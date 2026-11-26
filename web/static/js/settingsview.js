// Page « Réglages » (owner only, docs/ARCHITECTURE.md §4.3). The page (app.js) mounts it from the menu:
//   const m = await import('./settingsview.js'); m.mount(root, { household, me, reload });
// `household` is the answer of api/household, `me` the one of api/me, `reload()` the page's refresh of both (called after
// every saved change). The page is a table of independent sections, each saved on its own:
//   { id, title, intro?, render(ctx, body), save?(ctx, body) }
// `render` draws the section into `body`; `save` (optional: a read-only section has none) writes and resolves to
// { ok, errors?, message? }; the errors [{path, message}] are shown next to the field whose data-path matches.
// Another lot adds a section with registerSection({ id, title, render, save }, { before: 'etat' }).
// Every text goes through textContent / setAttribute (never as HTML). The stylesheet is loaded by this module.
// Nothing touches the DOM at import time: the pure helpers are tested under node (web/tests/settings.test.js).
import { WORDS } from './deal.js';

const CSS_ID = 'settings-css';
export const MAP_LIB = 'https://cdnjs.cloudflare.com/ajax/libs/maplibre-gl/4.7.1/';
const MAP_STYLES = { light: 'https://tiles.openfreemap.org/styles/positron', dark: 'https://tiles.openfreemap.org/styles/dark' };
export const ACCOUNT_HREF = '#compte';                  // the page's « Mon compte » dialog
export const MAX_DESTINATIONS = 6;

// ------------------------------------------------------------------------------------------------ words
export const CRITERION_TEXT = {
  parking: "Une place de stationnement (box, parking, garage) compte dans la note ; l'annonce qui n'en dit rien n'est pas écartée.",
  energy_cost: "Estime le coût du chauffage et de l'eau chaude d'après le DPE et l'ajoute au coût total du logement.",
  rent_cap: "Repère les communes où le loyer est plafonné (encadrement des loyers) et signale l'annonce qui dépasse le plafond.",
  employer_reserved: "Signale les logements réservés aux salariés d'entreprises qui cotisent (Action Logement) ; utile seulement si le foyer y a droit.",
};
export const MODE_TEXT = { drive: 'Voiture', transit: 'Transports en commun', bike: 'Vélo' };
export const ROLE_TEXT = {
  score: 'Compte dans la note (et écarte au-delà du temps maximal)',
  cut: 'Écarte seulement au-delà du temps maximal',
  info: 'Affichée pour information',
};
export const ZONE_TEXT = {
  '': 'Pas encore définie (toute la région)',
  isochrone: "Temps de trajet autour d'une destination",
  departments: 'Départements',
  communes: 'Communes',
  radius: "Rayon autour d'un point",
};
export const SOURCE_TEXT = { bienici: "Bien'ici", inli: 'In’li', cdchabitat: 'CDC Habitat', jinka: 'Jinka', mail: 'Alertes par courriel', captures: "Captures de l'extension" };
export const JOB_TEXT = { 'transit-profile': 'Profil des transports', 'dest-features': 'Temps de trajet des annonces', 'scope-build': 'Zone de recherche' };
export const JOB_STATE = { pending: 'en attente', running: 'en cours', done: 'terminé', failed: 'échec' };
export const AUTOPILOT_TEXT = "Je déclare disposer de l'autorisation de ce site pour une consultation automatisée et j'en assume la responsabilité";
const STATUS_TEXT = {
  0: 'Serveur injoignable : vérifiez la connexion et réessayez.',
  401: 'Session expirée : rechargez la page pour vous reconnecter.',
  403: 'Seul un propriétaire du foyer peut modifier les réglages.',
  404: "Cet élément n'existe plus : rechargez la page.",
  409: 'Les réglages ont été modifiés ailleurs entre-temps : rechargez la page.',
  413: 'Envoi trop volumineux.',
  428: 'Envoi refusé (révision manquante) : rechargez la page.',
};
// Server messages in plain words (the JSON Schema's are short: « doit être supérieur ou égal à 1 »)
export function plainMessage(message) {
  const m = String(message || '').trim();
  if (!m) return 'Valeur refusée.';
  if (m === 'valeur invalide' || m === 'format invalide') return "Cette valeur n'est pas acceptée.";
  if (/^doit être de type entier/.test(m)) return 'Un nombre entier est attendu.';
  if (/^doit être de type nombre/.test(m)) return 'Un nombre est attendu.';
  return m.charAt(0).toUpperCase() + m.slice(1) + (/[.!?]$/.test(m) ? '' : '.');
}
export function statusMessage(status, data) {
  if (data && typeof data.message === 'string') return data.message;
  return STATUS_TEXT[status] || (status >= 500 ? `Erreur du serveur (${status}) : réessayez plus tard.` : `Refusé (${status}).`);
}

