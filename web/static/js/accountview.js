// The account menu of the header and the "Mon compte" dialog (docs/ARCHITECTURE.md §3, §4.2).
// Menu: who I am (name, role), "Mon compte", "Réglages" (owner), "Comparer avec" (several other members who score),
// "Voir avec la formule de" (a viewer), "Se déconnecter".
// Dialog: my name, my API tokens (created, shown once, revoked); for an owner, the members (name, role, access), the
// invitations (a link created, copied, revoked) and every member's tokens (revoked).
// Every text is a text node or a plain attribute (util.js h): no name, label or link is ever read as HTML.
import { h } from './util.js';
import { S, api, send, scorers, peers, setLens, setPeer, initial, renameMember, reloadHousehold, memberClass } from './store.js';
import { me, can, memberName } from './household.js';
import { toast, openSheet, closeSheet } from './ui.js';
import { langRow } from './langswitch.js';

export const ROLE_LABEL = { owner: 'Propriétaire', member: 'Membre', viewer: 'Lecture seule' };
const ROLE_HINT = {
  owner: 'Tout : annonces, sa formule, réglages du foyer, membres et invitations.',
  member: 'Statuts, favoris, notes, notes de contact et sa propre formule.',
  viewer: 'Consulte les annonces avec la formule d\'un membre ; ne modifie rien.',
};
const $ = id => document.getElementById(id);
const day = iso => { if (!iso) return ''; const d = new Date(iso); return Number.isNaN(+d) ? '' : d.toLocaleDateString('fr-FR', { day: 'numeric', month: 'short', year: 'numeric' }); };
const ERR = {
  last_owner: 'Il faut garder au moins un propriétaire actif.',
  invitation_used: 'Cette invitation a déjà servi : elle ne peut plus être révoquée.',
  too_many_tokens: 'Nombre maximal de jetons atteint : révoquez-en un d\'abord.',
};
const errText = (e, fallback) => (e && e.body && ERR[e.body.detail]) || fallback;

// A round badge with the member's initial, in the member's colour (CSS .m0 .. .m7).
export const badge = (id, extra = '') => h('i', { class: `ini ${memberClass(id)}${extra ? ' ' + extra : ''}`, 'aria-hidden': 'true', text: initial(id) });

async function copy(text, input, what = 'Lien') {
  try { await navigator.clipboard.writeText(text); toast(`${what} copié.`); }
  catch { if (input) { input.focus(); input.select(); } toast(`Copie impossible ici : le ${what.toLowerCase()} est sélectionné, copiez-le à la main.`); }
}

