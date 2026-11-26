// Filters sheet (side sheet on a desktop, bottom sheet on a phone), the chips of the active filters above the list
// and the "Trier par" control. The rules live in filters.js; the state is S.view (personal, kept in this browser).
import { h, fmt0, sourceName } from './util.js';
import { S, STATUS_LABELS, saveView, filtered, viewCtx, peer, profileName, otherFormula, newsCount, scorers, memberClass, initial } from './store.js';
import { destsOf } from './scoring.js';
import { RANGES, FLAGS, CUSTOM, customGroup, setCustom, flagLabel, GROUPS, sortChoices, SWITCHES, DPE_CLASSES, activeFilters, removeFilter, clearFilters, setBound, lastFilter, sortDef, dirWords, sortNote, unknownCount, syncOrder, touch, named,
  SEEN_PRESETS, setSeen, toggleNews, seenLabel, dayKey, dayTime, sortLabel, statusByChoices, SINCE_PRESETS, cleanSince, sinceLabel } from './filters.js';
import { openSheet, closeSheet, swipeToClose } from './ui.js';
import { menuSelect } from './menu.js';

const $ = id => document.getElementById(id);
// other: the name of the member compared with, for the labels that carry it ("Score de Chloé"); it follows the choice
// now, baseline: what the detection-date chip is worded with ("depuis le 16/11", "ma dernière visite (17/11 à 21:40)")
const names = { source: sourceName, status: s => STATUS_LABELS[s] || s, get other() { const o = peer(); return o && S.profile ? profileName(o) : null; },
  get drive() { return primaryLabel('drive'); }, get transit() { return primaryLabel('transit'); },
  get now() { return S.now; }, get baseline() { return S.baseline; }, get settings() { return S.settings; },
  profile: id => profileName(id), get logOff() { return S.statusLogOff; } };
// The label of the household's main destination of a mode (filters.js named: {voiture}, {transports}).
function primaryLabel(mode) { const d = destsOf(S.settings).find(x => x.mode === mode && x.primary && x.role !== 'info'); return d && d.label ? d.label : null; }
const OTHER_KEYS = ['scoreOther', 'scoreGap'];           // only meaningful when there is another member to compare with
const CONTACT_KEYS = ['rating'];                         // the shared contact rating: absent while the server does not know it (S.contactOff)
const LOG_KEYS = ['statusAt'];                           // date of passage to the status: absent while the server keeps no history (S.statusLogOff)
const keyLabel = key => sortLabel(key, S.view, STATUS_LABELS);
const ls = { get: k => { try { return localStorage.getItem(k); } catch { return null; } }, set: (k, v) => { try { localStorage.setItem(k, v); } catch { /* ignore */ } } };
const syncs = [];                    // every control registers how to show the state again
let cityBox = null, sourceBox = null, cityQuery = '';
const changed = () => { saveView(); };          // saveView emits 'view': the app redraws, syncFilters() runs

export const active = () => activeFilters(S.view, names);
export const lastActive = () => lastFilter(S.view, names);
export function removeOne(id) { if (id === 'place') S.filters.place = null; else removeFilter(S.view, id); changed(); }
export function resetFilters() { S.filters.place = null; clearFilters(S.view); changed(); }
// The flats a filter is counted on: everything still online (the removed ones only when they are shown).
const pool = () => S.groups.filter(g => S.view.showRemoved || g.status !== 'removed');
const plural = n => `${fmt0(n)} appartement${n > 1 ? 's' : ''}`;