// ------------------------------------------------------------------------------------------------ pure helpers
// A typed number: { value } (null when empty) or { error } in plain words.
export function parseNum(text, { int = false, min = null, max = null, required = false } = {}) {
  const t = String(text ?? '').trim().replace(/\s/g, '').replace(',', '.');
  if (t === '') return required ? { error: 'Valeur obligatoire.' } : { value: null };
  if (!/^-?\d+(\.\d+)?$/.test(t)) return { error: 'Un nombre est attendu.' };
  const v = Number(t);
  if (int && !Number.isInteger(v)) return { error: 'Un nombre entier est attendu.' };
  if (min != null && v < min) return { error: `Au moins ${String(min).replace('.', ',')}.` };
  if (max != null && v > max) return { error: `Au plus ${String(max).replace('.', ',')}.` };
  return { value: v };
}
// The field (among `paths`) that shows an error at `errPath`: the longest field path equal to it or containing it on
// a dot boundary (search.zone.minutes -> search.zone.minutes, else search.zone); null: shown at the section's level.
export function matchPath(paths, errPath) {
  let best = null;
  for (const p of paths) {
    if (p === errPath || (errPath.startsWith(p + '.') && p)) { if (best === null || p.length > best.length) best = p; }
  }
  return best;
}
export const clone = o => JSON.parse(JSON.stringify(o));
const plus = (base, m) => (base == null ? null : base + (m || 0));
// The thresholds of each usage (app/appart/household.py thresholds(): budget + margins[usage]; display: no margin).
export function preview(s) {
  const b = s.budget || {}, mg = s.margins || {}, out = {};
  for (const u of ['collect', 'enrich', 'display']) {
    const m = u === 'display' ? {} : (mg[u] || {});
    out[u] = { rent_max: plus(b.rent_max, m.rent_max), surface_min: plus(b.surface_min, m.surface_min), rooms_min: plus(b.rooms_min, m.rooms_min) };
  }
  out.collect.max_minutes_extra = (mg.collect || {}).max_minutes || 0;
  return out;
}
export const fmtNum = v => (v == null ? '—' : String(Math.round(v * 100) / 100).replace('.', ','));
export function fmtDate(iso) {
  if (!iso) return '—';
  const d = new Date(iso.length === 10 ? iso + 'T12:00:00Z' : iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString('fr-FR', iso.length === 10 ? { day: 'numeric', month: 'long', year: 'numeric' } : { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' });
}
export function sectionList(sections) { return sections.map(s => s.id); }

// ------------------------------------------------------------------------------------------------ sections table
export const SECTIONS = [];
export function registerSection(sec, { before = null } = {}) {
  if (!sec || !sec.id || typeof sec.render !== 'function') throw new Error('section: id et render obligatoires');
  const old = SECTIONS.findIndex(s => s.id === sec.id);
  if (old >= 0) SECTIONS.splice(old, 1);
  const at = before ? SECTIONS.findIndex(s => s.id === before) : -1;
  if (at >= 0) SECTIONS.splice(at, 0, sec); else SECTIONS.push(sec);
  return sec;
}

// ------------------------------------------------------------------------------------------------ DOM helpers
export function el(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') e.className = v;
    else if (k === 'text') e.textContent = v;
    else if (k.startsWith('on') && typeof v === 'function') e.addEventListener(k.slice(2), v);
    else if (k === 'value') e.value = v;
    else if (k === 'checked' || k === 'disabled' || k === 'hidden' || k === 'selected') e[k] = !!v;
    else e.setAttribute(k, v === true ? '' : String(v));
  }
  for (const k of kids.flat(Infinity)) if (k != null && k !== false) e.append(k instanceof Node ? k : document.createTextNode(String(k)));
  return e;
}
// append / replace the children, skipping null and false (a condition that gave nothing)
const kept = kids => kids.flat(Infinity).filter(k => k != null && k !== false).map(k => (k instanceof Node ? k : document.createTextNode(String(k))));
export function add(node, ...kids) { node.append(...kept(kids)); return node; }
export function fill(node, ...kids) { node.replaceChildren(...kept(kids)); return node; }
let uid = 0;
const nextId = p => `${p}-${++uid}`;
// A labelled field: label, the control, a hint, and the message element its errors go to (aria-describedby).
export function field(label, control, { path = null, hint = null, wide = false, unit = null } = {}) {
  const id = control.id || nextId('f');
  control.id = id;
  const msg = el('p', { class: 'set-err', id: id + '-err', 'aria-live': 'polite', hidden: true });
  const hintEl = hint ? el('p', { class: 'set-hint', id: id + '-hint', text: hint }) : null;
  control.setAttribute('aria-describedby', [hintEl && hintEl.id, msg.id].filter(Boolean).join(' '));
  const box = el('div', { class: 'set-field' + (wide ? ' wide' : ''), 'data-path': path },
    el('label', { for: id, text: label }), unit ? el('div', { class: 'set-unit' }, control, el('span', { text: unit })) : control, hintEl, msg);
  return box;
}
export const input = (attrs = {}) => el('input', { type: 'text', autocomplete: 'off', ...attrs });
export const numInput = (value, attrs = {}) => el('input', { type: 'text', inputmode: 'decimal', autocomplete: 'off', value: value == null ? '' : String(value).replace('.', ','), ...attrs });
export function select(options, value, attrs = {}) {
  const s = el('select', attrs);
  for (const [v, t] of options) add(s, el('option', { value: v, text: t, selected: v === (value ?? '') }));
  s.value = value ?? '';
  return s;
}
export function check(label, checked, attrs = {}) {
  const c = el('input', { type: 'checkbox', checked, ...attrs });
  return { box: el('label', { class: 'set-check' }, c, el('span', { text: label })), input: c };
}
// Errors next to their fields: [{path, message}] (null: clear). The ones without a field go to the section's box.
export function showErrors(root, errors, general) {
  for (const m of root.querySelectorAll('.set-err')) { m.textContent = ''; m.hidden = true; }
  for (const f of root.querySelectorAll('[aria-invalid]')) f.removeAttribute('aria-invalid');
  const boxes = [...root.querySelectorAll('[data-path]')];
  const left = [];
  let first = null;
  for (const e of errors || []) {
    const p = matchPath(boxes.map(b => b.getAttribute('data-path')), e.path || '');
    const box = p == null ? null : boxes.find(b => b.getAttribute('data-path') === p);
    const msg = box && box.querySelector(':scope > .set-err');
    if (!msg) { left.push(e); continue; }
    msg.textContent = msg.textContent ? msg.textContent + ' ' + plainMessage(e.message) : plainMessage(e.message);
    msg.hidden = false;
    const ctl = box.querySelector('input, select, textarea');
    if (ctl) ctl.setAttribute('aria-invalid', 'true');
    first ||= ctl;
  }
  if (general) {
    general.textContent = left.map(e => plainMessage(e.message)).join(' ');
    general.hidden = !left.length;
    general.className = 'set-status bad';
  }
  if (first && typeof first.focus === 'function') first.focus({ preventScroll: false });
  return left;
}
function say(node, text, kind = 'good') { node.textContent = text || ''; node.hidden = !text; node.className = 'set-status ' + kind; }

// ------------------------------------------------------------------------------------------------ server
export function makeApi(fetchImpl) {
  const f = fetchImpl || ((...a) => fetch(...a));
  return async function api(method, path, { body, rev } = {}) {
    const headers = { Accept: 'application/json' };
    if (body !== undefined) headers['Content-Type'] = 'application/json';
    if (rev != null) headers['If-Match'] = `"${rev}"`;
    try {
      const r = await f(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body), credentials: 'same-origin', cache: 'no-store' });
      let data = null;
      try { data = await r.json(); } catch { data = null; }
      return { status: r.status, ok: r.ok, data };
    } catch { return { status: 0, ok: false, data: null }; }
  };
}

// The shared state of a mounted page (also used by the wizard, setupview.js).
export async function makeCtx({ household = null, me = null, reload = null, api = null } = {}) {
  const ctx = { household, me, reload, api: api || makeApi(), settings: null, revision: null, status: null, error: null, listeners: new Set() };
  ctx.loadSettings = async () => {
    const r = await ctx.api('GET', 'api/household/settings');
    if (!r.ok) { ctx.error = statusMessage(r.status, r.data); return false; }
    ctx.settings = r.data.settings; ctx.revision = r.data.revision; ctx.error = null;
    return true;
  };
  ctx.loadHousehold = async () => {
    const r = await ctx.api('GET', 'api/household');
    if (r.ok) ctx.household = r.data;
    return r.ok;
  };
  ctx.loadStatus = async () => {
    const r = await ctx.api('GET', 'api/household/status');
    ctx.status = r.ok ? r.data : null;
    return r.ok;
  };
  // A write is done: refresh what the other sections show (they redraw if the person did not start editing them).
  ctx.changed = async (what) => {
    await ctx.loadHousehold();
    try { if (typeof ctx.reload === 'function') await ctx.reload(); } catch { /* the page's refresh: never blocks */ }
    for (const fn of ctx.listeners) { try { fn(what); } catch { /* one section never breaks another */ } }
  };
  // Settings write: `mutate(settings)` changes a copy and returns client-side errors ([] to send). On a stale revision
  // the settings are read again and the same change is applied once more on top of them.
  ctx.saveSettings = async (mutate) => {
    for (let attempt = 0; attempt < 2; attempt++) {
      if (ctx.settings == null && !(await ctx.loadSettings())) return { ok: false, message: ctx.error };
      const s = clone(ctx.settings);
      const errs = mutate(s) || [];
      if (errs.length) return { ok: false, errors: errs };
      const r = await ctx.api('PUT', 'api/household/settings', { body: s, rev: ctx.revision });
      if (r.ok) {
        ctx.settings = r.data.settings; ctx.revision = r.data.revision;
        await ctx.changed('settings');
        return { ok: true, jobs: r.data.jobs || [] };
      }
      if (r.status === 409 && attempt === 0) { await ctx.loadSettings(); continue; }
      if (r.status === 422) return { ok: false, errors: (r.data && r.data.errors) || [] };
      return { ok: false, message: statusMessage(r.status, r.data) };
    }
    return { ok: false, message: STATUS_TEXT[409] };
  };
  // Destination write (POST, PUT, DELETE): the body does not depend on the revision, so a stale one is read again.
  // The caller then calls ctx.changed('destinations') (after setting what it wants to say, ctx.destNotice).
  ctx.saveDestination = async (method, id, body) => {
    const path = 'api/household/destinations' + (id ? '/' + encodeURIComponent(id) : '');
    for (let attempt = 0; attempt < 2; attempt++) {
      if (ctx.revision == null) await ctx.loadSettings();
      const r = await ctx.api(method, path, { body, rev: ctx.revision });
      if (r.ok) {
        ctx.revision = r.data.revision;
        await ctx.loadSettings();
        return { ok: true, destination: r.data.destination, jobs: r.data.jobs || [] };
      }
      if (r.status === 409 && r.data && r.data.detail === 'stale' && attempt === 0) { ctx.revision = r.data.revision; continue; }
      if (r.status === 422) return { ok: false, errors: (r.data && r.data.errors) || [] };
      return { ok: false, message: statusMessage(r.status, r.data) };
    }
    return { ok: false, message: STATUS_TEXT[409] };
  };
  ctx.members = () => ((ctx.household && ctx.household.members) || []).filter(m => m.active !== false);
  ctx.destinations = () => (ctx.household && ctx.household.destinations) || [];
  ctx.criteria = () => (ctx.household && ctx.household.criteria) || [];
  ctx.departments = () => (ctx.status && ctx.status.region && ctx.status.region.departments) || [];
  ctx.mapCenter = () => {
    const r = ctx.household && ctx.household.region && ctx.household.region.map;
    return (r && Array.isArray(r.center)) ? r.center : [2.35, 48.86];
  };
  return ctx;
}

