// The account menu of the header and the "Mon compte" (My account) dialog (docs/ARCHITECTURE.md §3, §4.2).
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
import { t, locale } from './i18n.js';

const ROLES = ['owner', 'member', 'viewer'];
// The name of a role in the page's language (an unknown role is shown as it is).
export const roleLabel = r => (ROLES.includes(r) ? t(`accountview.role.${r}`) : r);
const roleHint = r => (ROLES.includes(r) ? t(`accountview.roleHint.${r}`) : '');
const $ = id => document.getElementById(id);
const day = iso => { if (!iso) return ''; const d = new Date(iso); return Number.isNaN(+d) ? '' : d.toLocaleDateString(locale(), { day: 'numeric', month: 'short', year: 'numeric' }); };
// The error codes of the server (detail) the page explains.
const ERR = new Set(['last_owner', 'invitation_used', 'too_many_tokens']);
const errText = (e, fallback) => (e && e.body && ERR.has(e.body.detail) ? t(`accountview.err.${e.body.detail}`) : fallback);

// A round badge with the member's initial, in the member's colour (CSS .m0 .. .m7).
export const badge = (id, extra = '') => h('i', { class: `ini ${memberClass(id)}${extra ? ' ' + extra : ''}`, 'aria-hidden': 'true', text: initial(id) });

// what: 'link' | 'token'
async function copy(text, input, what = 'link') {
  try { await navigator.clipboard.writeText(text); toast(t(`accountview.copied.${what}`)); }
  catch { if (input) { input.focus(); input.select(); } toast(t(`accountview.copyFailed.${what}`)); }
}

// ---- the header menu
// hooks: { settings(): open the household settings, account(): open the dialog }
export function drawMenu(hooks) {
  const btn = $('account-btn'), pop = $('account-pop'); if (!btn || !pop) return;
  const m = me(), id = m ? m.id : null;
  $('account-ini').className = `ini ${memberClass(id)}`; $('account-ini').textContent = id ? initial(id) : '?';
  $('account-name').textContent = id ? memberName(id) : t('accountview.menu.account');
  btn.setAttribute('aria-label', id ? t('accountview.menu.label', { name: memberName(id), role: roleLabel(m.role) }) : t('accountview.menu.account'));
  const lens = !can('score') && scorers().length ? h('label', { class: 'acct-field' }, h('span', { text: t('accountview.menu.lens') }),
    h('select', { id: 'acct-lens', onchange: e => setLens(e.target.value) }, ...scorers().map(x => h('option', { value: x.id, selected: x.id === S.profile, text: x.name || x.id })))) : null;
  const ps = peers();
  const peer = ps.length > 1 ? h('label', { class: 'acct-field' }, h('span', { text: t('accountview.menu.peer') }),
    h('select', { id: 'acct-peer', onchange: e => setPeer(e.target.value) }, ...ps.map(x => h('option', { value: x.id, selected: x.id === S.peer, text: x.name || x.id })))) : null;
  const item = (idv, text, fn) => h('button', { type: 'button', class: 'acct-item', id: idv, text, onclick: () => { pop.hidden = true; btn.setAttribute('aria-expanded', 'false'); fn(); } });
  pop.replaceChildren(
    h('div', { class: 'acct-who' }, badge(id), h('div', {}, h('strong', { text: id ? memberName(id) : t('accountview.menu.account') }),
      h('span', { class: 'dim', id: 'acct-role', text: m ? roleLabel(m.role) : '' }))),
    lens, peer, langRow(),
    !can('score') ? h('p', { class: 'dim acct-note', id: 'acct-readonly', text: t('accountview.menu.readonly') }) : null,
    item('acct-account', t('accountview.menu.myAccount'), hooks.account),
    can('settings') && setupPending() && hooks.setup ? item('acct-setup', t('accountview.menu.setup'), hooks.setup) : null,
    can('settings') ? item('acct-settings', t('accountview.menu.settings'), hooks.settings) : null,
    can('settings') && hooks.assistant ? item('acct-assistant', t('accountview.menu.assistant'), hooks.assistant) : null,
    S.meResp && S.meResp.via === 'session' ? item('acct-logout', t('accountview.menu.logout'), logout) : null);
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
  if (!said) toast(t('accountview.setupNotice'));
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
    h('button', { class: 'btn sheet-close', id: 'account-close', 'aria-label': t('common.close'), text: t('common.close'), onclick: () => closeSheet(dlg) }),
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
  body.replaceChildren(h('h2', { id: 'account-title', text: t('accountview.title') }), h('p', { class: 'dim', text: t('accountview.loading') }));
  openSheet(box);
  await drawAccount(body);
}
async function drawAccount(body) {
  const m = me(); if (!m) return;
  const redraw = () => drawAccount(body);
  const parts = [h('h2', { id: 'account-title', text: t('accountview.title') }), meSection(m, redraw)];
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
  const input = h('input', { type: 'text', id: 'acct-myname', value: m.name || '', maxlength: 40, 'aria-label': t('accountview.me.nameLabel') });
  const save = async () => { const v = input.value.trim(); if (!v || v === m.name) return;
    try { await renameMember(m.id, v); toast(t('accountview.me.saved')); redraw(); } catch (e) { toast(errText(e, t('accountview.me.failed')), { error: true }); } };
  return section('acct-me', t('accountview.me.title'),
    h('div', { class: 'acct-who' }, badge(m.id), h('div', {}, h('strong', { text: memberName(m.id) }),
      h('span', { class: 'dim', text: `${roleLabel(m.role)}${S.meResp && S.meResp.email ? ` · ${S.meResp.email}` : ''}` }))),
    h('p', { class: 'dim', text: roleHint(m.role) }),
    can('write') || can('settings') ? h('div', { class: 'acct-row' }, input, h('button', { class: 'btn', type: 'button', id: 'acct-myname-save', text: t('accountview.me.rename'), onclick: save })) : null);
}