// ---- "Trier par": one select (score, each criterion of the formula, raw values) and a direction toggle
const sortCtls = [];
export function sortControl(selId, dirId) {
  const SORTS = sortChoices(), groups = [...new Set(SORTS.map(s => s.group))].map(gr => ({ label: gr, options: SORTS.filter(s => s.group === gr).map(s => (
    { value: s.key, label: s.key.startsWith('c:') ? `Note : ${s.label}` : named(s.label, names), search: s.label, raw: s.label })) }));
  const menu = menuSelect({ id: selId, label: 'Trier par', name: 'Trier par', groups, value: S.view.sort.key, cls: 'msel-sort',
    onChange: key => { S.view.sort = { key, dir: sortDef(key).dir }; changed(); } });
  const dir = h('button', { class: 'sort-dir', type: 'button', id: dirId }, h('i', { 'aria-hidden': 'true' }));
  dir.addEventListener('click', () => { S.view.sort = { key: S.view.sort.key, dir: S.view.sort.dir === 'asc' ? 'desc' : 'asc' }; changed(); });
  const sync = () => {
    const { key, dir: d } = S.view.sort, words = dirWords(key, d);
    // the entries that name the other profile follow the active profile; hidden while there is no second formula
    for (const o of groups.flatMap(g => g.options).filter(x => OTHER_KEYS.includes(x.value))) {
      o.label = named(o.raw, names);
      const el = menu.el.querySelector(`.msel-opt[data-value="${o.value}"]`); if (el) { el.hidden = !otherFormula(); el.querySelector('span').textContent = o.label; }
      if (key === o.value) { menu.button.querySelector('.msel-value').textContent = o.label; menu.button.setAttribute('aria-label', `Trier par : ${o.label}`); }
    }
    for (const k of CONTACT_KEYS) { const el = menu.el.querySelector(`.msel-opt[data-value="${k}"]`); if (el) el.hidden = S.contactOff; }
    // "Date de passage au statut", or "Date de passage en « À contacter »" while the filter keeps that one status
    for (const k of LOG_KEYS) {
      const o = groups.flatMap(g => g.options).find(x => x.value === k), el = menu.el.querySelector(`.msel-opt[data-value="${k}"]`);
      if (o) o.label = keyLabel(k);
      if (el) { el.hidden = S.statusLogOff; el.querySelector('span').textContent = keyLabel(k); }
    }
    menu.set(key);
    if (LOG_KEYS.includes(key)) { menu.button.querySelector('.msel-value').textContent = keyLabel(key); menu.button.setAttribute('aria-label', `Trier par : ${keyLabel(key)}`); }
    dir.dataset.dir = d;
    dir.title = `Ordre : ${words}. Cliquer pour inverser.`;
    dir.setAttribute('aria-label', `Ordre : ${words}. Inverser l'ordre.`);
  };
  sortCtls.push(sync); sync();
  return h('div', { class: 'sortctl' }, menu.el, dir);
}
// "243 annonces, les meilleures d'abord" / "..., triées par coût total"
export function sortWords() {
  const { key, dir } = S.view.sort, def = sortDef(key);
  if (key === 'score') return dir === 'desc' ? "les meilleures d'abord" : 'les moins bonnes d\'abord';
  const full = named(keyLabel(key), names), label = key === 'dpe' ? 'DPE' : full[0].toLowerCase() + full.slice(1);
  return `triées par ${key.startsWith('c:') ? `la note « ${def.label} »` : label}`;
}

// The value the current sort reads on a flat, for its card (null while sorting by the global score).
export const sortNoteOf = g => sortNote(S.view.sort.key, g, viewCtx(), names);