export function loadStyle(doc = document) {
  if (doc.getElementById(CSS_ID)) return;
  add(doc.head, el('link', { id: CSS_ID, rel: 'stylesheet', href: new URL('../css/settings.css', import.meta.url).href }));
}

// ------------------------------------------------------------------------------------------------ shared editors
// Each editor: { el, apply(settings) -> errors[] } (apply writes the typed values into a settings copy).
function numberInto(errs, path, text, opts, set) {
  const r = parseNum(text, opts);
  if (r.error) errs.push({ path, message: r.error }); else set(r.value);
}

// `rent: false` (a household that buys): the rent fields are not shown and the stored values are left as they are.
export function budgetEditor(ctx, s, { withPpm = true, rent = true } = {}) {
  const b = s.budget || {};
  const rentIn = numInput(b.rent_max, { name: 'rent_max' }), surf = numInput(b.surface_min, { name: 'surface_min' });
  const rooms = numInput(b.rooms_min, { name: 'rooms_min', inputmode: 'numeric' }), ppm = numInput(b.ppm_min, { name: 'ppm_min' });
  const furn = check('Accepter les logements meublés', !!(s.search || {}).furnished, { name: 'furnished' });
  const shared = check('Accepter la colocation', !!(s.search || {}).shared, { name: 'shared' });
  const node = el('div', { class: 'set-grid' },
    rent ? field('Loyer maximal', rentIn, { path: 'budget.rent_max', unit: '€ / mois', hint: 'Charges comprises. Vide : pas de plafond.' }) : null,
    field('Surface minimale', surf, { path: 'budget.surface_min', unit: 'm²' }),
    field('Pièces au minimum', rooms, { path: 'budget.rooms_min', unit: 'pièces' }),
    withPpm && rent ? field('Loyer au m² minimal', ppm, { path: 'budget.ppm_min', unit: '€ / m²', hint: 'En dessous : sans doute une chambre en colocation ou une erreur de saisie.' }) : null,
    rent ? el('div', { class: 'set-field wide', 'data-path': 'search.furnished' }, furn.box, el('p', { class: 'set-err', hidden: true })) : null,
    rent ? el('div', { class: 'set-field wide', 'data-path': 'search.shared' }, shared.box, el('p', { class: 'set-err', hidden: true })) : null);
  return {
    el: node,
    apply(t) {
      const errs = [];
      if (rent) numberInto(errs, 'budget.rent_max', rentIn.value, { int: true, min: 1 }, v => { t.budget.rent_max = v; });
      numberInto(errs, 'budget.surface_min', surf.value, { min: 0 }, v => { t.budget.surface_min = v; });
      numberInto(errs, 'budget.rooms_min', rooms.value, { int: true, min: 1 }, v => { t.budget.rooms_min = v; });
      if (withPpm && rent) numberInto(errs, 'budget.ppm_min', ppm.value, { min: 0 }, v => { t.budget.ppm_min = v; });
      if (rent) { t.search.furnished = furn.input.checked; t.search.shared = shared.input.checked; }
      return errs;
    },
  };
}

// Offline place search (api/household/places): a text box and the matching communes and stations; `onPick(place)`.
export function placeSearch(ctx, { onPick, kinds = null, label = 'Chercher une commune ou une gare' }) {
  const q = input({ type: 'search', placeholder: 'Nom, code postal…', 'aria-label': label });
  const list = el('ul', { class: 'set-places', role: 'listbox', hidden: true });
  const note = el('p', { class: 'set-hint', text: "Recherche dans les données de la région, sur ce serveur : rien n'est envoyé à un service extérieur." });
  let timer = null, seq = 0;
  const run = async () => {
    const mine = ++seq, text = q.value.trim();
    if (text.length < 2) { fill(list); list.hidden = true; return; }
    const r = await ctx.api('GET', 'api/household/places?q=' + encodeURIComponent(text));
    if (mine !== seq) return;
    const places = ((r.ok && r.data && r.data.places) || []).filter(p => !kinds || kinds.includes(p.kind));
    fill(list, ...(places.length ? places.map(p => el('li', {},
      el('button', { type: 'button', class: 'set-place', onclick: () => { list.hidden = true; q.value = p.label; onPick(p); } },
        el('strong', { text: p.label }), el('span', { class: 'dim', text: (p.kind === 'station' ? 'gare' : 'commune') + (p.detail ? ' · ' + p.detail : '') })))) :
      [el('li', { class: 'dim', text: r.ok ? 'Aucun lieu de ce nom dans les données de la région.' : statusMessage(r.status, r.data) })]));
    list.hidden = false;
  };
  q.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(run, 200); });
  q.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); clearTimeout(timer); run(); } });
  return { el: el('div', { class: 'set-search' }, q, list, note), input: q };
}

// The map, only when asked (« Choisir sur la carte »): MapLibre and its tiles are loaded at that moment only.
let mapLib = null;
function loadMapLib() {
  if (window.maplibregl) return Promise.resolve();
  mapLib ||= new Promise((ok, ko) => {
    add(document.head, el('link', { rel: 'stylesheet', href: MAP_LIB + 'maplibre-gl.min.css' }));
    const sc = el('script', { src: MAP_LIB + 'maplibre-gl.min.js' });
    sc.onload = ok; sc.onerror = () => { mapLib = null; ko(new Error('carte injoignable')); };
    add(document.head, sc);
  });
  return mapLib;
}
const isDark = () => {
  const t = document.documentElement.getAttribute('data-theme');
  return t ? t === 'dark' : !!(window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches);
};
export function pickOnMap(ctx, start) {
  return new Promise(resolve => {
    let map = null, marker = null, chosen = start && start.lat != null ? { lat: start.lat, lon: start.lon } : null;
    const box = el('div', { class: 'set-map' });
    const msg = el('p', { class: 'set-hint', text: 'Chargement de la carte…' });
    const use = el('button', { type: 'button', class: 'btn primary small', text: 'Utiliser ce point', disabled: !chosen });
    const close = (v) => { try { map && map.remove(); } catch { /* already gone */ } dlg.remove(); document.removeEventListener('keydown', esc); resolve(v); };
    const esc = e => { if (e.key === 'Escape') close(null); };
    const dlg = el('div', { class: 'set-dialog', role: 'dialog', 'aria-modal': 'true', 'aria-label': 'Choisir un point sur la carte' },
      el('div', { class: 'set-dialog-box' },
        el('h3', { text: 'Touchez la carte pour placer le point' }), box, msg,
        el('div', { class: 'set-actions' }, el('button', { type: 'button', class: 'btn ghost small', text: 'Annuler', onclick: () => close(null) }),
          el('span', { class: 'set-spacer' }), use)));
    use.addEventListener('click', () => close(chosen));
    document.addEventListener('keydown', esc);
    add(document.body, dlg);
    loadMapLib().then(() => {
      const gl = window.maplibregl;
      const center = chosen ? [chosen.lon, chosen.lat] : ctx.mapCenter();
      map = new gl.Map({ container: box, style: isDark() ? MAP_STYLES.dark : MAP_STYLES.light, center, zoom: chosen ? 13 : 10, attributionControl: { compact: true }, dragRotate: false });
      const place = (lon, lat) => {
        chosen = { lat: Math.round(lat * 1e5) / 1e5, lon: Math.round(lon * 1e5) / 1e5 };
        marker ||= new gl.Marker({ color: getComputedStyle(document.documentElement).getPropertyValue('--brand').trim() || undefined });
        marker.setLngLat([chosen.lon, chosen.lat]).addTo(map);
        use.disabled = false;
        msg.textContent = `Point choisi : ${fmtNum(chosen.lat)} ; ${fmtNum(chosen.lon)}`;
      };
      if (chosen) place(chosen.lon, chosen.lat); else msg.textContent = 'Aucun point choisi.';
      map.on('click', e => place(e.lngLat.lng, e.lngLat.lat));
    }).catch(() => { msg.textContent = 'Carte indisponible : saisissez la latitude et la longitude, ou cherchez une commune ou une gare.'; });
  });
}

