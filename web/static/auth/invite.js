// auth/invite and auth/bootstrap: the invitation is in the fragment (#t=afi_…), never sent in a URL. It is removed
// from the address bar at once, checked by POST auth/invite/accept (not consumed: the login that follows consumes it).
import { root, providerButtons, t } from './common.js';

const status = document.getElementById('status');
const title = document.getElementById('title');
const form = document.getElementById('claim-form');
const claim = document.getElementById('claim');
const list = document.getElementById('providers');
const token = new URLSearchParams(location.hash.slice(1)).get('t');
history.replaceState(null, '', location.pathname + location.search);
const REASONS = ['used', 'revoked', 'expired', 'unknown'];
const reasonText = r => t(`auth.invite.reason.${REASONS.includes(r) ? r : 'unknown'}`);

function fail(text) {
  title.textContent = t('auth.invite.invalid');
  status.textContent = text;
  status.className = 'error';
  form.hidden = true;
  list.hidden = true;
}

function accept(memberId) {
  const body = { token };
  if (memberId) body.member_id = memberId;
  return fetch(root + 'auth/invite/accept', {
    method: 'POST', credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' }, body: JSON.stringify(body),
  }).then(r => r.json().then(d => ({ ok: r.ok, status: r.status, d })));
}

function showProviders(d) {
  status.textContent = t(`auth.invite.signIn.${['owner', 'member', 'viewer'].includes(d.role) ? d.role : 'member'}`);
  document.getElementById('restricted').hidden = !d.email_restricted;
  form.hidden = true;
  providerButtons(list, d.providers || [], null);
  list.hidden = false;
}

if (!token) fail(reasonText('unknown'));
else {
  accept(null).then(({ ok, status: code, d }) => {
    if (!ok) { fail(code === 429 ? t('common.tooMany') : reasonText(d.reason)); return; }
    if (!d.bootstrap || !(d.claimable || []).length) { showProviders(d); return; }
    title.textContent = t('auth.invite.firstOwner');
    status.textContent = t('auth.invite.makesOwner');
    const options = [...d.claimable, { id: 'new', name: t('auth.invite.newMember') }];
    options.forEach((m, i) => {
      const label = document.createElement('label');
      const input = document.createElement('input');
      input.type = 'radio'; input.name = 'member'; input.value = m.id; input.checked = i === 0;
      const span = document.createElement('span');
      span.textContent = m.name;
      label.append(input, span);
      claim.append(label);
    });
    form.hidden = false;
    form.addEventListener('submit', ev => {
      ev.preventDefault();
      const chosen = form.querySelector('input[name=member]:checked');
      accept(chosen && chosen.value !== 'new' ? chosen.value : null).then(({ ok: ok2, d: d2 }) => {
        if (!ok2) { fail(reasonText(d2.reason)); return; }
        showProviders(d2);
      });
    });
  }).catch(() => fail(t('common.serverDown')));
}
