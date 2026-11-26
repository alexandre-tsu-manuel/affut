// Affût extension: pure functions (no DOM, no chrome.*). Loaded as a classic script by the content script, the
// service worker (importScripts) and the extension pages; required by the node tests (tests/core.test.js).
// The extension stays thin on purpose: it sends raw material, the server parses.
(function (root) {
  'use strict';

  const DEDUP_WINDOW_MS = 10 * 60 * 1000;

  // ---- configuration -----------------------------------------------------------------------------------------
  // Everything that is specific to a site (which pages are ads or searches, where the ad id is, how a search is
  // paginated, where the ad's data and photos are, what a removed-ad page or a verification page looks like, the
  // autopilot's defaults) is DATA: a declarative document, the built-in copy (lib/config.builtin.js) or the one the
  // Affût server serves (GET api/capture/config). It holds no code: patterns, selectors, paths and numbers, read by
  // the interpreters below. A served document is checked (validateConfig) before it replaces the one in force:
  //   - shape, sizes, and every pattern (length, a compile inside try/catch, a static refusal of the constructions
  //     that can make a pattern catastrophically slow);
  //   - numbers within the HARD limits below (payload caps can only go down, the autopilot's defaults cannot be
  //     faster than 10 s per page...);
  //   - the stop rules can only be ADDED to: every built-in challenge pattern must still be there, the thresholds
  //     may only move towards "stops more easily"; the private-path list of this file (PRIVATE_SEGMENT) is not in
  //     the document at all, a document can only add patterns to it;
  //   - a site keeps its domain: a built-in site cannot be pointed at another domain, a new site cannot take the
  //     domain of another one, nor the Affût server's.
  // What a document can never do: make the extension act on a host the owner did not approve (the service worker
  // only captures where Chrome's permission was granted by his click), change the server address, or add anything
  // to what a capture holds (no cookie, no storage, no form value: not configurable).
  const BUILTIN = root.AffutBuiltinConfig || (typeof module !== 'undefined' && module.exports ? require('./config.builtin.js') : null);
  const SCHEMA = 1;
  const LIMITS_HARD = { html: 600000, htmlSearch: 1600000, text: 200000, images: 300, blob: 1500000, blobs: 2000000, payload: 2800000 };
  const HARD = {
    bytes: 200000, sites: 12, regex: 600, quantifiers: 10, list: 30, selector: 300, input: 4000,
    photos: { max_per_ad: [1, 30], max_thumbs: [0, 200], min_side: [60, 600] },
    cards: { max: [1, 200], text_max: [100, 3000], images_max: [0, 32] },
    scroll: { step_ms: [300, 10000], quiet_steps: [2, 20], max_steps: [1, 400], max_cards: [1, 200], max_updates: [1, 60] },
    autopilot: { intervalS: [10, 86400], variationPct: [0, 90], runCap: [1, 500], dayCap: [1, 2000], resumeH: [0, 720], pageTimeoutMs: [20000, 180000] },
    walk: { max_pages: [1, 500], max_ads_per_page: [1, 200], max_signature: [100, 2000], resume_ms: [0, 3600000] },
    // only towards "stops more easily" than the built-in values: smaller frames count, longer pages still count as short
    thresholds: { frameW: [50, 300], frameH: [50, 150], shortText: [1500, 20000], titleText: [4000, 50000], cards: [3, 50], cover: [0.1, 0.5], confirmMs: [1000, 10000] },
    goneStatuses: [404, 410],
  };
  const SITE_ID = /^[a-z][a-z0-9]{1,19}$/;
  const HOST_RX = /^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.){1,6}[a-z][a-z0-9-]{1,23}$/;
  const SUFFIXES = /^(?:co|com|org|net|gov|ac|gouv|asso|tm|nom|presse)\.[a-z]{2}$/;       // "co.uk", "gouv.fr"...: not a site's own domain
  const KEY_RX = /^[A-Za-z0-9_@$-]{1,60}$/;
  const PATH_RX = /^[A-Za-z0-9_@$-]{1,60}(?:\.[A-Za-z0-9_@$-]{1,60}){0,11}$/;
  const BLOB_KINDS = ['next_data', 'ld_json', 'json', 'state'];

  function parseUrl(url) {
    try { return new URL(String(url)); } catch (e) { return null; }
  }

  function own(o, k) {
    return Object.prototype.hasOwnProperty.call(o, k) ? o[k] : undefined;
  }

  // "0.5.0" vs "0.10.1" -> -1 | 0 | 1 (unreadable parts count as 0).
  function cmpVersion(a, b) {
    const pa = String(a || '').split('.'), pb = String(b || '').split('.');
    for (let i = 0; i < 3; i++) {
      const x = parseInt(pa[i], 10) || 0, y = parseInt(pb[i], 10) || 0;
      if (x !== y) return x < y ? -1 : 1;
    }
    return 0;
  }

  // Why a pattern of a configuration is refused, or null. Static checks only (nothing of it is run): its length, the
  // constructions JavaScript and the server's Python do not share (back-references, look-behind, named groups, \p),
  // at most 10 unbounded quantifiers, and no unbounded repetition of a group that itself ends with one, holds an
  // unbounded "." or an alternative with one — "(a+)+", "(.*x)*", "(a|b+)*": the shapes that backtrack without end.
  // Then it must compile.
  function regexProblem(src, flags) {
    if (typeof src !== 'string' || !src || src.length > HARD.regex) return 'motif absent ou trop long';
    if (flags != null && flags !== '' && flags !== 'i') return 'options non admises';
    if (/\\[1-9kpP]|\(\?<|\(\?P/.test(src)) return 'construction non admise';
    const stack = [{ tail: false, prev: false, dot: false, alt: false, unb: false }];
    let n = 0, i = 0, last = null;
    while (i < src.length) {
      const c = src[i], top = stack[stack.length - 1];
      if (c === '\\') { i += 2; last = {}; top.prev = top.tail; top.tail = false; continue; }
      if (c === '[') {
        i++;
        if (src[i] === '^') i++;
        if (src[i] === ']') i++;
        while (i < src.length && src[i] !== ']') i += src[i] === '\\' ? 2 : 1;
        if (i >= src.length) return 'classe non fermée';
        i++; last = {}; top.prev = top.tail; top.tail = false;
        continue;
      }
      if (c === '(') {
        stack.push({ tail: false, prev: false, dot: false, alt: false, unb: false });
        i++;
        if (src[i] === '?') i += 2;                       // (?:  (?=  (?!
        last = null;
        continue;
      }
      if (c === ')') {
        const g = stack.pop(), up = stack[stack.length - 1];
        if (!up) return 'parenthèses';
        up.dot = up.dot || g.dot; up.unb = up.unb || g.unb; up.prev = up.tail; up.tail = g.tail;
        last = { group: g };
        i++;
        continue;
      }
      if (c === '|') { top.alt = true; top.prev = false; top.tail = false; last = null; i++; continue; }
      if (c === '*' || c === '+' || c === '{') {
        let unbounded = c !== '{';
        if (c === '{') {
          const m = /^\{(\d{0,5})(,(\d{0,5}))?\}/.exec(src.slice(i, i + 14));
          if (!m) { i++; last = {}; top.prev = top.tail; top.tail = false; continue; }      // a literal brace
          if (+m[1] > 1000 || +(m[3] || 0) > 1000) return 'répétition trop grande';
          unbounded = !!m[2] && m[3] === '';
          i += m[0].length - 1;
        }
        i++;
        if (src[i] === '?') i++;                          // lazy
        if (unbounded) {
          if (++n > HARD.quantifiers) return 'trop de répétitions non bornées';
          const g = last && last.group;
          if (g && (g.tail || g.dot || (g.alt && g.unb))) return 'répétitions imbriquées';
          top.unb = true; top.tail = true;
          if (last && last.dot) top.dot = true;
        }
        continue;
      }
      if (c === '?') { top.tail = top.tail || top.prev; i++; continue; }      // optional: what came before may still end the group
      if (c === '^' || c === '$') { i++; continue; }
      last = { dot: c === '.' }; top.prev = top.tail; top.tail = false;
      i++;
    }
    if (stack.length !== 1) return 'parenthèses';
    try { new RegExp(src, flags || ''); } catch (e) { return 'ne compile pas'; }
    return null;
  }

  const isObj = v => !!v && typeof v === 'object' && !Array.isArray(v);
  const sameRx = (a, b) => isObj(a) && isObj(b) && a.re === b.re && (a.flags || '') === (b.flags || '');
  const overlap = (a, b) => a === b || a.endsWith('.' + b) || b.endsWith('.' + a);

  // Checks a configuration document. opts: {extVersion (this extension's), serverHost (the Affût server's host)}.
  // -> {ok, errors: [at most 20, in French], needsUpdate: the document asks for a newer extension}
  function validateConfig(doc, opts) {
    const o = opts || {}, errors = [], B = BUILTIN;
    const err = (path, msg) => { if (errors.length < 20) errors.push(path + ' : ' + msg); };
    const done = extra => Object.assign({ ok: !errors.length, errors, needsUpdate: false }, extra || {});
    if (!isObj(doc)) { err('document', 'objet JSON attendu'); return done(); }
    let size = 0;
    try { size = JSON.stringify(doc).length; } catch (e) { size = Infinity; }
    if (size > HARD.bytes) { err('document', 'trop volumineux'); return done(); }
    if (doc.schema !== SCHEMA) { err('schema', 'version de format inconnue de cette extension'); return done({ needsUpdate: typeof doc.schema === 'number' && doc.schema > SCHEMA }); }
    if (!Number.isInteger(doc.config_version) || doc.config_version < 1) err('config_version', 'entier positif attendu');
    if (typeof doc.updated_at !== 'string' || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$/.test(doc.updated_at)) err('updated_at', 'date ISO attendue');
    if (typeof doc.min_ext !== 'string' || !/^\d{1,4}\.\d{1,4}\.\d{1,4}$/.test(doc.min_ext)) err('min_ext', 'version attendue');
    else if (o.extVersion && cmpVersion(doc.min_ext, o.extVersion) > 0) {
      err('min_ext', 'mise à jour de l\'extension nécessaire (version ' + doc.min_ext + ' ou plus)');
      return done({ needsUpdate: true });
    }

    const num = (path, v, range, integer, optional) => {
      if (v == null && optional) return;
      if (typeof v !== 'number' || !Number.isFinite(v) || (integer && !Number.isInteger(v))) { err(path, 'nombre attendu'); return; }
      if (v < range[0] || v > range[1]) err(path, 'hors limites (' + range[0] + ' à ' + range[1] + ')');
    };
    const nums = (path, obj, ranges, integer) => {
      if (obj == null) return;
      if (!isObj(obj)) { err(path, 'objet attendu'); return; }
      for (const k of Object.keys(ranges)) num(path + '.' + k, obj[k], ranges[k], integer && k !== 'intervalS' && k !== 'variationPct' && k !== 'resumeH' && k !== 'cover', true);
    };
    const rx = (path, p) => {
      if (!isObj(p)) { err(path, 'motif {re, flags} attendu'); return; }
      const why = regexProblem(p.re, p.flags);
      if (why) err(path, why);
    };
    const rxList = (path, list, optional) => {
      if (list == null && optional !== false) return [];
      if (!Array.isArray(list) || list.length > HARD.list) { err(path, 'liste d\'au plus ' + HARD.list + ' motifs attendue'); return []; }
      list.forEach((p, i) => rx(path + '[' + i + ']', p));
      return list;
    };
    const sel = (path, v) => {
      if (v == null) return;
      if (typeof v !== 'string' || !v.trim() || v.length > HARD.selector || /[<>{}]/.test(v)) err(path, 'sélecteur CSS attendu');
    };
    const key = (path, v, optional) => {
      if (v == null && optional) return;
      if (typeof v !== 'string' || !PATH_RX.test(v)) err(path, 'chemin a.b.c attendu');
    };
    const host = (path, v) => {
      if (typeof v !== 'string' || v.length > 100 || !HOST_RX.test(v)) { err(path, 'nom d\'hôte attendu'); return false; }
      return true;
    };
    const blobValue = (path, v) => {
      if (v == null) return;
      if (!isObj(v) || !BLOB_KINDS.includes(v.kind)) { err(path, '{kind, path} attendu'); return; }
      key(path + '.path', v.path);
    };
    // a list that can only be added to: every pattern of the built-in list must still be there
    const superset = (path, list, base) => {
      for (const b of base || []) if (!(Array.isArray(list) && list.some(p => sameRx(p, b)))) { err(path, 'une règle d\'origine ne peut pas être retirée'); return; }
    };
    const photos = (path, p) => {
      if (p == null) return;
      if (!isObj(p)) { err(path, 'objet attendu'); return; }
      nums(path, p, HARD.photos, true);
      if (p.hosts != null) {
        if (!Array.isArray(p.hosts) || p.hosts.length > 8) err(path + '.hosts', 'liste d\'au plus 8 hôtes attendue');
        else p.hosts.forEach((h, i) => host(path + '.hosts[' + i + ']', h));
      }
      if (p.path_require != null) rx(path + '.path_require', p.path_require);
      if (p.key_path != null) { rx(path + '.key_path', p.key_path); num(path + '.key_path.group', p.key_path && p.key_path.group, [1, 9], true, true); }
      rxList(path + '.exclude_path', p.exclude_path);
      for (const k of ['exclude_param', 'rank']) {
        rxList(path + '.' + k, p[k]).forEach((r, i) => {
          if (isObj(r) && r.param != null && !/^[A-Za-z0-9_.-]{1,40}$/.test(String(r.param))) err(path + '.' + k + '[' + i + '].param', 'nom de paramètre attendu');
          if (k === 'rank' && isObj(r) && r.dims !== true) num(path + '.rank[' + i + '].value', r.value, [0, 100000], true);
        });
      }
      if (p.size_params != null && !(Array.isArray(p.size_params) && p.size_params.length <= 2 && p.size_params.every(k => typeof k === 'string' && /^[A-Za-z0-9_.-]{1,40}$/.test(k)))) err(path + '.size_params', 'au plus deux noms de paramètre');
      num(path + '.rank_default', p.rank_default, [0, 100000], true, true);
    };
    const cards = (path, c) => {
      if (c == null) return;
      if (!isObj(c)) { err(path, 'objet attendu'); return; }
      nums(path, c, HARD.cards, true);
      sel(path + '.selector', c.selector); sel(path + '.link', c.link);
      if (c.batch != null) {
        if (!isObj(c.batch) || typeof c.batch.attr !== 'string' || !/^data-[a-z0-9-]{1,40}$/.test(c.batch.attr)) err(path + '.batch', '{selector, attr: data-…} attendu');
        else sel(path + '.batch.selector', c.batch.selector);
        if (isObj(c.batch) && typeof c.batch.selector !== 'string') err(path + '.batch.selector', 'sélecteur CSS attendu');
      }
    };
    const gone = (path, g) => {
      if (g == null) return;
      if (!isObj(g)) { err(path, 'objet attendu'); return; }
      rxList(path + '.phrases', g.phrases);
      if (g.statuses != null && !(Array.isArray(g.statuses) && g.statuses.every(s => HARD.goneStatuses.includes(s)))) err(path + '.statuses', '404 et 410 seulement');
    };
    const challenge = (path, c, base) => {
      if (c == null && !base) return;
      if (!isObj(c)) { err(path, 'objet attendu'); return; }
      for (const k of ['frame_wall', 'frame_form', 'titles', 'phrases']) { rxList(path + '.' + k, c[k]); if (base) superset(path + '.' + k, c[k], base[k]); }
      if (c.statuses != null && !(Array.isArray(c.statuses) && c.statuses.length <= 6 && c.statuses.every(s => Number.isInteger(s) && s >= 400 && s <= 599))) err(path + '.statuses', 'codes HTTP 4xx / 5xx attendus');
      if (base && !(base.statuses || []).every(s => Array.isArray(c.statuses) && c.statuses.includes(s))) err(path + '.statuses', 'un code d\'origine ne peut pas être retiré');
      nums(path + '.thresholds', c.thresholds, HARD.thresholds, false);
    };
    const autopilot = (path, a, s) => {
      if (a == null) return;
      nums(path, a, HARD.autopilot, true);
      if (isObj(a) && a.resumeH != null && a.resumeH > 0 && a.resumeH < 1) err(path + '.resumeH', '0 (manuel) ou au moins 1 heure');
      if (isObj(a) && a.outOfCriteria != null && typeof a.outOfCriteria !== 'boolean') err(path + '.outOfCriteria', 'booléen attendu');
      // the owner's declaration, served by Affût per site (0.6.0); never a default for every site
      if (isObj(a) && a.allowed != null && (typeof a.allowed !== 'boolean' || !s)) err(path + '.allowed', s ? 'booléen attendu' : 'propre à chaque site');
      if (isObj(a) && a.start_search != null) {
        const u = typeof a.start_search === 'string' && a.start_search.length <= 1000 ? parseUrl(a.start_search) : null;
        if (!s || !u || u.protocol !== 'https:' || u.username || u.password || !(Array.isArray(s.hosts) && s.hosts.includes(u.hostname))) err(path + '.start_search', 'adresse https d\'une recherche de ce site attendue');
      }
    };
    const walk = (path, w) => {
      if (w == null) return;
      nums(path, w, HARD.walk, true);
      if (isObj(w) && w.can_complete != null && typeof w.can_complete !== 'boolean') err(path + '.can_complete', 'booléen attendu');
    };

    if (!isObj(doc.limits)) err('limits', 'objet attendu');
    else for (const k of Object.keys(LIMITS_HARD)) num('limits.' + k, doc.limits[k], [1, LIMITS_HARD[k]], true);

    const d = doc.defaults, bd = (B && B.defaults) || {};
    if (!isObj(d)) { err('defaults', 'objet attendu'); return done(); }
    rxList('defaults.private_segments', d.private_segments); superset('defaults.private_segments', d.private_segments, bd.private_segments);
    rxList('defaults.volatile_params', d.volatile_params);
    photos('defaults.photos', d.photos); cards('defaults.cards', d.cards); gone('defaults.gone', d.gone);
    challenge('defaults.challenge', d.challenge, bd.challenge || {});
    autopilot('defaults.autopilot', d.autopilot, null); walk('defaults.walk', d.walk);

    const sites = doc.sites;
    if (!Array.isArray(sites) || !sites.length || sites.length > HARD.sites) { err('sites', 'liste de 1 à ' + HARD.sites + ' sites attendue'); return done(); }
    const seen = [];
    sites.forEach((s, n) => {
      const at = 'sites[' + n + ']';
      if (!isObj(s)) { err(at, 'objet attendu'); return; }
      if (typeof s.id !== 'string' || !SITE_ID.test(s.id)) { err(at + '.id', 'identifiant attendu (lettres minuscules, chiffres)'); return; }
      const p = at + '(' + s.id + ')';
      if (typeof s.label !== 'string' || !s.label.trim() || s.label.length > 40 || /[<>*]/.test(s.label)) err(p + '.label', 'nom court attendu');
      for (const k of ['validated', 'enabled']) if (s[k] != null && typeof s[k] !== 'boolean') err(p + '.' + k, 'booléen attendu');
      if (!host(p + '.domain', s.domain)) return;
      if (SUFFIXES.test(s.domain)) err(p + '.domain', 'domaine trop large');
      if (seen.some(x => x.id === s.id)) err(p + '.id', 'identifiant en double');
      if (seen.some(x => overlap(x.domain, s.domain))) err(p + '.domain', 'domaine déjà pris par un autre site');
      seen.push({ id: s.id, domain: s.domain });
      for (const b of (B && B.sites) || []) {
        if (b.id === s.id && b.domain !== s.domain) err(p + '.domain', 'le domaine d\'un site d\'origine ne peut pas changer');
        if (b.id !== s.id && overlap(b.domain, s.domain)) err(p + '.domain', 'domaine d\'un site d\'origine');
      }
      if (o.serverHost && overlap(String(o.serverHost).toLowerCase(), s.domain)) err(p + '.domain', 'c\'est le serveur Affût');
      if (!Array.isArray(s.hosts) || !s.hosts.length || s.hosts.length > 6) err(p + '.hosts', 'liste de 1 à 6 hôtes attendue');
      else {
        s.hosts.forEach((h, i) => { if (host(p + '.hosts[' + i + ']', h) && !(h === s.domain || h.endsWith('.' + s.domain))) err(p + '.hosts[' + i + ']', 'hors du domaine du site'); });
        const want = s.hosts.map(h => 'https://' + h + '/*').sort();
        if (!Array.isArray(s.matches) || JSON.stringify(s.matches.slice().sort()) !== JSON.stringify(want)) err(p + '.matches', 'https://<hôte>/* pour chaque hôte, rien d\'autre');
      }
      if (!Array.isArray(s.ad_paths) || !s.ad_paths.length || s.ad_paths.length > 12) err(p + '.ad_paths', 'liste de 1 à 12 motifs attendue');
      else s.ad_paths.forEach((r, i) => { rx(p + '.ad_paths[' + i + ']', r); num(p + '.ad_paths[' + i + '].group', isObj(r) ? r.group : null, [1, 9], true, true); });
      rxList(p + '.search_paths', s.search_paths); rxList(p + '.private_paths', s.private_paths); rxList(p + '.volatile_params', s.volatile_params);
      const pg = s.pagination;
      if (!isObj(pg) || !['param', 'scroll', 'none'].includes(pg.mode)) err(p + '.pagination.mode', 'param, scroll ou none attendu');
      else {
        if (pg.mode === 'param' && !(typeof pg.param === 'string' && /^[A-Za-z0-9_.-]{1,40}$/.test(pg.param))) err(p + '.pagination.param', 'nom de paramètre attendu');
        num(p + '.pagination.max_page', pg.max_page, [1, 500], true, true);
        sel(p + '.pagination.next_link', pg.next_link); sel(p + '.pagination.more_selector', pg.more_selector);
        blobValue(p + '.pagination.max_pages', pg.max_pages); blobValue(p + '.pagination.total', pg.total);
        nums(p + '.pagination', pg, HARD.scroll, true);
        if (pg.path_pages != null) {
          const pp = pg.path_pages;
          if (!isObj(pp)) err(p + '.pagination.path_pages', 'objet attendu');
          else {
            rx(p + '.pagination.path_pages', pp);
            num(p + '.pagination.path_pages.base_group', pp.base_group, [1, 9], true); num(p + '.pagination.path_pages.page_group', pp.page_group, [1, 9], true);
            if (typeof pp.canonical !== 'string' || !/^\/(?:[a-z0-9-]{1,40}\/){1,3}$/.test(pp.canonical)) err(p + '.pagination.path_pages.canonical', 'préfixe de chemin attendu (/xxx/)');
          }
        }
        if (pg.end_marker != null) {
          if (!isObj(pg.end_marker)) err(p + '.pagination.end_marker', 'objet attendu');
          else { sel(p + '.pagination.end_marker.selector', pg.end_marker.selector); if (pg.end_marker.text != null) rx(p + '.pagination.end_marker.text', pg.end_marker.text); }
        }
      }
      if (s.ad_data != null && !(Array.isArray(s.ad_data) && s.ad_data.length <= 8)) err(p + '.ad_data', 'liste d\'au plus 8 emplacements attendue');
      else (s.ad_data || []).forEach((l, i) => {
        const q = p + '.ad_data[' + i + ']';
        if (!isObj(l) || !BLOB_KINDS.includes(l.kind)) { err(q + '.kind', BLOB_KINDS.join(', ') + ' attendu'); return; }
        if (l.assign != null && !/^[A-Za-z0-9_$]{1,80}$/.test(String(l.assign))) err(q + '.assign', 'nom de variable attendu');
        if (l.script_id != null && !(typeof l.script_id === 'string' && l.script_id.length <= 80)) err(q + '.script_id', 'texte court attendu');
        sel(q + '.selector', l.selector); key(q + '.ad_path', l.ad_path, true); key(q + '.id_path', l.id_path, true);
        if (l.find != null) {
          if (!isObj(l.find) || typeof l.find.id_key !== 'string' || !KEY_RX.test(l.find.id_key)) err(q + '.find.id_key', 'clé attendue');
          else if (l.find.require_any != null && !(Array.isArray(l.find.require_any) && l.find.require_any.length <= 6 &&
            l.find.require_any.every(r => isObj(r) && typeof r.key === 'string' && KEY_RX.test(r.key) && ['object', 'string', 'number', 'array'].includes(r.type)))) err(q + '.find.require_any', '{key, type} attendus');
        }
        if (l.ld_types != null && !(Array.isArray(l.ld_types) && l.ld_types.length <= 20 && l.ld_types.every(t => typeof t === 'string' && /^[A-Za-z]{1,40}$/.test(t)))) err(q + '.ld_types', 'liste de types attendue');
        if (l.gallery != null && !(Array.isArray(l.gallery) && l.gallery.length <= 8)) err(q + '.gallery', 'liste d\'au plus 8 chemins attendue');
        else (l.gallery || []).forEach((g, j) => { if (!isObj(g)) err(q + '.gallery[' + j + ']', 'objet attendu'); else { key(q + '.gallery[' + j + '].path', g.path); key(q + '.gallery[' + j + '].item', g.item, true); } });
        // without a check of the ad id, a blob cannot be the last word on which pictures are the ad's own
        if (l.authoritative === true && !(l.find || (l.ad_path && l.id_path))) err(q + '.authoritative', 'réservé aux emplacements qui vérifient l\'identifiant de l\'annonce');
      });
      if (s.dom != null) {
        if (!isObj(s.dom)) err(p + '.dom', 'objet attendu');
        else {
          sel(p + '.dom.gallery', s.dom.gallery);
          if (s.dom.exclude != null && !(Array.isArray(s.dom.exclude) && s.dom.exclude.length <= 20)) err(p + '.dom.exclude', 'liste d\'au plus 20 sélecteurs attendue');
          else (s.dom.exclude || []).forEach((x, i) => { if (x == null) err(p + '.dom.exclude[' + i + ']', 'sélecteur CSS attendu'); else sel(p + '.dom.exclude[' + i + ']', x); });
        }
      }
      cards(p + '.cards', s.cards); photos(p + '.photos', s.photos); gone(p + '.gone', s.gone);
      challenge(p + '.challenge', s.challenge, null);
      autopilot(p + '.autopilot', s.autopilot, s); walk(p + '.walk', s.walk);
    });
    // an image host is fetched by the service worker: it cannot be a page host of a site, nor the Affût server
    const pageHosts = [].concat(...sites.map(s => (isObj(s) && Array.isArray(s.hosts) ? s.hosts : [])));
    sites.forEach(s => ((isObj(s) && isObj(s.photos) && Array.isArray(s.photos.hosts) && s.photos.hosts) || []).forEach(h => {
      if (pageHosts.includes(h) || (o.serverHost && h === String(o.serverHost).toLowerCase())) err('sites(' + s.id + ').photos.hosts', 'hôte de pages, pas d\'images');
    }));
    return done();
  }

  // ---- the configuration in force, compiled ---------------------------------------------------------------------
  const rxOf = p => new RegExp(p.re, p.flags || '');
  const test = (rx, s) => rx.test(String(s == null ? '' : s).slice(0, HARD.input));       // patterns never see more than 4 000 characters
  const first = (...vals) => vals.find(v => v != null);

  function compile(doc) {
    const d = doc.defaults || {}, dp = d.photos || {}, dc = d.cards || {}, dg = d.gone || {}, dch = d.challenge || {}, dap = d.autopilot || {}, dw = d.walk || {};
    const rxs = (...lists) => [].concat(...lists.map(l => l || [])).map(rxOf);
    const stop = c => ({
      frameWall: rxs(dch.frame_wall, c.frame_wall), frameForm: rxs(dch.frame_form, c.frame_form), titles: rxs(dch.titles, c.titles), phrases: rxs(dch.phrases, c.phrases),
      statuses: Array.from(new Set((dch.statuses || []).concat(c.statuses || []))),
      thr: Object.assign({ frameW: 300, frameH: 150, shortText: 1500, titleText: 4000, cards: 3, cover: 0.5, confirmMs: 3000 }, dch.thresholds || {}, c.thresholds || {}),
    });
    const ap = a => ({ intervalS: first(a.intervalS, dap.intervalS, 30), variationPct: first(a.variationPct, dap.variationPct, 25), runCap: first(a.runCap, dap.runCap, 80),
      dayCap: first(a.dayCap, dap.dayCap, 300), resumeH: first(a.resumeH, dap.resumeH, 6), pageTimeoutMs: first(a.pageTimeoutMs, dap.pageTimeoutMs, 60000),
      outOfCriteria: first(a.outOfCriteria, dap.outOfCriteria, false) === true,      // also open the ads out of the owners' criteria (0.5.3)
      startSearch: a.start_search || null,
      allowed: a.allowed === true });        // the household's owner declared this site (served by Affût, 0.6.0): never from the defaults
    const walk = w => ({ maxPages: first(w.max_pages, dw.max_pages, 500), maxAdsPerPage: first(w.max_ads_per_page, dw.max_ads_per_page, 200),
      maxSignature: first(w.max_signature, dw.max_signature, 2000), resumeMs: first(w.resume_ms, dw.resume_ms, 3600000), canComplete: first(w.can_complete, dw.can_complete, true) === true });
    const out = { doc, limits: Object.assign({}, doc.limits), sites: {}, ids: [], photoHosts: {}, apHosts: {}, privateSegments: rxs(d.private_segments),
      stop: stop({}), ap: ap({}), walk: walk({}), gonePhrases: rxs(dg.phrases), volatile: rxs(d.volatile_params),
      photo: { maxPerAd: first(dp.max_per_ad, 20), maxThumbs: first(dp.max_thumbs, 60), minSide: first(dp.min_side, 120) } };
    for (const s of doc.sites) {
      if (s.enabled === false) continue;
      const p = s.photos || {}, c = s.cards || {}, g = s.gone || {}, pg = s.pagination || {}, em = pg.end_marker || {};
      const site = {
        id: s.id, label: s.label, validated: s.validated === true, domain: s.domain, hosts: s.hosts.slice(), matches: s.matches.slice(),
        adPaths: s.ad_paths.map(r => ({ rx: rxOf(r), group: r.group || 1 })), searchPaths: rxs(s.search_paths), privatePaths: rxs(s.private_paths),
        volatile: rxs(d.volatile_params, s.volatile_params),
        pagination: { mode: pg.mode, param: pg.mode === 'param' ? pg.param : null, maxPage: first(pg.max_page, 500), nextLink: pg.next_link || null,
          maxPages: pg.max_pages || null, total: pg.total || null, stepMs: first(pg.step_ms, 900), quietSteps: first(pg.quiet_steps, 4), maxSteps: first(pg.max_steps, 120),
          maxCards: first(pg.max_cards, 200), maxUpdates: first(pg.max_updates, 40), endSelector: em.selector || null, endText: em.text ? rxOf(em.text) : null,
          moreSelector: pg.more_selector || null,
          pathPages: pg.path_pages ? { rx: rxOf(pg.path_pages), base: pg.path_pages.base_group, page: pg.path_pages.page_group, canonical: pg.path_pages.canonical } : null },
        adData: (s.ad_data || []).map(l => Object.assign({}, l)),
        dom: { gallery: (s.dom && s.dom.gallery) || null, exclude: ((s.dom && s.dom.exclude) || []).slice() },
        cards: { selector: first(c.selector, dc.selector, null), link: first(c.link, dc.link, 'a[href]'), max: first(c.max, dc.max, 200),
          textMax: first(c.text_max, dc.text_max, 1500), imagesMax: first(c.images_max, dc.images_max, 16),
          batch: c.batch ? { selector: c.batch.selector, attr: c.batch.attr } : null },
        photos: { hosts: (p.hosts || []).slice(), pathRequire: p.path_require ? rxOf(p.path_require) : null, excludePath: rxs(dp.exclude_path, p.exclude_path),
          excludeParam: (p.exclude_param || []).map(r => ({ param: r.param || null, rx: rxOf(r) })), sizeParams: p.size_params || null,
          keyPath: p.key_path ? { rx: rxOf(p.key_path), group: p.key_path.group || 1 } : null,
          rank: (p.rank || []).map(r => ({ param: r.param || null, rx: rxOf(r), value: r.value, dims: r.dims === true })), rankDefault: first(p.rank_default, 300),
          maxPerAd: first(p.max_per_ad, dp.max_per_ad, 20), maxThumbs: first(p.max_thumbs, dp.max_thumbs, 60), minSide: first(p.min_side, dp.min_side, 120) },
        gone: { statuses: Array.from(new Set((dg.statuses || []).concat(g.statuses || []))), phrases: rxs(dg.phrases, g.phrases) },
        stop: stop(s.challenge || {}), ap: ap(s.autopilot || {}), walk: walk(s.walk || {}),
      };
      out.sites[s.id] = site; out.ids.push(s.id);
      for (const h of site.hosts) out.apHosts[h] = s.id;
      for (const h of site.photos.hosts) if (!(h in out.photoHosts)) out.photoHosts[h] = s.id;
    }
    return out;
  }

  if (!BUILTIN) throw new Error('Affût: lib/config.builtin.js must be loaded before lib/core.js');
  {
    const v = validateConfig(BUILTIN);
    if (!v.ok) throw new Error('Affût: built-in configuration invalid: ' + v.errors.join(' ; '));
  }
  let ACTIVE = compile(BUILTIN);

  // Puts a document in force when it is valid; otherwise the one in force stays. -> validateConfig's result.
  function useConfig(doc, opts) {
    const v = validateConfig(doc, opts);
    if (v.ok) {
      try { ACTIVE = compile(JSON.parse(JSON.stringify(doc))); } catch (e) { return { ok: false, errors: ['document : illisible (' + (e && e.message || e) + ')'], needsUpdate: false }; }
    }
    return v;
  }

  function resetConfig() {
    ACTIVE = compile(BUILTIN);
  }

  // What the popup shows about the configuration in force.
  function configInfo() {
    const doc = ACTIVE.doc;
    return { config_version: doc.config_version, updated_at: doc.updated_at, min_ext: doc.min_ext, builtin: doc === BUILTIN,
      sites: ACTIVE.ids.map(id => { const s = ACTIVE.sites[id]; return { id, label: s.label, validated: s.validated, hosts: s.hosts.slice(), imageHosts: s.photos.hosts.slice(), mode: s.pagination.mode }; }) };
  }

  const siteRules = id => own(ACTIVE.sites, id) || null;

  // The Chrome origins a site needs: its pages (content script, autopilot tab) and its image hosts (photo fetches).
  function siteOrigins(id) {
    const s = siteRules(id);
    return s ? { pages: s.hosts.map(h => 'https://' + h + '/*'), images: s.photos.hosts.map(h => 'https://' + h + '/*') } : { pages: [], images: [] };
  }

  // May a page be captured? Only an https page of a host of a configured site that the owner granted (`granted`: the
  // host names Chrome's permissions cover, whatever the configuration says).
  function mayCapture(url, granted) {
    const u = parseUrl(url), site = u ? siteOf(u.href) : null;
    if (!site || !granted) return false;
    const host = u.hostname.toLowerCase();
    return own(ACTIVE.apHosts, host) === site && (granted instanceof Set ? granted.has(host) : Array.isArray(granted) && granted.includes(host));
  }

  // ---- URLs --------------------------------------------------------------------------------------------------
  function siteOf(url) {
    const u = parseUrl(url);
    if (!u || u.protocol !== 'https:') return null;
    const host = u.hostname.toLowerCase().replace(/\.$/, '');
    for (const id of ACTIVE.ids) {
      const dom = ACTIVE.sites[id].domain;
      if (host === dom || host.endsWith('.' + dom)) return id;
    }
    return null;
  }

  // Account, messaging, payment, publishing... never captured, whatever the page contains. This list is NOT part of
  // the configuration: a document can add patterns (defaults.private_segments, sites[].private_paths), never remove.
  const PRIVATE_SEGMENT = /^(?:compte|account|mon-?compte|espace[a-z-]*|messages?|messagerie|mes-[a-z-]+|favoris|favorites|login|logout|connexion|deconnexion|inscription|auth[a-z-]*|oauth[a-z-]*|profile?|profil|paiement|payment|checkout|deposer[a-z-]*|panier|parametres|settings|alertes?|dashboard|users?|membres?|member|transactions?|commandes?|reservations?|candidatures?|dossier[a-z-]*)$/i;

  // `site` (optional): also that site's own private paths.
  function isPrivatePath(pathname, site) {
    const path = String(pathname || ''), segs = path.split('/').filter(Boolean).slice(0, 2).map(s => s.replace(/\.html?$/i, ''));
    if (segs.some(s => PRIVATE_SEGMENT.test(s) || ACTIVE.privateSegments.some(rx => test(rx, s)))) return true;
    const s = site ? siteRules(site) : null;
    return !!s && s.privatePaths.some(rx => test(rx, path));
  }

  // Ad id guessed from the URL path (same shapes as the e-mail alert links). null when the path is not an ad.
  function externalId(url) {
    const site = siteOf(url), u = parseUrl(url);
    if (!site || isPrivatePath(u.pathname, site) || u.pathname.length > 2000) return null;
    for (const r of ACTIVE.sites[site].adPaths) {
      const m = r.rx.exec(u.pathname);
      if (m && m[r.group]) return String(m[r.group]);
    }
    return null;
  }

  function isSearchPath(site, pathname) {
    const s = siteRules(site);
    return !!s && s.searchPaths.some(rx => test(rx, pathname));
  }

  const AD_LD = /^(?:Apartment|House|Residence|SingleFamilyResidence|Accommodation|RealEstateListing|Product|Offer)$/;
  const SEARCH_LD = /^(?:ItemList|SearchResultsPage|CollectionPage|OfferCatalog)$/;

  // -> {type: 'ad' | 'search' | 'other', basis: 'url' | 'hint' | 'private' | 'site' | 'none'}
  // hints (optional, from the page): {nextPage: page name in __NEXT_DATA__, ldTypes: [@type of the JSON-LD blocks]}.
  // The URL decides when it can (the site's ad_paths, then its search_paths); the hints are the fallback for URL
  // shapes nobody has seen yet — the way a page of a site whose rules are still hypotheses gets captured anyway.
  function detectPageType(url, hints) {
    const site = siteOf(url), u = parseUrl(url);
    if (!site) return { type: 'other', basis: 'site' };
    if (isPrivatePath(u.pathname, site)) return { type: 'other', basis: 'private' };
    if (externalId(url)) return { type: 'ad', basis: 'url' };
    if (isSearchPath(site, u.pathname)) return { type: 'search', basis: 'url' };
    const h = hints || {};
    const page = String(h.nextPage || '').toLowerCase();
    if (/(^|\/)(ad|adview|annonce|detail|classified)(\/|$|\[)/.test(page)) return { type: 'ad', basis: 'hint' };
    if (/search|recherche|listing|list(\/|$)/.test(page)) return { type: 'search', basis: 'hint' };
    const types = Array.isArray(h.ldTypes) ? h.ldTypes.map(String) : [];
    if (types.some(t => SEARCH_LD.test(t))) return { type: 'search', basis: 'hint' };
    if (types.some(t => AD_LD.test(t))) return { type: 'ad', basis: 'hint' };
    return { type: 'other', basis: 'none' };
  }

  // Only links of the configured sites are ever opened by the popup, whatever the server answers.
  function isAllowedAdUrl(url) {
    const u = parseUrl(url), site = u ? siteOf(url) : null;
    return !!(u && site && !u.username && !u.password && !isPrivatePath(u.pathname, site));
  }

  function dedupKey(url) {
    const u = parseUrl(url);
    if (!u) return String(url);
    u.hash = '';
    return u.href;
  }

  // ---- dedup window ------------------------------------------------------------------------------------------
  // log: {[dedupKey]: {h: content hash, t: ms}}. Send when the URL was not sent within the window, or its content changed.
  function shouldSend(log, url, hash, now, windowMs) {
    const e = (log || {})[dedupKey(url)];
    if (!e) return true;
    if (now - e.t >= (windowMs == null ? DEDUP_WINDOW_MS : windowMs) || now < e.t) return true;
    return e.h !== hash;
  }

  function recordSent(log, url, hash, now, windowMs, maxEntries) {
    const w = windowMs == null ? DEDUP_WINDOW_MS : windowMs, out = {};
    const keep = Object.entries(log || {}).filter(([, e]) => e && now - e.t < w && now >= e.t);
    keep.sort((a, b) => b[1].t - a[1].t);
    for (const [k, e] of keep.slice(0, (maxEntries || 300) - 1)) out[k] = e;
    out[dedupKey(url)] = { h: hash, t: now };
    return out;
  }

  // ---- hash --------------------------------------------------------------------------------------------------
  function hashText(s) {
    s = String(s == null ? '' : s);
    let a = 0x811c9dc5, b = 0x01000193 ^ s.length;
    for (let i = 0; i < s.length; i++) {
      const c = s.charCodeAt(i);
      a = Math.imul(a ^ c, 0x01000193);
      b = Math.imul(b ^ c, 0x5bd1e995) ^ (b >>> 13);
    }
    return (a >>> 0).toString(16).padStart(8, '0') + (b >>> 0).toString(16).padStart(8, '0');
  }

  // ---- HTML: one pass that gives the sanitised HTML, its text and its image URLs --------------------------------
  const RAW_DROP = new Set(['script', 'style', 'textarea', 'iframe', 'noscript', 'xmp', 'noembed', 'noframes']);   // dropped with their raw text
  const NEST_DROP = new Set(['svg', 'select', 'template', 'object', 'canvas', 'datalist', 'math', 'frameset', 'dialog']);  // dropped with their subtree
  const VOID_DROP = new Set(['input', 'link', 'meta', 'base', 'embed', 'frame', 'param']);
  const UNWRAP = new Set(['form', 'html', 'head', 'body']);       // tag removed, children kept (a form may wrap the whole result list)
  const VOID = new Set(['area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input', 'link', 'meta', 'param', 'source', 'track', 'wbr', 'frame']);
  const BLOCK = new Set(['address', 'article', 'aside', 'blockquote', 'br', 'dd', 'details', 'div', 'dl', 'dt', 'fieldset', 'figcaption', 'figure',
    'footer', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'header', 'hr', 'li', 'main', 'nav', 'ol', 'p', 'pre', 'section', 'summary', 'table', 'tr', 'td', 'th', 'ul']);
  const DROP_ATTR = /^(?:on.*|style|value|checked|selected|nonce|integrity|srcdoc|placeholder|autocomplete|action|formaction|contenteditable|ping)$/i;
  const IMG_ATTR = /^(?:src|data-src|data-lazy|data-lazy-src|data-original|poster)$/i;
  const SRCSET_ATTR = /^(?:srcset|data-srcset|imagesrcset)$/i;
  const ENTITIES = { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", nbsp: ' ', euro: '€', eacute: 'é', egrave: 'è', agrave: 'à', ccedil: 'ç', sup2: '²' };

  function decodeEntities(s) {
    return String(s).replace(/&(#x[0-9a-f]+|#\d+|[a-z][a-z0-9]*);/gi, (m, e) => {
      if (e[0] === '#') {
        const n = e[1] === 'x' || e[1] === 'X' ? parseInt(e.slice(2), 16) : parseInt(e.slice(1), 10);
        try { return n === 160 ? ' ' : String.fromCodePoint(n); } catch (err) { return ''; }
      }
      const k = e.toLowerCase();
      return Object.prototype.hasOwnProperty.call(ENTITIES, k) ? ENTITIES[k] : m;
    });
  }

  function escAttr(v) {
    return String(v).replace(/"/g, '&quot;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
  }

  function absUrl(raw, base) {
    const v = decodeEntities(String(raw || '')).trim();
    if (!v || /^(?:data|blob|javascript|about|chrome|chrome-extension):/i.test(v)) return null;
    try {
      const u = base ? new URL(v, base) : new URL(v);
      return u.protocol === 'https:' || u.protocol === 'http:' ? u.href : null;
    } catch (e) { return null; }
  }

  const ATTR_RX = /\s*([^\s"'<>\/=]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/y;
  const TAG_RX = /<(\/?)([a-zA-Z][^\s\/>]*)/y;
  const END_RX = /\s*(\/?)>/y;

  // distill(html, {baseUrl, maxHtml, maxText, maxImages}) -> {html, html_truncated, text, text_truncated, images, removed}
  // Removes scripts, styles, iframes, SVG, form controls (inputs, textareas, selects: so no typed or default value can
  // leave the page), editable regions, event handlers, inline styles and `value` attributes. <form> tags are unwrapped.
  // The text and the image URLs come from the whole input; only the HTML copy is capped (at a tag boundary).
  function distill(html, opts) {
    const o = opts || {}, src = String(html == null ? '' : html), n = src.length;
    const maxHtml = o.maxHtml == null ? ACTIVE.limits.html : o.maxHtml, maxText = o.maxText == null ? ACTIVE.limits.text : o.maxText;
    const maxImages = o.maxImages == null ? ACTIVE.limits.images : o.maxImages;
    const out = [], text = [], images = [], seen = new Set();
    let outLen = 0, truncated = false, removed = 0, i = 0, skip = null;

    const emit = s => {
      if (truncated || !s) return;
      if (outLen + s.length > maxHtml) { truncated = true; return; }
      out.push(s); outLen += s.length;
    };
    const image = raw => {
      const u = absUrl(raw, o.baseUrl);
      if (u && !seen.has(u) && images.length < maxImages) { seen.add(u); images.push(u); }
    };

    while (i < n) {
      const lt = src.indexOf('<', i);
      const chunk = src.slice(i, lt < 0 ? n : lt);
      if (chunk && !skip) { emit(chunk); text.push(chunk); }
      if (lt < 0) break;
      if (src.startsWith('<!--', lt)) {
        const end = src.indexOf('-->', lt + 4);
        i = end < 0 ? n : end + 3;
        continue;
      }
      TAG_RX.lastIndex = lt;
      const t = TAG_RX.exec(src);
      if (!t) {                                    // "<!doctype", "<?...", or a stray "<" in text
        if (src[lt + 1] === '!' || src[lt + 1] === '?') {
          const end = src.indexOf('>', lt);
          i = end < 0 ? n : end + 1;
        } else {
          if (!skip) { emit('&lt;'); text.push('<'); }
          i = lt + 1;
        }
        continue;
      }
      const closing = t[1] === '/', name = t[2].toLowerCase();
      let p = TAG_RX.lastIndex;
      const attrs = [];
      let ended = false, editable = false;
      for (;;) {
        END_RX.lastIndex = p;
        const e = END_RX.exec(src);
        if (e) { p = END_RX.lastIndex; ended = true; break; }
        ATTR_RX.lastIndex = p;
        const a = ATTR_RX.exec(src);
        if (!a || ATTR_RX.lastIndex === p) break;
        p = ATTR_RX.lastIndex;
        attrs.push([a[1], a[2] != null ? a[2] : a[3] != null ? a[3] : a[4] != null ? a[4] : null]);
      }
      if (!ended) {                                // broken tag: drop it up to the next ">" (or everything)
        const end = src.indexOf('>', p);
        i = end < 0 ? n : end + 1;
        continue;
      }
      i = p;

      if (skip) {                                  // inside a dropped subtree: only count same-name nesting
        if (name === skip.name) {
          if (closing) { if (--skip.depth === 0) skip = null; } else if (!VOID.has(name)) skip.depth++;
        }
        continue;
      }
      if (closing) {
        if (BLOCK.has(name)) text.push('\n');
        if (!UNWRAP.has(name) && !RAW_DROP.has(name) && !NEST_DROP.has(name) && !VOID.has(name)) emit('</' + name + '>');
        continue;
      }
      if (RAW_DROP.has(name)) {                    // raw text element: jump to its end tag
        const rx = new RegExp('</' + name + '\\s*>', 'ig');
        rx.lastIndex = i;
        i = rx.exec(src) ? rx.lastIndex : n;
        removed++;
        continue;
      }
      for (const [k, v] of attrs) {
        if (/^contenteditable$/i.test(k) && String(v == null ? '' : v).toLowerCase() !== 'false') editable = true;
      }
      if (NEST_DROP.has(name) || (editable && !VOID.has(name))) { skip = { name, depth: 1 }; removed++; continue; }
      if (VOID_DROP.has(name)) { removed++; continue; }
      if (BLOCK.has(name)) text.push('\n');
      if (UNWRAP.has(name)) continue;

      let tag = '<' + name;
      for (const [k, v] of attrs) {
        if (/^style$/i.test(k) && v) {             // background images, before the style is dropped
          const rx = /url\(\s*(?:&quot;|["'])?([^"')]+?)(?:&quot;|["'])?\s*\)/gi;
          let m;
          while ((m = rx.exec(v))) image(m[1]);
        }
        if (name === 'img' || name === 'source' || name === 'video' || name === 'picture' || /^data-/i.test(k)) {
          if (IMG_ATTR.test(k) && v) image(v);
          if (SRCSET_ATTR.test(k) && v) decodeEntities(v).split(',').forEach(part => image(part.trim().split(/\s+/)[0]));
        }
        if (DROP_ATTR.test(k)) continue;
        if (v != null && /^(?:href|src|xlink:href)$/i.test(k) && /^\s*(?:javascript|data|vbscript):/i.test(decodeEntities(v))) continue;
        tag += v == null ? ' ' + k : ' ' + k + '="' + escAttr(v) + '"';
      }
      emit(tag + '>');
    }

    let txt = decodeEntities(text.join('')).replace(/[ \t\f\v\r ]+/g, ' ').replace(/ ?\n ?/g, '\n').replace(/\n{2,}/g, '\n').trim();
    const textTruncated = txt.length > maxText;
    if (textTruncated) txt = txt.slice(0, maxText);
    return { html: out.join(''), html_truncated: truncated, text: txt, text_truncated: textTruncated, images, removed };
  }

  // ---- embedded JSON -----------------------------------------------------------------------------------------
  const STATE_RX = /(?:window|self|globalThis)\s*(?:\.\s*|\[\s*["'])__[A-Za-z0-9_$]+(?:__)?(?:["']\s*\])?\s*=[^=]|__next_f\s*\.\s*push|__NUXT__|__APOLLO_STATE__|__PRELOADED_STATE__|__REDUX_STATE__|__INITIAL_STATE__|__INITIAL_PROPS__/;

  // Kind of an inline script worth sending, or null. `s`: {id, type, text} (inline scripts only, no src).
  function blobKind(s) {
    const type = String((s && s.type) || '').toLowerCase().trim(), text = String((s && s.text) || '');
    if (!text.trim()) return null;
    if (s.kind && BLOB_KINDS.includes(s.kind)) return s.kind;        // named by a locator of the site's rules (ad_data[].selector)
    if (s.id === '__NEXT_DATA__') return 'next_data';
    if (type === 'application/ld+json') return 'ld_json';
    if (type === 'application/json' || /\+json$/.test(type)) return 'json';
    if ((!type || /javascript|ecmascript|module/.test(type)) && STATE_RX.test(text.slice(0, 20000))) return 'state';
    return null;
  }

  // scripts: [{id, type, text}] -> [{kind, id, type, text, chars, truncated}] within the size budget (largest state last).
  function pickBlobs(scripts, limits) {
    const lim = Object.assign({}, ACTIVE.limits, limits || {}), out = [];
    let total = 0;
    const order = ['next_data', 'ld_json', 'json', 'state'];
    const kinds = (scripts || []).map(s => ({ s, kind: blobKind(s) })).filter(x => x.kind);
    kinds.sort((a, b) => order.indexOf(a.kind) - order.indexOf(b.kind));       // stable: document order within a kind
    for (const { s, kind } of kinds) {
      const full = String(s.text), room = Math.max(0, Math.min(lim.blob, lim.blobs - total));
      const text = full.length > room ? '' : full;          // a cut JSON is useless: keep it whole or say it was too big
      total += text.length;
      out.push({ kind, id: s.id || null, type: s.type || null, text, chars: full.length, truncated: text.length !== full.length });
    }
    return out;
  }

  // @type values of JSON-LD blocks (page-type hint). Never throws.
  function ldTypes(texts) {
    const types = [];
    const walk = (v, depth) => {
      if (!v || depth > 4) return;
      if (Array.isArray(v)) { v.slice(0, 50).forEach(x => walk(x, depth + 1)); return; }
      if (typeof v !== 'object') return;
      const t = v['@type'];
      (Array.isArray(t) ? t : [t]).forEach(x => { if (typeof x === 'string' && !types.includes(x)) types.push(x); });
      if (v['@graph']) walk(v['@graph'], depth + 1);
      if (v.mainEntity) walk(v.mainEntity, depth + 1);
    };
    for (const t of texts || []) {
      try { walk(JSON.parse(t), 0); } catch (e) { /* not JSON: ignored */ }
    }
    return types;
  }

  function nextPage(text) {
    try {
      const p = JSON.parse(text).page;
      return typeof p === 'string' ? p : null;
    } catch (e) { return null; }
  }

  // ---- payload size ------------------------------------------------------------------------------------------
  function utf8Length(s) {
    let n = 0;
    for (let i = 0; i < s.length; i++) {
      const c = s.charCodeAt(i);
      if (c < 0x80) n += 1;
      else if (c < 0x800) n += 2;
      else if (c >= 0xd800 && c <= 0xdbff) { n += 4; i++; } else n += 3;
    }
    return n;
  }

  // Makes the JSON of the payload fit in maxBytes: drops the HTML copy first, then the largest blobs, then cuts the text.
  // The result cards (payload.cards) are never dropped.
  // What was dropped is listed in payload.trimmed. Returns a new object.
  function fitPayload(payload, maxBytes) {
    const max = maxBytes == null ? ACTIVE.limits.payload : maxBytes;
    const p = Object.assign({}, payload, { json: (payload.json || []).map(b => Object.assign({}, b)), trimmed: (payload.trimmed || []).slice() });
    const size = () => utf8Length(JSON.stringify(p));
    if (size() <= max) return p;
    if (p.blob_fresh === false) {                 // embedded JSON of another address (client-side navigation): first to go
      for (const b of p.json) if (b.text) { b.text = ''; b.truncated = true; p.trimmed.push('json:' + (b.id || b.kind)); }
      if (size() <= max) return p;
    }
    if (p.html) { p.html = ''; p.html_truncated = true; p.trimmed.push('html'); }
    while (size() > max) {
      const big = p.json.filter(b => b.text).sort((a, b) => b.text.length - a.text.length)[0];
      if (!big) break;
      big.text = ''; big.truncated = true;
      p.trimmed.push('json:' + (big.id || big.kind));
    }
    if (size() > max && p.text) {
      p.text = p.text.slice(0, Math.max(0, Math.floor(p.text.length - (size() - max) - 64)));
      p.text_truncated = true; p.trimmed.push('text');
    }
    if (size() > max && p.images && p.images.length) { p.images = []; p.trimmed.push('images'); }
    return p;
  }

  // ---- server ------------------------------------------------------------------------------------------------
  // The address of the member's own Affût server, typed in the options: there is no default one.
  // -> {url (with a trailing slash), origin} or {error}. Plain http only for a local server: the token travels with it.
  function normalizeServer(input) {
    const raw = String(input == null ? '' : input).trim();
    if (!raw) return { error: 'Saisir l\'adresse de votre serveur Affût.' };
    const u = parseUrl(/^[a-z][a-z0-9+.-]*:\/\//i.test(raw) ? raw : 'https://' + raw);
    if (!u || !/^https?:$/.test(u.protocol)) return { error: 'Adresse du serveur invalide.' };
    const local = /^(?:localhost|127\.0\.0\.1|\[::1\])$/.test(u.hostname);
    if (u.protocol === 'http:' && !local) return { error: 'Le serveur doit être en https (le jeton est envoyé avec chaque capture).' };
    if (siteOf(u.href)) return { error: 'Cette adresse est celle d\'un site d\'annonces, pas celle d\'Affût.' };
    if (u.username || u.password) return { error: 'L\'adresse ne doit contenir ni identifiant ni mot de passe : seul le jeton d\'API sert à se connecter.' };
    return { url: u.origin + u.pathname.replace(/\/+$/, '') + '/', origin: u.origin };
  }

  // An API token of a member (scope "capture"), created in Affût and shown once: "afm_" then 43 base64url characters.
  // -> {token} or {error}
  const TOKEN_RX = /^afm_[A-Za-z0-9_-]{43}$/;
  function normalizeToken(input) {
    const t = String(input == null ? '' : input).replace(/^\s*Bearer\s+/i, '').trim();
    if (!t) return { error: 'Coller le jeton d\'API créé dans Affût.' };
    if (!TOKEN_RX.test(t)) return { error: 'Ce n\'est pas un jeton d\'extension Affût : il commence par « afm_ » et compte 47 caractères.' };
    return { token: t };
  }

  function bearerAuth(token) {
    return 'Bearer ' + String(token == null ? '' : token);
  }

  // ---- photos ------------------------------------------------------------------------------------------------
  // The listing photos the page showed are fetched by the service worker (never by the server), reduced and sent.
  // Only from the image hosts of the configuration (sites[].photos.hosts) — and, in the service worker, only those
  // Chrome's permissions cover: the manifest's for the sites the extension is installed with, the owner's click
  // ("Autoriser <site>") for the others. Which addresses are listing photos, which variant is the largest and which
  // are logos or avatars is told by the site's photo rules (path_require, exclude_path, exclude_param, size_params,
  // rank). The mechanics below (sizes, quality, time budget, memo) are the extension's own and are not configurable.
  const PHOTO_FIXED = { maxSide: 1280, quality: 0.8, maxBytes: 1500000, budgetMs: 25000, delayMs: 150,
    memoTtlMs: 24 * 3600 * 1000, memoMax: 4000, pauseMs: 15 * 60 * 1000 };
  const photoConst = () => Object.assign({}, ACTIVE.photo, PHOTO_FIXED);

  // -> {site, key (the photo whatever its size variant), rank (bigger variant = bigger rank)}; null when the address
  // is not a listing photo of an accepted host (logo, avatar, pictogram, svg, sprite, tiny variant...).
  function photoInfo(url) {
    const u = parseUrl(url);
    if (!u || u.protocol !== 'https:' || u.username || u.password) return null;
    const host = u.hostname.toLowerCase(), site = own(ACTIVE.photoHosts, host);
    if (!site) return null;
    const P = ACTIVE.sites[site].photos, path = u.pathname;
    if (path.length > 2000 || P.excludePath.some(rx => test(rx, path))) return null;
    if (P.pathRequire && !test(P.pathRequire, path)) return null;
    const param = k => String(u.searchParams.get(k) || '').toLowerCase().slice(0, 200);
    if (P.excludeParam.some(e => test(e.rx, e.param ? param(e.param) : path))) return null;
    let rank = null;
    if (P.sizeParams) {                            // sizes asked in the address: a tiny one is a logo, none is the original
      const dims = P.sizeParams.map(k => parseInt(u.searchParams.get(k), 10) || 0);
      if (dims.some(v => v && v < P.minSide)) return null;
      if (dims.some(Boolean)) rank = Math.max(...dims);
    }
    for (const r of rank == null ? P.rank : []) {
      const m = r.rx.exec(r.param ? param(r.param) : path);
      if (!m) continue;
      rank = r.dims ? Math.max(0, ...m.slice(1).map(Number).filter(Number.isFinite)) : r.value;
      break;
    }
    if (rank == null) rank = P.rankDefault;
    let key = path;
    if (P.keyPath) { const m = P.keyPath.rx.exec(path); if (m && m[P.keyPath.group]) key = '/' + m[P.keyPath.group]; }
    return { site, key: host + key, rank };
  }

  // Embedded blob -> object. `state` blobs are JavaScript: only the shape window["X"]=JSON.parse("...") is read;
  // nothing is ever evaluated.
  function parseBlob(b) {
    const text = String((b && b.text) || '');
    if (!text) return null;
    try {
      if (b.kind !== 'state') return JSON.parse(text);
      const m = /=\s*JSON\.parse\(\s*("(?:[^"\\]|\\[\s\S])*")\s*\)\s*;?\s*$/.exec(text.trim());
      return m ? JSON.parse(JSON.parse(m[1])) : null;
    } catch (e) { return null; }
  }

  // Walks a parsed blob (bounded) and calls visit(object, key under which it was found).
  function walkBlob(root, visit) {
    const stack = [[root, '']];
    let n = 0;
    while (stack.length && n++ < 60000) {
      const [v, key] = stack.pop();
      if (!v || typeof v !== 'object') continue;
      if (!Array.isArray(v) && visit(v, key) === false) return;
      const keys = Array.isArray(v) ? null : Object.keys(v);
      for (let i = (keys || v).length - 1; i >= 0; i--) {                      // pushed backwards: visited in document order
        const c = keys ? v[keys[i]] : v[i];
        if (c && typeof c === 'object') stack.push([c, keys ? keys[i] : key]);
      }
    }
  }

  function uniquePhotos(urls, site, max) {
    const out = [], seen = new Set();
    for (const raw of urls || []) {
      const info = typeof raw === 'string' ? photoInfo(raw) : null;
      if (!info || info.site !== site || seen.has(info.key)) continue;
      seen.add(info.key); out.push(raw);
      if (out.length >= max) break;
    }
    return out;
  }

  // Value at a dotted path ("a.b.c") of a parsed blob; undefined when the path leaves the objects.
  function getPath(obj, path) {
    let v = obj;
    for (const k of String(path).split('.')) {
      if (!v || typeof v !== 'object' || !Object.prototype.hasOwnProperty.call(v, k)) return undefined;
      v = v[k];
    }
    return v;
  }

  // A list of addresses from a blob value: an array of strings, an array of objects (`item`: the path of the
  // address in each), or one string.
  function urlList(v, item) {
    const arr = Array.isArray(v) ? v : v == null ? [] : [v];
    return arr.map(x => (item ? (x && typeof x === 'object' ? getPath(x, item) : null) : x)).filter(u => typeof u === 'string');
  }

  function blobMatches(b, loc) {
    if (!b || b.kind !== loc.kind) return false;
    if (loc.assign) return b.id === loc.assign || String(b.text || '').slice(0, 200).includes(loc.assign);
    if (loc.script_id) return b.id === loc.script_id;
    return true;
  }

  const TYPE_OK = { object: v => !!v && typeof v === 'object', array: Array.isArray, string: v => typeof v === 'string', number: v => typeof v === 'number' };

  // The ad's own data in the page's embedded blobs, by the site's ordered locators (sites[].ad_data):
  //   ad_path + id_path   the object at that path, when its id is the ad's   (seloger: app_cldp.data.classified, id)
  //   find                any object whose `id_key` is the ad's id           (leboncoin: list_id in __NEXT_DATA__)
  //   ld_types            a JSON-LD object of one of these @type             (cannot check the id: never authoritative)
  // -> {found (a locator that checks the id described THIS ad), urls (its gallery, first non-empty `gallery` path)}
  function adFromBlobs(payload, site, id, max) {
    const S = siteRules(site), res = { found: false, urls: [] };
    if (!S || !payload || payload.blob_fresh === false) return res;          // a stale blob describes another page
    const gallery = (o, loc) => {
      for (const g of loc.gallery || []) {
        const list = urlList(getPath(o, g.path), g.item);
        if (list.length) return uniquePhotos(list, site, max);
      }
      return [];
    };
    for (const loc of S.adData) {
      for (const b of payload.json || []) {
        if (res.urls.length) return res;
        if (!blobMatches(b, loc)) continue;
        const root = parseBlob(b);
        if (!root) continue;
        if (loc.ad_path) {
          const o = getPath(root, loc.ad_path);
          if (!o || typeof o !== 'object') continue;
          if (loc.id_path && String(getPath(o, loc.id_path)) !== String(id)) continue;
          if (loc.id_path && loc.authoritative) res.found = true;
          res.urls = gallery(o, loc);
        } else if (loc.find) {
          const need = loc.find.require_any || [];
          walkBlob(root, o => {
            if (String(o[loc.find.id_key]) !== String(id) || (need.length && !need.some(r => (TYPE_OK[r.type] || (() => false))(o[r.key])))) return true;
            if (loc.authoritative) res.found = true;
            res.urls = gallery(o, loc);
            return !res.urls.length;
          });
        } else if (loc.ld_types) {
          walkBlob(root, o => {
            const t = o['@type'];
            if (!(Array.isArray(t) ? t : [t]).some(x => loc.ld_types.includes(x))) return true;
            res.urls = gallery(o, loc);
            return !res.urls.length;
          });
        } else res.urls = gallery(root, loc);
      }
      if (res.urls.length) return res;
    }
    return res;
  }

  // A rendered image that cannot be a picture of the page's own ad: shown inside a card or link of ANOTHER ad
  // (`ad`), inside a list of other ads ("similar ads" carousel, recommendations), a banner, a logo, a link to
  // something that is not this ad (`zone`, set by the content script), or with the shape of a banner (over 3:1).
  function photoForeign(r, id) {
    if (!r) return true;
    if (r.ad && String(r.ad) !== String(id)) return true;
    if (r.zone) return true;
    const w = Number(r.w) || 0, h = Number(r.h) || 0;
    return w > 0 && h > 0 && (w > 3 * h || h > 3 * w);
  }

  // Gallery of an ad page -> {urls (gallery order, one per photo, largest sensible variant, at most 20), basis}.
  // basis 'blob': the list the page embeds FOR THIS AD, and nothing else (adFromBlobs: leboncoin: the ad of
  // __NEXT_DATA__ with this list_id, images.urls_large; seloger: app_cldp.data.classified with this id,
  // sections.gallery.images). An `authoritative` blob is the allow-list: whatever else the page shows (similar ads,
  // agency banners) is never a gallery photo.
  // basis 'images' (no usable blob: client-side navigation, blob too big, site without such a blob): the images the
  // page RENDERED in its main content, minus the foreign ones (photoForeign), best variant of each.
  // `rendered`: [{url, w, h, ad, zone}].
  function adPhotos(payload, rendered, max) {
    const p = payload || {}, site = siteOf(p.url || ''), id = p.external_id || externalId(p.url || '');
    if (!site || !id) return { urls: [], basis: 'none' };
    const P = ACTIVE.sites[site].photos, lim = max == null ? P.maxPerAd : max;
    const blob = adFromBlobs(p, site, id, lim);
    // An authoritative blob is the last word, even when it lists nothing: an ad without any picture has no gallery
    // (seen on the real site: the pictures of the similar ads shown under such an ad were uploaded as its own).
    if (blob.urls.length || blob.found) return { urls: blob.urls, basis: 'blob' };

    const order = [], byKey = new Map();
    for (const r of rendered || []) {
      if (photoForeign(r, id) || Math.min(Number(r.w) || 0, Number(r.h) || 0) < P.minSide) continue;
      const info = photoInfo(r.url);
      if (!info || info.site !== site) continue;
      if (!byKey.has(info.key)) { order.push(info.key); byKey.set(info.key, { url: r.url, rank: info.rank }); }
    }
    for (const url of p.images || []) {                                  // a larger variant of a picture kept above
      const info = photoInfo(url), cur = info ? byKey.get(info.key) : null;
      if (cur && info.rank > cur.rank) byKey.set(info.key, { url, rank: info.rank });
    }
    const urls = order.slice(0, lim).map(k => byKey.get(k).url);
    return { urls, basis: urls.length ? 'images' : 'none' };
  }

  // Search page: one loaded photo per result. `rendered`: the page's <img> that are loaded, [{url (the variant the
  // browser chose), w, h (natural size), ad (id of the only ad its card links to)}], in document order.
  function searchThumbs(site, rendered, max) {
    const S = siteRules(site), P = S ? S.photos : ACTIVE.photo;
    const out = [], seen = new Set(), lim = max == null ? P.maxThumbs : max;
    for (const r of rendered || []) {
      if (!r || !r.ad || seen.has(String(r.ad)) || out.length >= lim) continue;
      if (!(Math.min(r.w || 0, r.h || 0) >= P.minSide)) continue;               // logo, avatar, pictogram, or not loaded
      const info = photoInfo(r.url);
      if (!info || info.site !== site) continue;
      seen.add(String(r.ad));
      out.push({ external_id: String(r.ad), url: r.url });
    }
    return out;
  }

  // Jobs of a captured page: [{site, external_id, url, order, kind: 'gallery' | 'thumb'}].
  function photoJobs(payload, rendered, pageType) {
    const p = payload || {}, site = siteOf(p.url || '');
    if (!site) return [];
    if (pageType === 'ad') {
      const id = p.external_id || externalId(p.url || '');
      return adPhotos(p, rendered).urls.map((url, i) => ({ site, external_id: String(id), url, order: i, kind: 'gallery' }));
    }
    if (pageType === 'search') return searchThumbs(site, rendered).map(t => ({ site, external_id: t.external_id, url: t.url, order: 0, kind: 'thumb' }));
    return [];
  }

  // Target size: null for a tiny picture (short side under 120 px), else at most 1280 px on the long side.
  function fitSize(w, h, maxSide, minSide) {
    const max = maxSide == null ? PHOTO_FIXED.maxSide : maxSide, min = minSide == null ? ACTIVE.photo.minSide : minSide;
    if (!(w > 0) || !(h > 0) || Math.min(w, h) < min) return null;
    const k = Math.min(1, max / Math.max(w, h));
    return { w: Math.max(1, Math.round(w * k)), h: Math.max(1, Math.round(h * k)), scaled: k < 1 };
  }

  function photoMemoKey(job) {
    return hashText(job.site + '|' + job.external_id + '|' + job.url);
  }

  // memo: {[photoMemoKey]: ms}. Entries older than a day are forgotten; at most 4000 are kept.
  function photoMemoPrune(memo, now, ttlMs, maxEntries) {
    const ttl = ttlMs == null ? PHOTO_FIXED.memoTtlMs : ttlMs;
    const keep = Object.entries(memo || {}).filter(([, t]) => typeof t === 'number' && now - t < ttl && now >= t);
    keep.sort((a, b) => b[1] - a[1]);
    return Object.fromEntries(keep.slice(0, maxEntries || PHOTO_FIXED.memoMax));
  }

  function photoTodo(jobs, memo, now) {
    const m = photoMemoPrune(memo, now);
    return (jobs || []).filter(j => !(photoMemoKey(j) in m));
  }

  // What the server answered to "which do you have" -> the jobs still to do, and those to remember as done.
  // A search thumbnail is not sent for an ad that already has photos; nothing is sent for an ad at its cap.
  function photoAfterKnown(jobs, answer, capPerAd) {
    const known = (answer && answer.known) || [], counts = (answer && answer.counts) || {}, cap = capPerAd || 30;
    const todo = [], done = [], room = {};
    (jobs || []).forEach((j, i) => {
      const n = counts[j.external_id] || 0;
      if (!(j.external_id in room)) room[j.external_id] = cap - n;
      if (known[i] === true || (j.kind === 'thumb' && n > 0)) done.push(j);
      else if (room[j.external_id] > 0) { room[j.external_id]--; todo.push(j); }
    });
    return { todo, done };
  }

  // Runs the jobs one after the other, with a pause between two and a time budget for the page. No retry: an image
  // host answering 403 or 429 stops the page. deps: {fetchImage(url) -> {blob, width, height} | {skip, transient} |
  // {blocked: status}, upload(job, image) -> {ok, status, error}, now(), sleep(ms), budgetMs, delayMs}.
  // -> {sent, skipped, done (jobs not to try again), stopped: null | 'budget' | 'blocked' | 'server', error}
  async function runPhotoJobs(jobs, deps) {
    const d = deps, budget = d.budgetMs == null ? PHOTO_FIXED.budgetMs : d.budgetMs, delay = d.delayMs == null ? PHOTO_FIXED.delayMs : d.delayMs;
    const started = d.now(), res = { sent: 0, skipped: 0, done: [], stopped: null, error: null }, full = new Set();
    let first = true;
    for (const job of jobs || []) {
      if (full.has(job.external_id)) continue;
      if (d.now() - started >= budget) { res.stopped = 'budget'; break; }
      if (!first) await d.sleep(delay);
      first = false;
      let img;
      try { img = await d.fetchImage(job.url); } catch (e) { img = { skip: 'erreur', transient: true }; }
      if (!img || img.blocked) {
        res.stopped = 'blocked'; res.error = 'Photos : le serveur d\'images a refusé (' + ((img && img.blocked) || '?') + '), arrêt pour cette page';
        break;
      }
      if (!img.blob) { res.skipped++; if (!img.transient) res.done.push(job); continue; }
      const up = await d.upload(job, img);
      if (up && up.ok) { res.sent++; res.done.push(job); continue; }
      const status = up ? up.status : 0;
      if (status === 409) { full.add(job.external_id); continue; }              // this ad has its 30 photos
      if (status === 422 || status === 413 || status === 415) { res.skipped++; res.done.push(job); continue; }
      res.stopped = 'server'; res.error = 'Photos : ' + ((up && up.error) || 'envoi impossible');
      break;
    }
    return res;
  }

  // ---- an ad address that answers with ANOTHER page --------------------------------------------------------------
  // requested: the ad address that was asked for (by the autopilot, or by a click in the popup); shown: the address
  // of the page that came. null when the page is that ad (or when `requested` is not an ad address); else what the
  // landing page is by the site's rules: {to: its path, to_kind: 'search' | 'ad' | 'other'} — the ad was most likely
  // removed and the site sent its visitor elsewhere. Such a page is never captured in the ad's place.
  function adRedirect(requested, shown) {
    const want = externalId(requested), u = parseUrl(shown);
    if (!want || !u || siteOf(u.href) !== siteOf(requested)) return null;
    if (externalId(u.href) === want) return null;
    const t = detectPageType(u.href);
    return { to: u.pathname.slice(0, 300), to_kind: t.basis === 'url' && (t.type === 'search' || t.type === 'ad') ? t.type : 'other' };
  }

  // Which search the autopilot of a site walks, and whether to walk it now. o: {site, front (the address in front of
  // the owner when he clicks, if any), last ({url, at}: the last search page HE opened in this browser), server (the
  // server's start[site]: {start_url, origin, pinned_at, last_complete_at, due} or null), config (the site's
  // start_search), fromFirst ("Relancer la recherche")}. -> {url, due, from: 'front' | 'server' | 'browser' | 'config' | null}
  //   1. the search in front of him (not with fromFirst);
  //   2. the search he pinned on the server, or wrote in its configuration;
  //   3. a search he opened himself since the last complete walk the server holds;
  //   4. the search of that last complete walk; 5. what this browser remembers; 6. the configuration's.
  // due: always for 1 and with fromFirst; else false only when the server says its last complete walk OF THAT SEARCH
  // is recent enough.
  function walkSeed(o) {
    const site = o.site, ok = u => typeof u === 'string' && apKind(u) === 'search' && apSite(u) === site;
    if (!o.fromFirst && ok(o.front)) return { url: o.front, due: true, from: 'front' };
    const sv = o.server || null, theirs = sv && ok(sv.start_url) ? sv.start_url : null, mine = o.last && ok(o.last.url) ? o.last.url : null;
    const fixed = !!theirs && (sv.origin === 'pinned' || sv.origin === 'config');
    const ref = theirs ? Date.parse(sv.pinned_at || sv.last_complete_at || '') || 0 : 0;
    const newer = !!mine && (!theirs || (!fixed && o.last.at > ref));
    const url = newer ? mine : theirs || mine || (ok(o.config) ? o.config : null);
    if (!url) return { url: null, due: false, from: null };
    const same = !!theirs && searchSignature(url) === searchSignature(theirs);
    return { url, due: !!o.fromFirst || !sv || !same || sv.due !== false, from: newer ? 'browser' : theirs ? 'server' : mine ? 'browser' : 'config' };
  }

  // The walk of a site's search as the server knows it (GET api/capture/walks -> start[site]), in plain French.
  // w: {start_url, last_complete_at, last_complete_pages, last_complete_ads, due}; now: ms; time: ms -> text.
  function walkDueLine(w, now, time) {
    if (!w) return '';
    if (!w.last_complete_at) return 'Aucun parcours complet reçu par Affût pour ce site — à faire' + (w.start_url ? '.' : ' : ouvrez votre recherche dans un onglet, puis « Utiliser la recherche de cet onglet ».');
    const at = Date.parse(w.last_complete_at), h = Math.max(0, (now - at) / 3600000);
    const ago = h < 1 ? 'il y a moins d\'une heure' : h < 48 ? 'il y a ' + Math.round(h) + ' h' : 'il y a ' + Math.round(h / 24) + ' jours';
    return 'Dernier parcours complet : ' + (time ? time(at) : new Date(at).toISOString().slice(0, 16)) + ' (' + ago + (w.last_complete_pages ? ', ' + w.last_complete_pages + ' pages, ' + w.last_complete_ads + ' annonces' : '') + ')' +
      (w.due ? ' — à refaire' : ' — à jour') + '.';
  }

  // ---- updated captures ---------------------------------------------------------------------------------------
  // before / now: {cards (ads listed), text (characters of the main content), images (loaded photos)}. True when the
  // page shows meaningfully more than at the last capture: lazy-loaded results, description, gallery.
  function grewEnough(before, now) {
    if (!before || !now) return false;
    if (now.cards > before.cards) return true;
    if (now.text - before.text >= Math.max(200, Math.round(before.text * 0.03))) return true;
    return now.images - before.images >= 2;
  }

  // ---- cumulative result cards (scroll mode) --------------------------------------------------------------------
  // On a search whose list grows as the page is scrolled, a site may drop from the page the cards that left the
  // screen. The cards of one page view are therefore accumulated: `known` (those already seen, in order) plus the
  // new ones of `now`, one per ad id, the newest text of each, at most `max`.
  function mergeCards(known, now, max) {
    const out = [], at = new Map(), lim = max == null ? 200 : max;
    for (const c of (known || []).concat(now || [])) {
      if (!c || c.id == null) continue;
      const id = String(c.id);
      if (at.has(id)) { out[at.get(id)] = c; continue; }
      if (out.length >= lim) continue;
      at.set(id, out.length); out.push(c);
    }
    return out;
  }

  // ---- autopilot ---------------------------------------------------------------------------------------------
  // One dedicated tab loads, one page at a time and slowly, the next pages of the user's search, then the ads the
  // server lists as to complete. An ordinary visible browser tab: nothing is hidden or simulated, and it stops at the
  // first sign that the site does not want it (challenge page, error page, login page).
  // Everything is per site of the configuration: its own tab, queue, pace, counters, stop state and block. The
  // defaults (pace, caps, hours before resuming) come from the configuration, within its hard limits; the values the
  // owner typed in the options always win.
  const AP_STOPS = {
    user: 'Arrêté par vous.',
    'tab-closed': 'Onglet de l\'autopilote fermé.',
    done: 'Terminé : plus rien à charger.',
    'run-cap': 'Plafond de pages par session atteint.',
    'day-cap': 'Plafond de pages par jour atteint.',
    challenge: 'Le site demande une vérification (captcha / anti-robot).',
    'http-error': 'Le site a répondu par une page d\'erreur.',
    login: 'Le site a renvoyé vers une page de connexion ou de compte.',
    'same-url-twice': 'La même page a échoué deux fois.',
    'three-failures': 'Trois pages de suite sans capture réussie.',
    config: 'Extension à configurer.',
    blocked: 'Bloqué après une vérification du site.',
    'no-tab': 'Impossible d\'ouvrir l\'onglet de l\'autopilote.',
    'no-search': 'Aucune recherche connue pour ce site : ouvrez d\'abord votre recherche dans un onglet.',
    'no-permission': 'Site pas encore autorisé : cliquez d\'abord sur « Autoriser » dans la fenêtre de l\'extension.',
    'scroll-cap': 'Plafond de défilement atteint avant la fin de la liste.',
    'more-button': 'La page demande un clic (« voir plus ») pour afficher la suite : rien n\'est cliqué à votre place.',
    'todo-failed': 'Liste des annonces à ouvrir indisponible (serveur Affût injoignable ou trop lent) : rien n\'a pu être ouvert.',
    'not-allowed': 'Autopilote non autorisé par Affût pour ce site : le propriétaire du foyer ne l\'a pas déclaré dans les Réglages d\'Affût.',
    'no-consent': 'Autopilote désactivé : la déclaration d\'autorisation de ce site n\'est pas cochée dans les réglages de l\'extension.',
  };

  // ---- the autopilot's two declarations (0.6.0) ------------------------------------------------------------------
  // The autopilot is OFF by default on every site. It may run on a site only when BOTH
  //   - the Affût server serves `autopilot.allowed: true` for that site: the household's owner declared, in Affût's
  //     Réglages page, that the household has the site's permission (capture.autopilot_sites), and
  //   - this member ticked, in this extension's options, his own declaration below for that site (stored in
  //     chrome.storage.local `apConsent`, told to the server as an `autopilot-consent` event).
  // A declaration made under an older wording (text_version) no longer counts: it has to be ticked again.
  const AP_CONSENT_VERSION = 1;
  function apConsentText(label) {
    return 'Je déclare disposer de l\'autorisation de ' + String(label || 'ce site') + ' pour une consultation automatisée de ses pages ' +
      'par cette extension (autopilote), et j\'en assume la responsabilité.';
  }

  // consent: the stored entry of the site ({on, text_version, at}) or nothing.
  function apConsentOk(consent) {
    return !!consent && consent.on === true && consent.text_version === AP_CONSENT_VERSION;
  }

  // -> {ok: true} | {ok: false, reason: 'not-allowed' | 'no-consent', text (why the button is inactive, whole sentence)}
  // The server's verdict is told first: without it, ticking the box changes nothing.
  function apGate(o) {
    const allowed = !!(o && o.allowed === true), consent = apConsentOk(o && o.consent);
    if (allowed && consent) return { ok: true, reason: null, text: '' };
    if (!allowed) {
      return { ok: false, reason: 'not-allowed', text: 'Autopilote inactif : Affût ne l\'autorise pas pour ce site. Le propriétaire du foyer doit déclarer, dans les Réglages d\'Affût, ' +
        'que le foyer dispose de l\'autorisation du site' + (consent ? '.' : ' ; vous devrez aussi cocher votre propre déclaration dans les réglages de l\'extension.') };
    }
    return { ok: false, reason: 'no-consent', text: 'Autopilote inactif : cochez, dans les réglages de l\'extension, la déclaration d\'autorisation pour ce site.' };
  }

  // The event that tells the Affût server a member ticked or unticked his declaration (api/capture/event).
  function apConsentEvent(site, on, now, version, label) {
    return { site: String(site), kind: 'autopilot-consent', on: on === true, text_version: AP_CONSENT_VERSION, text: apConsentText(label),
      at: new Date(now).toISOString(), extension_version: String(version || '') };
  }

  function num(v, def, min, max, integer) {
    if (v == null || String(v).trim() === '') return def;
    let n = Number(String(v).replace(',', '.'));
    if (!Number.isFinite(n)) return def;
    if (integer) n = Math.round(n);
    return Math.min(max, Math.max(min, n));
  }

  // Options of one site -> effective settings. All are the owner's choice: seconds between two pages (0 or more;
  // the next page is never loaded before the current one is captured and its photos sent), pages per run and per day
  // (0 = no limit), hours before resuming by itself after a challenge stop (0 = never, manual unblocking).
  // `site` (optional): the site whose configured defaults fill what the owner left empty.
  // outOfCriteria (0.5.3): also open the ads the server lists as out of the owners' criteria (priority 3). Off unless
  // the owner ticked it; the options page stores it only when it differs from the configuration's default, so that
  // default (the server's document) can change without a reinstallation.
  function apSiteSettings(raw, site) {
    const r = raw || {}, S = site ? siteRules(site) : null, d = S ? S.ap : ACTIVE.ap;
    return { intervalS: num(r.intervalS, d.intervalS, 0, 86400), variationPct: num(r.variationPct, d.variationPct, 0, 90),
      runCap: num(r.runCap, d.runCap, 0, 1e6, true),
      dayCap: num(r.dayCap, d.dayCap, 0, 1e6, true), resumeH: num(r.resumeH, d.resumeH, 0, 720),
      outOfCriteria: typeof r.outOfCriteria === 'boolean' ? r.outOfCriteria : d.outOfCriteria === true };
  }

  // The configuration's own default of that option for a site (what an untouched checkbox means).
  function apOutOfCriteriaDefault(site) {
    const S = site ? siteRules(site) : null;
    return (S ? S.ap : ACTIVE.ap).outOfCriteria === true;
  }

  function apSettings(raw) {
    const r = raw || {}, out = {};
    for (const id of ACTIVE.ids) out[id] = apSiteSettings(r[id], id);
    return out;
  }

  // Wait before the next page, in ms: drawn uniformly in [interval x (1 - v), interval x (1 + v)], v = the site's
  // "variation du délai" (25 % by default; 0 = always the interval itself). An interval of 0 stays 0.
  // `random`: a source of numbers in [0, 1) (Math.random by default; injected by the tests).
  function apWaitMs(settings, random) {
    const s = apSiteSettings(settings), base = s.intervalS * 1000, v = s.variationPct / 100;
    if (!(base > 0) || !(v > 0)) return Math.round(base);
    const r = Math.min(1, Math.max(0, Number((random || Math.random)()) || 0));
    return Math.round(base * (1 - v + 2 * v * r));
  }

  // Site of an address the autopilot may load (a site of the configuration), else null.
  function apSite(url) {
    const u = parseUrl(url);
    return u && apKind(url) ? own(ACTIVE.apHosts, u.hostname.toLowerCase()) || null : null;
  }

  // 'search' | 'ad' for an address the autopilot may load: https, exactly one of the configured page hosts of a site
  // (www.leboncoin.fr, www.seloger.com...), an ad or search page by the shape of its URL. null for everything else.
  function apKind(url) {
    const u = parseUrl(url);
    if (!u || u.protocol !== 'https:' || u.username || u.password || u.port) return null;
    if (!own(ACTIVE.apHosts, u.hostname.toLowerCase())) return null;
    const k = detectPageType(u.href);
    return k.basis === 'url' && (k.type === 'ad' || k.type === 'search') ? k.type : null;
  }

  // A number the page's embedded JSON tells about its search (sites[].pagination.max_pages / total: {kind, path}).
  // blobs: [{kind, text}] (the capture's `json`). null when unknown.
  function blobNumber(blobs, where) {
    if (!where) return null;
    for (const b of blobs || []) {
      if (!b || b.kind !== where.kind || !b.text) continue;
      const v = getPath(parseBlob(b), where.path);
      if (typeof v === 'number' && v >= 0) return v;
    }
    return null;
  }

  // What a search page says about its own extent: {max_pages, total} (null when the site's rules name no such value).
  function searchNav(site, blobs) {
    const S = siteRules(site), P = S ? S.pagination : {}, n = blobNumber(blobs, P.maxPages);
    return { max_pages: n > 0 ? n : null, total: blobNumber(blobs, P.total) };
  }

  // The same from the text of a __NEXT_DATA__ blob alone, with the rules of the first site that reads one (leboncoin:
  // props.pageProps.searchData.max_pages / total).
  function nextDataNumber(text, which) {
    for (const id of ACTIVE.ids) {
      const where = ACTIVE.sites[id].pagination[which];
      if (where && where.kind === 'next_data') return blobNumber([{ kind: 'next_data', text: String(text || '') }], where);
    }
    return null;
  }

  function searchMaxPages(nextDataText) {
    const n = nextDataNumber(nextDataText, 'maxPages');
    return n > 0 ? n : null;
  }

  // Next page of a search, by the site's pagination rule (sites[].pagination.mode):
  //   param    the result pages are ?<param>=N (absent on the first page): leboncoin, seloger (page=N)
  //   scroll   ONE page view holds the whole list, which grows as the page is scrolled: there is no next page;
  //            whether the list was read to its end is told by the scroll itself (scrollEnd)
  //   none     one page, no continuation
  // nav (from the page, optional): {next: href of its rel=next link, results: number of NEW ads it lists, max_pages}.
  // In `param` mode, without a rel=next link, the parameter of the address is increased.
  // -> {url, end}: `url` null when there is none, and then `end` says why:
  //   'no-new-ads'  the page listed no ad that was not already seen        } the search is over
  //   'last-page'   the site says this was its last page (max_pages)        } (a natural end)
  //   'single-view' scroll / none: this page view was the whole search
  //   'page-limit'  the configured last page (500): this code's own limit, not the site's
  //   'bad-next'    the page's rel=next link is not a search page of the same site, or the address is not a search
  function searchNext(url, nav) {
    const n = nav || {}, u = parseUrl(url);
    if (!u || apKind(u.href) !== 'search') return { url: null, end: 'bad-next' };
    const P = ACTIVE.sites[apSite(u.href)].pagination;
    if (n.results === 0) return { url: null, end: 'no-new-ads' };
    if (P.pathPages) {
      // numbered pages in the PATH: the next page is the link of the page itself that leads to page N + 1 of the
      // same search. No such link and no link to a later page: this was the last page. Never built by hand.
      const me = pathKey(u.href), sig = searchSignature(u.href);
      if (!me || !me.canonical || !sig) return { url: null, end: 'bad-next' };
      let next = null, max = me.page;
      for (const href of Array.isArray(n.links) ? n.links.slice(0, 400) : []) {
        const v = parseUrl(href), k = v ? pathKey(v.href) : null;
        if (!k || !k.canonical || v.hostname !== u.hostname || apKind(v.href) !== 'search' || searchSignature(v.href) !== sig) continue;
        max = Math.max(max, k.page);
        if (k.page === me.page + 1 && !next) { v.hash = ''; next = v.href; }
      }
      if (next) return me.page >= P.maxPage ? { url: null, end: 'page-limit' } : { url: next, end: null };
      return { url: null, end: max > me.page ? 'bad-next' : 'last-page' };
    }
    if (P.mode !== 'param') return { url: null, end: 'single-view' };
    u.hash = '';
    if (n.next) {
      const v = parseUrl(n.next);
      if (v) v.hash = '';
      const ok = v && apKind(v.href) === 'search' && v.hostname === u.hostname && v.href !== u.href;
      return ok ? { url: v.href, end: null } : { url: null, end: 'bad-next' };
    }
    const raw = u.searchParams.get(P.param), cur = raw == null ? 1 : parseInt(raw, 10);
    if (!(cur >= 1)) return { url: null, end: 'bad-next' };
    if (cur >= P.maxPage) return { url: null, end: 'page-limit' };
    if (n.max_pages && cur >= n.max_pages) return { url: null, end: 'last-page' };
    u.searchParams.set(P.param, String(cur + 1));
    return { url: u.href, end: null };
  }

  // How the scroll of a `scroll` search ended, as the walk's end: 'end' when the list was read to its end ('quiet':
  // nothing new after the configured number of steps at the bottom; 'marker': the page's own "end of results" sign),
  // else why it was cut ('scroll-cap': the step or card cap, 'more-button': the page wants a click, never made).
  function scrollEnd(scroll) {
    const e = scroll && typeof scroll === 'object' ? String(scroll.end || '') : '';
    if (e === 'quiet' || e === 'marker') return 'end';
    return e === 'more-button' ? 'more-button' : e === 'cap-steps' || e === 'cap-cards' ? 'scroll-cap' : 'scroll-interrupted';
  }

  // One step of the scroll of a `scroll` search (pure: the content script feeds it what it sees after each step).
  // st: {steps, quiet, cards} so far ({} at the start). seen: {cards (ads listed now), atBottom, marker (the page's
  // end-of-results sign is shown), more (a "see more" control is shown)}. -> {st, end: null (go on) | 'quiet' |
  // 'marker' | 'more-button' | 'cap-steps' | 'cap-cards'}
  function scrollStep(site, st, seen) {
    const S = siteRules(site), P = S ? S.pagination : { quietSteps: 4, maxSteps: 120, maxCards: 200 };
    const prev = st || {}, cards = Number(seen && seen.cards) || 0, grew = cards > (prev.cards || 0);
    const next = { steps: (prev.steps || 0) + 1, cards: Math.max(cards, prev.cards || 0), quiet: grew || !(seen && seen.atBottom) ? 0 : (prev.quiet || 0) + 1 };
    let end = null;
    if (next.cards >= P.maxCards) end = 'cap-cards';
    else if (seen && seen.marker && seen.atBottom && !grew) end = 'marker';
    else if (next.quiet >= P.quietSteps) end = seen && seen.more ? 'more-button' : 'quiet';
    else if (next.steps >= P.maxSteps) end = 'cap-steps';
    return { st: next, end };
  }

  // How long the autopilot waits for a page before counting it as failed: the site's page timeout, plus, for a
  // search read by scrolling, the time its scroll may take (at most 10 minutes in all).
  function apPageTimeoutMs(site, kind) {
    const S = siteRules(site);
    if (!S) return ACTIVE.ap.pageTimeoutMs;
    const P = S.pagination;
    return kind === 'search' && walkMode(site) === 'scroll' ? Math.min(600000, S.ap.pageTimeoutMs + P.maxSteps * (P.stepMs + 300)) : S.ap.pageTimeoutMs;
  }

  function nextSearchUrl(url, nav) {
    return searchNext(url, nav).url;
  }

  // ---- search walks ------------------------------------------------------------------------------------------
  // When the autopilot loads the pages of one search one after the other, every capture of that walk carries
  // `walk: {id, site, signature, page, started_at}`, and a summary is sent when it ends. Only a walk that started at
  // page 1, captured every page up to the last and ended because the site had nothing more is `complete`: the
  // server may then conclude that an ad it knew from that search and did not see is no longer listed.
  // Parameters that do not change WHICH ads a search lists: the result page itself, where the search was opened
  // from, list / map view, campaign tracking.
  // (defaults.volatile_params of the configuration, plus the site's own sites[].volatile_params)

  // The search an address belongs to, whatever its page: "<site> <path>?<key=value&...>" with the parameters sorted,
  // decoded, without the volatile ones; a comma-separated value is sorted too. null when it is not a search page.
  // The same rule is implemented by the backend (appart/captures.py, search_signature): keep the two in step.
  function searchSignature(url) {
    const u = parseUrl(url), site = u ? siteOf(u.href) : null;
    if (!site || isPrivatePath(u.pathname, site) || externalId(u.href) || !isSearchPath(site, u.pathname)) return null;
    const pairs = [], S = ACTIVE.sites[site];
    for (const [k, v] of u.searchParams) {
      if (S.volatile.some(rx => test(rx, k))) continue;
      pairs.push(k + '=' + (v.includes(',') ? v.split(',').map(x => x.trim()).sort().join(',') : v));
    }
    pairs.sort();
    const k = S.pagination.pathPages ? pathKey(u.href) : null;
    if (S.pagination.pathPages && !k) return null;
    const sig = site + ' ' + (k ? k.path : u.pathname.toLowerCase().replace(/\/+$/, '') || '/') + '?' + pairs.join('&');
    return sig.length <= S.walk.maxSignature ? sig : null;
  }

  // Sites whose result pages are numbered in the PATH (sites[].pagination.path_pages: {re, base_group, page_group,
  // canonical}; pap: /annonce/<slug>, /annonce/<slug>-2 … then /proximite/<slug>-7 when the site widens the search
  // to nearby areas). The pattern is applied to the lower-cased path without its trailing slash.
  // -> {path (canonical + base: the search whatever its page and prefix), page, canonical (the address has the
  // canonical prefix: a page of the search itself, not of its widened continuation)} | null
  function pathKey(url) {
    const u = parseUrl(url), site = u ? siteOf(u.href) : null, PP = site ? ACTIVE.sites[site].pagination.pathPages : null;
    if (!PP) return null;
    const path = u.pathname.toLowerCase().replace(/\/+$/, '').slice(0, 2000), m = PP.rx.exec(path);
    if (!m || !m[PP.base]) return null;
    const page = m[PP.page] == null || m[PP.page] === '' ? 1 : parseInt(m[PP.page], 10);
    return page >= 1 ? { path: PP.canonical + m[PP.base], page, canonical: path.startsWith(PP.canonical) } : null;
  }

  // Page number of a search address: with path_pages the number in the path; in `param` mode the value of the site's page parameter (1 when absent), null
  // when unreadable; always 1 in the other modes (one page view is the whole search).
  function searchPage(url) {
    const u = parseUrl(url);
    if (!u) return null;
    const site = siteOf(u.href), P = site ? ACTIVE.sites[site].pagination : { mode: 'param', param: 'page' };
    if (P.pathPages) { const k = pathKey(u.href); return k ? k.page : null; }
    if (P.mode !== 'param') return 1;
    const raw = u.searchParams.get(P.param);
    if (raw == null) return 1;
    return /^\d{1,4}$/.test(raw) && +raw >= 1 ? +raw : null;
  }

  // Page 1 of the search an address belongs to (an address the autopilot may load), or null.
  function searchFirstUrl(url) {
    const u = parseUrl(url);
    if (!u || apKind(u.href) !== 'search') return null;
    const P = ACTIVE.sites[apSite(u.href)].pagination;
    u.hash = '';
    if (P.pathPages) {                              // page 1, canonical prefix, no query
      const k = pathKey(u.href);
      if (!k) return null;
      u.pathname = k.path; u.search = '';
    } else if (P.mode === 'param') u.searchParams.delete(P.param);
    return apKind(u.href) === 'search' ? u.href : null;
  }

  const walkRules = site => (siteRules(site) || ACTIVE).walk;
  // How the autopilot walks a site's search: 'scroll' (one page view scrolled to its end) or 'param' (page after
  // page: a page parameter, or numbered pages in the path — then walked by their links even when the list also
  // grows on scroll for the owner).
  const walkMode = site => { const S = siteRules(site); return S && S.pagination.mode === 'scroll' && !S.pagination.pathPages ? 'scroll' : 'param'; };

  // A walk that starts with the page `url`. o: {id, url, now}. null when the address is not a search.
  function walkNew(o) {
    const signature = searchSignature(o.url), first = searchPage(o.url), site = apSite(o.url);
    if (!signature || !first || !site) return null;
    return { id: String(o.id), site, signature, url: searchFirstUrl(o.url), started_at: new Date(o.now).toISOString(), first, pages: [], broken: null, total: null,
      held: null, resumes: [], mode: walkMode(site), scroll: null };
  }

  // ---- a walk cut by a verification of the site (challenge) can be resumed -------------------------------------
  // The walk is HELD: {at, page (the one that was refused), reason}. Within the walk's resume delay (one hour) it goes on from that page
  // under the same id ("Débloquer" then "Activer", or the automatic resumption); later it is over and the search is
  // walked again from its page 1. A resumed walk is complete like any other when every page 1..N was captured in
  // order and the site had nothing more; the pauses are told in the summary (`resumes`), and the server checks them.
  function walkHold(walk, now, reason) {
    return Object.assign({}, walk, { held: { at: now, page: walk.first + walk.pages.length, reason: String(reason || 'challenge') } });
  }

  // May the held walk go on with the page `url` now?
  function walkCanResume(walk, url, now) {
    if (!walk || !walk.held || !(now >= walk.held.at) || now - walk.held.at > walkRules(walk.site).resumeMs) return false;
    return searchSignature(url) === walk.signature && searchPage(url) === walk.first + walk.pages.length;
  }

  function walkResume(walk, now) {
    const h = walk.held || {};
    return Object.assign({}, walk, { held: null, resumes: (walk.resumes || []).concat({ page: h.page, stopped_at: new Date(h.at).toISOString(),
      resumed_at: new Date(now).toISOString(), reason: h.reason }).slice(-20) });
  }

  // What a capture of the walk's next page carries; null when the page shown is not a page of that search.
  function walkTag(walk, url) {
    if (!walk || searchSignature(url) !== walk.signature) return null;
    return { id: walk.id, site: walk.site, signature: walk.signature, page: walk.first + walk.pages.length, started_at: walk.started_at };
  }

  // The walk after one more page was captured. p: {url (the address shown), capture_id, ads: [ids listed, in page
  // order], total (results the site announces, when known)}. A page of another search, or not the page expected,
  // breaks the walk: it goes on, but can no longer be complete.
  function walkPage(walk, p) {
    const w = Object.assign({}, walk, { pages: walk.pages.slice() }), page = walk.first + walk.pages.length;
    if (searchSignature(p.url) !== walk.signature) w.broken = w.broken || 'other-search';
    else if (searchPage(p.url) !== page) w.broken = w.broken || 'page-mismatch';
    const ads = [], seen = new Set();
    for (const a of Array.isArray(p.ads) ? p.ads : []) {
      const id = String(a).slice(0, 40);
      if (id && !seen.has(id) && ads.length < walkRules(walk.site).maxAdsPerPage) { seen.add(id); ads.push(id); }
    }
    w.pages.push({ page, capture_id: p.capture_id ? String(p.capture_id) : null, ads });
    if (typeof p.total === 'number' && p.total >= 0 && w.total == null) w.total = Math.round(p.total);
    if (p.scroll && typeof p.scroll === 'object') w.scroll = { end: String(p.scroll.end || '').slice(0, 20), steps: Math.round(Number(p.scroll.steps) || 0), cards: Math.round(Number(p.scroll.cards) || 0) };
    return w;
  }

  // The summary sent to the server when a walk ends. `end`: 'end' when the site had no further page / no new ad
  // (searchNext: 'no-new-ads', 'last-page'), else why it was cut (the autopilot's stop reason, 'page-limit'...).
  // complete: started at page 1, every page from 1 to the last captured (each with the id the server gave to its
  // capture), nothing unexpected on the way, and a natural end. `why`: the first of these that failed.
  // SCROLL MODE (walk.mode 'scroll'): the walk is ONE page view; its single "page" holds the cumulative list of the
  // ads that appeared while the page was scrolled, and names the LAST cumulative capture. It is complete when that
  // view was scrolled to the end of the list (`end` = 'end': scrollEnd) without a stop.
  // A site whose rules are not validated yet (sites[].walk.can_complete false) never gives a complete walk: nothing
  // may be concluded from the absence of an ad while the rules that list the ads are still hypotheses.
  function walkSummary(walk, end, now) {
    const W = walkRules(walk.site), pages = walk.pages.slice(0, W.maxPages), ids = new Set();
    pages.forEach(p => p.ads.forEach(a => ids.add(a)));
    let why = null;
    if (walk.first !== 1) why = 'not-from-page-1';
    else if (!pages.length) why = 'no-page';
    else if (walk.broken) why = walk.broken;
    else if (pages.some((p, i) => p.page !== i + 1 || !p.capture_id)) why = 'page-not-captured';
    else if (walk.pages.length > W.maxPages) why = 'page-limit';
    else if (walk.mode === 'scroll' && pages.length !== 1) why = 'page-mismatch';
    else if (end !== 'end') why = 'stopped:' + String(end || '?').slice(0, 30);
    else if (!ids.size) why = 'no-ad';
    else if (!W.canComplete) why = 'unvalidated';
    const extra = walk.mode === 'scroll' ? { mode: 'scroll', scroll: walk.scroll || null } : {};
    return Object.assign(extra, { id: walk.id, site: walk.site, signature: walk.signature, url: walk.url, started_at: walk.started_at,
      ended_at: new Date(now).toISOString(), first_page: walk.first, end: String(end || '?').slice(0, 40), pages,
      n_pages: pages.length, n_ads: ids.size, site_total: walk.total, complete: why === null, why, resumes: (walk.resumes || []).slice(-20) });
  }

  // ---- the state of a walk, in plain French (popup) -------------------------------------------------------------
  const plural = (n, one, many) => n + ' ' + (n > 1 ? many : one);
  const walkCounts = (pages, ads) => plural(pages, 'page', 'pages') + ', ' + plural(ads, 'annonce', 'annonces');

  // Why a walk is not complete. w: {why, first, n_pages}; the page named is the one that was not captured.
  function walkWhy(w) {
    const why = String((w && w.why) || ''), first = (w && w.first) || 1, page = first + ((w && w.n_pages) || 0);
    const stops = {
      challenge: 'interrompu par une vérification du site à la page ' + page,
      'run-cap': 'plafond de pages par session atteint à la page ' + page + ' (à relever dans les réglages)',
      'day-cap': 'plafond de pages par jour atteint à la page ' + page + ' (à relever dans les réglages, ou relancer demain)',
      user: 'arrêté par vous avant la page ' + page,
      'tab-closed': 'onglet de l\'autopilote fermé avant la page ' + page,
      'http-error': 'le site a répondu par une page d\'erreur à la page ' + page,
      login: 'le site a renvoyé vers une page de connexion à la page ' + page,
      'same-url-twice': 'la page ' + page + ' a échoué deux fois',
      'three-failures': 'trois pages de suite sans capture',
      'page-limit': 'plafond atteint (500 pages)',
      'bad-next': 'page suivante introuvable après la page ' + (page - 1),
      'no-next-page': 'la page ' + page + ' n\'a pas été capturée',
      'next-page-refused': 'page suivante refusée après la page ' + (page - 1),
      'scroll-cap': 'plafond de défilement atteint avant la fin de la liste',
      'more-button': 'la page demande un clic (« voir plus ») pour afficher la suite',
      'scroll-interrupted': 'défilement interrompu avant la fin de la liste',
    };
    const known = {
      'not-from-page-1': 'démarré à la page ' + first,
      'no-page': 'aucune page capturée',
      'other-search': 'le site a montré une autre recherche',
      'page-mismatch': 'le site n\'a pas montré la page demandée',
      'page-not-captured': 'une page n\'a pas été capturée',
      'page-limit': 'plafond atteint (500 pages)',
      'no-ad': 'aucune annonce',
      unvalidated: 'règles de ce site pas encore validées (rien n\'en est déduit)',
    };
    if (/^stopped:/.test(why)) return stops[why.slice(8)] || 'interrompu (' + why.slice(8) + ')';
    if (/^serveur : /.test(why)) return 'non retenu par Affût : ' + why.slice(10);
    return known[why] || why || 'incomplet';
  }

  // One sentence about the walk of a site. o: {walk: the walk in progress or held ({first, pages, ads, held: {at,
  // page}, resumes}) or null, lastWalk: {at, complete, why, first, n_pages, n_ads, server: {complete, why}} or null,
  // now, time: ms -> text of an hour}. '' when there is nothing to say.
  function walkLine(o) {
    const w = o && o.walk, last = o && o.lastWalk, time = (o && o.time) || (ms => new Date(ms).toISOString().slice(11, 16));
    if (w && w.held) {
      const until = w.held.at + ACTIVE.walk.resumeMs, base = 'Parcours interrompu par une vérification du site à la page ' + w.held.page + ' — ' + walkCounts(w.pages, w.ads) + ' jusque-là. ';
      return base + (o.now <= until ? 'Reprise possible à cette page jusqu\'à ' + time(until) + ' (« Débloquer » si besoin, puis « Activer ») : il restera complet.'
        : 'Trop tard pour le reprendre : la recherche repartira de la page 1.');
    }
    if (w) {
      return 'Parcours en cours — page ' + (w.first + w.pages) + ', ' + walkCounts(w.pages, w.ads) + ' jusqu\'ici' +
        (w.resumes ? ' (repris après une vérification du site)' : '') + (w.first !== 1 ? ' ; démarré à la page ' + w.first + ' : il ne pourra pas être complet' : '') + '.';
    }
    if (!last) return '';
    const counts = walkCounts(last.n_pages || 0, last.n_ads || 0), at = last.at ? ' (' + time(last.at) + ')' : '';
    const server = last.complete && last.server && last.server.complete === false ? last.server : null;     // the server refused the claim
    if (last.complete && !server) return 'Dernier parcours' + at + ' : parcours complet — ' + counts + '.';
    return 'Dernier parcours' + at + ' : incomplet — ' + walkWhy(server ? { why: 'serveur : ' + String(server.why || '').replace(/^serveur : /, '') } : last) + ' (' + counts + ').';
  }

  // Number of results a search announces, from its embedded JSON when it is the page's own (leboncoin:
  // __NEXT_DATA__ props.pageProps.searchData.total). null when unknown.
  function searchTotal(nextDataText) {
    return nextDataNumber(nextDataText, 'total');
  }

  // Ads of the server's to-complete list, in its order: the autopilot's queue for a site (all sites when none is
  // given). It is todoSelect's `open`: opts {outOfCriteria (false: the ads out of the owners' criteria are left
  // out; also asked of the server with `?criteria=in`, which an older server ignores), gone, now, granted}.
  function apTodoQueue(items, visited, site, opts) {
    const o = opts || {};
    return todoSelect(items, { site: site || null, visited, open: o.outOfCriteria === false ? {} : true, gone: o.gone, now: o.now, granted: o.granted || null })
      .open.map(it => ({ url: it.url, kind: 'ad' }));
  }

  // ---- what the autopilot tells the server about itself (0.5.3) ---------------------------------------------------
  // One small event per start and per stop, so that "why is nothing being opened" can be answered from the server.
  // Counters, caps and reasons only: no address, no title, nothing of any page (the evidence of a challenge / error /
  // login stop — C.stopDiag — is the one exception, as before).
  const evInt = v => (Number.isFinite(Number(v)) && Number(v) > 0 ? Math.round(Number(v)) : 0);
  const evWord = v => (v == null ? null : String(v).replace(/[^A-Za-z0-9:_-]/g, '').slice(0, 40) || null);

  function apEventBase(o, kind) {
    const s = apSiteSettings(o.settings), st = o.state || {};
    return { site: String(o.site), kind, at: new Date(o.now).toISOString(), day: apDayKey(o.now), extension_version: String(o.version || ''),
      today: evInt(o.today), run_cap: s.runCap, day_cap: s.dayCap, interval_s: s.intervalS, criteria: s.outOfCriteria ? 'all' : 'in',
      queue_left: Array.isArray(st.queue) ? st.queue.length : 0, todo_loaded: !!st.todoLoaded };
  }

  // o: {site, reason, now, version, state (the site's autopilot state at the stop, before it is reset), today (pages
  // loaded today), settings, diag (stopDiag, challenge / http-error / login only), block ({until}), refused (the
  // autopilot was not started: `reason` says why)}.
  function apStopEvent(o) {
    const st = o.state || {}, w = st.walk || null, reason = evWord(o.reason) || 'unknown';
    const ev = Object.assign(apEventBase(o, 'autopilot-stop'), { reason, known: own(AP_STOPS, reason) != null,
      pages_run: evInt(st.run), pages_done: evInt(st.done),
      walk: { in_progress: !!w, page: w ? evInt(w.first) + (Array.isArray(w.pages) ? w.pages.length : 0) : null, pages: w && Array.isArray(w.pages) ? w.pages.length : 0,
        outcome: evWord(st.walkEnd) },
      page_kind: st.current && (st.current.kind === 'ad' || st.current.kind === 'search') ? st.current.kind : null });
    if (o.refused) ev.refused_start = true;
    if (o.block && typeof o.block === 'object') ev.resume_at = o.block.until > 0 ? new Date(o.block.until).toISOString() : null;
    if (o.diag && typeof o.diag === 'object' && ['challenge', 'http-error', 'login'].includes(reason)) ev.diag = o.diag;
    return ev;
  }

  // o: {site, now, version, state (the fresh state), today, settings, mode: 'start' | 'resume' (by itself, after the
  // delay of a challenge stop) | 'continue' (the owner's "Continuer" after a run cap)}.
  function apStartEvent(o) {
    const st = o.state || {}, head = Array.isArray(st.queue) && st.queue[0] ? st.queue[0] : null;
    return Object.assign(apEventBase(o, o.mode === 'resume' ? 'autopilot-resume' : 'autopilot-start'), {
      walk: { planned: !!st.walking, resumed: !!(st.walk && Array.isArray(st.walk.pages) && st.walk.pages.length) },
      first_kind: head && (head.kind === 'ad' || head.kind === 'search') ? head.kind : null, continued: o.mode === 'continue' });
  }

  // ---- the popup, in plain French (pure: tested without a browser) -------------------------------------------------
  // "~2 h 10", "~35 min".
  function apEta(ms) {
    const m = Math.max(1, Math.round(ms / 60000));
    return '~' + (m >= 60 ? Math.floor(m / 60) + ' h ' + String(m % 60).padStart(2, '0') : m + ' min');
  }

  // Why a site's autopilot is, or is not, running: one line. s: the site's status ({on, armed, done, run, queued,
  // walking, todoLoaded, startedAt, today, settings, last: {reason, text, at, done, left, runCap, dayCap}, block:
  // {at, until}, walk, todoCount (ads the server lists for this site, when known)}); time: ms -> text of an hour.
  // -> {text, tone: 'on' | 'err' | 'muted', canContinue (the owner may go on after a run cap), more (pages "Continuer" adds)}
  function apWhy(s, now, time) {
    const t = time || (ms => new Date(ms).toISOString().slice(11, 16)), set = apSiteSettings(s.settings), last = s.last || null;
    const pages = n => plural(n, 'page', 'pages');
    if (s.on) {
      const pace = s.done >= 3 && s.startedAt > 0 && now > s.startedAt ? (now - s.startedAt) / s.done : set.intervalS * 1000 + 5000;
      const caps = [set.runCap > 0 ? [set.runCap - (s.run || 0), 'session'] : null, set.dayCap > 0 ? [set.dayCap - (s.today || 0), 'jour'] : null].filter(Boolean).sort((a, b) => a[0] - b[0])[0] || null;
      const done = plural(s.done || 0, 'ouverte', 'ouvertes');
      if (s.walking && !s.todoLoaded) {
        return { tone: 'on', canContinue: false, more: 0, text: 'en cours : parcours de la recherche' + (s.walk ? ' (page ' + (s.walk.first + s.walk.pages) + ')' : '') + ', ' + done +
          (s.todoCount > 0 ? ' ; ensuite ' + plural(s.todoCount, 'annonce', 'annonces') + ' à ouvrir' : ' ; les annonces à ouvrir suivront') };
      }
      const left = s.queued || 0;
      const tail = !left ? '' : caps && caps[0] < left ? ' ; pause au plafond de ' + (caps[1] === 'session' ? 'session' : 'pages par jour') + ' dans ' + pages(Math.max(0, caps[0])) + ' (' + apEta(Math.max(0, caps[0]) * pace) + ')'
        : ', ' + apEta(left * pace) + ' au rythme actuel';
      return { tone: 'on', canContinue: false, more: 0, text: 'en cours : ' + done + ', ' + plural(left, 'restante', 'restantes') + tail };
    }
    if (s.block) {
      const then = !s.block.until ? 'déblocage manuel requis (« Débloquer »)'
        : s.armed ? 'reprise automatique à ' + t(s.block.until) + ' ou « Débloquer »' : 'réactivation possible à ' + t(s.block.until) + ', ou « Débloquer »';
      return { tone: 'err', canContinue: false, more: 0, text: 'arrêté : vérification du site à ' + t(s.block.at) + ' — ' + then };
    }
    if (!last) return { tone: 'muted', canContinue: false, more: 0, text: 'à l\'arrêt : pas activé depuis l\'ouverture du navigateur (l\'autopilote ne démarre jamais seul) — « Activer » pour le lancer' };
    const at = t(last.at), dayCap = last.dayCap > 0 ? last.dayCap : set.dayCap, runCap = last.runCap > 0 ? last.runCap : set.runCap;
    const capped = set.dayCap > 0 && (s.today || 0) >= set.dayCap;
    if (last.reason === 'day-cap' || capped) {
      return { tone: 'err', canContinue: false, more: 0, text: capped
        ? 'arrêté : plafond de ' + (capped ? set.dayCap : dayCap) + ' pages par jour atteint (le compteur repart de zéro à minuit : reprise demain, par « Activer »)'
        : 'arrêté (' + at + ') : plafond de ' + dayCap + ' pages par jour atteint — le compteur est reparti de zéro, « Activer » pour reprendre' };
    }
    if (last.reason === 'run-cap') {
      const left = Math.min(evInt(last.left), evInt(s.queued)), can = left > 0;
      return { tone: 'err', canContinue: can, more: can ? set.runCap : 0, text: 'arrêté à ' + at + ' : plafond de ' + runCap + ' pages par session atteint' +
        (evInt(last.left) > 0 ? ' — ' + plural(evInt(last.left), 'restante', 'restantes') + (can ? ' (« Continuer » en ouvre ' + (set.runCap > 0 ? set.runCap : 'la suite') + (set.runCap > 0 ? ' de plus' : '') + ')' : ' (« Activer » pour reprendre)') : '') };
    }
    if (last.reason === 'done') return { tone: 'muted', canContinue: false, more: 0, text: 'terminé à ' + at + ' : plus rien à ouvrir (' + pages(evInt(last.done)) + ' cette session)' };
    if (last.reason === 'user') return { tone: 'muted', canContinue: false, more: 0, text: 'arrêté par vous à ' + at + ' (' + pages(evInt(last.done)) + ' cette session)' };
    const why = String(own(AP_STOPS, last.reason) || last.text || last.reason || '').replace(/\.$/, '');
    return { tone: 'err', canContinue: false, more: 0, text: 'arrêté à ' + at + ' : ' + why.charAt(0).toLowerCase() + why.slice(1) };
  }

  // The to-open list of the popup, under small headings by the server's priority. Server order kept inside a group.
  const TODO_GROUPS = [
    ['recheck', 'À revérifier (retirée ailleurs)'], ['complete', 'À compléter'], ['missing', 'Absentes du dernier parcours'],
    ['out', 'Hors critères'], ['photos', 'Photos à récupérer'],
  ];
  const TODO_VERIFY = 'à vérifier : absente du dernier parcours';

  function todoGroup(it) {
    const p = it && it.priority;
    if (p === 0 || (it && it.recheck)) return 'recheck';
    if (p === 4 || (it && it.photos)) return 'photos';
    if (it && it.verify) return 'missing';
    return p === 3 ? 'out' : 'complete';
  }

  // The reason shown for an item: the server's own; the older fixed words only when it gave none.
  function todoReason(it) {
    const r = it && typeof it.reason === 'string' ? it.reason.replace(/\s+/g, ' ').trim().slice(0, 200) : '';
    return r || (it && it.verify ? TODO_VERIFY : it && it.photos ? 'photos à récupérer' : '');
  }

  // ONE selection of what is to open, for the popup's list AND the autopilot's queue (0.5.3): they can no longer
  // disagree. items: the server's list, in its order. o: {site (only that site's items), granted (Set of the hosts
  // the owner approved; null: not checked), open: {site: bool} | true (out-of-criteria ads are opened too), gone:
  // {dedupKey: ms} (ads the autopilot found gone or redirected), now, visited: [dedupKey] (loaded in this run)}.
  // -> {open: [items], skipped: {waiting, unopenable, 'not-granted', out, gone: [items]}}
  //   waiting      already captured, the server has not used the capture yet
  //   unopenable   not the address of an ad page of a configured page host (a click-tracking link of an e-mail...)
  //   not-granted  a site the owner has not approved
  //   out          out of the owners' criteria (the server's priority 3) while that site's option is off
  //   gone         found gone or redirected less than a week ago by the autopilot. A publication to RE-CHECK
  //                (priority 0) is the exception: the server asks for it again on purpose, so that memory only
  //                holds for 12 hours — the server's own "at most once per 12 hours" (it does not store the same
  //                verdict twice within a day, and would otherwise have the page opened again at every run)
  const GONE_SKIP_MS = 7 * 24 * 3600 * 1000, RECHECK_SKIP_MS = 12 * 3600 * 1000;
  function todoSelect(items, o) {
    const q = o || {}, open = [], skipped = { waiting: [], unopenable: [], 'not-granted': [], out: [], gone: [] };
    const seen = new Set(q.visited || []), gone = q.gone || {}, now = q.now || 0;
    for (const it of Array.isArray(items) ? items : []) {
      if (!it || typeof it.url !== 'string') continue;
      const site = siteOf(it.url);
      if (q.site && site !== q.site) continue;
      const key = dedupKey(it.url), recheck = it.recheck === true || it.priority === 0;
      if (it.captured_at) skipped.waiting.push(it);
      else if (apKind(it.url) !== 'ad') skipped.unopenable.push(it);
      else if (q.granted && !mayCapture(it.url, q.granted)) skipped['not-granted'].push(it);
      else if (it.priority === 3 && !(q.open === true || (q.open && q.open[site] === true))) skipped.out.push(it);
      else if (gone[key] > 0 && now - gone[key] < (recheck ? RECHECK_SKIP_MS : GONE_SKIP_MS)) skipped.gone.push(it);
      else if (!seen.has(key)) { seen.add(key); open.push(it); }
    }
    return { open, skipped };
  }

  // What the popup lists. o: todoSelect's options, plus {counts: the server's `counts_by_site` or null, blocked:
  // {site: {until, label}} (sites whose autopilot waits after a verification), time: ms -> text of an hour}.
  // -> {groups: [{key, title, items, note}], items (what "Ouvrir les 5 suivantes" opens, in display order), count
  //     (what the autopilots would open now: the sum of their queues), photos (of which: photos only), hidden (out
  //     of criteria, not listed), waiting, bySite: {site: count}}
  function todoView(items, o) {
    const q = o || {}, sel = todoSelect(items, q), by = {}, held = {}, bySite = {}, t = q.time || (ms => new Date(ms).toISOString().slice(11, 16));
    const blocked = q.blocked || {};
    for (const it of sel.open) {
      const site = siteOf(it.url);
      if (own(blocked, site)) { (held[site] = held[site] || []).push(it); continue; }
      (by[todoGroup(it)] = by[todoGroup(it)] || []).push(it);
      bySite[site] = (bySite[site] || 0) + 1;
    }
    const groups = TODO_GROUPS.filter(g => by[g[0]]).map(g => ({ key: g[0], title: g[1], items: by[g[0]] }));
    const items2 = [].concat(...groups.map(g => g.items));
    for (const site of Object.keys(held)) {
      const b = blocked[site] || {};
      groups.push({ key: 'blocked:' + site, title: 'En attente : ' + (b.label || site) + ' bloqué ' + (b.until > 0 ? 'jusqu\'à ' + t(b.until) : '(déblocage manuel)'), items: held[site],
        note: 'Ouvertes par l\'autopilote à la reprise.' });
    }
    if (sel.skipped.gone.length) groups.push({ key: 'gone', title: 'Ignorées : page disparue ou redirigée à la dernière ouverture', items: sel.skipped.gone, retry: true,
      note: 'Déjà signalées à Affût ; l\'autopilote ne les rouvre pas avant une semaine.' });
    if (sel.skipped.unopenable.length) groups.push({ key: 'unopenable', title: 'Non ouvrables : adresse d\'annonce non reconnue', items: sel.skipped.unopenable,
      note: 'L\'autopilote ne les ouvre pas.' });
    if (sel.skipped['not-granted'].length) groups.push({ key: 'not-granted', title: 'Site pas encore autorisé', items: sel.skipped['not-granted'], note: 'Cliquez d\'abord sur « Autoriser ».' });
    // out of criteria: the server's own count when it filtered them itself (`criteria=in`), else what was set aside here
    const dropped = {};
    for (const it of sel.skipped.out) { const site = siteOf(it.url); dropped[site] = (dropped[site] || 0) + 1; }
    let hidden = 0;
    const counts = isObj(q.counts) ? q.counts : {};
    for (const site of new Set(Object.keys(dropped).concat(Object.keys(counts)))) {
      if (q.open === true || (q.open && q.open[site] === true) || (q.site && site !== q.site)) continue;
      const c = isObj(counts[site]) ? Number(counts[site]['3']) : NaN;
      hidden += Math.max(Number.isFinite(c) && c > 0 ? Math.round(c) : 0, dropped[site] || 0);
    }
    return { groups, items: items2, count: items2.length, photos: (by.photos || []).length, hidden, waiting: sel.skipped.waiting.length, bySite };
  }

  // The small event that tells the server what the extension will not open, and why (counts and ad ids only).
  // skipped: todoSelect's. null when there is nothing to tell.
  function todoSkipEvent(site, skipped, now, version) {
    const out = { site: String(site), kind: 'todo-skip', at: new Date(now).toISOString(), extension_version: String(version || ''), reasons: {} };
    let n = 0;
    for (const reason of ['unopenable', 'gone', 'not-granted']) {
      const list = (skipped && skipped[reason]) || [];
      if (!list.length) continue;
      n += list.length;
      out.reasons[reason] = { n: list.length, keys: list.slice(0, 40).map(it => String(it.key || externalId(it.url) || '').slice(0, 60)).filter(Boolean) };
    }
    return n ? out : null;
  }

  function apDayKey(now) {
    const d = new Date(now);
    return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
  }

  // counter: {day, count} of one site -> the count of today (0 on a new day).
  function apToday(counter, now) {
    return counter && counter.day === apDayKey(now) && counter.count > 0 ? counter.count : 0;
  }

  // Block of a site after a challenge stop: {at, until}. until 0: no automatic resumption, manual unblocking only.
  function apBlock(now, settings) {
    const h = apSiteSettings(settings).resumeH;
    return { at: now, until: h > 0 ? now + Math.round(h * 3600 * 1000) : 0 };
  }

  function apBlocked(block, now) {
    return !!block && (block.until === 0 || now < block.until);
  }

  // May the autopilot of a site be switched on now? -> {ok} or {ok: false, reason, until}
  function apCanStart(o) {
    if (apBlocked(o.block, o.now)) return { ok: false, reason: 'blocked', until: o.block.until };
    const cap = apSiteSettings(o.settings).dayCap;
    if (cap > 0 && apToday(o.counter, o.now) >= cap) return { ok: false, reason: 'day-cap' };
    return { ok: true };
  }

  // What to do next. state: {queue: [{url, kind}], run (pages loaded in this run)}; settings of the site.
  // -> {stop: reason} | {load: item, skip}. Only addresses of that site are ever loaded.
  function apNext(state, counter, settings, now, site) {
    const s = apSiteSettings(settings);
    // the caps are the owner's: a walk they cut is incomplete, and the popup says at which page and how to raise them
    if (s.runCap > 0 && (state.run || 0) >= s.runCap) return { stop: 'run-cap' };
    if (s.dayCap > 0 && apToday(counter, now) >= s.dayCap) return { stop: 'day-cap' };
    const q = state.queue || [];
    for (let i = 0; i < q.length; i++) if (site ? apSite(q[i].url) === site : apKind(q[i].url)) return { load: q[i], skip: i };
    return { stop: 'done' };
  }

  // A page that gave no capture. state: {fails: {url: n}, streak}. -> {fails, streak, stop: reason | null, retry}
  // The page is tried once more, at the end of the queue; twice the same page, or three pages in a row, stops.
  function apFailure(state, url) {
    const fails = Object.assign({}, state.fails), key = dedupKey(url);
    fails[key] = (fails[key] || 0) + 1;
    const streak = (state.streak || 0) + 1;
    const stop = fails[key] >= 2 ? 'same-url-twice' : streak >= 3 ? 'three-failures' : null;
    return { fails, streak, stop, retry: !stop };
  }

  // ---- challenge / block pages ----------------------------------------------------------------------------------
  // The autopilot stops a site when the site answers with a verification INSTEAD of the page asked. A captcha script
  // or a captcha frame that merely exists in a normal page (invisible reCAPTCHA of a contact form, hidden anti-bot
  // frame) is not that: only a challenge that actually blocks the page counts. Nothing is ever solved or dismissed.
  // The patterns (frame hosts, titles, wordings), the HTTP statuses and the thresholds are the configuration's
  // (defaults.challenge, plus what a site adds in sites[].challenge). A served configuration can only ADD to the
  // built-in ones and move a threshold towards "stops more easily" (validateConfig).
  // The rules of the site an address belongs to (the defaults for any other address).
  function stopRules(url) {
    const site = url ? siteOf(url) : null;
    return site ? ACTIVE.sites[site].stop : ACTIVE.stop;
  }

  // A frame as the content script describes it: {src, w, h (rendered box, px), visible (not display:none /
  // visibility:hidden / opacity 0 / off-screen, itself and its ancestors), cover (share of the viewport, 0..1)}.
  // A bare string is a frame of unknown box: it can never count.
  function stopFrame(f) {
    const o = f && typeof f === 'object' ? f : { src: f };
    return { src: String(o.src || ''), w: Math.round(Number(o.w) || 0), h: Math.round(Number(o.h) || 0), visible: o.visible === true,
      cover: Math.max(0, Math.min(1, Number(o.cover) || 0)) };
  }

  function frameHost(src) {
    const m = /^(?:[a-z][a-z0-9+.-]*:)?\/\/([^/?#\s]+)/i.exec(String(src || '').trim());
    return m ? m[1].replace(/^.*@/, '').toLowerCase().slice(0, 80) : '';
  }

  // info: {title, text (start of the visible text), textLength, cards (ads the page links to, null when unknown),
  // frames: [frame], status (HTTP status of the navigation, 0 when unknown), url}. To be evaluated on a settled page.
  // -> {reason: 'challenge' | 'http-error' | 'login', rule} | null.
  // "Little real content": under 1500 characters of visible text and fewer than 3 ads linked. A page that shows its
  // ad or its results is captured, whatever captcha frame or wording it embeds: the capture comes first. Rules, in order:
  //   frame-wall   a visible anti-bot captcha frame of at least 300 x 150 px, in a page with little real content
  //                (interstitial) or covering at least half of the window (blocking overlay)
  //   frame-form   a visible reCAPTCHA / hCaptcha frame of that size AND a page with little real content
  //   title        a block-page title, on a page with little real content
  //   text         captcha / robot / blocked wording in a short page with no ad recognised
  //   status       HTTP 403 / 429 with a short page
  //   http-error   any other HTTP status of 400 or more
  //   login        account or login address
  function stopDetail(info) {
    const i = info || {}, frames = (i.frames || []).map(stopFrame);
    const title = String(i.title || ''), text = String(i.text || ''), len = i.textLength == null ? text.length : i.textLength;
    const R = stopRules(i.url), STOP = R.thr, any = (list, v) => list.some(rx => test(rx, v));
    const cards = Number(i.cards) || 0, short = len < STOP.shortText, poor = short && cards < STOP.cards;
    const big = f => f.visible && f.w >= STOP.frameW && f.h >= STOP.frameH;
    if (frames.some(f => any(R.frameWall, f.src) && big(f) && (poor || f.cover >= STOP.cover))) return { reason: 'challenge', rule: 'frame-wall' };
    if (poor && frames.some(f => any(R.frameForm, f.src) && big(f))) return { reason: 'challenge', rule: 'frame-form' };
    if (any(R.titles, title.trim()) && len < STOP.titleText && cards < STOP.cards) return { reason: 'challenge', rule: 'title' };
    if (poor && any(R.phrases, title.slice(0, 500) + '\n' + text)) return { reason: 'challenge', rule: 'text' };
    if (R.statuses.includes(i.status) && short) return { reason: 'challenge', rule: 'status' };
    if (i.status >= 400) return { reason: 'http-error', rule: 'http-error' };
    const u = parseUrl(i.url || '');
    if (u && siteOf(u.href) && isPrivatePath(u.pathname, siteOf(u.href))) return { reason: 'login', rule: 'login' };
    return null;
  }

  // -> 'challenge' | 'http-error' | 'login' | null
  function detectStop(info) {
    const d = stopDetail(info);
    return d ? d.reason : null;
  }

  // Two-step confirmation: `first` and `second` are stopDetail() of the same page, about 3 s apart. A challenge only
  // stops when it is still there the second time; a page that has become an ordinary one meanwhile is captured.
  function confirmStop(first, second) {
    return first && second ? second : null;
  }

  // What is kept (and sent to the Affût server) about a stop, so that it can be understood afterwards. Nothing of the
  // page beyond: its title, the length and first 200 characters of its visible text, its frames' hosts and boxes, the
  // HTTP status, the path of its address (no query).
  function stopEvidence(info, detail) {
    const i = info || {}, d = detail || stopDetail(i) || {}, u = parseUrl(i.url || '');
    const text = String(i.text || '').replace(/\s+/g, ' ').trim();
    return {
      reason: d.reason || null, rule: d.rule || null,
      title: String(i.title || '').slice(0, 200),
      textLength: i.textLength == null ? String(i.text || '').length : Number(i.textLength) || 0,
      text: text.slice(0, 200),
      cards: i.cards == null ? null : Number(i.cards) || 0,
      frames: (i.frames || []).slice(0, 20).map(stopFrame).map(f => ({ host: frameHost(f.src), w: f.w, h: f.h, visible: f.visible, cover: Math.round(f.cover * 100) / 100 })),
      status: Number(i.status) || 0,
      path: u ? u.pathname.slice(0, 300) : '',
    };
  }

  // A diagnostic received from a content script, reduced to the known fields and sizes (what is stored and sent).
  function stopDiag(raw) {
    const r = raw && typeof raw === 'object' ? raw : {}, str = (v, n) => String(v == null ? '' : v).slice(0, n), n = v => Math.round(Number(v) || 0);
    const out = { reason: str(r.reason, 20) || null, rule: str(r.rule, 20) || null, title: str(r.title, 200), textLength: n(r.textLength), text: str(r.text, 200),
      cards: r.cards == null ? null : n(r.cards), status: n(r.status), path: str(r.path, 300).split(/[?#]/)[0],
      frames: (Array.isArray(r.frames) ? r.frames : []).slice(0, 20).map(f => ({ host: str(f && f.host, 80).replace(/[^a-z0-9.:\[\]-]/gi, ''), w: n(f && f.w), h: n(f && f.h),
        visible: !!(f && f.visible), cover: Math.round((Number(f && f.cover) || 0) * 100) / 100 })) };
    if (r.confirmed) { out.confirmed = true; out.confirmMs = n(r.confirmMs); }
    return out;
  }

  // The same, as the lines shown under "Détails" in the popup (and copied by "Copier").
  function stopLines(diag, meta) {
    const d = diag || {}, m = meta || {}, out = [];
    if (m.site) out.push('Site : ' + m.site + (m.version ? ' · extension ' + m.version : '') + (m.at ? ' · ' + new Date(m.at).toISOString() : ''));
    out.push('Règle : ' + (d.rule || '?') + ' (' + (d.reason || '?') + ')' + (d.confirmed ? ' · confirmée après ' + Math.round((d.confirmMs || ACTIVE.stop.thr.confirmMs) / 1000) + ' s' : ''));
    out.push('Adresse : ' + (d.path || '?') + ' · HTTP ' + (d.status || '?'));
    out.push('Titre : ' + (d.title || '(vide)'));
    out.push('Texte visible : ' + (d.textLength || 0) + ' caractères' + (d.cards == null ? '' : ' · ' + d.cards + ' annonce(s) reconnue(s)'));
    if (d.text) out.push('Début : ' + d.text);
    const frames = d.frames || [];
    out.push('Cadres (iframes) : ' + (frames.length ? '' : 'aucun'));
    for (const f of frames) out.push('  ' + (f.host || '(sans hôte)') + ' · ' + f.w + '×' + f.h + ' · ' + (f.visible ? 'visible' : 'invisible') + (f.cover ? ' · ' + Math.round(f.cover * 100) + ' % de la fenêtre' : ''));
    return out;
  }

  // ---- ad pages that are gone -----------------------------------------------------------------------------------
  // An ad address that answers 404 / 410, or shows the site's "this ad is no longer online" page, tells that the ad
  // was removed: a small `gone` event is sent instead of a capture. Conservative on purpose: 'gone' only on an HTTP
  // status or on a known wording in the page's TITLE or at the very START of its text; the same wording further
  // down (a similar ad's label, a sentence of a description) is only 'unknown' — reported, never acted upon.
  // NONE of these wordings was seen on the real sites yet (no expired page among the captures of 2026-11-12): they
  // are guesses, to be corrected with the first 'unknown' / missed pages. One pattern per line, matched on lower-case
  // text with plain apostrophes and single spaces.
  // The wordings and the HTTP statuses are the configuration's (defaults.gone, plus sites[].gone).
  const GONE = { head: 400, phrase: 80, pageText: 2000, pageTitle: 200 };

  function goneText(s) {
    return String(s == null ? '' : s).toLowerCase().replace(/[’‘ʼ`´]/g, "'").replace(/[\s  ]+/g, ' ').trim();
  }

  // info: what stopDetail takes ({title, text, textLength, cards, frames, status, url}), plus `main`: the start of the
  // text of the page's main content (without the site's banner and menus) when the page has one.
  // -> {state: 'gone' | 'unknown', evidence: 'http-404' | 'http-410' | 'title' | 'text-start' | 'text', status, phrase}
  //    or null: an ordinary page, a page that is not an ad address, or a challenge / login page (stopDetail's rules
  //    come first: a block page is never read as a removed ad, whatever its status or wording).
  function goneDetail(info) {
    const i = info || {}, url = String(i.url || ''), status = Number(i.status) || 0;
    if (!externalId(url)) return null;
    const stop = stopDetail(i);
    if (stop && stop.reason !== 'http-error') return null;
    const G = ACTIVE.sites[siteOf(url)].gone;
    if (G.statuses.includes(status)) return { state: 'gone', evidence: 'http-' + status, status, phrase: null };
    if (stop) return null;                                     // another error status: the usual http-error stop
    const title = goneText(i.title), text = goneText(i.text);
    const find = s => { for (const rx of G.phrases) { const m = rx.exec(String(s).slice(0, HARD.input)); if (m) return m; } return null; };
    let m = find(title);
    if (m) return { state: 'gone', evidence: 'title', status, phrase: m[0].slice(0, GONE.phrase) };
    const head = goneText(i.main == null ? i.text : i.main).slice(0, GONE.head);
    m = find(head);
    if (m) return { state: 'gone', evidence: 'text-start', status, phrase: m[0].slice(0, GONE.phrase) };
    m = find(text) || find(goneText(i.main));
    return m ? { state: 'unknown', evidence: 'text', status, phrase: m[0].slice(0, GONE.phrase) } : null;
  }

  // What is sent about it (POST api/capture/gone): the site, the ad id and path of the address (no query), the
  // verdict and its evidence, the page title; for an 'unknown' also the 200 characters around the wording, so that
  // the list above can be corrected. `raw` may come from a content script: only the known fields, cut to size.
  function goneEvent(url, raw, now) {
    const u = parseUrl(url), site = u ? siteOf(u.href) : null, id = u ? externalId(u.href) : null, r = raw && typeof raw === 'object' ? raw : {};
    if (!site || !id) return null;
    const state = r.state === 'gone' ? 'gone' : 'unknown', str = (v, n) => String(v == null ? '' : v).replace(/\s+/g, ' ').trim().slice(0, n);
    const out = { site, external_id: id, path: u.pathname.slice(0, 300), state, evidence: str(r.evidence, 20).replace(/[^a-z0-9-]/g, '') || 'unknown',
      status: Math.round(Number(r.status) || 0), phrase: str(r.phrase, GONE.phrase) || null, title: str(r.title, 120), at: new Date(now).toISOString() };
    if (state === 'unknown' && r.context) out.context = str(r.context, 200);
    if (r.to) out.to = str(r.to, 300).split(/[?#]/)[0];
    if (out.evidence === 'redirect' && ['search', 'ad', 'other'].includes(r.to_kind)) out.to_kind = r.to_kind;
    // What the page showed, so that its wording can be learned (the configured wordings are still guesses): the title, the first
    // 2 000 characters of the visible text (line breaks kept) and the HTTP status. Nothing else of the page.
    const pg = r.page && typeof r.page === 'object' ? r.page : null;
    if (pg && state === 'gone') {          // an 'unknown' page is captured as usual: nothing more is needed
      out.page = { title: str(pg.title, GONE.pageTitle), status: Math.round(Number(pg.status) || 0),
        text: String(pg.text == null ? '' : pg.text).replace(/[ \t\r\f\v\u00a0]+/g, ' ').replace(/ ?\n ?/g, '\n').replace(/\n{3,}/g, '\n\n').trim().slice(0, GONE.pageText),
        text_length: Math.max(0, Math.round(Number(pg.text_length) || 0)) };
    }
    return out;
  }

  // The same from the page's side: detail (goneDetail) + info -> the `raw` of goneEvent.
  function goneEvidence(info, detail) {
    const i = info || {}, d = detail || {}, out = { state: d.state, evidence: d.evidence, status: d.status, phrase: d.phrase, title: String(i.title || '').slice(0, 120) };
    if (d.state === 'unknown' && d.phrase) {
      const text = [i.text, i.main].map(goneText).find(t => t.includes(d.phrase)) || '', at = Math.max(0, text.indexOf(d.phrase));
      out.context = text.slice(Math.max(0, at - 60), at + 140);
    }
    if (d.state === 'gone') out.page = { title: String(i.title || '').slice(0, GONE.pageTitle), status: Number(i.status) || 0, text: String(i.text || '').slice(0, GONE.pageText * 2),
      text_length: i.textLength == null ? String(i.text || '').length : Number(i.textLength) || 0 };
    return out;
  }

  const api = {
    DEDUP_WINDOW_MS, HARD, LIMITS_HARD, BUILTIN,
    validateConfig, regexProblem, useConfig, resetConfig, configInfo, siteRules, siteOrigins, mayCapture, cmpVersion,
    siteOf, externalId, isPrivatePath, isSearchPath, detectPageType, isAllowedAdUrl, dedupKey, shouldSend, recordSent, hashText,
    distill, decodeEntities, blobKind, pickBlobs, ldTypes, nextPage, utf8Length, fitPayload, normalizeServer, normalizeToken, bearerAuth,
    photoInfo, parseBlob, getPath, adFromBlobs, photoForeign, adPhotos, searchThumbs, photoJobs, fitSize, photoMemoKey, photoMemoPrune, photoTodo,
    photoAfterKnown, runPhotoJobs, grewEnough, mergeCards, adRedirect, walkSeed, walkDueLine,
    AP_STOPS, AP_CONSENT_VERSION, apConsentText, apConsentOk, apGate, apConsentEvent, apSiteSettings, apSettings, apWaitMs, apKind, apSite, searchMaxPages, searchNav, nextSearchUrl, searchNext, scrollStep, scrollEnd, pathKey, walkMode, apPageTimeoutMs, apTodoQueue, apDayKey, apToday,
    apBlock, apBlocked, apCanStart, apNext, apFailure, apOutOfCriteriaDefault, apStopEvent, apStartEvent, apEta, apWhy,
    TODO_GROUPS, GONE_SKIP_MS, todoGroup, todoReason, todoSelect, todoView, todoSkipEvent,
    stopRules, detectStop, stopDetail, confirmStop, stopEvidence, stopDiag, stopLines,
    searchSignature, searchPage, searchFirstUrl, searchTotal, walkNew, walkTag, walkPage, walkSummary, walkHold, walkCanResume, walkResume, walkWhy, walkLine,
    GONE, goneDetail, goneEvent, goneEvidence,
  };
  // The values below follow the configuration in force (the names are those of the constants they once were).
  const live = {
    LIMITS: () => ACTIVE.limits,
    SITES: () => Object.fromEntries(ACTIVE.ids.map(id => [id, ACTIVE.sites[id].domain])),
    AP_SITES: () => ACTIVE.ids.slice(),
    AP_HOSTS: () => Object.assign({}, ACTIVE.apHosts),
    PHOTO_HOSTS: () => Object.assign({}, ACTIVE.photoHosts),
    PHOTO: photoConst,
    AP: () => ACTIVE.ap,
    STOP: () => ACTIVE.stop.thr,
    WALK: () => ACTIVE.walk,
    GONE_PHRASES: () => ACTIVE.gonePhrases.slice(),
    SEARCH_VOLATILE: () => ACTIVE.volatile.slice(),
  };
  for (const k of Object.keys(live)) Object.defineProperty(api, k, { enumerable: true, get: live[k] });
  root.AffutCore = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