// ---- the header menu
// hooks: { settings(): open the household settings, account(): open the dialog }
export function drawMenu(hooks) {
  const btn = $('account-btn'), pop = $('account-pop'); if (!btn || !pop) return;
  const m = me(), id = m ? m.id : null;
  $('account-ini').className = `ini ${memberClass(id)}`; $('account-ini').textContent = id ? initial(id) : '?';
  $('account-name').textContent = id ? memberName(id) : 'Compte';
  btn.setAttribute('aria-label', id ? `Compte : ${memberName(id)} (${ROLE_LABEL[m.role] || m.role}). Ouvrir le menu.` : 'Compte');
  const lens = !can('score') && scorers().length ? h('label', { class: 'acct-field' }, h('span', { text: 'Voir avec la formule de' }),
    h('select', { id: 'acct-lens', onchange: e => setLens(e.target.value) }, ...scorers().map(x => h('option', { value: x.id, selected: x.id === S.profile, text: x.name || x.id })))) : null;
  const ps = peers();
  const peer = ps.length > 1 ? h('label', { class: 'acct-field' }, h('span', { text: 'Comparer avec' }),
    h('select', { id: 'acct-peer', onchange: e => setPeer(e.target.value) }, ...ps.map(x => h('option', { value: x.id, selected: x.id === S.peer, text: x.name || x.id })))) : null;
  const item = (idv, text, fn) => h('button', { type: 'button', class: 'acct-item', id: idv, text, onclick: () => { pop.hidden = true; btn.setAttribute('aria-expanded', 'false'); fn(); } });
  pop.replaceChildren(
    h('div', { class: 'acct-who' }, badge(id), h('div', {}, h('strong', { text: id ? memberName(id) : 'Compte' }),
      h('span', { class: 'dim', id: 'acct-role', text: m ? ROLE_LABEL[m.role] || m.role : '' }))),
    lens, peer, langRow(),
    !can('score') ? h('p', { class: 'dim acct-note', id: 'acct-readonly', text: 'Accès en lecture seule : statuts, favoris, notes et formules ne se modifient pas d\'ici.' }) : null,
    item('acct-account', 'Mon compte', hooks.account),
    can('settings') && setupPending() && hooks.setup ? item('acct-setup', 'Premiers réglages (à terminer)', hooks.setup) : null,
    can('settings') ? item('acct-settings', 'Réglages du foyer', hooks.settings) : null,
    can('settings') && hooks.assistant ? item('acct-assistant', 'Parlez à votre assistant', hooks.assistant) : null,
    S.meResp && S.meResp.via === 'session' ? item('acct-logout', 'Se déconnecter', logout) : null);
}
const setupPending = () => !!(S.household && S.household.setup && S.household.setup.done === false);
// Once per visit (tab), for an owner whose household is not set up yet: where to finish it.
// At start, for an owner whose household is not set up: the wizard opens by itself unless it was put off in this tab
// (setupview.shouldOpen); otherwise (put off, or a server without the wizard) the toast says where to find it.
export async function maybeOpenSetup(ctx) {
  if (!setupPending() || !can('settings')) return false;
  let mod = null;
  try { mod = await import('./setupview.js'); } catch { mod = null; }
  if (mod && typeof mod.shouldOpen === 'function' && mod.shouldOpen(S.household, S.meResp)) { await openModule('setup', ctx); return true; }
  setupNotice();
  return false;
}
export function setupNotice() {
  if (!setupPending() || !can('settings')) return;
  let said = false; try { said = sessionStorage.getItem('appart.setupSaid') === '1'; sessionStorage.setItem('appart.setupSaid', '1'); } catch { /* private window */ }
  if (!said) toast('Le foyer n\'est pas encore entièrement réglé : « Premiers réglages » dans le menu du compte.');
}
export function bindMenu() {
  const btn = $('account-btn'), pop = $('account-pop'); if (!btn || !pop) return;
  btn.addEventListener('click', e => { e.stopPropagation(); pop.hidden = !pop.hidden; btn.setAttribute('aria-expanded', pop.hidden ? 'false' : 'true'); });
  document.addEventListener('click', e => { if (!pop.hidden && !pop.contains(e.target)) { pop.hidden = true; btn.setAttribute('aria-expanded', 'false'); } });
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && !pop.hidden) { pop.hidden = true; btn.setAttribute('aria-expanded', 'false'); btn.focus(); } });
}
async function logout() {
  try { await api('auth/logout', { method: 'POST' }); } catch { /* the session may be gone already */ }
  location.assign('auth/login');
}

