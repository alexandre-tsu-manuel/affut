// The household's criteria, what the page shows (docs/ARCHITECTURE.md §8.2, §8.9, §9.3):
// chips of a card, block of the detail, block « Vos critères » of the Réglages page. Every text of the
// household or of a listing (label, phrase, evidence, folder) goes in through textContent / setAttribute: never through
// markup. Classes: settings.css, app.css and custom.css (linked once by this module). Self-contained (no import of
// settingsview.js) so that the cards can use chips() and detail() cheaply.
//
// For the cards and the detail view:
//   chips(l, result)  -> <div class="badges"> with at most 3 <span class="badge …">: « ✓ label » / « ✗ label » for a
//                        weighted line with a clear note (lines first, in the formula's order), then the criteria of
//                        mode like that gave points (good when it adds, bad when it takes), then the known values of
//                        mode info (« label : valeur », neutral); or null. `result` is score(l, s).
//   detail(l, result, hh?) -> <div class="custom-detail"> with one <p> per criterion (weighted lines, then like and
//                        info): "Label : oui", "Label : 23,5 m²", "Label : oui (+10 points)"; the evidence of
//                        l.custom_detail[key] as its title (the hover, tags dropped); "Label : l'annonce ne le dit pas"
//                        (.dim); under a criterion with questions (custom_detail[key].answers), one line per question
//                        with its answer and evidence (the question's words from hh's registry when given); then one grey
//                        <p class="dim"> "Label : non évalué" per result.unrated; null when none.
import * as custom from './custom.js';

const API = 'api/household/criteria/custom';
const POLL_MS = 5000;
const ANSWER_TEXT = { tri: 'oui / non', scale: 'une note de 0 à 1' };
const POLARITY_TEXT = { good: "c'est un plus", bad: "c'est un moins" };
const GROUPS = ['Logement', 'Quartier', 'Prix', 'Trajets'];
const METHOD_TEXT = { model: 'lu par le modèle', keyword: 'mot-clé dans le texte', field: "donnée de l'annonce", poi: 'distance à un lieu' };
const VALUE_TEXT = { yes: 'oui', no: 'non', unknown: 'inconnu' };
export const PENDING_TEXT = 'résultat à la prochaine exécution des tâches (5 minutes au plus)';
export const MODEL_OFF_TEXT = custom.UNAVAILABLE_TEXT.enrich_disabled;
const STATUS_TEXT = {
  0: 'Serveur injoignable : vérifiez la connexion et réessayez.',
  401: 'Session expirée : rechargez la page pour vous reconnecter.',
  403: 'Seul un propriétaire du foyer peut modifier les critères.',
  404: "Ce critère n'existe plus : rechargez la page.",
  409: 'Les réglages ont été modifiés ailleurs entre-temps : rechargez la page.',
  428: 'Envoi refusé (révision manquante) : rechargez la page.',
  429: "Plafond d'essais du jour atteint : réessayez demain, ou enregistrez sans essai.",
};
export const DISK_TEXT = 'défini sur le serveur';
const ANSWER_KIND_TEXT = { tri: 'oui / non', scale: 'une note de 0 à 1', number: 'un nombre', enum: 'une valeur parmi une liste' };
const MODE_TEXT = { weight: 'pondéré dans la note', like: 'des points en plus ou en moins', info: 'pour information, hors de la note' };
const ANALYZER_TEXT = { text: "texte de l'annonce", photos: 'photos', plan: 'plan', field: "donnée de l'annonce", keyword: 'mot-clé dans le texte', poi: 'distance à un lieu' };
const statusText = (status, data) => (status === 409 && data && data.detail === 'limit'
  ? `Au plus ${data.max} critères personnalisés actifs : désactivez-en un d'abord.`
  : status === 409 && data && data.detail === 'disk_criterion'
    ? `Ce critère est ${DISK_TEXT} (dossier ${shortPath(data.path)}) : il se modifie dans son fichier criterion.toml.`
    : STATUS_TEXT[status] || (status >= 500 ? `Erreur du serveur (${status}) : réessayez plus tard.` : `Refusé (${status}).`));