// ---- controls
const numOf = input => { const v = parseFloat(String(input.value).replace(',', '.')); return Number.isFinite(v) ? v : null; };
function unknownToggle(id, isOn, get, set, what) {
  const cb = h('input', { type: 'checkbox', id: `fu-${id}` }), txt = h('span');
  const row = h('label', { class: 'f-unk', hidden: true }, cb, txt);
  cb.addEventListener('change', () => { set(cb.checked); changed(); });
  syncs.push(() => {
    // shown once the filter is set, and only while it has something to say (some flats have no value, or they are excluded)
    const n = isOn() ? unknownCount(pool(), id, viewCtx()) : 0;
    row.hidden = !isOn() || (!n && get());
    if (row.hidden) return;
    cb.checked = get();
    txt.textContent = `Inclure les inconnus (${n ? `${fmt0(n)} ${what || `annonce${n > 1 ? 's' : ''}`}` : 'aucun pour le moment'})`;
  });
  return row;
}
// One slider per end (two thumbs on one track when both ends can be set) and a number field per end.
// A slider at its far end means "no limit". Sliders are native: arrows, Page Up / Down, Home / End all work.
function rangeControl(r) {
  const dual = r.bounds.length > 1, parts = {};
  const none = b => (b === 'max' ? r.hi : r.lo);
  const entry = () => S.view.ranges[r.id] || {};
  const write = (b, v) => {
    if (v != null) {
      v = Math.min(r.hi, Math.max(r.lo, v));
      const o = entry()[b === 'max' ? 'min' : 'max'];
      if (o != null) v = b === 'max' ? Math.max(v, o) : Math.min(v, o);
    }
    setBound(S.view, r.id, b, v == null || v === none(b) ? null : v); changed();
  };
  for (const b of r.bounds) {
    const word = b === 'max' ? 'maximum' : 'minimum';
    const slider = h('input', { type: 'range', id: `fr-${r.id}-${b}`, min: r.lo, max: r.hi, step: r.step, 'aria-label': `${named(r.label, names)}, ${word}${r.unit ? ` en ${r.unit}` : ''}` });
    const field = h('input', { type: 'number', id: `fn-${r.id}-${b}`, min: r.lo, max: r.hi, step: r.step, inputmode: 'decimal', placeholder: b === 'max' ? 'max' : 'min', 'aria-label': `${named(r.label, names)}, ${word}${r.unit ? ` en ${r.unit}` : ''}` });
    slider.addEventListener('input', () => write(b, +slider.value));
    field.addEventListener('change', () => write(b, numOf(field)));
    field.addEventListener('keydown', e => { if (e.key === 'Enter') field.blur(); });
    parts[b] = { slider, field };
  }
  const track = h('div', { class: 'f-track' + (dual ? ' dual' : ` one ${r.bounds[0]}`) }, r.bounds.map(b => parts[b].slider));
  const fields = h('div', { class: 'f-nums' }, r.bounds.map((b, i) => [dual && i ? h('span', { class: 'f-to', text: 'à' }) : null, !dual ? h('span', { class: 'f-to', text: b === 'max' ? 'jusqu\'à' : 'à partir de' }) : null, parts[b].field]), r.unit ? h('span', { class: 'f-unit', text: r.unit }) : null);
  const el = h('div', { class: 'f-range', id: `f-${r.id}`, role: 'group', 'aria-label': named(r.label, names) },
    h('div', { class: 'f-top' }, h('div', { class: 'f-name' }, h('span', { class: 'f-label', text: named(r.label, names) }), r.hint ? h('small', { text: r.hint }) : null), fields), track,
    r.known || r.strict ? null : unknownToggle(r.id, () => !!S.view.ranges[r.id], () => entry().unk !== false, v => { if (S.view.ranges[r.id]) S.view.ranges[r.id].unk = v; }));
  if (OTHER_KEYS.includes(r.id)) syncs.push(() => {
    const label = named(r.label, names);
    el.hidden = !otherFormula(); el.setAttribute('aria-label', label); el.querySelector('.f-label').textContent = label;
    for (const b of r.bounds) for (const i of [parts[b].slider, parts[b].field]) i.setAttribute('aria-label', `${label}, ${b === 'max' ? 'maximum' : 'minimum'}${r.unit ? ` en ${r.unit}` : ''}`);
  });
  syncs.push(() => {
    const e = entry(), frac = v => (v - r.lo) / (r.hi - r.lo);
    for (const b of r.bounds) {
      const { slider, field } = parts[b], v = e[b];
      slider.value = v == null ? none(b) : v;
      slider.setAttribute('aria-valuetext', v == null ? 'sans limite' : `${fmt0(v)}${r.unit ? ' ' + r.unit : ''}`);
      if (document.activeElement !== field) field.value = v == null ? '' : v;
    }
    // the coloured part runs between the two thumb centres, and to the very end of the track on a side without limit
    const at = f => `calc(13px + (100% - 26px) * ${f.toFixed(4)})`;
    track.style.setProperty('--a', e.min == null ? '0%' : at(frac(e.min)));
    track.style.setProperty('--b', e.max == null ? '100%' : at(frac(e.max)));
    el.classList.toggle('on', e.min != null || e.max != null);
  });
  return el;
}
// "Tous · 2+ · 3+ · 4+": minimum number of rooms / bedrooms
function choiceControl(r) {
  const btns = [null, ...r.choices].map(v => h('button', { type: 'button', id: `fc-${r.id}-${v ?? 'all'}`, text: v == null ? 'Tous' : v === r.hi && r.say ? `${v}` : `${v}+`, 'aria-label': v == null ? `${r.label} : peu importe` : r.say ? r.say(v) : `${v} ${r.short} ou plus`,
    onclick: () => { setBound(S.view, r.id, 'min', v); changed(); } }));
  const el = h('div', { class: 'f-range f-choice', id: `f-${r.id}`, role: 'group', 'aria-label': `${r.label}, minimum` },
    h('div', { class: 'f-top' }, h('div', { class: 'f-name' }, h('span', { text: r.label }), r.hint ? h('small', { text: r.hint }) : null), h('div', { class: 'seg' }, btns)),
    r.strict ? null : unknownToggle(r.id, () => !!S.view.ranges[r.id], () => (S.view.ranges[r.id] || {}).unk !== false, v => { if (S.view.ranges[r.id]) S.view.ranges[r.id].unk = v; }));
  if (CONTACT_KEYS.includes(r.id)) syncs.push(() => { el.hidden = S.contactOff; });
  syncs.push(() => { const cur = (S.view.ranges[r.id] || {}).min ?? null; btns.forEach((b, i) => b.setAttribute('aria-pressed', ([null, ...r.choices][i] === cur) ? 'true' : 'false')); });
  return el;
}
// DPE: the worst class accepted. Touching a letter keeps it and every better one; touching it again clears.
function dpeControl() {
  const say = h('small');
  const btns = DPE_CLASSES.map(c => h('button', { type: 'button', class: `dpe-${c}`, id: `fd-${c}`, text: c, 'aria-label': `DPE ${c}${c === 'A' ? '' : ' ou mieux'}`,
    onclick: () => { S.view.dpe = S.view.dpe && S.view.dpe.worst === c ? null : { worst: c, unk: S.view.dpe ? S.view.dpe.unk : true }; touch(S.view, 'dpe'); changed(); } }));
  const el = h('div', { class: 'f-range f-dpe', id: 'f-dpe', role: 'group', 'aria-label': 'DPE, pire classe acceptée' },
    h('div', { class: 'f-top' }, h('div', { class: 'f-name' }, h('span', { text: 'DPE' }), say)), h('div', { class: 'dpe-row' }, btns),
    unknownToggle('dpe', () => !!S.view.dpe, () => S.view.dpe.unk !== false, v => { S.view.dpe.unk = v; }, 'sans DPE'));
  syncs.push(() => {
    const i = S.view.dpe ? DPE_CLASSES.indexOf(S.view.dpe.worst) : -1;
    btns.forEach((b, k) => { b.classList.toggle('in', k <= i); b.setAttribute('aria-pressed', k === i ? 'true' : 'false'); });
    say.textContent = i < 0 ? 'pire classe acceptée' : i === 0 ? 'A seulement' : `de A à ${DPE_CLASSES[i]}`;
  });
  return el;
}
// label: a text, or a function of nothing that gives it (a chip worded with the formula in force: read again at each sync)
const chip = (id, label, get, set) => {
  const cb = h('input', { type: 'checkbox', id }), word = () => (typeof label === 'function' ? label() : label), span = h('span', { text: word() });
  cb.addEventListener('change', () => { set(cb.checked); changed(); });
  syncs.push(() => { cb.checked = get(); if (typeof label === 'function') span.textContent = word(); });
  return h('label', { class: 'chip' }, cb, span);
};
const toggleIn = (key, id) => (on_ => { S.view[key] = on_ ? [...new Set([...S.view[key], id])] : S.view[key].filter(x => x !== id); });
function flagChips(group) {
  const fl = FLAGS.filter(f => f.group === group);
  const row = h('div', { class: 'f-chips' }, fl.map(f => chip(`ff-${f.id}`, typeof f.label === 'function' ? () => flagLabel(f, S.settings) : f.label, () => S.view.flags.includes(f.id), toggleIn('flags', f.id))));
  if (fl.every(f => f.exact)) return row;
  // one switch for the chips whose answer can be missing from a listing
  const cb = h('input', { type: 'checkbox', id: 'fu-flags' });
  const unk = h('label', { class: 'f-unk', hidden: true }, cb, h('span', { text: "Inclure les annonces qui ne le précisent pas" }));
  cb.addEventListener('change', () => { S.view.flagsUnk = cb.checked; changed(); });
  syncs.push(() => { unk.hidden = !fl.some(f => !f.exact && S.view.flags.includes(f.id)); cb.checked = S.view.flagsUnk !== false; });
  return [row, unk];
}
// A day filter: quick choices (touching the chosen one again removes it), or a range of days "du ... au ...", either
// end optional. Native date fields: they follow the theme through `color-scheme` (app.css). Used for the detection
// date (group "Nouveautés", ids fseen-*) and for the date of passage to the status (group "Score & suivi", fsince-*).
//   idp: id prefix; presets: [[id, label]]; get / put: the view's value; label: its words; word: what the fields say
//   ("Détectées"); unknown: how many flats the filter leaves out for want of a date, or null; extra(id, cb, txt): more
//   syncing of a preset
function dateControl({ idp, presets: list, get, put, label, word, group, unknown = null, extra = null }) {
  const cur = () => get() || {};
  const set = v => { put(v); changed(); };
  const presets = list.map(([id, text]) => {
    const cb = h('input', { type: 'checkbox', id: `${idp}-${id}` }), txt = h('span', { text });
    cb.addEventListener('change', () => set(cb.checked ? { preset: id } : null));
    syncs.push(() => { cb.checked = cur().preset === id; if (extra) extra(id, cb, txt, text); });
    return h('label', { class: 'chip' }, cb, txt);
  });
  const field = (b, w) => {
    const i = h('input', { type: 'date', id: `${idp}-${b}`, 'aria-label': `${word} ${w}` });
    i.addEventListener('change', () => { const c = cur().preset ? {} : cur(); set({ from: c.from, to: c.to, [b]: i.value || null }); });
    return i;
  };
  const from = field('from', 'à partir du'), to = field('to', "jusqu'au"), say = h('span', { id: `${idp}-say` });
  const state = h('div', { class: 'f-seen-state', id: `${idp}-state`, hidden: true }, say, h('button', { type: 'button', class: 'btn small', id: `${idp}-clear`, text: 'Retirer', onclick: () => set(null) }));
  syncs.push(() => {
    const c = cur(), today = dayKey(new Date());
    for (const [i, v] of [[from, c.from], [to, c.to]]) { if (document.activeElement !== i) i.value = (!c.preset && v) || ''; i.max = today; i.classList.toggle('on', !c.preset && !!v); }
    state.hidden = !get();
    if (state.hidden) return;
    const n = unknown ? unknown() : 0;
    say.textContent = `${label(get())}${n ? ` · ${fmt0(n)} sans date, non affichée${n > 1 ? 's' : ''}` : ''}`;
  });
  return [h('div', { class: 'f-chips', id: `${idp}-presets`, role: 'group', 'aria-label': group }, presets),
    h('div', { class: 'f-dates', role: 'group', 'aria-label': `${word} entre deux dates` }, h('label', {}, h('span', { text: 'du' }), from), h('label', {}, h('span', { text: 'au' }), to)), state];
}
// Detection date (group "Nouveautés")
const seenControl = () => dateControl({ idp: 'fseen', presets: SEEN_PRESETS, get: () => S.view.seen, put: v => setSeen(S.view, v), label: v => seenLabel(v, names),
  word: 'Détectées', group: 'Date de détection', unknown: () => unknownCount(pool(), 'seen'),
  extra: (id, cb, txt, text) => {
    if (id !== 'visit') return;
    cb.disabled = !S.baseline && !cb.checked;            // a first visit on this device: nothing to compare with yet
    txt.textContent = S.baseline ? `${text} (${dayTime(S.baseline)})` : `${text} (aucune avant celle-ci sur cet appareil)`;
  } });