// ---- the dialog
let dlg = null;
function dialog() {
  if (dlg) return dlg;
  dlg = h('aside', { id: 'account', class: 'sheet account', role: 'dialog', 'aria-modal': 'true', 'aria-labelledby': 'account-title', hidden: true },
    h('div', { class: 'grab', 'aria-hidden': 'true' }),
    h('button', { class: 'btn sheet-close', id: 'account-close', 'aria-label': 'Fermer', text: 'Fermer', onclick: () => closeSheet(dlg) }),
    h('div', { class: 'sheet-body', id: 'account-body' }));
  // « Mon compte » links of the settings and the wizard (ACCOUNT_HREF = #compte): the account in the same dialog
  dlg.addEventListener('click', e => { const a = e.target.closest && e.target.closest(`a[href="${ACCOUNT_HASH}"]`); if (a) { e.preventDefault(); openAccount(); } });
  document.body.append(dlg);
  return dlg;
}
// The address of « Mon compte »: #compte opens the account dialog (on load, or from a link anywhere in the page).
export const ACCOUNT_HASH = '#compte';
export async function openAccount() {
  const box = dialog(), body = box.querySelector('#account-body');
  body.replaceChildren(h('h2', { id: 'account-title', text: 'Mon compte' }), h('p', { class: 'dim', text: 'Chargement…' }));
  openSheet(box);
  await drawAccount(body);
}
async function drawAccount(body) {
  const m = me(); if (!m) return;
  const redraw = () => drawAccount(body);
  const parts = [h('h2', { id: 'account-title', text: 'Mon compte' }), meSection(m, redraw)];
  const session = S.meResp && S.meResp.via === 'session';
  if (session) parts.push(await tokensSection(redraw));
  if (can('invite') && session) {
    let list = null;
    try { list = (await api('api/household/members')).members || []; } catch { /* each section says it */ }
    parts.push(membersSection(list, redraw), await invitationsSection(list, redraw), await householdTokensSection(list, redraw));
  }
  body.replaceChildren(...parts);
}
function section(id, title, ...kids) { return h('section', { class: 'acct-sec', id }, h('h3', { text: title }), ...kids); }

function meSection(m, redraw) {
  const input = h('input', { type: 'text', id: 'acct-myname', value: m.name || '', maxlength: 40, 'aria-label': 'Mon nom affiché' });
  const save = async () => { const v = input.value.trim(); if (!v || v === m.name) return;
    try { await renameMember(m.id, v); toast('Nom enregistré.'); redraw(); } catch (e) { toast(errText(e, "Le nom n'a pas pu être enregistré."), { error: true }); } };
  return section('acct-me', 'Moi',
    h('div', { class: 'acct-who' }, badge(m.id), h('div', {}, h('strong', { text: memberName(m.id) }),
      h('span', { class: 'dim', text: `${ROLE_LABEL[m.role] || m.role}${S.meResp && S.meResp.email ? ` · ${S.meResp.email}` : ''}` }))),
    h('p', { class: 'dim', text: ROLE_HINT[m.role] || '' }),
    can('write') || can('settings') ? h('div', { class: 'acct-row' }, input, h('button', { class: 'btn', type: 'button', id: 'acct-myname-save', text: 'Renommer', onclick: save })) : null);
}

