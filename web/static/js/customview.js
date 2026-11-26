// Custom criteria, what the page shows (docs/ARCHITECTURE-H.md §11.1.4, §11.1.7): chips of a card, block of the detail,
// block « Vos critères » of the Réglages page. Every text of the household or of a listing (label, phrase, evidence)
// goes in through textContent / setAttribute: never through markup. Classes: settings.css and app.css (no CSS of its
// own). Self-contained (no import of settingsview.js) so that the cards can use chips() and detail() cheaply.
//
// For lot B (cards.js, the detail view):
//   chips(l, result)  -> <div class="badges"> with at most 3 <span class="badge good|bad"> « ✓ label » / « ✗ label »,
//                        or null. `result` is score(l, s); only the custom lines (subs[key].custom) with a clear answer.
//   detail(l, result) -> <div class="custom-detail"> with one <p> per custom line of the formula: "Label : oui" (the
//                        evidence of l.custom_detail[key] as its title, the hover), "Label : l'annonce ne le dit pas"
//                        (.dim), then one grey <p class="dim"> "Label : non évalué" per result.unrated; null when none.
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
const statusText = (status, data) => (status === 409 && data && data.detail === 'limit'
  ? `Au plus ${data.max} critères personnalisés actifs : désactivez-en un d'abord.`
  : STATUS_TEXT[status] || (status >= 500 ? `Erreur du serveur (${status}) : réessayez plus tard.` : `Refusé (${status}).`));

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
// The rate of §11.1.7: "412 annonces évaluées sur 530, dont 287 avec une réponse"; pending: "évaluation en cours".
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
// Chips of a card: one per clear answer (« ✓ pas de vis-à-vis », « ✗ … »), at most 3, in the formula's order.
export function chips(l, result) {
  const subs = result && result.subs;
  if (!subs) return null;
  const keys = Array.isArray(result.lines) ? result.lines.map(x => x.key) : Object.keys(subs);
  const out = [];
  for (const key of keys) {
    const r = subs[key];
    if (!r || !r.custom || r.unknown || typeof r.sub !== 'number') continue;
    if (r.sub >= 0.75) out.push([true, r.label || key]);
    else if (r.sub <= 0.25) out.push([false, r.label || key]);
    if (out.length >= 3) break;
  }
  if (!out.length) return null;
  return el('div', { class: 'badges' }, out.map(([ok, label]) =>
    el('span', { class: 'badge ' + (ok ? 'good' : 'bad'), text: `${ok ? '✓' : '✗'} ${lower(String(label))}` })));
}

// Block of the detail: one line per custom criterion of the formula, its evidence as the hover; not evaluated in grey.
export function detail(l, result) {
  if (!result) return null;
  const subs = result.subs || {};
  const lines = (result.lines || []).filter(x => x && subs[x.key] && subs[x.key].custom);
  const unrated = Array.isArray(result.unrated) ? result.unrated : [];
  if (!lines.length && !unrated.length) return null;
  const det = (l && l.custom_detail) || {};
  const box = el('div', { class: 'custom-detail' });
  for (const x of lines) {
    const p = el('p', { text: `${x.label} : ${x.raw}` });
    const ev = det[x.key] && typeof det[x.key].evidence === 'string' ? det[x.key].evidence : '';
    if (ev) p.setAttribute('title', `« ${hoverText(ev)} »`);
    if (x.unknown) p.className = 'dim';
    box.append(p);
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
    const active = st.list.filter(c => c.enabled).length;
    box.replaceChildren(...[
      el('h3', { text: 'Vos critères' }),
      el('p', { class: 'set-hint', text: `Une phrase vérifiée sur chaque annonce, par le modèle ou par une règle simple. ${st.limit} critères actifs au plus (${active} actuellement). Pas de distance à une école dans cette version : aucune école dans les données.` }),
      st.enrich ? null : el('p', { class: 'set-warn', text: 'Le modèle est désactivé sur cette installation ([enrich] enabled) : les critères « lu par le modèle » ne sont pas évalués et ne comptent pas dans les notes.' }),
      st.list.length ? el('ul', { class: 'set-list' }, st.list.map(row)) : el('p', { class: 'set-hint', text: 'Aucun critère personnalisé pour le moment.' }),
      owner && !st.form ? el('div', { class: 'set-actions' }, el('button', { type: 'button', class: 'btn small', text: 'Ajouter un critère', onclick: () => openForm(null) })) : null,
      st.form,
    ].filter(Boolean));
  }

  function row(c) {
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