async function tokensSection(redraw) {
  let list = [];
  try { list = (await api('api/me/tokens')).tokens || []; } catch { return section('acct-tokens', t('accountview.tokens.title'), h('p', { class: 'dim', text: t('accountview.tokens.readFailed') })); }
  const live = list.filter(tk => !tk.revoked_at);
  const label = h('input', { type: 'text', id: 'acct-token-label', maxlength: 60, placeholder: t('accountview.tokens.placeholder'), 'aria-label': t('accountview.tokens.nameLabel') });
  const shown = h('div', { id: 'acct-token-new', hidden: true });
  const create = async () => {
    const v = label.value.trim(); if (!v) { label.focus(); return; }
    try {
      const r = await send('POST', 'api/me/tokens', { label: v });
      const out = h('input', { type: 'text', readonly: true, id: 'acct-token-secret', value: r.secret, 'aria-label': t('accountview.tokens.secretLabel') });
      shown.replaceChildren(h('p', { class: 'acct-once', text: t('accountview.tokens.once') }),
        h('div', { class: 'acct-row' }, out, h('button', { class: 'btn primary', type: 'button', id: 'acct-token-copy', text: t('accountview.tokens.copy'), onclick: () => copy(r.secret, out, 'token') })),
        h('button', { class: 'btn ghost small', type: 'button', text: t('accountview.tokens.noted'), onclick: redraw }));
      shown.hidden = false; label.value = ''; out.select();
    } catch (e) { toast(errText(e, t('accountview.tokens.createFailed')), { error: true }); }
  };
  const row = tk => h('li', { class: 'acct-li', 'data-token': tk.id },
    h('div', {}, h('strong', { text: tk.label }), h('span', { class: 'dim', text: ` ${tk.prefix || ''}… · ${t('accountview.tokens.created', { date: day(tk.created_at) })}${tk.last_used_at ? ` · ${t('accountview.tokens.used', { date: day(tk.last_used_at) })}` : ` · ${t('accountview.tokens.neverUsed')}`}${tk.expires_at ? ` · ${t('accountview.tokens.expires', { date: day(tk.expires_at) })}` : ''}` })),
    h('button', { class: 'btn ghost small', type: 'button', text: t('accountview.tokens.revoke'), 'aria-label': t('accountview.tokens.revokeLabel', { label: tk.label }), onclick: async () => {
      try { await api(`api/me/tokens/${encodeURIComponent(tk.id)}`, { method: 'DELETE' }); toast(t('accountview.tokens.revoked')); redraw(); } catch (e) { toast(errText(e, t('accountview.tokens.revokeFailed')), { error: true }); } } }));
  return section('acct-tokens', t('accountview.tokens.title'),
    h('p', { class: 'dim', text: t('accountview.tokens.intro') }),
    live.length ? h('ul', { class: 'acct-list' }, ...live.map(row)) : h('p', { class: 'dim', id: 'acct-tokens-none', text: t('accountview.tokens.none') }),
    can('write') ? h('div', { class: 'acct-row' }, label, h('button', { class: 'btn', type: 'button', id: 'acct-token-create', text: t('accountview.tokens.create'), onclick: create })) : null,
    shown);
}