async function tokensSection(redraw) {
  let list = [];
  try { list = (await api('api/me/tokens')).tokens || []; } catch { return section('acct-tokens', "Jetons d'API", h('p', { class: 'dim', text: 'La liste des jetons n\'a pas pu être lue.' })); }
  const live = list.filter(t => !t.revoked_at);
  const label = h('input', { type: 'text', id: 'acct-token-label', maxlength: 60, placeholder: 'Extension Chrome, ordinateur portable', 'aria-label': 'Nom du jeton' });
  const shown = h('div', { id: 'acct-token-new', hidden: true });
  const create = async () => {
    const v = label.value.trim(); if (!v) { label.focus(); return; }
    try {
      const r = await send('POST', 'api/me/tokens', { label: v });
      const out = h('input', { type: 'text', readonly: true, id: 'acct-token-secret', value: r.secret, 'aria-label': 'Jeton (affiché une seule fois)' });
      shown.replaceChildren(h('p', { class: 'acct-once', text: 'Copiez ce jeton maintenant : il ne sera plus jamais affiché. Collez-le dans les réglages de l\'extension.' }),
        h('div', { class: 'acct-row' }, out, h('button', { class: 'btn primary', type: 'button', id: 'acct-token-copy', text: 'Copier', onclick: () => copy(r.secret, out, 'Jeton') })),
        h('button', { class: 'btn ghost small', type: 'button', text: "C'est noté", onclick: redraw }));
      shown.hidden = false; label.value = ''; out.select();
    } catch (e) { toast(errText(e, "Le jeton n'a pas pu être créé."), { error: true }); }
  };
  const row = t => h('li', { class: 'acct-li', 'data-token': t.id },
    h('div', {}, h('strong', { text: t.label }), h('span', { class: 'dim', text: ` ${t.prefix || ''}… · créé le ${day(t.created_at)}${t.last_used_at ? ` · servi le ${day(t.last_used_at)}` : ' · jamais servi'}${t.expires_at ? ` · expire le ${day(t.expires_at)}` : ''}` })),
    h('button', { class: 'btn ghost small', type: 'button', text: 'Révoquer', 'aria-label': `Révoquer le jeton ${t.label}`, onclick: async () => {
      try { await api(`api/me/tokens/${encodeURIComponent(t.id)}`, { method: 'DELETE' }); toast('Jeton révoqué.'); redraw(); } catch (e) { toast(errText(e, "Le jeton n'a pas pu être révoqué."), { error: true }); } } }));
  return section('acct-tokens', "Jetons d'API",
    h('p', { class: 'dim', text: "Un jeton permet à l'extension Chrome ou à un script d'envoyer des annonces en votre nom. Il ne donne pas accès aux réglages." }),
    live.length ? h('ul', { class: 'acct-list' }, ...live.map(row)) : h('p', { class: 'dim', id: 'acct-tokens-none', text: 'Aucun jeton actif.' }),
    can('write') ? h('div', { class: 'acct-row' }, label, h('button', { class: 'btn', type: 'button', id: 'acct-token-create', text: 'Créer un jeton', onclick: create })) : null,
    shown);
}

function membersSection(list, redraw) {
  if (!list) return section('acct-members', 'Membres', h('p', { class: 'dim', text: 'La liste des membres n\'a pas pu être lue.' }));
  const patch = async (id, body, ok) => {
    try {
      await send('PATCH', `api/household/members/${encodeURIComponent(id)}`, body); toast(ok);
      if (id === S.me && body.role) { location.reload(); return; }          // my own rights changed: the page starts again
      await reloadHousehold(); redraw();
    }
    catch (e) { toast(errText(e, "La modification n'a pas pu être enregistrée."), { error: true }); redraw(); }
  };
  const row = m => {
    const active = m.active !== false;
    const role = h('select', { 'aria-label': `Rôle de ${m.name}`, 'data-role-of': m.id, disabled: !active, onchange: e => patch(m.id, { role: e.target.value }, 'Rôle modifié.') },
      ...Object.entries(ROLE_LABEL).map(([v, t]) => h('option', { value: v, selected: v === m.role, text: t })));
    return h('li', { class: 'acct-li' + (active ? '' : ' off'), 'data-member': m.id },
      h('div', { class: 'acct-who' }, badge(m.id), h('div', {}, h('strong', { text: m.name || m.id }),
        h('span', { class: 'dim', text: [m.id === S.me ? 'vous' : '', m.email || '', !active ? 'désactivé' : m.claimed === false ? 'en attente de connexion' : m.last_seen_at ? `vu le ${day(m.last_seen_at)}` : ''].filter(Boolean).join(' · ') }))),
      h('div', { class: 'acct-actions' }, role,
        m.id === S.me ? null : h('button', { class: 'btn ghost small', type: 'button', text: active ? 'Désactiver' : 'Réactiver', 'aria-label': `${active ? 'Désactiver' : 'Réactiver'} ${m.name}`,
          onclick: () => patch(m.id, { disabled: active }, active ? 'Membre désactivé : ses sessions et jetons sont fermés.' : 'Membre réactivé.') })));
  };
  return section('acct-members', 'Membres', h('ul', { class: 'acct-list' }, ...list.map(row)),
    h('p', { class: 'dim', text: Object.entries(ROLE_HINT).map(([k, v]) => `${ROLE_LABEL[k]} : ${v}`).join(' ') }));
}