// The search zone (§5.3 search.zone): its kind, then the fields of that kind.
export function zoneEditor(ctx, s) {
  const zone = (s.search || {}).zone || null;
  const kind = select(Object.entries(ZONE_TEXT), zone ? zone.kind : '', { name: 'zone_kind' });
  const parts = el('div', { class: 'set-zone' });
  const dests = ctx.destinations();
  const destSel = select([['', dests.length ? 'Choisir…' : "Ajoutez d'abord une destination"], ...dests.map(d => [d.id, d.label])], zone && zone.kind === 'isochrone' ? zone.destination : '', { name: 'zone_destination' });
  const minutes = numInput(zone && zone.kind === 'isochrone' ? zone.minutes : 45, { name: 'zone_minutes', inputmode: 'numeric' });
  const depts = ctx.departments();
  const chosenDepts = new Set(zone && zone.kind === 'departments' ? zone.codes : []);
  const deptBoxes = depts.map(code => check(code, chosenDepts.has(code), { value: code }));
  const deptText = input({ value: depts.length ? '' : [...chosenDepts].join(', '), placeholder: '75, 92, 93', name: 'zone_codes' });
  const insee = el('textarea', { rows: 2, name: 'zone_insee', placeholder: '75056, 92012' });
  insee.value = zone && zone.kind === 'communes' ? zone.insee.join(', ') : '';
  const lat = numInput(zone && zone.kind === 'radius' ? zone.lat : null, { name: 'zone_lat' });
  const lon = numInput(zone && zone.kind === 'radius' ? zone.lon : null, { name: 'zone_lon' });
  const km = numInput(zone && zone.kind === 'radius' ? zone.km : 10, { name: 'zone_km' });
  const addCommune = placeSearch(ctx, { kinds: ['commune'], label: 'Ajouter une commune', onPick: p => { if (p.insee) { const cur = insee.value.split(/[\s,;]+/).filter(Boolean); if (!cur.includes(p.insee)) cur.push(p.insee); insee.value = cur.join(', '); } } });
  const center = placeSearch(ctx, { label: 'Centre du rayon', onPick: p => { lat.value = fmtNum(p.lat); lon.value = fmtNum(p.lon); } });
  const views = {
    '': el('p', { class: 'set-hint', text: "Sans zone, la collecte parcourt toute la région : c'est plus long et plus d'annonces sont écartées ensuite." }),
    isochrone: el('div', { class: 'set-grid' },
      field('Destination', destSel, { path: 'search.zone.destination' }),
      field('Temps de trajet maximal', minutes, { path: 'search.zone.minutes', unit: 'min', hint: 'Entre 5 et 180 minutes.' })),
    departments: el('div', {}, depts.length
      ? el('div', { class: 'set-field wide', 'data-path': 'search.zone.codes' }, el('span', { class: 'set-label', text: 'Départements de la zone' }), el('div', { class: 'set-chips' }, deptBoxes.map(b => b.box)), el('p', { class: 'set-err', hidden: true }))
      : field('Départements (codes séparés par des virgules)', deptText, { path: 'search.zone.codes', wide: true })),
    communes: el('div', {}, field('Codes INSEE des communes', insee, { path: 'search.zone.insee', wide: true, hint: 'Séparés par des virgules. Ajoutez-en avec la recherche ci-dessous.' }), addCommune.el),
    radius: el('div', {}, center.el, el('div', { class: 'set-grid' },
      field('Latitude du centre', lat, { path: 'search.zone.lat' }), field('Longitude du centre', lon, { path: 'search.zone.lon' }),
      field('Rayon', km, { path: 'search.zone.km', unit: 'km' }))),
  };
  const show = () => fill(parts, views[kind.value]);
  kind.addEventListener('change', show);
  show();
  return {
    el: el('div', {}, field('Zone de recherche', kind, { path: 'search.zone', wide: true, hint: 'La changer recalcule la liste des communes de la zone (tâche « Zone de recherche »).' }), parts),
    apply(t) {
      const errs = [], k = kind.value;
      if (k === '') t.search.zone = null;
      else if (k === 'isochrone') {
        if (!destSel.value) errs.push({ path: 'search.zone.destination', message: 'Choisissez une destination.' });
        numberInto(errs, 'search.zone.minutes', minutes.value, { int: true, min: 5, max: 180, required: true }, v => { t.search.zone = { kind: k, destination: destSel.value, minutes: v }; });
      } else if (k === 'departments') {
        const codes = depts.length ? deptBoxes.filter(b => b.input.checked).map(b => b.input.value) : deptText.value.split(/[\s,;]+/).filter(Boolean).map(c => c.toUpperCase());
        if (!codes.length) errs.push({ path: 'search.zone.codes', message: 'Choisissez au moins un département.' });
        t.search.zone = { kind: k, codes };
      } else if (k === 'communes') {
        const list = insee.value.split(/[\s,;]+/).filter(Boolean).map(c => c.toUpperCase());
        if (!list.length) errs.push({ path: 'search.zone.insee', message: 'Indiquez au moins une commune.' });
        const bad = list.find(c => !/^[0-9][0-9AB][0-9]{3}$/.test(c));
        if (bad) errs.push({ path: 'search.zone.insee', message: `« ${bad} » n'est pas un code INSEE (5 caractères, par exemple 92012).` });
        t.search.zone = { kind: k, insee: list };
      } else if (k === 'radius') {
        const z = { kind: k };
        numberInto(errs, 'search.zone.lat', lat.value, { min: -90, max: 90, required: true }, v => { z.lat = v; });
        numberInto(errs, 'search.zone.lon', lon.value, { min: -180, max: 180, required: true }, v => { z.lon = v; });
        numberInto(errs, 'search.zone.km', km.value, { min: 0.1, max: 200, required: true }, v => { z.km = v; });
        t.search.zone = z;
      }
      return errs;
    },
  };
}

// The criteria a household of this kind is offered (§10.3): a criterion with `deals` counts only for those kinds (the
// furnished, rent cap and employer housing criteria are rent only); its label in the household's words (the cost
// criterion of a household that buys is a monthly cost estimate, not the "total cost" of a rent).
export const dealKind = s => (s && s.search && s.search.kind === 'buy' ? 'buy' : 'rent');
export const offered = (c, kind) => !(Array.isArray(c.deals) && c.deals.length && !c.deals.includes(kind));
export const critLabel = (c, kind) => (c.id === 'cost' && kind === 'buy' ? WORDS.buy.cost : c.label);

