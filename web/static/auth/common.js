// Shared by the login pages: the relative root of the application, the texts of the page in its language
// (static/js/i18n.js, the language the server wrote in <html lang>), the language switch and the provider buttons.
// Text is always inserted with textContent (never markup).
import { t, applyStatic, getLang, LANGS, LANG_NAMES } from '../js/i18n.js';

export { t };
export const root = document.body.dataset.root || '';

// The switch: a cookie the server reads (dash/lang.py) before the browser's language, then the page again.
function langSwitch(nav) {
  if (!nav) return;
  const path = new URL(root || './', location.href).pathname;
  nav.replaceChildren(...LANGS.map(code => {
    const b = document.createElement('button');
    b.type = 'button';
    b.lang = code;
    b.textContent = LANG_NAMES[code];
    b.setAttribute('aria-pressed', code === getLang() ? 'true' : 'false');
    b.addEventListener('click', () => {
      if (code === getLang()) return;
      document.cookie = `affut_lang=${code}; path=${path}; max-age=${400 * 86400}; samesite=lax`;
      location.reload();
    });
    return b;
  }));
}
applyStatic(document);
langSwitch(document.getElementById('langs'));

export function providerButtons(list, providers, next) {
  list.replaceChildren();
  for (const p of providers) {
    const li = document.createElement('li');
    const a = document.createElement('a');
    a.className = 'btn';
    let href = root + 'auth/login/' + encodeURIComponent(p.id);
    if (next) href += '?next=' + encodeURIComponent(next);
    a.href = href;
    a.textContent = t('auth.continueWith', { provider: p.label });
    li.append(a);
    list.append(li);
  }
}
