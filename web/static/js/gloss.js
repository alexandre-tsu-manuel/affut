// Copy of ~/.claude/snippets/glossary-hover.js as an ES module (same code, exports instead of module.exports).
// Owner rule (1/11/2026): a hover must never show raw markup like "What <abbr class=". That bug came from wrapping terms
// one after another over HTML already modified: a term found inside another term's inserted definition got wrapped there.
// The fix: ONE pass over the PLAIN text with one alternation of every term (longest first); everything inserted is
// escaped and never scanned again. Usage: gloss(plainText, {term: definition}) -> safe HTML string.
import { region, kind } from './household.js';
import { t, getLang } from './i18n.js';

export function escHtml(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
export function gloss(text, glossary, cls) {
  const keys = Object.keys(glossary || {}).filter(Boolean).sort((a, b) => b.length - a.length);
  const src = String(text == null ? '' : text);
  if (!keys.length) return escHtml(src);
  const re = new RegExp('(^|[^\\p{L}\\p{N}_])(' + keys.map(k => k.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|') + ')(?![\\p{L}\\p{N}_])', 'gu');
  let out = '', last = 0, m;
  while ((m = re.exec(src))) {
    const at = m.index + m[1].length;
    out += escHtml(src.slice(last, at)) + `<abbr class="${cls || 'ac'}" tabindex="0" data-tip="${escHtml(glossary[m[2]])}">${escHtml(m[2])}</abbr>`;
    last = at + m[2].length;
    re.lastIndex = last;
  }
  return out + escHtml(src.slice(last));
}
// checkGloss(html): throws if any attribute value holds markup or a glossary tag is nested in another; run it in tests.
export function checkGloss(html) {
  for (const m of String(html).matchAll(/data-tip="([^"]*)"/g)) if (/[<>]/.test(m[1])) throw new Error('markup inside a hover: ' + m[1].slice(0, 80));
  if (/<abbr[^>]*>(?:(?!<\/abbr>).)*<abbr/s.test(html)) throw new Error('a glossary term nested in another');
  return true;
}

// The dashboard's glossary: generic terms, plus those of the active packs, plus the lines the region puts forward on
// the map. The terms and their definitions come from the catalogue of the active language (gloss.<set>.<id>.term and
// .def): in English the terms are the words the English texts use ("incl. charges", "median"...). Definitions
// deliberately mention other terms (DPE, LLI, Pinel, CC, HC...): the single-pass wrapper never rescans what it
// inserted, so they stay plain text inside the hover.
const BASE_IDS = ['cc', 'hc', 'dualAspect', 'censored', 'kaplanMeier', 'median', 'hardLimits'];
const PACK_IDS = { fr: ['dpe', 'lli', 'pinel'] };
// Buy: the terms of a purchase, used only while the household buys; the rent terms (CC, HC, LLI, Pinel) are then
// left out. Definitions mention other terms on purpose (VEFA, down payment, viager...), like those above.
const BUY_IDS = ['notaryFees', 'vefa', 'downPayment', 'monthlyRepayment', 'borrowerInsurance', 'propertyTax', 'coOwnership', 'viager', 'bareOwnership'];
const RENT_IDS = [['base', 'cc'], ['base', 'hc'], ['pack.fr', 'lli'], ['pack.fr', 'pinel']];
const build = (set, ids) => Object.freeze(Object.fromEntries(ids.map(id => [t(`gloss.${set}.${id}.term`), t(`gloss.${set}.${id}.def`)])));
export const baseGlossary = () => build('base', BASE_IDS);
export const packGlossary = pack => build(`pack.${pack}`, PACK_IDS[pack] || []);
export const buyGlossary = () => build('buy', BUY_IDS);
// The glossaries in the language of the page (they do not change while the page is shown).
export const BASE_GLOSSARY = baseGlossary();
export const PACK_GLOSSARY = Object.freeze({ fr: packGlossary('fr') });
export const BUY_GLOSSARY = buyGlossary();
const lineTip = () => t('gloss.lineTip');
// The glossary in use (rebuilt in place by setGlossary). Until the household is read: the generic terms and the `fr`
// pack (the default region's).
export const GLOSSARY = {};
// region: the household's region (api/household `region`: {packs, map: {emphasis_lines}}). A line's name never
// replaces a term already defined.
// dealKind: 'buy' swaps the rent terms for the buy glossary; anything else (the default) builds the glossary as before.
export function setGlossary(region, dealKind = 'rent') {
  for (const k of Object.keys(GLOSSARY)) delete GLOSSARY[k];
  Object.assign(GLOSSARY, baseGlossary());
  const packs = region && Array.isArray(region.packs) ? region.packs : ['fr'];
  for (const p of packs) Object.assign(GLOSSARY, packGlossary(p));
  if (dealKind === 'buy') { for (const [set, id] of RENT_IDS) delete GLOSSARY[t(`gloss.${set}.${id}.term`)]; Object.assign(GLOSSARY, buyGlossary()); }
  const lines = region && region.map && Array.isArray(region.map.emphasis_lines) ? region.map.emphasis_lines : [];
  for (const name of lines) if (typeof name === 'string' && name.trim() && !(name.trim() in GLOSSARY)) GLOSSARY[name.trim()] = lineTip();
  return GLOSSARY;
}
setGlossary(null);

// The glossary of the household read last (household.js region()), rebuilt when the region changes.
let synced, syncedKind = 'rent', syncedLang = getLang();
function current() { const r = region(), k = kind(), l = getLang(); if (r !== synced || k !== syncedKind || l !== syncedLang) { synced = r; syncedKind = k; syncedLang = l; setGlossary(r, k); } return GLOSSARY; }

// Wrap the glossary terms of an element holding PLAIN text. Runs once per element, never on wrapped nodes.
export function glossElement(el) {
  if (!el || el.dataset.glossed) return;
  const html = gloss(el.textContent, current());
  checkGloss(html);
  el.innerHTML = html;
  el.dataset.glossed = '1';
}

// One floating tooltip for every abbr.ac; the definition is set with textContent.
export function installTips(tip) {
  const show = a => {
    tip.textContent = a.dataset.tip || '';
    tip.hidden = false;
    const r = a.getBoundingClientRect(), tb = tip.getBoundingClientRect();
    let x = Math.max(8, Math.min(r.left, window.innerWidth - tb.width - 8));
    let y = r.bottom + 6;
    if (y + tb.height > window.innerHeight - 8) y = Math.max(8, r.top - tb.height - 6);
    tip.style.left = x + 'px'; tip.style.top = y + 'px';
  };
  const hide = () => { tip.hidden = true; };
  const target = e => (e.target && e.target.closest ? e.target.closest('abbr.ac') : null);
  document.addEventListener('mouseover', e => { const a = target(e); if (a) show(a); });
  document.addEventListener('mouseout', e => { if (target(e)) hide(); });
  document.addEventListener('focusin', e => { const a = target(e); if (a) show(a); });
  document.addEventListener('focusout', e => { if (target(e)) hide(); });
  document.addEventListener('click', e => { const a = target(e); if (a) show(a); else hide(); });
  window.addEventListener('scroll', hide, true);
}
