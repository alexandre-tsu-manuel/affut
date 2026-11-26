// Computes WCAG 2.x contrast ratios from the real tokens.css (both themes), checks the colour ramps
// under simulated colour-blindness, and writes contrast.json (read by build.mjs and the README table).
// Usage: node tools/contrast.mjs   (exit code 1 if a requirement fails)
import { readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const css = readFileSync(join(root, 'tokens.css'), 'utf8');

function block(startRe) {
  const m = startRe.exec(css);
  if (!m) throw new Error('block not found: ' + startRe);
  let i = css.indexOf('{', m.index + m[0].length - 1), depth = 0, j = i;
  for (; j < css.length; j++) { if (css[j] === '{') depth++; if (css[j] === '}' && --depth === 0) break; }
  const out = {};
  for (const d of css.slice(i + 1, j).matchAll(/(--[\w-]+)\s*:\s*([^;]+);/g)) out[d[1]] = d[2].trim();
  return out;
}
const light = block(/^:root\s*\{/m);
const darkMedia = block(/:root:not\(\[data-theme="light"\]\)\s*\{/);
const darkAttr = block(/^:root\[data-theme="dark"\]\s*\{/m);
const drift = Object.keys({ ...darkMedia, ...darkAttr }).filter(k => darkMedia[k] !== darkAttr[k]);
if (drift.length) { console.error('Dark blocks differ on: ' + drift.join(', ')); process.exit(1); }
const themes = { light, dark: { ...light, ...darkAttr } };

const hex = (t, name) => {
  let v = t[name];
  for (let n = 0; n < 5 && v && v.startsWith('var('); n++) v = t[v.slice(4, -1).trim()];
  if (!/^#[0-9a-f]{6}$/i.test(v || '')) throw new Error(`${name} is not a hex colour: ${v}`);
  return v;
};
const rgb = h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16) / 255);
const lin = c => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
const lum = h => { const [r, g, b] = rgb(h).map(lin); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
const ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); };

// [foreground, background, minimum, what it is]
const pairs = [
  ['--text', '--bg', 4.5, 'Texte courant sur la page'],
  ['--text', '--surface-1', 4.5, 'Texte courant sur une carte'],
  ['--text', '--surface-2', 4.5, 'Texte courant sur un fond creux'],
  ['--text', '--surface-3', 4.5, 'Texte courant sur un panneau flottant'],
  ['--text-2', '--bg', 4.5, 'Texte secondaire sur la page'],
  ['--text-2', '--surface-1', 4.5, 'Texte secondaire sur une carte'],
  ['--text-2', '--surface-2', 4.5, 'Texte secondaire sur un fond creux'],
  ['--text-3', '--bg', 4.5, 'Légende sur la page'],
  ['--text-3', '--surface-1', 4.5, 'Légende sur une carte'],
  ['--link', '--bg', 4.5, 'Lien sur la page'],
  ['--link', '--surface-1', 4.5, 'Lien sur une carte'],
  ['--on-brand', '--brand', 4.5, 'Texte du bouton principal'],
  ['--on-brand', '--brand-hover', 4.5, 'Texte du bouton principal survolé'],
  ['--on-accent', '--accent', 4.5, 'Texte sur fond ambre'],
  ['--accent-ink', '--surface-1', 4.5, 'Texte ambre sur une carte'],
  ['--accent-ink', '--accent-soft', 4.5, 'Texte ambre sur fond ambre pâle'],
  ['--brand', '--brand-soft', 4.5, 'Texte indigo sur fond indigo pâle'],
  ['--good', '--surface-1', 4.5, 'Bon score, texte sur une carte'],
  ['--good', '--good-soft', 4.5, 'Bon score, pastille'],
  ['--medium', '--surface-1', 4.5, 'Score moyen, texte sur une carte'],
  ['--medium', '--medium-soft', 4.5, 'Score moyen, pastille'],
  ['--bad', '--surface-1', 4.5, 'Mauvais score, texte sur une carte'],
  ['--bad', '--bad-soft', 4.5, 'Mauvais score, pastille'],
  ['--warning', '--surface-1', 4.5, 'Avertissement, texte sur une carte'],
  ['--warning', '--warning-soft', 4.5, 'Avertissement, pastille'],
  ['--info', '--surface-1', 4.5, 'Information, texte sur une carte'],
  ['--info', '--info-soft', 4.5, 'Information, pastille'],
  ['--brand-ink', '--bg', 3, 'Logo (traits) sur la page'],
  ['--brand-ink', '--surface-1', 3, 'Logo (traits) sur une carte'],
  ['--brand', '--bg', 3, 'Bouton, curseur, focus sur la page'],
  ['--brand', '--surface-1', 3, 'Bouton, curseur, focus sur une carte'],
  ['--border-strong', '--bg', 3, 'Contour de contrôle sur la page'],
  ['--border-strong', '--surface-1', 3, 'Contour de contrôle sur une carte'],
  ['--score-1', '--surface-1', 3, 'Jauge de score, niveau 1 sur une carte'],
  ['--score-2', '--surface-1', 3, 'Jauge de score, niveau 2 sur une carte'],
  ['--score-3', '--surface-1', 3, 'Jauge de score, niveau 3 sur une carte'],
  ['--score-4', '--surface-1', 3, 'Jauge de score, niveau 4 sur une carte'],
  ['--score-5', '--surface-1', 3, 'Jauge de score, niveau 5 sur une carte'],
  ['--zone-outline', '--bg', 3, 'Contour des zones de trajet'],
  // Informative only (min 0): zone fills are light by design and always carry the outline above.
  ['--zone-1', '--bg', 0, 'Zone 1 (aplat, toujours cernée)'],
  ['--zone-2', '--bg', 0, 'Zone 2 (aplat, toujours cernée)'],
  ['--zone-3', '--bg', 0, 'Zone 3 (aplat, toujours cernée)'],
  ['--zone-4', '--bg', 0, 'Zone 4 (aplat, toujours cernée)'],
  ['--zone-5', '--bg', 0, 'Zone 5 (aplat, toujours cernée)'],
  ['--accent', '--bg', 0, 'Point ambre du logo (jamais seul porteur de sens)'],
];

// ---- Colour-blindness: Machado et al. 2009 matrices (severity 1.0), applied in linear RGB ----
const CVD = {
  protan: [[0.152286, 1.052583, -0.204868], [0.114503, 0.786281, 0.099216], [-0.003882, -0.048116, 1.051998]],
  deutan: [[0.367322, 0.860646, -0.227968], [0.280085, 0.672501, 0.047413], [-0.011820, 0.042940, 0.968881]],
  tritan: [[1.255528, -0.076749, -0.178779], [-0.078411, 0.930809, 0.147602], [0.004733, 0.691367, 0.303900]],
};
const sim = (h, m) => { const c = rgb(h).map(lin); return m.map(r => Math.min(1, Math.max(0, r[0] * c[0] + r[1] * c[1] + r[2] * c[2]))); };
const toLab = ([r, g, b]) => {
  const X = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047, Y = 0.2126 * r + 0.7152 * g + 0.0722 * b, Z = (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883;
  const f = t => (t > 0.008856 ? Math.cbrt(t) : 7.787 * t + 16 / 116);
  return [116 * f(Y) - 16, 500 * (f(X) - f(Y)), 200 * (f(Y) - f(Z))];
};
const dE = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
const views = { normal: h => rgb(h).map(lin), protan: h => sim(h, CVD.protan), deutan: h => sim(h, CVD.deutan), tritan: h => sim(h, CVD.tritan) };

const ramps = {
  'Zones de trajet (5 pas)': ['--zone-1', '--zone-2', '--zone-3', '--zone-4', '--zone-5'],
  'Échelle de score (5 pas)': ['--score-1', '--score-2', '--score-3', '--score-4', '--score-5'],
  'Bon / moyen / mauvais': ['--good', '--medium', '--bad'],
};
const MIN_DE = 10; // adjacent steps must stay at least this far apart (CIE76) for every vision type

const result = { generated: 'node tools/contrast.mjs', themes: {}, ramps: {} };
let failed = 0;
for (const [name, t] of Object.entries(themes)) {
  result.themes[name] = pairs.map(([fg, bg, min, label]) => {
    const r = ratio(hex(t, fg), hex(t, bg));
    const pass = r >= min;
    if (!pass) failed++;
    return { fg, bg, fgHex: hex(t, fg), bgHex: hex(t, bg), ratio: Math.round(r * 100) / 100, min, pass, label };
  });
  result.ramps[name] = Object.entries(ramps).map(([label, steps]) => {
    const hs = steps.map(s => hex(t, s));
    const L = hs.map(h => toLab(views.normal(h))[0]);
    const mono = label.startsWith('Bon') ? null : L.every((v, i) => i === 0 || (v - L[i - 1]) * (L[1] - L[0]) > 0);
    const minDE = {};
    for (const [v, fn] of Object.entries(views)) {
      let m = Infinity;
      const labs = hs.map(h => toLab(fn(h)));
      const pairsIdx = label.startsWith('Bon') ? [[0, 1], [1, 2], [0, 2]] : labs.slice(1).map((_, i) => [i, i + 1]);
      for (const [a, b] of pairsIdx) m = Math.min(m, dE(labs[a], labs[b]));
      minDE[v] = Math.round(m * 10) / 10;
    }
    const pass = (mono === null || mono) && Object.values(minDE).every(v => v >= MIN_DE);
    if (!pass) failed++;
    return { label, steps, hex: hs, lightness: L.map(v => Math.round(v)), monotonic: mono, minDeltaE: minDE, pass };
  });
}
writeFileSync(join(root, 'contrast.json'), JSON.stringify(result, null, 2) + '\n');

for (const [name, rows] of Object.entries(result.themes)) {
  console.log(`\n== ${name} ==`);
  for (const r of rows) console.log(`${r.pass ? 'ok  ' : 'FAIL'} ${r.ratio.toFixed(2).padStart(5)}:1 (min ${r.min || '-'})  ${r.fg} ${r.fgHex} on ${r.bg} ${r.bgHex}  ${r.label}`);
  for (const r of result.ramps[name]) console.log(`${r.pass ? 'ok  ' : 'FAIL'} ${r.label}: L*=${r.lightness.join('>')} monotone=${r.monotonic} minDeltaE=${JSON.stringify(r.minDeltaE)}`);
}
console.log(failed ? `\n${failed} requirement(s) FAILED` : '\nAll requirements pass.');
process.exit(failed ? 1 : 0);