// Who put the flat in its current status, and since when (the status history, statuslog.js). Hidden while the server
// keeps no history (S.statusLogOff).
function statusByControl() {
  // one choice per member of the household who can set a status (in their colour), then "inconnu"; drawn again when
  // the household changes (a member joins, leaves, is renamed)
  const seg = h('div', { class: 'seg' });
  const el = h('div', { class: 'f-range f-choice', id: 'f-statusBy', role: 'group', 'aria-label': 'Mis dans ce statut par' },
    h('div', { class: 'f-top' }, h('div', { class: 'f-name' }, h('span', { text: 'Mis dans ce statut par' }), h('small', { text: 'qui a choisi le statut actuel ; inconnu : avant que ce soit noté' })), seg));
  const word = v => (v == null ? 'Tous' : v === 'unknown' ? 'inconnu' : profileName(v));
  let drawn = '';
  syncs.push(() => {
    el.hidden = S.statusLogOff;
    const choices = [null, ...statusByChoices(scorers().map(m => m.id))], key = JSON.stringify(choices.map(v => [v, v && word(v)]));
    if (key !== drawn) {
      drawn = key;
      seg.replaceChildren(...choices.map(v => h('button', { type: 'button', id: `fby-${v ?? 'all'}`, 'data-by': v ?? '', class: v && v !== 'unknown' ? `by-${memberClass(v)}` : null,
        onclick: () => { S.view.statusBy = v; touch(S.view, 'statusBy'); changed(); } },
        v && v !== 'unknown' ? h('i', { class: `ini ${memberClass(v)}`, 'aria-hidden': 'true', text: initial(v) }) : null, h('span', { text: word(v) }))));
    }
    [...seg.children].forEach((b, i) => { const v = choices[i]; b.setAttribute('aria-label', v == null ? 'Mis dans ce statut par : peu importe' : `Mis dans ce statut par ${word(v)}`); b.setAttribute('aria-pressed', (S.view.statusBy ?? null) === v ? 'true' : 'false'); });
  });
  return el;
}
function statusSinceControl() {
  const head = h('div', { class: 'f-name f-since-name' }, h('span', { text: 'Depuis' }), h('small', { text: 'date de passage au statut actuel' }));
  const body = dateControl({ idp: 'fsince', presets: SINCE_PRESETS, get: () => S.view.statusSince, put: v => { S.view.statusSince = cleanSince(v); touch(S.view, 'statusSince'); },
    label: v => sinceLabel(v, names), word: 'Passées à ce statut', group: 'Date de passage au statut' });
  const el = h('div', { class: 'f-since', id: 'f-statusSince' }, head, body);
  syncs.push(() => { el.hidden = S.statusLogOff; });
  return el;
}
// The one-click shortcut beside "Filtres": "12 nouvelles" = the flats first detected since my last visit that the
// other filters let through. One click shows them, the latest first; a second one puts the list back as it was.
let newsBtn = null;
function newsButton() {
  const n = h('span', { id: 'news-n' }), word = h('span', { class: 'news-word' });
  newsBtn = h('button', { id: 'news-toggle', class: 'btn news-btn', type: 'button', 'aria-pressed': 'false', hidden: true, onclick: () => { toggleNews(S.view); changed(); } },
    h('i', { class: 'new-dot', 'aria-hidden': 'true' }), h('span', {}, n, word));
  syncs.push(() => {
    const k = newsCount(), on_ = !!(S.view.seen && S.view.seen.preset === 'visit'), s = k > 1 ? 's' : '';
    newsBtn.hidden = !S.baseline || (!k && !on_);
    if (newsBtn.hidden) return;
    n.textContent = fmt0(k); word.textContent = ` nouvelle${s}`;
    newsBtn.setAttribute('aria-pressed', on_ ? 'true' : 'false');
    const what = `${fmt0(k)} appartement${s} détecté${s} depuis votre dernière visite (${dayTime(S.baseline)})`;
    newsBtn.setAttribute('aria-label', on_ ? `Nouveautés affichées : ${what}. Revenir à la liste et au tri d'avant.` : `Nouveautés : voir les ${what}, les plus récents d'abord.`);
    newsBtn.setAttribute('title', on_ ? "Revenir à la liste et au tri d'avant" : `Détectés depuis votre dernière visite (${dayTime(S.baseline)})`);
  });
  return newsBtn;
}
const norm = s => s.normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase();
// Communes: a search box over a list of checkboxes with the number of flats, the chosen ones first.
function fillCities() {
  if (!cityBox) return;
  const n = {}; for (const g of pool()) if (g.l.city) n[g.l.city] = (n[g.l.city] || 0) + 1;
  for (const c of S.view.cities) n[c] ||= 0;
  const q = norm(cityQuery.trim()), sel = new Set(S.view.cities);
  const list = Object.keys(n).filter(c => !q || norm(c).includes(q)).sort((a, b) => sel.has(b) - sel.has(a) || n[b] - n[a] || a.localeCompare(b, 'fr'));
  cityBox.replaceChildren(...list.map(c => { const cb = h('input', { type: 'checkbox', checked: sel.has(c) });
    cb.addEventListener('change', () => { toggleIn('cities', c)(cb.checked); changed(); });
    return h('label', { class: 'f-opt' }, cb, h('span', { class: 'f-opt-name', text: c }), h('span', { class: 'f-opt-n', text: fmt0(n[c]) })); }),
  list.length ? null : h('div', { class: 'dim f-none', text: 'Aucune commune à ce nom.' }));
}
function fillSources() {
  if (!sourceBox) return;
  const n = {}; for (const g of pool()) for (const s of new Set(g.members.map(m => m.source))) n[s] = (n[s] || 0) + 1;
  for (const s of S.view.sources) n[s] ||= 0;
  sourceBox.replaceChildren(...Object.keys(n).sort((a, b) => sourceName(a).localeCompare(sourceName(b), 'fr')).map(s => { const cb = h('input', { type: 'checkbox', id: `fs-${s}`, checked: S.view.sources.includes(s) });
    cb.addEventListener('change', () => { toggleIn('sources', s)(cb.checked); changed(); });
    return h('label', { class: 'chip' }, cb, h('span', {}, sourceName(s), h('small', { text: fmt0(n[s]) }))); }));
}