// The folder of a server criterion as the page shows it: its last two parts (`criteria/<slug>/`), never the whole
// absolute path of the server (a temporary directory in the demo, a system path elsewhere: noise for the reader, and
// no business of the page). A short or relative path is shown as it is.
export function shortPath(p) {
  const parts = String(p || '').split(/[\\/]+/).filter(Boolean);
  if (!parts.length) return '';
  const tail = parts.slice(-2).join('/') + '/';
  return parts.length > 2 || /^([\\/]|[A-Za-z]:)/.test(String(p)) ? '…/' + tail : tail;
}
const isDisk = c => !!c && ((c.custom && c.custom.origin === 'disk') || c.origin === 'disk');

// custom.css, linked once next to the page's other stylesheets (as settingsview.js links settings.css).
const CSS_ID = 'custom-css';
function linkCss() {
  if (typeof document === 'undefined' || !document.head || typeof document.getElementById !== 'function' || document.getElementById(CSS_ID)) return;
  const link = document.createElement('link');
  link.id = CSS_ID; link.rel = 'stylesheet';
  link.setAttribute('href', new URL('../css/custom.css', import.meta.url).href);
  document.head.append(link);
}

// ------------------------------------------------------------------------------------------------ DOM helpers
function el(tag, attrs, ...kids) {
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
  for (const c of kids.flat(Infinity)) if (c != null && c !== false) e.append(c instanceof Node ? c : document.createTextNode(String(c)));
  return e;
}
let uid = 0;
function field(label, control, { path, hint = null, wide = false } = {}) {
  control.id = control.id || `cc-${++uid}`;
  const msg = el('p', { class: 'set-err', id: control.id + '-err', 'aria-live': 'polite', hidden: true });
  const h = hint ? el('p', { class: 'set-hint', id: control.id + '-hint', text: hint }) : null;
  control.setAttribute('aria-describedby', [h && h.id, msg.id].filter(Boolean).join(' '));
  return el('div', { class: 'set-field' + (wide ? ' wide' : ''), 'data-path': path }, el('label', { for: control.id, text: label }), control, h, msg);
}
function select(options, value, attrs = {}) {
  const s = el('select', attrs);
  for (const [v, t] of options) s.append(el('option', { value: v, text: t, selected: v === value }));
  s.value = value;
  return s;
}
function say(node, text, kind = 'good') { node.textContent = text || ''; node.hidden = !text; node.className = 'set-status ' + kind; }
// errors [{path, message}] next to their field (data-path, first segment); the others in `general`
function showErrors(root, errors, general) {
  for (const m of root.querySelectorAll('.set-err')) { m.textContent = ''; m.hidden = true; }
  for (const f of root.querySelectorAll('[aria-invalid]')) f.removeAttribute('aria-invalid');
  const left = [];
  for (const e of errors || []) {
    const top = String(e.path || '').split('.')[0];
    const box = top ? [...root.querySelectorAll('[data-path]')].find(b => b.getAttribute('data-path') === top) : null;
    const msg = box && box.querySelector(':scope > .set-err');
    if (!msg) { left.push(e); continue; }
    msg.textContent = [msg.textContent, String(e.message || '')].filter(Boolean).join(' ');
    msg.hidden = false;
    const ctl = box.querySelector('input, select, textarea');
    if (ctl) ctl.setAttribute('aria-invalid', 'true');
  }
  if (general) say(general, left.map(e => String(e.message || '')).join(' '), 'bad');
}

