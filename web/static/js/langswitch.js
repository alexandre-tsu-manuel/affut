// The choice of language in the account menu: stored for the member (PATCH api/household/members/{me} language,
// read back by the server when it serves the page, dash/lang.py), then the page again in that language.
import { h } from './util.js';
import { t, getLang, LANGS, LANG_NAMES } from './i18n.js';
import { S, send } from './store.js';
import { toast } from './ui.js';

export async function chooseLanguage(code) {
  if (!LANGS.includes(code) || code === getLang()) return;
  const m = S.meResp && S.meResp.member;
  if (m && m.id && S.meResp.via === 'session') {
    try { await send('PATCH', `api/household/members/${encodeURIComponent(m.id)}`, { language: code }); }
    catch { toast(t('lang.failed'), { error: true }); return; }
  } else {
    // no session of a member (a token): the cookie alone, as on the login pages
    const path = new URL('./', location.href).pathname;
    document.cookie = `affut_lang=${code}; path=${path}; max-age=${400 * 86400}; samesite=lax`;
  }
  toast(t('lang.saving'));
  location.reload();
}

// Two buttons, each language written in its own words.
export function langRow() {
  return h('div', { class: 'acct-field acct-lang', id: 'acct-lang' },
    h('span', { id: 'acct-lang-label', text: t('lang.label') }),
    h('div', { class: 'seg', role: 'group', 'aria-labelledby': 'acct-lang-label' }, LANGS.map(code =>
      h('button', { type: 'button', lang: code, 'data-lang': code, 'aria-pressed': code === getLang() ? 'true' : 'false', text: LANG_NAMES[code],
        onclick: () => chooseLanguage(code) }))));
}