async function invitationsSection(all, redraw) {
  let list = [];
  try { list = (await api('api/household/invitations')).invitations || []; } catch { return section('acct-invites', 'Invitations', h('p', { class: 'dim', text: 'La liste des invitations n\'a pas pu être lue.' })); }
  const pending = list.filter(i => i.state === 'pending');
  const role = h('select', { id: 'acct-inv-role', 'aria-label': 'Rôle de la personne invitée' }, h('option', { value: 'member', text: 'Membre' }), h('option', { value: 'viewer', text: 'Lecture seule' }));
  const email = h('input', { type: 'email', id: 'acct-inv-email', maxlength: 254, placeholder: 'adresse e-mail (facultatif)', 'aria-label': 'Adresse e-mail de la personne invitée (facultatif)' });
  // an active member who never signed in (the second person of a migrated install, docs/ARCHITECTURE.md §4.2): the invitation can be tied to it
  const unclaimed = (all || []).filter(m => m.id !== S.me && m.active !== false && m.claimed === false);
  const tie = unclaimed.length ? h('select', { id: 'acct-inv-member', 'aria-label': 'Rattacher à un membre existant' }, h('option', { value: '', text: 'Nouveau membre' }),
    ...unclaimed.map(m => h('option', { value: m.id, text: `Rattacher à ${m.name || m.id}` }))) : null;
  const ttl = h('select', { id: 'acct-inv-ttl', 'aria-label': "Durée de validité du lien" }, h('option', { value: '24', text: 'valable 1 jour' }),
    h('option', { value: '72', text: 'valable 3 jours', selected: true }), h('option', { value: '168', text: 'valable 7 jours' }));
  const out = h('div', { id: 'acct-inv-new', hidden: true });
  const create = async () => {
    const body = { role: role.value, expires_in_hours: +ttl.value };
    if (email.value.trim()) body.email = email.value.trim();
    if (tie && tie.value) body.member_id = tie.value;
    try {
      const r = await send('POST', 'api/household/invitations', body);
      const link = h('input', { type: 'text', readonly: true, id: 'acct-inv-link', value: r.url, 'aria-label': "Lien d'invitation" });
      out.replaceChildren(h('p', { class: 'acct-once', text: `Envoyez ce lien à la personne invitée. Il sert une fois et expire le ${day(r.invitation && r.invitation.expires_at)}.` }),
        h('div', { class: 'acct-row' }, link, h('button', { class: 'btn primary', type: 'button', id: 'acct-inv-copy', text: 'Copier le lien', onclick: () => copy(r.url, link) })),
        h('button', { class: 'btn ghost small', type: 'button', text: 'Terminé', onclick: redraw }));
      out.hidden = false; link.select();
    } catch (e) { toast(errText(e, "L'invitation n'a pas pu être créée."), { error: true }); }
  };
  const row = i => h('li', { class: 'acct-li', 'data-invitation': i.id },
    h('div', {}, h('strong', { text: `${ROLE_LABEL[i.role] || i.role}${i.email ? ` · ${i.email}` : ''}${i.member_id ? ` · pour ${memberName(i.member_id)}` : ''}` }),
      h('span', { class: 'dim', text: ` créée le ${day(i.created_at)}, expire le ${day(i.expires_at)}` })),
    h('button', { class: 'btn ghost small', type: 'button', text: 'Révoquer', 'aria-label': "Révoquer l'invitation", onclick: async () => {
      try { await api(`api/household/invitations/${encodeURIComponent(i.id)}`, { method: 'DELETE' }); toast('Invitation révoquée.'); redraw(); }
      catch (e) { toast(errText(e, "L'invitation n'a pas pu être révoquée."), { error: true }); redraw(); } } }));
  return section('acct-invites', 'Invitations',
    pending.length ? h('ul', { class: 'acct-list' }, ...pending.map(row)) : h('p', { class: 'dim', id: 'acct-inv-none', text: 'Aucune invitation en attente.' }),
    h('div', { class: 'acct-row' }, role, email), h('div', { class: 'acct-row' }, tie, ttl, h('button', { class: 'btn', type: 'button', id: 'acct-inv-create', text: 'Créer un lien', onclick: create })),
    out);
}