// ------------------------------------------------------------------------------------------------ wording
// The evaluation rate of a criterion: "412 annonces évaluées sur 530, dont 287 avec une réponse"; pending: "évaluation en cours".
export function rateText(cov, batch = 5, cap = 20) {
  if (!cov) return '';
  const n = (x, one, many) => `${x} ${x > 1 ? many : one}`;
  let t = `${n(cov.evaluated, 'annonce évaluée', 'annonces évaluées')} sur ${cov.eligible}, dont ${cov.known} avec une réponse`;
  if (cov.pending) {
    const runs = Math.max(1, Math.ceil(cov.pending / (batch * cap)));
    t += ` ; évaluation en cours, environ ${n(runs, 'passage', 'passages')}`;
  }
  return t;
}
const answerText = r => {
  if (r.state === 'not_eligible') return 'non évaluable (fiche ou texte absent)';
  if (r.state === 'pending') return 'en attente';
  if (r.state === 'failed') return 'échec';
  if (r.value === 'yes' || r.value === 'no' || r.value === 'unknown') return VALUE_TEXT[r.value];
  return r.score == null ? 'inconnu' : `${Math.round(r.score * 100)} %`;
};
const lower = t => (t ? t.charAt(0).toLowerCase() + t.slice(1) : t);
// A hover never shows markup (owner rule): tags of a quoted listing are dropped, a stray < or > too.
export const hoverText = t => String(t).replace(/<[^>]*>/g, ' ').replace(/[<>]/g, '').replace(/\s+/g, ' ').trim();

// ------------------------------------------------------------------------------------------------ cards and detail
// Chips of a card, at most 3: the weighted lines with a clear note (« ✓ pas de vis-à-vis », « ✗ … »), in the
// formula's order, then the criteria of mode like that gave points, then the known values of mode info.
export function chips(l, result) {
  const subs = result && result.subs;
  if (!subs) return null;
  linkCss();
  const keys = Array.isArray(result.lines) ? result.lines.map(x => x.key) : Object.keys(subs).filter(k => subs[k] && !subs[k].mode);
  const out = [];
  for (const key of keys) {
    const r = subs[key];
    if (!r || !r.custom || r.mode || r.unknown || typeof r.sub !== 'number') continue;
    if (r.sub >= 0.75) out.push(['good', `✓ ${lower(String(r.label || key))}`]);
    else if (r.sub <= 0.25) out.push(['bad', `✗ ${lower(String(r.label || key))}`]);
  }
  const pts = new Map((Array.isArray(result.likes) ? result.likes : []).map(x => [x && x.key, x && x.points]));
  for (const [key, r] of Object.entries(subs)) {
    if (!r || !r.custom || r.mode !== 'like' || !(+pts.get(key))) continue;
    out.push([pts.get(key) > 0 ? 'good' : 'bad', `${pts.get(key) > 0 ? '✓' : '✗'} ${lower(String(r.label || key))}`]);
  }
  for (const [key, r] of Object.entries(subs)) {
    if (!r || !r.custom || r.mode !== 'info' || r.value == null) continue;
    out.push(['cc-info', `${String(r.label || key)} : ${String(r.raw)}`]);
  }
  if (!out.length) return null;
  return el('div', { class: 'badges' }, out.slice(0, 3).map(([kind, text]) => el('span', { class: 'badge ' + kind, text })));
}

const pointsText = p => `${p > 0 ? '+' : '−'}${Math.abs(p)} point${Math.abs(p) > 1 ? 's' : ''}`;
// The words of one question's answer (custom_detail[key].answers[i].value).
function askAnswer(a, ask) {
  if (!a || a.known === false || a.value == null || a.value === 'unknown') return 'inconnu';
  const v = a.value;
  if (v === true || v === 'yes') return 'oui';
  if (v === false || v === 'no') return 'non';
  if (typeof v === 'number' && Number.isFinite(v)) {
    return ask && ask.answer === 'scale' ? `${Math.round(v * 100)} %` : String(Math.round(v * 100) / 100).replace('.', ',');
  }
  return custom.choiceText(String(v));
}
// The questions of a criterion with their answers, one <li> each: "Question : réponse", the evidence quoted under it.
function answersList(det, entry) {
  const ans = det && Array.isArray(det.answers) ? det.answers.filter(a => a && typeof a === 'object') : [];
  if (!ans.length || (ans.length < 2 && det.origin !== 'disk')) return null;
  const asks = entry ? custom.info(entry).asks : [];
  return el('ul', { class: 'cc-answers' }, ans.map(a => {
    const ask = asks.find(q => q.id === a.id) || null;
    const words = ask && typeof ask.question === 'string' && ask.question ? ask.question
      : `${String(a.id || 'question')} (${ANALYZER_TEXT[a.analyzer] || String(a.analyzer || '')})`;
    const ev = typeof a.evidence === 'string' && a.evidence.trim() ? a.evidence.trim() : '';
    return el('li', { class: a.known === false ? 'dim' : null },
      el('span', { text: `${words} : ${askAnswer(a, ask)}` }),
      ev ? el('small', { class: 'cc-evidence', text: ` « ${ev} »` }) : null);
  }));
}