// Optional criteria, on or off, with their description (and the employer's `eligible` parameter).
export function criteriaEditor(ctx, s) {
  const on = new Set(s.criteria.enabled);
  const params = s.criteria.params || {};
  const rows = [];
  const node = el('div', { class: 'set-crit' });
  // a household that buys: the rent-only criteria (rent cap, employer housing: `deals: ["rent"]`, §10.3) are not offered;
  // their stored state is kept as it is (apply() leaves the ids it does not show untouched)
  const kind = dealKind(s);
  for (const c of ctx.criteria().filter(c => c.kind === 'optional' && offered(c, kind))) {
    const box = check(c.label, on.has(c.id), { value: c.id, name: 'criterion' });
    const extra = [];
    let eligible = null;
    if (c.id === 'employer_reserved') {
      eligible = check('Le foyer y a droit (un membre est salarié d’une entreprise qui cotise)', !!((params.employer_reserved || {}).eligible ?? (c.params || {}).eligible), { name: 'eligible' });
      extra.push(el('div', { class: 'set-sub' }, eligible.box));
    }
    const notes = [];
    if (c.available === false && c.unavailable_reason !== 'rent_only') notes.push('indisponible sur cette installation' + (c.requires && c.requires.length ? ` (service ${c.requires.join(', ')} arrêté)` : ''));
    if (c.pack) notes.push(`pack « ${c.pack} »`);
    rows.push({ c, box, eligible });
    add(node, el('div', { class: 'set-crit-row', 'data-path': `criteria.enabled.${c.id}` }, box.box,
      el('p', { class: 'set-hint', text: CRITERION_TEXT[c.id] || '' }), notes.length ? el('p', { class: 'set-hint dim', text: notes.join(' · ') }) : null, extra));
  }
  if (!rows.length) add(node, el('p', { class: 'dim', text: 'Aucun critère optionnel sur cette installation.' }));
  return {
    el: node,
    apply(t) {
      const keep = t.criteria.enabled.filter(id => !rows.some(r => r.c.id === id));
      t.criteria.enabled = [...keep, ...rows.filter(r => r.box.input.checked).map(r => r.c.id)];
      for (const r of rows) if (r.eligible) t.criteria.params[r.c.id] = { ...(t.criteria.params[r.c.id] || {}), eligible: r.eligible.input.checked };
      return [];
    },
  };
}

// One destination's form (new when `dest` is null). Saved on its own: POST, PUT, DELETE.
export function destinationForm(ctx, dest, { onDone = null, compact = false, notice = null } = {}) {
  const d = dest || { label: '', lat: null, lon: null, address: '', mode: 'transit', members: [], max_minutes: null, role: 'score', transit_stops: null };
  const label = input({ value: d.label, maxlength: 80, name: 'label' });
  const lat = numInput(d.lat, { name: 'lat' }), lon = numInput(d.lon, { name: 'lon' });
  const address = input({ value: d.address || '', maxlength: 300, name: 'address' });
  const mode = select(Object.entries(MODE_TEXT), d.mode, { name: 'mode' });
  const role = select(Object.entries(ROLE_TEXT), d.role, { name: 'role' });
  const maxm = numInput(d.max_minutes, { name: 'max_minutes', inputmode: 'numeric' });
  const who = ctx.members().filter(m => m.scoring !== false).map(m => ({ m, c: check(m.name, (d.members || []).includes(m.id), { value: m.id }) }));
  const status = el('p', { class: 'set-status', hidden: true, 'aria-live': 'polite' });
  if (notice) say(status, notice, 'good');
  const search = placeSearch(ctx, { label: 'Chercher le lieu', onPick: p => { lat.value = fmtNum(p.lat); lon.value = fmtNum(p.lon); if (!address.value) address.value = p.label; if (!label.value) label.value = p.label; geoNote(); } });
  const mapBtn = el('button', { type: 'button', class: 'btn small', text: 'Choisir sur la carte' });
  const warn = el('p', { class: 'set-warn', hidden: true, text: 'Le point ou le mode a changé : à l’enregistrement, les temps de trajet de toutes les annonces vers cette destination seront recalculés (« en cours de recalcul » le temps du calcul).' });
  const orig = { lat: d.lat, lon: d.lon, mode: d.mode };
  const geoNote = () => {
    if (!dest) return;
    const a = parseNum(lat.value).value, b = parseNum(lon.value).value;
    warn.hidden = !(a !== orig.lat || b !== orig.lon || mode.value !== orig.mode);
  };
  for (const x of [lat, lon]) x.addEventListener('input', geoNote);
  mode.addEventListener('change', geoNote);
  mapBtn.addEventListener('click', async () => {
    const p = await pickOnMap(ctx, { lat: parseNum(lat.value).value, lon: parseNum(lon.value).value });
    if (p) { lat.value = fmtNum(p.lat); lon.value = fmtNum(p.lon); geoNote(); }
  });
  const state = dest && dest.state && dest.state !== 'ready'
    ? el('span', { class: 'set-badge ' + (dest.state === 'failed' ? 'bad' : 'warn'), text: dest.state === 'failed' ? 'échec du recalcul' : 'en cours de recalcul' }) : null;
  const form = el('form', { class: 'set-dest' + (compact ? ' compact' : ''), novalidate: true, 'data-dest': dest ? dest.id : 'new' },
    dest ? el('div', { class: 'set-dest-head' }, el('h3', { text: dest.label }), state) : null,
    el('div', { class: 'set-grid' },
      field('Libellé', label, { path: 'label', hint: 'Par exemple « Travail » ou « École ».' }),
      field('Mode de trajet', mode, { path: 'mode' })),
    el('div', { class: 'set-point' },
      el('span', { class: 'set-label', text: 'Point' }), search.el,
      el('div', { class: 'set-grid' }, field('Latitude', lat, { path: 'lat' }), field('Longitude', lon, { path: 'lon' }),
        el('div', { class: 'set-field set-mapbtn' }, mapBtn)),
      field('Adresse (note pour le foyer)', address, { path: 'address', wide: true, hint: "Gardée telle quelle, jamais envoyée à un service de géocodage : c'est la latitude et la longitude qui comptent." }),
      warn),
    el('div', { class: 'set-grid' },
      field('Rôle', role, { path: 'role' }),
      field('Temps maximal', maxm, { path: 'max_minutes', unit: 'min', hint: 'Vide : aucun plafond.' })),
    who.length ? el('div', { class: 'set-field wide', 'data-path': 'members' }, el('span', { class: 'set-label', text: 'Membres concernés' }), el('div', { class: 'set-chips' }, who.map(w => w.c.box)), el('p', { class: 'set-err', hidden: true })) : null,
    el('div', { class: 'set-actions' },
      dest ? el('button', { type: 'button', class: 'btn ghost small set-remove', text: 'Retirer' }) : null,
      el('span', { class: 'set-spacer' }),
      el('button', { type: 'submit', class: 'btn primary small', text: dest ? 'Enregistrer' : 'Ajouter la destination' })),
    status);
  const read = () => {
    const errs = [], body = { label: label.value.trim(), address: address.value.trim() || null, mode: mode.value, role: role.value,
      members: who.filter(w => w.c.input.checked).map(w => w.m.id), transit_stops: d.transit_stops || null };
    if (!body.label) errs.push({ path: 'label', message: 'Donnez un libellé.' });
    numberInto(errs, 'lat', lat.value, { min: -90, max: 90, required: true }, v => { body.lat = v; });
    numberInto(errs, 'lon', lon.value, { min: -180, max: 180, required: true }, v => { body.lon = v; });
    numberInto(errs, 'max_minutes', maxm.value, { int: true, min: 1, max: 300 }, v => { body.max_minutes = v; });
    return { body, errs };
  };
  form.addEventListener('submit', async e => {
    e.preventDefault();
    const { body, errs } = read();
    if (errs.length) { showErrors(form, errs, status); return; }
    const btn = form.querySelector('button[type=submit]');
    btn.disabled = true;
    const r = await ctx.saveDestination(dest ? 'PUT' : 'POST', dest && dest.id, body);
    btn.disabled = false;
    if (!r.ok) { if (r.errors) showErrors(form, r.errors, status); else { showErrors(form, []); say(status, r.message, 'bad'); } return; }
    showErrors(form, []);
    const text = r.jobs.length ? `Enregistré. Recalcul lancé : ${r.jobs.map(j => JOB_TEXT[j.kind] || j.kind).join(', ')}.` : 'Enregistré, sans recalcul.';
    say(status, text, 'good');
    ctx.destNotice = { id: r.destination.id, text };
    if (onDone) await onDone(r);
  });
  const rm = form.querySelector('.set-remove');
  if (rm) {
    let armed = false;
    rm.addEventListener('click', async () => {
      if (!armed) { armed = true; rm.textContent = 'Confirmer le retrait'; rm.classList.add('danger'); return; }
      rm.disabled = true;
      const r = await ctx.saveDestination('DELETE', dest.id);
      rm.disabled = false; armed = false; rm.textContent = 'Retirer'; rm.classList.remove('danger');
      if (!r.ok) { say(status, r.message || 'Retrait refusé.', 'bad'); return; }
      say(status, 'Destination retirée.', 'good');
      ctx.destNotice = { id: null, text: `« ${dest.label} » retirée.` };
      if (onDone) await onDone(r);
    });
  }
  return form;
}