function membersSection(list, redraw) {
  if (!list) return section('acct-members', t('accountview.members.title'), h('p', { class: 'dim', text: t('accountview.members.readFailed') }));
  const patch = async (id, body, ok) => {
    try {
      await send('PATCH', `api/household/members/${encodeURIComponent(id)}`, body); toast(ok);
      if (id === S.me && body.role) { location.reload(); return; }          // my own rights changed: the page starts again
      await reloadHousehold(); redraw();
    }
    catch (e) { toast(errText(e, t('accountview.members.patchFailed')), { error: true }); redraw(); }
  };
  const row = m => {
    const active = m.active !== false;
    const role = h('select', { 'aria-label': t('accountview.members.roleOf', { name: m.name }), 'data-role-of': m.id, disabled: !active, onchange: e => patch(m.id, { role: e.target.value }, t('accountview.members.roleChanged')) },
      ...ROLES.map(v => h('option', { value: v, selected: v === m.role, text: roleLabel(v) })));
    return h('li', { class: 'acct-li' + (active ? '' : ' off'), 'data-member': m.id },
      h('div', { class: 'acct-who' }, badge(m.id), h('div', {}, h('strong', { text: m.name || m.id }),
        h('span', { class: 'dim', text: [m.id === S.me ? t('accountview.members.you') : '', m.email || '', !active ? t('accountview.members.disabled') : m.claimed === false ? t('accountview.members.unclaimed') : m.last_seen_at ? t('accountview.members.seen', { date: day(m.last_seen_at) }) : ''].filter(Boolean).join(' · ') }))),
      h('div', { class: 'acct-actions' }, role,
        m.id === S.me ? null : h('button', { class: 'btn ghost small', type: 'button', text: active ? t('accountview.members.disable') : t('accountview.members.enable'), 'aria-label': active ? t('accountview.members.disableLabel', { name: m.name }) : t('accountview.members.enableLabel', { name: m.name }),
          onclick: () => patch(m.id, { disabled: active }, active ? t('accountview.members.disabledToast') : t('accountview.members.enabledToast')) })));
  };
  return section('acct-members', t('accountview.members.title'), h('ul', { class: 'acct-list' }, ...list.map(row)),
    h('p', { class: 'dim', text: ROLES.map(k => t('accountview.roleHintLine', { role: roleLabel(k), hint: roleHint(k) })).join(' ') }));
}

async function invitationsSection(all, redraw) {
  let list = [];
  try { list = (await api('api/household/invitations')).invitations || []; } catch { return section('acct-invites', t('accountview.inv.title'), h('p', { class: 'dim', text: t('accountview.inv.readFailed') })); }
  const pending = list.filter(i => i.state === 'pending');
  const role = h('select', { id: 'acct-inv-role', 'aria-label': t('accountview.inv.roleLabel') }, h('option', { value: 'member', text: roleLabel('member') }), h('option', { value: 'viewer', text: roleLabel('viewer') }));
  const email = h('input', { type: 'email', id: 'acct-inv-email', maxlength: 254, placeholder: t('accountview.inv.emailPlaceholder'), 'aria-label': t('accountview.inv.emailLabel') });
  // an active member who never signed in (the second person of a migrated install, docs/ARCHITECTURE.md §4.2): the invitation can be tied to it
  const unclaimed = (all || []).filter(m => m.id !== S.me && m.active !== false && m.claimed === false);
  const tie = unclaimed.length ? h('select', { id: 'acct-inv-member', 'aria-label': t('accountview.inv.tieLabel') }, h('option', { value: '', text: t('accountview.inv.newMember') }),
    ...unclaimed.map(m => h('option', { value: m.id, text: t('accountview.inv.tieTo', { name: m.name || m.id }) }))) : null;
  const ttl = h('select', { id: 'acct-inv-ttl', 'aria-label': t('accountview.inv.ttlLabel') }, h('option', { value: '24', text: t('accountview.inv.ttl1') }),
    h('option', { value: '72', text: t('accountview.inv.ttl3'), selected: true }), h('option', { value: '168', text: t('accountview.inv.ttl7') }));
  const out = h('div', { id: 'acct-inv-new', hidden: true });
  const create = async () => {
    const body = { role: role.value, expires_in_hours: +ttl.value };
    if (email.value.trim()) body.email = email.value.trim();
    if (tie && tie.value) body.member_id = tie.value;
    try {
      const r = await send('POST', 'api/household/invitations', body);
      const link = h('input', { type: 'text', readonly: true, id: 'acct-inv-link', value: r.url, 'aria-label': t('accountview.inv.linkLabel') });
      out.replaceChildren(h('p', { class: 'acct-once', text: t('accountview.inv.once', { date: day(r.invitation && r.invitation.expires_at) }) }),
        h('div', { class: 'acct-row' }, link, h('button', { class: 'btn primary', type: 'button', id: 'acct-inv-copy', text: t('accountview.inv.copy'), onclick: () => copy(r.url, link) })),
        h('button', { class: 'btn ghost small', type: 'button', text: t('accountview.inv.done'), onclick: redraw }));
      out.hidden = false; link.select();
    } catch (e) { toast(errText(e, t('accountview.inv.createFailed')), { error: true }); }
  };
  const row = i => h('li', { class: 'acct-li', 'data-invitation': i.id },
    h('div', {}, h('strong', { text: `${roleLabel(i.role)}${i.email ? ` · ${i.email}` : ''}${i.member_id ? ` · ${t('accountview.inv.for', { name: memberName(i.member_id) })}` : ''}` }),
      h('span', { class: 'dim', text: ` ${t('accountview.inv.dates', { created: day(i.created_at), expires: day(i.expires_at) })}` })),
    h('button', { class: 'btn ghost small', type: 'button', text: t('accountview.tokens.revoke'), 'aria-label': t('accountview.inv.revokeLabel'), onclick: async () => {
      try { await api(`api/household/invitations/${encodeURIComponent(i.id)}`, { method: 'DELETE' }); toast(t('accountview.inv.revoked')); redraw(); }
      catch (e) { toast(errText(e, t('accountview.inv.revokeFailed')), { error: true }); redraw(); } } }));
  return section('acct-invites', t('accountview.inv.title'),
    pending.length ? h('ul', { class: 'acct-list' }, ...pending.map(row)) : h('p', { class: 'dim', id: 'acct-inv-none', text: t('accountview.inv.none') }),
    h('div', { class: 'acct-row' }, role, email), h('div', { class: 'acct-row' }, tie, ttl, h('button', { class: 'btn', type: 'button', id: 'acct-inv-create', text: t('accountview.inv.create'), onclick: create })),
    out);
}