// Block of the detail: one line per household criterion (weighted lines of the formula, then like and info), its
// evidence as the hover, the answer of each of its questions; not evaluated in grey. `hh` (optional): the household,
// for the words of the questions.
export function detail(l, result, hh = null) {
  if (!result) return null;
  const subs = result.subs || {};
  const lines = (result.lines || []).filter(x => x && subs[x.key] && subs[x.key].custom);
  const inLines = new Set(lines.map(x => x.key));
  const pts = new Map((Array.isArray(result.likes) ? result.likes : []).map(x => [x && x.key, x && x.points]));
  const extra = Object.entries(subs).filter(([k, r]) => r && r.custom && (r.mode === 'like' || r.mode === 'info') && !inLines.has(k))
    .map(([key, r]) => ({ key, label: r.label || key, raw: r.raw, unknown: !!r.unknown, mode: r.mode }));
  const unrated = Array.isArray(result.unrated) ? result.unrated : [];
  if (!lines.length && !extra.length && !unrated.length) return null;
  linkCss();
  const det = (l && l.custom_detail) || {};
  const reg = new Map(custom.customOf(hh).map(c => [c.id, c]));
  const box = el('div', { class: 'custom-detail' });
  for (const x of [...lines, ...extra]) {
    let text = `${x.label} : ${x.raw}`;
    if (x.mode === 'like' && +pts.get(x.key)) text += ` (${pointsText(+pts.get(x.key))})`;
    if (x.mode === 'info') text += ' (pour information)';
    const p = el('p', { text });
    const ev = custom.evidenceOf(l, x.key);
    if (ev) p.setAttribute('title', `« ${hoverText(ev)} »`);
    if (x.unknown) p.className = 'dim';
    box.append(p);
    const qs = answersList(det[x.key], reg.get(x.key));
    if (qs) box.append(qs);
  }
  for (const u of unrated) box.append(el('p', { class: 'dim', text: `${u.label} : ${custom.NOT_EVALUATED_TEXT}` }));
  return box;
}