// ------------------------------------------------------------------------------------------------ the sections
registerSection({
  id: 'foyer', title: 'Foyer',
  render(ctx, body) {
    const s = ctx.settings;
    const name = input({ value: s.name, maxlength: 80, name: 'name' });
    const pc = el('textarea', { rows: 3, maxlength: 1000, name: 'prompt_context' });
    pc.value = s.prompt_context || '';
    const members = ctx.members();
    add(body, 
      el('div', { class: 'set-grid' }, field('Nom du foyer', name, { path: 'name' })),
      field("Ce que l'analyse des annonces doit savoir du foyer", pc, { path: 'prompt_context', wide: true, hint: 'Facultatif, 1 000 caractères au plus. Par exemple : « deux adultes, un enfant, télétravail trois jours par semaine ».' }),
      el('div', { class: 'set-members' }, el('span', { class: 'set-label', text: `Membres (${members.length})` }),
        el('ul', {}, members.map(m => el('li', {}, el('span', { class: `set-dot m${(m.color ?? 0) % 8}` }), el('span', { text: m.name }), el('span', { class: 'dim', text: { owner: ' · propriétaire', member: ' · membre', viewer: ' · lecture seule' }[m.role] || '' })))),
        el('p', { class: 'set-hint' }, 'Membres, invitations et jetons de l’extension se gèrent dans ', el('a', { href: ACCOUNT_HREF, text: 'Mon compte' }), '.')));
    body._apply = t => { t.name = name.value.trim(); t.prompt_context = pc.value.trim(); return t.name ? [] : [{ path: 'name', message: 'Donnez un nom au foyer.' }]; };
  },
  save: (ctx, body) => ctx.saveSettings(body._apply),
});

registerSection({
  id: 'recherche', title: 'Recherche',
  intro: 'La zone, le budget et les seuils servent à la collecte, à l’analyse et à l’affichage des annonces.',
  render(ctx, body) {
    const s = ctx.settings, buy = !!(s.search && s.search.kind === 'buy');      // buy: the price is set in « Louer ou acheter »
    const zone = zoneEditor(ctx, s), budget = budgetEditor(ctx, s, { rent: !buy });
    const depts = ctx.departments();
    const excl = new Set(s.search.exclude_departments || []);
    const exclBoxes = depts.map(code => check(code, excl.has(code), { value: code }));
    const exclText = input({ value: depts.length ? '' : [...excl].join(', '), name: 'exclude_departments' });
    const mg = s.margins || {};
    const m = {
      cr: numInput(mg.collect?.rent_max, { name: 'm_collect_rent' }), cs: numInput(mg.collect?.surface_min, { name: 'm_collect_surface' }),
      co: numInput(mg.collect?.rooms_min, { name: 'm_collect_rooms', inputmode: 'numeric' }), cm: numInput(mg.collect?.max_minutes, { name: 'm_collect_minutes' }),
      er: numInput(mg.enrich?.rent_max, { name: 'm_enrich_rent' }), es: numInput(mg.enrich?.surface_min, { name: 'm_enrich_surface' }),
      eo: numInput(mg.enrich?.rooms_min, { name: 'm_enrich_rooms', inputmode: 'numeric' }), est: numInput(mg.estimate_min, { name: 'm_estimate' }),
    };
    const table = el('table', { class: 'set-preview' });
    const apply = t => {
      const errs = [...zone.apply(t), ...budget.apply(t)];
      t.search.exclude_departments = depts.length ? exclBoxes.filter(b => b.input.checked).map(b => b.input.value) : exclText.value.split(/[\s,;]+/).filter(Boolean).map(c => c.toUpperCase());
      const put = (obj, key, inp, path, opts) => numberInto(errs, path, inp.value, opts, v => { if (v == null) delete obj[key]; else obj[key] = v; });
      t.margins.collect ||= {}; t.margins.enrich ||= {};
      if (!buy) put(t.margins.collect, 'rent_max', m.cr, 'margins.collect.rent_max', {});
      put(t.margins.collect, 'surface_min', m.cs, 'margins.collect.surface_min', {});
      put(t.margins.collect, 'rooms_min', m.co, 'margins.collect.rooms_min', { int: true });
      put(t.margins.collect, 'max_minutes', m.cm, 'margins.collect.max_minutes', { min: 0 });
      if (!buy) put(t.margins.enrich, 'rent_max', m.er, 'margins.enrich.rent_max', {});
      put(t.margins.enrich, 'surface_min', m.es, 'margins.enrich.surface_min', {});
      put(t.margins.enrich, 'rooms_min', m.eo, 'margins.enrich.rooms_min', { int: true });
      numberInto(errs, 'margins.estimate_min', m.est.value, { min: 0, required: true }, v => { t.margins.estimate_min = v; });
      return errs;
    };
    const redraw = () => {
      const t = clone(ctx.settings);
      apply(t);
      const p = preview(t);
      fill(table, 
        el('thead', {}, el('tr', {}, el('th', { text: '' }), el('th', { text: 'Collecte' }), el('th', { text: 'Analyse' }), el('th', { text: 'Affichage' }))),
        el('tbody', {}, [['Loyer maximal (€)', 'rent_max'], ['Surface minimale (m²)', 'surface_min'], ['Pièces au minimum', 'rooms_min']].filter(([, k]) => !buy || k !== 'rent_max').map(([lbl, k]) =>
          el('tr', {}, el('th', { text: lbl }), ['collect', 'enrich', 'display'].map(u => el('td', { class: 'num', text: fmtNum(p[u][k]) }))))));
    };
    body.addEventListener('input', redraw);
    body.addEventListener('change', redraw);
    add(body, 
      el('h3', { text: 'Zone' }), zone.el,
      depts.length
        ? el('div', { class: 'set-field wide', 'data-path': 'search.exclude_departments' }, el('span', { class: 'set-label', text: 'Départements à exclure' }), el('div', { class: 'set-chips' }, exclBoxes.map(b => b.box)), el('p', { class: 'set-err', hidden: true }))
        : field('Départements à exclure', exclText, { path: 'search.exclude_departments', wide: true }),
      el('h3', { text: 'Budget et logement' }), budget.el,
      el('details', { class: 'set-details' }, el('summary', { text: 'Seuils par usage (marges)' }),
        el('p', { class: 'set-hint', text: 'Une marge élargit le budget pour un usage : la collecte garde un peu plus large, pour ne pas perdre une annonce à 20 € près. Vide : aucune marge.' }),
        el('div', { class: 'set-grid' },
          buy ? null : field('Collecte : loyer en plus', m.cr, { path: 'margins.collect.rent_max', unit: '€' }),
          field('Collecte : surface en plus', m.cs, { path: 'margins.collect.surface_min', unit: 'm²', hint: 'Négatif : accepte plus petit.' }),
          field('Collecte : pièces en plus', m.co, { path: 'margins.collect.rooms_min' }),
          field('Collecte : minutes en plus', m.cm, { path: 'margins.collect.max_minutes', unit: 'min' }),
          buy ? null : field('Analyse : loyer en plus', m.er, { path: 'margins.enrich.rent_max', unit: '€' }),
          field('Analyse : surface en plus', m.es, { path: 'margins.enrich.surface_min', unit: 'm²' }),
          field('Analyse : pièces en plus', m.eo, { path: 'margins.enrich.rooms_min' }),
          field('Marge des temps estimés', m.est, { path: 'margins.estimate_min', unit: 'min', hint: 'Ajoutée aux temps de trajet estimés (sans calcul exact).' })),
        el('div', { class: 'set-table-wrap' }, table)));
    redraw();
    body._apply = apply;
  },
  save: (ctx, body) => ctx.saveSettings(body._apply),
});

