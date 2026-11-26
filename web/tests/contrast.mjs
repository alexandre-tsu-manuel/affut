// Computes WCAG contrast ratios for the palette: brand tokens (static/brand/tokens.css) plus the app's own additions (static/css/app.css), in both themes.
// Run: node tests/contrast.mjs   (exit 1 when a pair is under its floor)
import { readFileSync } from 'node:fs';
const read = f => readFileSync(new URL(f, import.meta.url), 'utf8');
const block = s => Object.fromEntries([...s.matchAll(/--([\w-]+):\s*(#[0-9a-fA-F]{6})\b/g)].map(m => [m[1], m[2]]));
const split = css => { const i = css.indexOf('@media (prefers-color-scheme: dark)'); const rest = css.slice(i); const j = rest.search(/:root\[data-theme="dark"\]|@media \(max-width/); return [block(css.slice(0, i)), block(rest.slice(0, j))]; };
const [bl, bd] = split(read('../static/brand/tokens.css'));       // brand tokens
const [al, ad] = split(read('../static/css/app.css'));            // the few values the app adds
const light = { ...bl, ...al }, dark = { ...bl, ...bd, ...al, ...ad };
const lum = hex => { const c = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255).map(v => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)); return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]; };
export const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };
// [foreground, background, floor, what]
const PAIRS = [
  ['text', 'bg', 4.5, 'texte sur la page'], ['text', 'surface-1', 4.5, 'texte sur une carte'], ['text-2', 'surface-1', 4.5, 'texte secondaire sur une carte'],
  ['text-2', 'bg', 4.5, 'texte secondaire sur la page'], ['text-2', 'surface-2', 4.5, 'texte secondaire sur badge neutre'],
  ['text-3', 'surface-1', 4.5, 'texte discret sur une carte'], ['text-3', 'bg', 4.5, 'texte discret sur la page'],
  ['link', 'surface-1', 4.5, 'lien sur une carte'], ['link', 'bg', 4.5, 'lien sur la page'], ['on-brand', 'brand', 4.5, 'bouton principal'],
  ['good', 'good-soft', 4.5, 'badge favorable'], ['warning', 'warning-soft', 4.5, 'badge attention'],
  ['bad', 'bad-soft', 4.5, 'badge défavorable'], ['info', 'info-soft', 4.5, 'badge information et case cochée'],
  ['accent-ink', 'accent-soft', 3, 'étoile favori (marque)'], ['bg', 'text', 4.5, 'toast et infobulle'], ['bad-soft', 'bad', 4.5, "toast d'erreur"],
  ['warning', 'surface-1', 4.5, 'état « non enregistré »'],
  ['border-strong', 'surface-1', 3, 'bord des champs'], ['brand', 'surface-1', 3, 'curseur, focus, marque active'], ['brand', 'score-track', 3, 'curseur sur sa piste'],
  ['score-1', 'surface-1', 3, 'score bande 1 (anneau)'], ['score-2', 'surface-1', 3, 'score bande 2'], ['score-3', 'surface-1', 3, 'score bande 3'],
  ['score-4', 'surface-1', 3, 'score bande 4'], ['score-5', 'surface-1', 3, 'score bande 5'],
  ['rer-a', 'surface-1', 4.5, 'pastille RER A'], ['surface-1', 'line-j', 4.5, 'pastille ligne J'],
  ['zone-outline', 'bg', 3, 'contour et libellé des zones de trajet'], ['good', 'bg', 3, 'zones de marche'],
  ['series-1', 'surface-1', 3, 'graphique série 1'], ['series-2', 'surface-1', 3, 'graphique série 2'],
  ['gold-text', 'surface-1', 4.5, 'chiffre du score en or (85 et plus)'], ['gold-text', 'surface-3', 4.5, 'chiffre en or dans une fiche ou une liste flottante'], ['gold-1', 'surface-1', 3, 'arc du score en or, ton sombre'], ['gold-2', 'surface-1', 3, 'arc du score en or, ton moyen'],
  ['text', 'brand-soft', 4.5, 'puce de filtre actif et classe DPE retenue'], ['on-accent', 'accent', 4.5, 'compteur de filtres actifs'], ['text-2', 'surface-3', 4.5, 'texte du panneau des filtres'],
  ['text-3', 'surface-3', 4.5, 'aide et compteurs du panneau des filtres'], ['link', 'bg', 4.5, '« Tout effacer »'], ['border-strong', 'surface-3', 3, 'bord des cases et des classes DPE'],
];
let bad = 0;
for (const [name, t] of [['clair', light], ['sombre', dark]]) {
  console.log(`\nThème ${name}`);
  for (const [fg, bg, floor, what] of PAIRS) {
    const r = ratio(t[fg], t[bg]);
    if (r < floor) bad++;
    console.log(`  ${r < floor ? 'ÉCHEC' : 'ok   '} ${r.toFixed(2).padStart(5)}:1 (min ${floor}) ${what}: ${fg} ${t[fg]} sur ${bg} ${t[bg]}`);
  }
}
if (bad) { console.error(`\n${bad} paire(s) sous le seuil`); process.exit(1); }