function groupBody(id) {
  const ranges = RANGES.filter(r => r.group === id).map(r => (r.choices ? choiceControl(r) : rangeControl(r)));
  const sub = t => h('h4', { class: 'f-sub', text: t });
  if (id === 'seen') return seenControl();
  if (id === 'prix') return [ranges, flagChips(id)];
  if (id === 'logement') return [ranges.slice(0, 2), h('div', { class: 'f-pair' }, ranges.slice(2)), dpeControl(), sub('Avec'), flagChips(id)];
  if (id === 'trajets') return ranges;
  if (id === 'lieu') {
    const search = h('input', { type: 'search', id: 'fc-search', placeholder: 'Chercher une commune', 'aria-label': 'Chercher une commune' });
    search.addEventListener('input', () => { cityQuery = search.value; fillCities(); });
    cityBox = h('div', { class: 'f-opts', id: 'fc-list', role: 'group', 'aria-label': 'Communes' });
    sourceBox = h('div', { class: 'f-chips', id: 'fs-list', role: 'group', 'aria-label': 'Sites' });
    return [sub('Communes'), search, cityBox, sub('Sites d\'annonces'), sourceBox];
  }
  const sw = { hideDiscarded: ['f-hide-discarded', 'Masquer les écartées'], showRemoved: ['f-removed', 'Afficher les retirées'], showCut: ['f-cut', 'Afficher les exclues par les seuils'] };
  return [ranges, flagChips(id), sub('Statut'),
    h('div', { class: 'f-chips', id: 'fst-list', role: 'group', 'aria-label': 'Statut' }, Object.entries(STATUS_LABELS).map(([v, t]) => chip(`fst-${v}`, t, () => S.view.statuses.includes(v), toggleIn('statuses', v)))),
    statusByControl(), statusSinceControl(),
    sub('Affichage'), h('div', { class: 'f-chips' }, SWITCHES.map(([k]) => chip(sw[k][0], sw[k][1], () => S.view[k], on_ => { S.view[k] = on_; })))];
}