// ------------------------------------------------------------------------------------------------ Réglages
// Block « Vos critères » (settingsview.js mounts it in its section « Critères »). ctx: {me, api(method, path, {body,
// rev}) -> {status, ok, data}, changed(what)}; the revision comes from GET api/household/criteria/custom.
export function mountSettings(root, ctx = {}) {
  if (!root) return null;
  const api = typeof ctx.api === 'function' ? ctx.api : fallbackApi;
  const role = ctx.me && (ctx.me.role || (ctx.me.member && ctx.me.member.role));
  const owner = !role || role === 'owner';                // the Réglages page is the owners' (the server checks)
  const st = { list: [], limit: 8, enrich: true, revision: null, form: null, timer: null, alive: true };
  const box = el('div', { class: 'set-crit' });
  root.replaceChildren(box);
  linkCss();

  async function load() {
    const r = await api('GET', API);
    if (!r.ok || !r.data) { box.replaceChildren(el('p', { class: 'set-status bad', text: statusText(r.status, r.data) })); return false; }
    st.list = Array.isArray(r.data.criteria) ? r.data.criteria : [];
    st.limit = r.data.limit || 8; st.enrich = r.data.enrich !== false; st.revision = r.data.revision;
    return true;
  }
  async function write(method, path, body) {
    const r = await api(method, path, { body, rev: st.revision });
    if (r.ok && r.data && r.data.revision != null) st.revision = r.data.revision;
    return r;
  }
  async function after() {
    if (await load()) draw();
    try { if (typeof ctx.changed === 'function') await ctx.changed('custom'); } catch { /* never blocks */ }
  }

  function draw() {
    if (!st.form) stopPoll();
    const active = st.list.filter(c => c.enabled && !isDisk(c)).length;   // the cap counts the page's criteria
    box.replaceChildren(...[
      el('h3', { text: 'Vos critères' }),
      el('p', { class: 'set-hint', text: `Une phrase vérifiée sur chaque annonce, par le modèle ou par une règle simple. ${st.limit} critères actifs au plus${st.list.some(isDisk) ? ' ajoutés depuis cette page' : ''} (${active} actuellement). Pas de distance à une école dans cette version : aucune école dans les données.` }),
      st.list.some(isDisk) ? el('p', { class: 'set-hint', text: `Les critères « ${DISK_TEXT} » sont écrits dans un dossier de l'installation : ils se lisent ici et se modifient dans leur fichier, pas depuis cette page.` }) : null,
      st.enrich ? null : el('p', { class: 'set-warn', text: 'Le modèle est désactivé sur cette installation ([enrich] enabled) : les critères « lu par le modèle » ne sont pas évalués et ne comptent pas dans les notes.' }),
      st.list.length ? el('ul', { class: 'set-list' }, st.list.map(row)) : el('p', { class: 'set-hint', text: 'Aucun critère personnalisé pour le moment.' }),
      owner && !st.form ? el('div', { class: 'set-actions' }, el('button', { type: 'button', class: 'btn small', text: 'Ajouter un critère', onclick: () => openForm(null) })) : null,
      st.form,
    ].filter(Boolean));
  }

  // A criterion written on the server (origin disk): read-only, with its folder (docs/ARCHITECTURE.md §8.4; the
  // file is the authority).
  function diskRow(c) {
    const d = custom.info(c), x = c.custom || {};
    const rate = c.available === false || !(x.coverage && x.coverage.eligible) ? '' : rateText(x.coverage);
    const how = [ANSWER_KIND_TEXT[d.answer] + (d.unit ? ` (${d.unit})` : ''), MODE_TEXT[d.mode], POLARITY_TEXT[d.polarity]];
    if (d.cut && d.mode !== 'info') how.push('écarte les annonces');
    const asks = d.asks.map(q => `${ANALYZER_TEXT[q.analyzer] || String(q.analyzer || '')}${typeof q.question === 'string' && q.question ? ` : ${q.question}` : ''}`);
    return el('li', { 'data-id': c.id, class: 'cc-disk' },
      el('span', {}, el('strong', { text: c.label })),
      el('span', { class: 'set-badge cc-origin', text: DISK_TEXT }),
      el('span', { class: 'set-badge' + (c.enabled ? ' good' : ''), text: c.enabled ? 'actif' : 'désactivé' }),
      d.phrase ? el('p', { class: 'set-hint', text: d.phrase }) : null,
      el('p', { class: 'set-hint', text: `Réponse : ${how.join(', ')}.` }),
      asks.length ? el('ul', { class: 'cc-asks' }, asks.map(t => el('li', { text: t }))) : null,
      el('p', { class: 'set-hint cc-path' }, 'Dossier : ', el('code', { text: d.path ? shortPath(d.path) : `${String(c.id).replace(/^x_/, '')}/` }),
        ' — modifiable seulement dans son fichier criterion.toml.'),
      rate ? el('p', { class: 'set-hint cc-rate', text: rate }) : null,
      d.error ? el('p', { class: 'set-warn', text: `Dossier invalide ou absent : ${d.error}` }) : null,
      c.available === false ? el('p', { class: 'set-warn', text: x.unavailable_reason === 'enrich_disabled' ? MODEL_OFF_TEXT : 'Non disponible sur cette installation.' }) : null);
  }

  function row(c) {
    if (isDisk(c)) return diskRow(c);
    const x = c.custom || {};
    const rate = c.available === false || !(x.coverage && x.coverage.eligible) ? '' : rateText(x.coverage);
    const msg = el('p', { class: 'set-status', hidden: true });
    const actions = owner ? el('span', { class: 'set-actions' },
      el('button', { type: 'button', class: 'btn ghost small', text: 'Modifier', onclick: () => openForm(c) }),
      el('button', { type: 'button', class: 'btn ghost small', text: c.enabled ? 'Désactiver' : 'Activer', onclick: () => toggle(c, msg) }),
      el('button', { type: 'button', class: 'btn ghost small danger', text: 'Retirer', onclick: () => remove(c, msg) })) : null;
    return el('li', { 'data-id': c.id },
      el('span', {}, el('strong', { text: c.label })),
      el('span', { class: 'set-badge', text: x.method_text || METHOD_TEXT[x.method] || '' }),
      el('span', { class: 'set-badge' + (c.enabled ? ' good' : ''), text: c.enabled ? 'actif' : 'désactivé' }),
      actions,
      el('p', { class: 'set-hint', text: `${x.phrase || ''} (${POLARITY_TEXT[x.polarity] || ''}${x.cut ? ', écarte les annonces' : ''})` }),
      x.method && x.method !== 'model' && x.explain ? el('p', { class: 'set-hint', text: x.explain }) : null,
      rate ? el('p', { class: 'set-hint cc-rate', text: rate }) : null,
      c.available === false ? el('p', { class: 'set-warn', text: x.unavailable_reason === 'enrich_disabled' ? MODEL_OFF_TEXT : 'Non disponible sur cette installation.' }) : null,
      msg);
  }

  async function toggle(c, msg) {
    const r = await write('PUT', `${API}/${encodeURIComponent(c.id)}`, { state: c.enabled ? 'off' : 'active' });
    if (!r.ok) { say(msg, statusText(r.status, r.data), 'bad'); return; }
    await after();
  }
  async function remove(c, msg) {
    if (typeof window !== 'undefined' && typeof window.confirm === 'function' && !window.confirm(`Retirer le critère « ${c.label} » ? Ses réponses seront oubliées.`)) return;
    const r = await write('DELETE', `${API}/${encodeURIComponent(c.id)}`);
    if (!r.ok) { say(msg, statusText(r.status, r.data), 'bad'); return; }
    await after();
  }

  function openForm(c) {
    stopPoll();
    st.form = form(c);
    draw();
    const first = st.form.querySelector('textarea, input');
    if (first) first.focus();
  }

  function form(c) {
    const x = (c && c.custom) || {};
    const phrase = el('textarea', { rows: 2, maxlength: 200, name: 'phrase', placeholder: "Le logement n'a pas de vis-à-vis proche" });
    phrase.value = x.phrase || '';
    const label = el('input', { type: 'text', maxlength: 40, name: 'label', autocomplete: 'off', value: c ? c.label : '', placeholder: 'Pas de vis-à-vis' });
    const answer = select(Object.entries(ANSWER_TEXT), x.answer || 'tri', { name: 'answer' });
    const polarity = select(Object.entries(POLARITY_TEXT), x.polarity || 'good', { name: 'polarity' });
    const weight = el('input', { type: 'text', inputmode: 'decimal', name: 'weight', autocomplete: 'off', value: String(c ? (c.weight ?? c.default_weight ?? 4) : 4).replace('.', ',') });
    const group = select(GROUPS.map(g => [g, g]), c ? c.group : 'Logement', { name: 'group' });
    const cut = el('input', { type: 'checkbox', name: 'cut', checked: !!x.cut });
    const methodSel = select(Object.entries(METHOD_TEXT), x.method || 'model', { name: 'method' });
    const spec = el('textarea', { rows: 2, name: 'spec' });
    spec.value = JSON.stringify(x.spec || {});
    const suggestion = el('div', { class: 'set-body cc-suggest', hidden: true });
    const modelOff = el('p', { class: 'set-warn', hidden: true, text: MODEL_OFF_TEXT });
    const general = el('p', { class: 'set-status', hidden: true, 'aria-live': 'polite' });
    const results = el('div', { class: 'set-body cc-results' });
    const testBtn = el('button', { type: 'button', class: 'btn small', text: 'Tester sur 5 annonces' });
    const saveBtn = el('button', { type: 'submit', class: 'btn primary small', text: 'Enregistrer' });
    const cancel = el('button', { type: 'button', class: 'btn ghost small', text: 'Annuler', onclick: () => { stopPoll(); st.form = null; draw(); } });
    let declined = false;

    function refresh() {
      modelOff.hidden = !(methodSel.value === 'model' && !st.enrich);
      const s = custom.suggestMethod(phrase.value);
      suggestion.replaceChildren();
      suggestion.hidden = true;
      if (!s.text || methodSel.value !== 'model') return;
      suggestion.append(el('p', { class: 'set-hint', text: s.text }));
      if (s.method !== 'model' && !declined) {
        suggestion.append(el('span', { class: 'set-actions' },
          el('button', { type: 'button', class: 'btn small', text: 'Utiliser cette méthode', onclick: () => {
            if (s.answer) answer.value = s.answer;
            methodSel.value = s.method; spec.value = JSON.stringify(s.spec || {}); refresh();
          } }),
          el('button', { type: 'button', class: 'btn ghost small', text: 'Garder le modèle', onclick: () => { declined = true; refresh(); } })));
      }
      suggestion.hidden = false;
    }
    phrase.addEventListener('input', refresh);
    methodSel.addEventListener('change', () => { if (methodSel.value === 'model') spec.value = '{}'; refresh(); });

    function body() {
      const errs = [];
      const w = Number(String(weight.value).trim().replace(',', '.'));
      if (String(weight.value).trim() === '' || !Number.isFinite(w) || w < 0 || w > 10) errs.push({ path: 'weight', message: 'Un nombre de 0 à 10.' });
      if (!phrase.value.trim()) errs.push({ path: 'phrase', message: 'La phrase à vérifier est obligatoire.' });
      let sp = {};
      try { sp = JSON.parse(spec.value.trim() || '{}'); } catch { errs.push({ path: 'spec', message: 'Paramètres JSON invalides.' }); }
      const lab = label.value.trim() || phrase.value.trim().slice(0, 40);
      return { errs, body: { label: lab, phrase: phrase.value.trim(), answer: answer.value, polarity: polarity.value, method: methodSel.value,
        spec: methodSel.value === 'model' ? {} : sp, cut: cut.checked, weight: w, group: group.value, uses_photos: false } };
    }

    function showResults(doc) {
      results.replaceChildren();
      if (!doc) return;
      if (doc.state === 'unavailable') { results.append(el('p', { class: 'set-warn', text: MODEL_OFF_TEXT })); return; }
      if (doc.state === 'pending') results.append(el('p', { class: 'set-status dim', text: PENDING_TEXT }));
      if (doc.state === 'failed') results.append(el('p', { class: 'set-status bad', text: "L'essai a échoué : réessayez plus tard." }));
      const rs = Array.isArray(doc.results) ? doc.results : [];
      if (!rs.length && doc.state === 'done') results.append(el('p', { class: 'set-hint', text: 'Aucune annonce à essayer pour le moment.' }));
      if (rs.length) {
        results.append(el('ul', { class: 'set-list' }, rs.map(r => el('li', {},
          el('span', { text: String(r.title || r.key || '') }),
          el('span', { class: 'set-badge' + (r.state === 'done' && r.value === 'yes' ? ' good' : r.state === 'done' && r.value === 'no' ? ' bad' : ''), text: answerText(r) }),
          typeof r.evidence === 'string' && r.evidence ? el('p', { class: 'set-hint', text: `« ${r.evidence} »` }) : null))));
      }
    }
    function poll(version) {
      stopPoll();
      st.timer = setTimeout(async () => {
        st.timer = null;
        if (!st.alive || !results.isConnected) return;
        const r = await api('GET', `${API}/test?version=${encodeURIComponent(version)}`);
        if (!st.alive || !results.isConnected) return;
        if (!r.ok) { say(general, statusText(r.status, r.data), 'bad'); return; }
        showResults(r.data);
        if (r.data.state === 'pending') poll(version);
      }, POLL_MS);
    }
    testBtn.addEventListener('click', async () => {
      const { errs, body: b } = body();
      showErrors(f, errs, general);
      if (errs.length) return;
      testBtn.disabled = true;
      say(general, 'Essai en cours…', 'dim');
      const r = await api('POST', `${API}/test`, { body: b });
      testBtn.disabled = false;
      if (r.status === 422 && r.data) { showErrors(f, r.data.errors, general); return; }
      if (!r.ok) { say(general, statusText(r.status, r.data), 'bad'); return; }
      say(general, '', 'dim');
      showResults(r.data);
      if (r.data.state === 'pending') poll(r.data.version);
    });

    const f = el('form', { class: 'set-card set-form', novalidate: true, 'aria-label': c ? `Modifier le critère ${c.label}` : 'Ajouter un critère' },
      el('h3', { text: c ? `Modifier « ${c.label} »` : 'Ajouter un critère' }),
      el('div', { class: 'set-grid' },
        field('Phrase à vérifier sur chaque annonce', phrase, { path: 'phrase', wide: true, hint: '200 caractères au plus. Exemple : « Le logement n’a pas de vis-à-vis proche ».' }),
        field('Libellé court', label, { path: 'label', hint: '40 caractères au plus ; vide : le début de la phrase.' }),
        field('Type de réponse', answer, { path: 'answer' }),
        field('Sens', polarity, { path: 'polarity' }),
        field('Poids par défaut (0 à 10)', weight, { path: 'weight' }),
        field('Rubrique', group, { path: 'group' })),
      el('div', { 'data-path': 'cut' }, el('label', { class: 'set-check' }, cut, el('span', { text: "écarter les annonces où ce n'est pas le cas" })), el('p', { class: 'set-err', hidden: true })),
      suggestion,
      el('details', { class: 'set-details' }, el('summary', { text: 'Méthode et paramètres' }),
        el('div', { class: 'set-grid' }, field('Méthode', methodSel, { path: 'method' }),
          field('Paramètres (JSON)', spec, { path: 'spec', wide: true, hint: 'Vide pour « lu par le modèle ». Exemple pour un mot-clé : {"any": ["sans vis-à-vis"]}.' }))),
      el('div', { 'data-path': 'uses_photos' }, el('p', { class: 'set-err', hidden: true })),
      modelOff,
      el('div', { class: 'set-actions' }, testBtn, saveBtn, cancel),
      general,
      results);
    f.addEventListener('submit', async ev => {
      ev.preventDefault();
      const { errs, body: b } = body();
      showErrors(f, errs, general);
      if (errs.length) return;
      saveBtn.disabled = true;
      const r = c ? await write('PUT', `${API}/${encodeURIComponent(c.id)}`, b) : await write('POST', API, b);
      saveBtn.disabled = false;
      if (r.status === 422 && r.data) { showErrors(f, r.data.errors, general); return; }
      if (!r.ok) { say(general, statusText(r.status, r.data), 'bad'); return; }
      stopPoll();
      st.form = null;
      await after();
      const saved = r.data && r.data.criterion;
      const li = saved && [...box.querySelectorAll('li[data-id]')].find(n => n.getAttribute('data-id') === saved.id);
      const m = li && li.querySelector(':scope > .set-status');
      if (m) say(m, (r.data.jobs || []).length ? 'Enregistré : évaluation demandée.' : 'Enregistré.', 'good');
    });
    refresh();
    return f;
  }

  function stopPoll() { if (st.timer) { clearTimeout(st.timer); st.timer = null; } }

  (async () => { if (await load()) draw(); })();
  return { reload: async () => { if (await load()) draw(); }, destroy: () => { st.alive = false; stopPoll(); } };
}

async function fallbackApi(method, path, { body, rev } = {}) {
  const headers = { Accept: 'application/json' };
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (rev != null) headers['If-Match'] = `"${rev}"`;
  try {
    const r = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body), credentials: 'same-origin', cache: 'no-store' });
    let data = null;
    try { data = await r.json(); } catch { data = null; }
    return { status: r.status, ok: r.ok, data };
  } catch { return { status: 0, ok: false, data: null }; }
}
