// Copy of ~/.claude/snippets/glossary-hover.js as an ES module (same code, exports instead of module.exports).
// Owner rule (1/11/2026): a hover must never show raw markup like "What <abbr class=". That bug came from wrapping terms
// one after another over HTML already modified: a term found inside another term's inserted definition got wrapped there.
// The fix: ONE pass over the PLAIN text with one alternation of every term (longest first); everything inserted is
// escaped and never scanned again. Usage: gloss(plainText, {term: definition}) -> safe HTML string.
import { region, kind } from './household.js';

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
// the map. Definitions deliberately mention other terms (DPE, LLI, Pinel, CC, HC...): the single-pass wrapper never
// rescans what it inserted, so they stay plain text inside the hover.
export const BASE_GLOSSARY = Object.freeze({
  'CC': "Charges comprises : loyer plus provision pour charges.",
  'HC': "Hors charges : le loyer seul. Les plafonds de loyer portent sur ce montant, pas sur le loyer CC.",
  'traversant': "Appartement ouvert sur deux façades opposées : il se ventile la nuit, ce qui aide en été à défaut de climatisation.",
  'censurées': "Annonces encore en ligne à la fin de l'observation : on sait seulement qu'elles ont tenu au moins ce temps. Elles ne comptent pas comme retirées.",
  'Kaplan-Meier': "Estimation de la part d'annonces encore en ligne après N jours, qui tient compte des annonces censurées.",
  'médiane': "Durée au bout de laquelle la moitié des annonces ont été retirées.",
  'seuils': "Coupes franches : une annonce qui en franchit une est exclue du classement, quel que soit son score.",
});
export const PACK_GLOSSARY = Object.freeze({
  fr: Object.freeze({
    'DPE': "Diagnostic de performance énergétique, lettre de A (sobre) à G. Sert ici d'indice de confort d'été quand il n'y a pas de climatisation.",
    'LLI': "Logement locatif intermédiaire : loyer hors charges plafonné au barème Pinel, réservé aux ménages sous un plafond de ressources.",
    'Pinel': "Dispositif fiscal : le loyer hors charges est plafonné selon la zone et la surface. Le LLI applique les mêmes plafonds.",
  }),
});
// Lot H, buy: the terms of a purchase, used only while the household buys; the rent terms (CC, HC, LLI, Pinel) are then
// left out. Definitions mention other terms on purpose (VEFA, apport, viager...), like those above.
export const BUY_GLOSSARY = Object.freeze({
  'frais de notaire': "Droits et taxes payés à l'achat : environ 7,5 % du prix dans l'ancien, 2,5 % dans le neuf (VEFA). Ils s'ajoutent au prix ; l'apport les couvre souvent.",
  'VEFA': "Vente en l'état futur d'achèvement : achat sur plan d'un logement neuf. Les frais de notaire y sont réduits.",
  'apport': "Somme payée sans emprunter : elle réduit le capital du prêt, donc la mensualité. Elle couvre souvent les frais de notaire.",
  'mensualité': "Remboursement de chaque mois d'un prêt à taux fixe, hors assurance emprunteur. Elle dépend du capital emprunté (prix plus frais de notaire, moins l'apport), du taux et de la durée.",
  'assurance emprunteur': "Assurance exigée par la banque, comptée ici en pourcentage annuel du capital emprunté et ajoutée à la mensualité.",
  'taxe foncière': "Impôt annuel du propriétaire, compté par mois dans le coût estimé. Souvent absente des annonces : elle reste alors inconnue.",
  'copropriété': "Bâtiment partagé entre plusieurs propriétaires : ses charges (entretien, syndic) entrent dans le coût par mois estimé, à côté de la taxe foncière.",
  'viager': "Vente où l'acheteur verse un bouquet puis une rente au vendeur, qui garde souvent l'usage du logement. Exclu par défaut, comme la nue-propriété.",
  'nue-propriété': "Achat des murs sans l'usage du logement, qui reste à l'usufruitier pendant une durée fixée. Exclue par défaut, comme le viager.",
});
const RENT_TERMS = ['CC', 'HC', 'LLI', 'Pinel'];
const LINE_TIP = "Ligne de transport mise en avant sur la carte : elle dessert les destinations du foyer.";
// The glossary in use (rebuilt in place by setGlossary). Until the household is read: the generic terms and the `fr`
// pack (the default region's).
export const GLOSSARY = {};
// region: the household's region (api/household `region`: {packs, map: {emphasis_lines}}). A line's name never
// replaces a term already defined.
// dealKind: 'buy' swaps the rent terms for BUY_GLOSSARY; anything else (the default) builds the glossary as before.
export function setGlossary(region, dealKind = 'rent') {
  for (const k of Object.keys(GLOSSARY)) delete GLOSSARY[k];
  Object.assign(GLOSSARY, BASE_GLOSSARY);
  const packs = region && Array.isArray(region.packs) ? region.packs : ['fr'];
  for (const p of packs) Object.assign(GLOSSARY, PACK_GLOSSARY[p] || {});
  if (dealKind === 'buy') { for (const k of RENT_TERMS) delete GLOSSARY[k]; Object.assign(GLOSSARY, BUY_GLOSSARY); }
  const lines = region && region.map && Array.isArray(region.map.emphasis_lines) ? region.map.emphasis_lines : [];
  for (const name of lines) if (typeof name === 'string' && name.trim() && !(name.trim() in GLOSSARY)) GLOSSARY[name.trim()] = LINE_TIP;
  return GLOSSARY;
}
setGlossary(null);

// The glossary of the household read last (household.js region()), rebuilt when the region changes.
let synced, syncedKind = 'rent';
function current() { const r = region(), k = kind(); if (r !== synced || k !== syncedKind) { synced = r; syncedKind = k; setGlossary(r, k); } return GLOSSARY; }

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
    const r = a.getBoundingClientRect(), t = tip.getBoundingClientRect();
    let x = Math.max(8, Math.min(r.left, window.innerWidth - t.width - 8));
    let y = r.bottom + 6;
    if (y + t.height > window.innerHeight - 8) y = Math.max(8, r.top - t.height - 6);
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