// The household criteria in this group (filters.js CUSTOM, custom.filterDefs), by kind:
//   tri    « Tous · oui · non · inconnu ou non évalué »;
//   range  a minimum and a maximum (two thumbs and two number fields), in % for a scale, in its unit for a number,
//          between the bounds of the flats shown (d.bounds); a scale keeps « oui · non · inconnu » beside it, a number
//          « inconnu ou non évalué »;
//   multi  one checkbox per choice of the enum, and « inconnu ou non évalué », with the number of flats of each.
const customHead = (d, extra = null) => h('div', { class: 'f-top' }, h('div', { class: 'f-name' }, h('span', { class: 'f-label', text: d.label }), h('small', { text: 'critère personnalisé' })), extra);
const customVal = d => ((S.view.custom || {})[d.key] ?? null);
// « Tous » and the states of d.options: buttons that set the filter to that one state (« Tous »: no filter)
function customSeg(d) {
  const opts = [[null, 'Tous'], ...d.options];
  const btns = opts.map(([v, text]) => h('button', { type: 'button', id: `fx-${d.key}-${v || 'all'}`, text, 'aria-label': v ? `${d.label} : ${text}` : `${d.label} : peu importe`,
    onclick: () => { setCustom(S.view, d.key, v); changed(); } }));
  syncs.push(() => { const cur = customVal(d); btns.forEach((b, i) => b.setAttribute('aria-pressed', (typeof cur === 'string' ? cur : null) === opts[i][0] && (opts[i][0] != null || cur == null) ? 'true' : 'false')); });
  return h('div', { class: 'seg' }, btns);
}
function customTri(d) {
  return h('div', { class: 'f-range f-choice f-custom', id: `fx-${d.key}`, role: 'group', 'aria-label': d.label }, customHead(d, customSeg(d)));
}
function customRange(d) {
  const unit = d.unit || '', parts = {};
  let lo = d.min, hi = d.max;
  const cur = () => { const v = customVal(d); return v && typeof v === 'object' && !Array.isArray(v) ? v : {}; };
  const write = (b, x) => {
    const r = { min: cur().min ?? null, max: cur().max ?? null };
    if (x == null || !Number.isFinite(x)) r[b] = null;
    else {
      x = Math.min(hi, Math.max(lo, x));
      const o = r[b === 'max' ? 'min' : 'max'];
      if (o != null) x = b === 'max' ? Math.max(x, o) : Math.min(x, o);
      r[b] = (b === 'max' ? x >= hi : x <= lo) ? null : x;          // a thumb at its far end: no limit on that side
    }
    setCustom(S.view, d.key, r.min == null && r.max == null ? null : r); changed();
  };
  for (const b of ['min', 'max']) {
    const word = `${d.label}, ${b === 'max' ? 'maximum' : 'minimum'}${unit ? ` en ${unit}` : ''}`;
    const slider = h('input', { type: 'range', id: `fx-${d.key}-r${b}`, min: lo, max: hi, step: d.step, 'aria-label': word });
    const field = h('input', { type: 'number', id: `fx-${d.key}-n${b}`, min: lo, max: hi, step: d.step, inputmode: 'decimal', placeholder: b, 'aria-label': word });
    slider.addEventListener('input', () => write(b, +slider.value));
    field.addEventListener('change', () => write(b, numOf(field)));
    field.addEventListener('keydown', e => { if (e.key === 'Enter') field.blur(); });
    parts[b] = { slider, field };
  }
  const track = h('div', { class: 'f-track dual' }, parts.min.slider, parts.max.slider);
  const fields = h('div', { class: 'f-nums' }, parts.min.field, h('span', { class: 'f-to', text: 'à' }), parts.max.field, unit ? h('span', { class: 'f-unit', text: unit }) : null);
  const el = h('div', { class: 'f-range f-custom', id: `fx-${d.key}`, role: 'group', 'aria-label': d.label },
    customHead(d, fields), track, d.options.length ? h('div', { class: 'f-custom-states' }, customSeg(d)) : null);
  syncs.push(() => {
    [lo, hi] = d.bounds ? d.bounds(pool()) : [d.min, d.max];
    if (!(hi > lo)) hi = lo + (d.step || 1);
    const e = cur(), frac = v => (v - lo) / (hi - lo);
    for (const b of ['min', 'max']) {
      const { slider, field } = parts[b], v = e[b] ?? null;
      for (const i of [slider, field]) { i.min = lo; i.max = hi; }
      slider.value = v == null ? (b === 'max' ? hi : lo) : v;
      slider.setAttribute('aria-valuetext', v == null ? 'sans limite' : `${fmt0(v)}${unit ? ' ' + unit : ''}`);
      if (document.activeElement !== field) field.value = v == null ? '' : v;
    }
    const at = f => `calc(13px + (100% - 26px) * ${Math.min(1, Math.max(0, f)).toFixed(4)})`;
    track.style.setProperty('--a', e.min == null ? '0%' : at(frac(e.min)));
    track.style.setProperty('--b', e.max == null ? '100%' : at(frac(e.max)));
    el.classList.toggle('on', e.min != null || e.max != null);
  });
  return el;
}
function customMulti(d) {
  const picked = () => { const v = customVal(d); return Array.isArray(v) ? v : typeof v === 'string' ? [v] : []; };
  const boxes = d.options.map(([v, text]) => {
    const cb = h('input', { type: 'checkbox', id: `fx-${d.key}-${v}` }), n = h('small');
    cb.addEventListener('change', () => {
      const p = new Set(picked()); if (cb.checked) p.add(v); else p.delete(v);
      setCustom(S.view, d.key, p.size ? [...p] : null); changed();
    });
    syncs.push(() => {
      cb.checked = picked().includes(v);
      const k = pool().filter(g => { const x = d.valueOf(g.l); return v === 'unknown' ? x == null : x === v; }).length;
      n.textContent = fmt0(k);
    });
    return h('label', { class: 'chip' }, cb, h('span', {}, text, ' ', n));
  });
  return h('div', { class: 'f-range f-custom', id: `fx-${d.key}`, role: 'group', 'aria-label': d.label },
    customHead(d), h('div', { class: 'f-chips', role: 'group', 'aria-label': `${d.label} : une ou plusieurs valeurs` }, boxes));
}
function customControls(group) {
  const defs = CUSTOM.filter(d => customGroup(d) === group);
  if (!defs.length) return null;
  return defs.map(d => (d.kind === 'range' ? customRange(d) : d.kind === 'multi' ? customMulti(d) : customTri(d)));
}