registerSection({
  id: 'destinations', title: 'Destinations',
  intro: 'Les lieux où le foyer se rend : leurs temps de trajet comptent dans la note ou écartent une annonce. Changer le point, le mode ou les arrêts d’une destination relance le calcul de ses temps de trajet pour toutes les annonces ; les valeurs sont « en cours de recalcul » jusqu’à la fin.',
  render(ctx, body) {
    const dests = ctx.destinations();
    const n = ctx.destNotice;
    ctx.destNotice = null;
    const done = () => ctx.changed('destinations');           // the section is drawn again with the new states
    if (n && !dests.some(d => d.id === n.id)) add(body, el('p', { class: 'set-status good', text: n.text }));
    for (const d of dests) add(body, destinationForm(ctx, d, { onDone: done, notice: n && n.id === d.id ? n.text : null }));
    if (!dests.length) add(body, el('p', { class: 'dim', text: 'Aucune destination pour l’instant.' }));
    if (dests.length < MAX_DESTINATIONS) {
      const more = el('details', { class: 'set-details set-add' }, el('summary', { text: 'Ajouter une destination' }),
        destinationForm(ctx, null, { onDone: done }));
      if (!dests.length) more.open = true;
      add(body, more);
    } else add(body, el('p', { class: 'set-hint', text: `Au plus ${MAX_DESTINATIONS} destinations : retirez-en une pour en ajouter une autre.` }));
  },
});

registerSection({
  id: 'criteres', title: 'Critères',
  intro: 'Les critères de base comptent toujours. Ceux-ci s’ajoutent si le foyer le souhaite.',
  render(ctx, body) {
    const ed = criteriaEditor(ctx, ctx.settings);
    const kind = dealKind(ctx.settings), base = ctx.criteria().filter(c => c.kind === 'base' && offered(c, kind));
    add(body, ed.el, base.length ? el('details', { class: 'set-details' }, el('summary', { text: `Critères toujours actifs (${base.length})` }),
      el('p', { class: 'set-hint', text: base.map(c => critLabel(c, kind)).join(' · ') })) : null);
    // custom criteria (docs/ARCHITECTURE.md §8.3): customview.js draws its block here
    const box = el('div', { class: 'set-custom' });
    add(body, box);
    import('./customview.js').then(m => m.mountSettings(box, ctx)).catch(() => {});
    body._apply = ed.apply;
  },
  save: (ctx, body) => ctx.saveSettings(body._apply),
});

registerSection({
  id: 'poids', title: 'Poids par défaut',
  intro: 'Les poids de départ d’un nouveau membre (de 0 à 100) ; chacun règle ensuite les siens. Vide : la valeur proposée par Affût.',
  render(ctx, body) {
    const dw = ctx.settings.default_weights || {};
    const kind = dealKind(ctx.settings), rows = ctx.criteria().filter(c => c.weight_key && c.enabled !== false && offered(c, kind));
    const inputs = rows.map(c => ({ c, i: numInput(dw[c.weight_key], { name: 'w_' + c.weight_key, placeholder: String(c.default_weight ?? 0), inputmode: 'numeric' }) }));
    add(body, el('div', { class: 'set-grid' }, inputs.map(({ c, i }) => field(c.kind === 'destination' ? `Trajet : ${c.label}` : critLabel(c, kind), i, { path: `default_weights.${c.weight_key}` }))));
    body._apply = t => {
      const errs = [];
      t.default_weights ||= {};
      for (const { c, i } of inputs) numberInto(errs, `default_weights.${c.weight_key}`, i.value, { min: 0, max: 100 }, v => { if (v == null) delete t.default_weights[c.weight_key]; else t.default_weights[c.weight_key] = v; });
      return errs;
    };
  },
  save: (ctx, body) => ctx.saveSettings(body._apply),
});

registerSection({
  id: 'sources', title: 'Sources et services',
  intro: 'Fixés par la personne qui installe, dans le fichier affut.toml : affichés ici pour information.',
  render(ctx, body) {
    const st = ctx.status;
    if (!st) { add(body, el('p', { class: 'set-status bad', text: 'État de l’installation illisible.' })); return; }
    const on = new Set(st.sources.enabled);
    add(body, 
      el('ul', { class: 'set-list' }, st.sources.known.map(id => el('li', {}, el('span', { text: SOURCE_TEXT[id] || id }), el('span', { class: 'set-badge ' + (on.has(id) ? 'good' : ''), text: on.has(id) ? 'active' : 'inactive' })))),
      el('p', { class: 'set-hint' }, 'Clé : ', el('code', { text: st.sources.key }), ' (lecture seule).'),
      el('h3', { text: 'Services' }),
      el('ul', { class: 'set-list' }, [['enrich', 'Analyse des annonces par le modèle'], ['routing', 'Temps en voiture et à vélo'], ['journeys', 'Temps en transports en commun']].map(([k, t]) => {
        const sv = st.services[k] || {};
        return el('li', {}, el('span', { text: t + (k === 'enrich' && sv.enabled && sv.model ? ` (${sv.model})` : '') }), el('code', { text: sv.key }),
          el('span', { class: 'set-badge ' + (sv.enabled ? 'good' : ''), text: sv.enabled ? 'en marche' : 'arrêté' }));
      })));
  },
});

registerSection({
  id: 'parcours', title: 'Parcours automatique de l’extension',
  intro: 'L’extension peut parcourir seule les pages de résultats d’un site. Rien ne se fait sans votre déclaration ici pour ce site, puis celle de chaque membre dans son extension.',
  render(ctx, body) {
    const sites = (ctx.status && ctx.status.capture_sites) || [];
    const on = new Set(ctx.settings.capture.autopilot_sites || []);
    const boxes = sites.map(site => ({ site, c: check(AUTOPILOT_TEXT, on.has(site.id), { value: site.id, name: 'autopilot' }) }));
    add(body, sites.length ? el('div', { class: 'set-sites' }, boxes.map(({ site, c }) =>
      el('div', { class: 'set-site', 'data-path': `capture.autopilot_sites.${site.id}` }, el('h4', {}, el('span', { text: site.label }),
        site.enabled === false ? el('span', { class: 'set-badge', text: 'site désactivé' }) : null), c.box, el('p', { class: 'set-err', hidden: true }))))
      : el('p', { class: 'dim', text: 'Aucun site de capture configuré.' }));
    const consents = el('div', { class: 'set-consents' }, el('p', { class: 'dim', text: 'Chargement des déclarations…' }));
    add(body, el('h3', { text: 'Déclarations des membres (dans leur extension)' }), consents);
    ctx.api('GET', 'api/capture/consents').then(r => {
      const cur = (r.ok && r.data && r.data.current) || [];
      if (!r.ok) { fill(consents, el('p', { class: 'set-status bad', text: statusMessage(r.status, r.data) })); return; }
      if (!cur.length) { fill(consents, el('p', { class: 'dim', text: 'Aucune déclaration reçue pour l’instant.' })); return; }
      const label = id => (sites.find(s => s.id === id) || {}).label || id;
      fill(consents, el('ul', { class: 'set-list' }, cur.map(c => el('li', {},
        el('span', { text: `${c.member_name || c.login || c.member_id} · ${label(c.site)}` }),
        el('span', { class: 'set-badge ' + (c.on ? 'good' : ''), text: c.on ? 'déclaré' : 'retiré' }),
        el('span', { class: 'dim', text: fmtDate(c.at) })))));
    });
    body._apply = t => { t.capture.autopilot_sites = boxes.filter(b => b.c.input.checked).map(b => b.site.id); return []; };
  },
  save: (ctx, body) => ctx.saveSettings(body._apply),
});