// Every member's tokens (owner, docs/ARCHITECTURE.md §4.2): who sends listings in whose name, and a way to close one.
async function householdTokensSection(all, redraw) {
  let list = [];
  try { list = (await api('api/household/tokens')).tokens || []; } catch { return section('acct-hh-tokens', t('accountview.hhTokens.readFailedTitle'), h('p', { class: 'dim', text: t('accountview.hhTokens.readFailed') })); }
  const live = list.filter(tk => !tk.revoked_at && tk.member_id !== S.me);
  const name = id => { const m = (all || []).find(x => x.id === id); return m && m.name ? m.name : memberName(id); };
  const row = tk => h('li', { class: 'acct-li', 'data-hh-token': tk.id },
    h('div', { class: 'acct-who' }, badge(tk.member_id), h('div', {}, h('strong', { text: `${name(tk.member_id)} · ${tk.label || t('accountview.hhTokens.token')}` }),
      h('span', { class: 'dim', text: `${tk.prefix || ''}… · ${t('accountview.tokens.created', { date: day(tk.created_at) })}${tk.last_used_at ? ` · ${t('accountview.tokens.used', { date: day(tk.last_used_at) })}` : ` · ${t('accountview.tokens.neverUsed')}`}` }))),
    h('button', { class: 'btn ghost small', type: 'button', text: t('accountview.tokens.revoke'), 'aria-label': t('accountview.hhTokens.revokeLabel', { label: tk.label || '', name: name(tk.member_id) }), onclick: async () => {
      try { await api(`api/household/tokens/${encodeURIComponent(tk.id)}`, { method: 'DELETE' }); toast(t('accountview.tokens.revoked')); redraw(); }
      catch (e) { toast(errText(e, t('accountview.tokens.revokeFailed')), { error: true }); redraw(); } } }));
  return section('acct-hh-tokens', t('accountview.hhTokens.title'),
    live.length ? h('ul', { class: 'acct-list' }, ...live.map(row)) : h('p', { class: 'dim', id: 'acct-hh-tokens-none', text: t('accountview.hhTokens.none') }));
}

// ---- the household settings and the first-run wizard (settingsview.js, setupview.js). Loaded on demand; a page
// without them says so instead of failing. Only on a click: the page never fetches a module the server may not have.
export async function openModule(name, ctx) {
  let mod = null;
  try { mod = await import(`./${name}view.js`); } catch { mod = null; }
  const box = dialog(), body = box.querySelector('#account-body');
  body.replaceChildren(h('h2', { id: 'account-title', text: name === 'setup' ? t('accountview.module.setup') : name === 'assistant' ? t('accountview.module.assistant') : t('accountview.module.settings') }));
  openSheet(box);
  if (mod) {
    const root = h('div', { id: `${name}-root` }); body.append(root);
    // the wizard ends (« Terminer ») or is put off (« Je réglerai plus tard »): the dialog closes, the menu follows
    const close = why => { if (box.contains(root)) closeSheet(box); if (ctx && typeof ctx.closed === 'function') ctx.closed(why); };
    try { await mod.mount(root, name === 'setup' ? { ...ctx, close } : ctx); return; } catch { root.remove(); }
  }
  body.append(h('p', { id: `${name}-missing`, text: name === 'setup' ? t('accountview.missing.setup') : t('accountview.missing.other') }));
}