// ---- chips of the active filters, above the list
function drawChips() {
  const box = $('active-filters'), act = active();
  // the temporary filter coming from the map ("the flats of this bubble") is a chip like the others
  if (S.filters.place) act.unshift({ id: 'place', label: S.filters.place.label });
  const old = new Set([...box.children].map(c => c.dataset.id));
  box.hidden = !act.length;
  box.replaceChildren(...act.map(f => h('button', { class: 'fchip' + (old.has(f.id) ? '' : ' in'), type: 'button', 'data-id': f.id, 'aria-label': `Retirer le filtre : ${f.label}`, title: 'Retirer ce filtre', onclick: () => removeOne(f.id) },
    h('span', { text: f.label }), h('i', { 'aria-hidden': 'true', text: '×' }))),
  act.length > 1 ? h('button', { class: 'fchip-clear', type: 'button', id: 'filters-clear', text: 'Tout effacer', onclick: resetFilters }) : null);
}

// Everything that shows the view: controls, chips, counts. Called after each change and after a data reload.
export function syncFilters() {
  syncOrder(S.view);
  for (const f of syncs) f();
  for (const f of sortCtls) f();
  fillCities(); fillSources();
  const act = active(), n = act.length, shown = filtered().length;
  for (const [id] of GROUPS) { const k = act.filter(f => f.group === id).length, b = $(`fg-n-${id}`); if (b) { b.textContent = k; b.hidden = !k; } }
  const badge = $('filters-n'), btn = $('filters-toggle');
  badge.textContent = n; badge.hidden = !n;
  btn.classList.toggle('has', n > 0);
  btn.setAttribute('aria-label', n ? `Filtres, ${n} actif${n > 1 ? 's' : ''}` : 'Filtres');
  $('fsheet-count').textContent = shown ? `Voir ${plural(shown)}` : 'Aucun appartement';
  $('fsheet-live').textContent = `${plural(shown)} ${shown > 1 ? 'correspondent' : 'correspond'}`;
  $('fsheet-reset').disabled = !n;
  drawChips();
}
export function initFilters() {
  const open = new Set((ls.get('appart.filterGroups') || 'prix').split(',').filter(Boolean));
  // the "Nouveautés" group is open the first time it exists; then it stays as it is left, like the others
  if (!ls.get('appart.filterGroups.seen')) { open.add('seen'); ls.set('appart.filterGroups.seen', '1'); ls.set('appart.filterGroups', [...open].join(',')); }
  $('fsheet-body').replaceChildren(
    h('p', { class: 'f-intro', id: 'f-intro', text: 'Filtres personnels, gardés sur cet appareil : ils ne changent ni votre score ni vos seuils éliminatoires, qui se règlent à part, pour vous seul, dans « Réglages du score ».' }),
    ...GROUPS.map(([id, title, hint]) => {
      const d = h('details', { class: 'f-group', id: `fg-${id}`, open: open.has(id) },
        h('summary', {}, h('span', { class: 'fg-title', text: title }), h('span', { class: 'nav-count', id: `fg-n-${id}`, hidden: true }), h('span', { class: 'fg-hint', text: named(hint, names) })),
        h('div', { class: 'fg-body' }, groupBody(id), customControls(id)));
      d.addEventListener('toggle', () => { if (d.open) open.add(id); else open.delete(id); ls.set('appart.filterGroups', [...open].join(',')); });
      return d;
    }));
  const sheet = $('fsheet'), btn = $('filters-toggle');
  btn.after(newsButton());
  const close = () => closeSheet(sheet);
  btn.addEventListener('click', () => {
    if (sheet.classList.contains('open')) { close(); return; }
    openSheet(sheet, { onClose: () => { btn.setAttribute('aria-expanded', 'false'); btn.focus({ preventScroll: true }); } });
    btn.setAttribute('aria-expanded', 'true');
    $('fsheet-close').focus({ preventScroll: true });
  });
  $('fsheet-close').addEventListener('click', close);
  $('fsheet-count').addEventListener('click', close);
  $('fsheet-reset').addEventListener('click', resetFilters);
  swipeToClose(sheet, $('fsheet-grab'), close);
  syncFilters();
}