// Every member's tokens (owner, docs/ARCHITECTURE.md §4.2): who sends listings in whose name, and a way to close one.
async function householdTokensSection(all, redraw) {
  let list = [];
  try { list = (await api('api/household/tokens')).tokens || []; } catch { return section('acct-hh-tokens', 'Jetons du foyer', h('p', { class: 'dim', text: 'La liste des jetons du foyer n\'a pas pu être lue.' })); }
  const live = list.filter(t => !t.revoked_at && t.member_id !== S.me);
  const name = id => { const m = (all || []).find(x => x.id === id); return m && m.name ? m.name : memberName(id); };
  const row = t => h('li', { class: 'acct-li', 'data-hh-token': t.id },
    h('div', { class: 'acct-who' }, badge(t.member_id), h('div', {}, h('strong', { text: `${name(t.member_id)} · ${t.label || 'jeton'}` }),
      h('span', { class: 'dim', text: `${t.prefix || ''}… · créé le ${day(t.created_at)}${t.last_used_at ? ` · servi le ${day(t.last_used_at)}` : ' · jamais servi'}` }))),
    h('button', { class: 'btn ghost small', type: 'button', text: 'Révoquer', 'aria-label': `Révoquer le jeton ${t.label || ''} de ${name(t.member_id)}`, onclick: async () => {
      try { await api(`api/household/tokens/${encodeURIComponent(t.id)}`, { method: 'DELETE' }); toast('Jeton révoqué.'); redraw(); }
      catch (e) { toast(errText(e, "Le jeton n'a pas pu être révoqué."), { error: true }); redraw(); } } }));
  return section('acct-hh-tokens', 'Jetons des autres membres',
    live.length ? h('ul', { class: 'acct-list' }, ...live.map(row)) : h('p', { class: 'dim', id: 'acct-hh-tokens-none', text: 'Aucun autre jeton actif dans le foyer.' }));
}

// ---- the household settings and the first-run wizard (settingsview.js, setupview.js). Loaded on demand; a page
// without them says so instead of failing. Only on a click: the page never fetches a module the server may not have.
export async function openModule(name, ctx) {
  let mod = null;
  try { mod = await import(`./${name}view.js`); } catch { mod = null; }
  const box = dialog(), body = box.querySelector('#account-body');
  body.replaceChildren(h('h2', { id: 'account-title', text: name === 'setup' ? 'Premiers réglages' : name === 'assistant' ? 'Assistant' : 'Réglages du foyer' }));
  openSheet(box);
  if (mod) {
    const root = h('div', { id: `${name}-root` }); body.append(root);
    // the wizard ends (« Terminer ») or is put off (« Je réglerai plus tard »): the dialog closes, the menu follows
    const close = why => { if (box.contains(root)) closeSheet(box); if (ctx && typeof ctx.closed === 'function') ctx.closed(why); };
    try { await mod.mount(root, name === 'setup' ? { ...ctx, close } : ctx); return; } catch { root.remove(); }
  }
  body.append(h('p', { id: `${name}-missing`, text: name === 'setup'
    ? "L'assistant de premiers réglages n'est pas encore disponible sur ce serveur. Les annonces restent consultables ; les destinations et critères s'ajouteront ici."
    : "La page des réglages du foyer n'est pas encore disponible sur ce serveur. Les membres, rôles, invitations et jetons se gèrent dans « Mon compte »." }));
}