registerSection({
  id: 'etat', title: 'État',
  render(ctx, body) {
    const st = ctx.status;
    const jobsBox = el('div', {}, el('p', { class: 'dim', text: 'Chargement des tâches…' }));
    const refresh = el('button', { type: 'button', class: 'btn small', text: 'Actualiser' });
    refresh.addEventListener('click', async () => { refresh.disabled = true; await ctx.loadStatus(); fill(body); this.render(ctx, body); });
    add(body, el('div', { class: 'set-actions' }, el('h3', { text: 'Tâches de calcul' }), el('span', { class: 'set-spacer' }), refresh), jobsBox);
    ctx.api('GET', 'api/household/jobs').then(r => {
      if (!r.ok) { fill(jobsBox, el('p', { class: 'set-status bad', text: statusMessage(r.status, r.data) })); return; }
      const open = r.data.jobs.filter(j => j.state !== 'done');
      const done = r.data.jobs.filter(j => j.state === 'done').slice(0, 5);
      const row = j => el('li', {}, el('span', { text: JOB_TEXT[j.kind] || j.kind }),
        j.payload && j.payload.destination_id ? el('span', { class: 'dim', text: ((ctx.destinations().find(d => d.id === j.payload.destination_id) || {}).label) || j.payload.destination_id }) : null,
        el('span', { class: 'set-badge ' + ({ failed: 'bad', pending: 'warn', running: 'warn', done: 'good' }[j.state] || ''), text: JOB_STATE[j.state] || j.state }),
        el('span', { class: 'dim', text: fmtDate(j.finished_at || j.started_at || j.requested_at) }),
        j.error ? el('p', { class: 'set-hint bad', text: j.error }) : null);
      fill(jobsBox, 
        open.length ? el('ul', { class: 'set-list', 'data-jobs': 'open' }, open.map(row)) : el('p', { class: 'dim', text: 'Aucune tâche en attente ni en échec.' }),
        done.length ? el('details', { class: 'set-details' }, el('summary', { text: 'Dernières tâches terminées' }), el('ul', { class: 'set-list' }, done.map(row))) : null,
        el('p', { class: 'set-hint', text: 'Les tâches tournent sur le serveur toutes les cinq minutes (python -m appart jobs).' }));
    });
    if (!st) return;
    const reg = st.region || {}, tt = reg.timetable || {};
    const items = [];
    if (reg.error) items.push(['Données de la région', reg.error]);
    else {
      items.push(['Région', `${reg.label || reg.id || '—'}${reg.packs && reg.packs.length ? ' · packs ' + reg.packs.join(', ') : ''}`]);
      items.push(['Horaires des transports valables', tt.validity && tt.validity.from ? `du ${fmtDate(tt.validity.from)} au ${fmtDate(tt.validity.to)}${Number.isInteger(tt.days_left) && tt.days_left >= 0 ? ` (encore ${tt.days_left} jour${tt.days_left > 1 ? 's' : ''})` : ''}` : 'horaires absents']);
      items.push(['Tableau des horaires construit', tt.built_at ? fmtDate(tt.built_at) : 'pas encore']);
      for (const [f, at] of Object.entries(reg.files || {})) items.push([`Fichier ${f}`, at ? fmtDate(at) : 'absent']);
    }
    const en = st.services.enrich || {};
    items.push(['Analyse par le modèle', en.enabled ? `en marche${en.model ? ' (' + en.model + ')' : ''}` : 'arrêtée']);
    if (st.legacy_basic && st.legacy_basic.enabled) items.push(['Ancien accès par mot de passe', st.legacy_basic.last_used ? `dernier usage le ${fmtDate(st.legacy_basic.last_used)}` : 'jamais utilisé']);
    // the server's advice on the timetable (expired, or about to): its own sentence, with the command to run; an older
    // server without it: the page's own sentence once the calendar has ended
    const stale = tt.validity && tt.validity.to && new Date(tt.validity.to + 'T23:59:59Z') < new Date();
    const advice = typeof tt.advice === 'string' && tt.advice.trim() ? tt.advice.trim()
      : stale ? 'Les horaires des transports ont expiré : reconstruisez les données de la région sur le serveur.' : null;
    add(body, el('h3', { text: 'Fraîcheur des données' }), el('dl', { class: 'set-dl' }, items.map(([k, v]) => [el('dt', { text: k }), el('dd', { text: v })])),
      advice ? el('p', { class: 'set-warn', 'data-advice': 'timetable', text: advice }) : null);
  },
});

// ------------------------------------------------------------------------------------------------ mount
function sectionCard(ctx, sec) {
  const body = el('div', { class: 'set-body' });
  const status = el('p', { class: 'set-status', hidden: true, 'aria-live': 'polite' });
  const btn = sec.save ? el('button', { type: 'submit', class: 'btn primary', text: 'Enregistrer' }) : null;
  // a section that saves is one form; the destinations section holds one form per destination instead
  const inner = sec.save ? el('form', { class: 'set-form', novalidate: true }, body, el('div', { class: 'set-actions' }, status, el('span', { class: 'set-spacer' }), btn)) : body;
  const card = el('section', { class: 'set-card', id: 'set-' + sec.id, 'data-section': sec.id, 'aria-labelledby': 'set-h-' + sec.id },
    el('h2', { id: 'set-h-' + sec.id, text: sec.title }), sec.intro ? el('p', { class: 'set-intro', text: sec.intro }) : null, inner);
  let dirty = false;
  const mark = v => { dirty = v; card.classList.toggle('dirty', v && !!sec.save); };
  const draw = () => {
    fill(body);
    try { sec.render(ctx, body); } catch (e) { fill(body, el('p', { class: 'set-status bad', text: 'Section illisible : ' + (e && e.message ? e.message : e) })); }
    mark(false);
  };
  const touched = e => { if (!e.target.closest('.set-search')) mark(true); };
  body.addEventListener('input', touched);
  body.addEventListener('change', touched);
  if (sec.save) {
    inner.addEventListener('submit', async e => {
      e.preventDefault();
      btn.disabled = true; say(status, 'Enregistrement…', 'dim');
      let r;
      try { r = await sec.save(ctx, body); } catch (err) { r = { ok: false, message: String((err && err.message) || err) }; }
      btn.disabled = false;
      if (r && r.ok) {
        showErrors(inner, []);
        const jobs = r.jobs || [];
        say(status, jobs.length ? `Enregistré. Recalcul lancé : ${jobs.map(j => JOB_TEXT[j.kind] || j.kind).join(', ')}.` : 'Enregistré.', 'good');
        mark(false);
      } else if (r && r.errors) { showErrors(inner, r.errors, status); if (!status.textContent) say(status, 'Corrigez les champs signalés.', 'bad'); }
      else { showErrors(inner, []); say(status, (r && r.message) || 'Enregistrement refusé.', 'bad'); }
    });
  }
  // another section saved: this one is drawn again unless the person started editing it (the destinations
  // section always, after its own writes)
  ctx.listeners.add(what => { if (!dirty || (what === 'destinations' && sec.id === 'destinations')) draw(); });
  draw();
  return card;
}

export async function mount(root, { household = null, me = null, reload = null } = {}) {
  loadStyle();
  fill(root, el('div', { class: 'set-page' }, el('p', { class: 'dim', text: 'Chargement des réglages…' })));
  const ctx = await makeCtx({ household, me, reload });
  await import('./dealview.js').catch(() => {});        // rent or buy: section « Louer ou acheter », registered before « État »
  await import('./assistantview.js').catch(() => {});   // section « Assistant » (owner only), registered before « État »
  const [ok] = await Promise.all([ctx.loadSettings(), household ? Promise.resolve(true) : ctx.loadHousehold(), ctx.loadStatus()]);
  if (!ok) { fill(root, el('div', { class: 'set-page' }, el('p', { class: 'set-status bad', text: ctx.error }))); return ctx; }
  if (!ctx.household) await ctx.loadHousehold();
  const nav = el('nav', { class: 'set-nav', 'aria-label': 'Sections des réglages' }, SECTIONS.map(s => el('a', { href: '#set-' + s.id, text: s.title, onclick: e => { e.preventDefault(); const t = root.querySelector('#set-' + s.id); if (t) t.scrollIntoView({ behavior: 'smooth', block: 'start' }); } })));
  const page = el('div', { class: 'set-page' },
    el('header', { class: 'set-header' }, el('h1', { text: 'Réglages' }), el('p', { class: 'dim', text: `${ctx.settings.name} · réservé aux propriétaires du foyer` })),
    nav, SECTIONS.map(s => sectionCard(ctx, s)));
  fill(root, page);
  ctx.root = page;
  return ctx;
}
