// Stamps the standalone SVG files and index.html from the hand-written sources:
//   logo.js (geometry, animation CSS, BRAND.name), tokens.css, contrast.json, tools/index.template.html
// Usage: node tools/contrast.mjs && node tools/build.mjs   (then tools/render.py for the PNG icons)
import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { BRAND, LOGO_CSS, wordmarkSVG } from '../logo.js';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const read = f => readFileSync(join(root, f), 'utf8');
const write = (f, s) => { mkdirSync(dirname(join(root, f)), { recursive: true }); writeFileSync(join(root, f), s.trim() + '\n'); console.log('wrote', f); };

const INK = '#2A2473', INK_ON_DARK = '#E4E1FF', DOT = '#FFB000', DOT_ON_DARK = '#FFBE2E', NIGHT = '#2A2473', ON_NIGHT = '#F3F1FF';
const HEAD = `<!-- ${BRAND.name} — hand-written mark, 64 px grid, 7 px strokes. Geometry lives in logo.js. -->`;

/* ---- static symbol ---- */
const symbol = (ink, dot, extra = '') => `
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" fill="none" stroke="${ink}" stroke-width="7" stroke-linecap="round" stroke-linejoin="round"${extra}>
  ${HEAD}
  <title>${BRAND.name}</title>
  <path d="M8 24 32 6l24 18"/>
  <path d="M14 31v8a18 18 0 0 0 36 0v-8"/>
  <circle cx="32" cy="39" r="6.5" fill="${dot}" stroke="none"/>
</svg>`;
write('logo/symbol.svg', symbol(INK, DOT));
write('logo/symbol-on-dark.svg', symbol(INK_ON_DARK, DOT_ON_DARK));
write('logo/symbol-mono.svg', symbol('currentColor', 'currentColor', ' color="#000"'));
write('logo/symbol-mono-white.svg', symbol('#FFFFFF', '#FFFFFF'));

/* ---- lockup: symbol + wordmark ---- */
const wm = wordmarkSVG();
const wmPlain = wm.markup.replace(/ class="[^"]*"/g, '').replace(/<\/?g>/g, '').replace(/></g, '>\n    <').trim();
const lockup = (ink, dot, extra = '') => `
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${82 + wm.width + 2} 64" fill="none" stroke="${ink}" stroke-width="7" stroke-linecap="round" stroke-linejoin="round"${extra}>
  ${HEAD}
  <title>${BRAND.name}</title>
  <path d="M8 24 32 6l24 18"/>
  <path d="M14 31v8a18 18 0 0 0 36 0v-8"/>
  <circle cx="32" cy="39" r="6.5" fill="${dot}" stroke="none"/>
  <g transform="translate(82 0)" stroke-width="6"${wm.markup.includes('<text') ? ` fill="${ink}" stroke="none"` : ''}>
    ${wmPlain}
  </g>
</svg>`;
write('logo/lockup.svg', lockup(INK, DOT));
write('logo/lockup-on-dark.svg', lockup(INK_ON_DARK, DOT_ON_DARK));
write('logo/lockup-mono.svg', lockup('currentColor', 'currentColor', ' color="#000"'));
write('logo/lockup-mono-white.svg', lockup('#FFFFFF', '#FFFFFF'));

/* ---- app icons ---- */
// icon: rounded tile. maskable: full-bleed square, mark inside the 80 % safe circle.
// favicon: small-size cut, heavier strokes and a bigger point so it holds at 16 px.
const tile = ({ rx, scale, sw, r, note, small }) => {
  const tx = +(32 - 32 * scale).toFixed(2), ty = +(32 - 31.5 * scale).toFixed(2);
  return `
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
  <!-- ${BRAND.name} — ${note} -->
  <title>${BRAND.name}</title>
  <rect width="64" height="64" rx="${rx}" fill="${NIGHT}"/>
  <g transform="translate(${tx} ${ty}) scale(${scale})" fill="none" stroke="${ON_NIGHT}" stroke-width="${sw}" stroke-linecap="round" stroke-linejoin="round">
    <path d="${small ? 'M8 22 32 5l24 17' : 'M8 24 32 6l24 18'}"/>
    <path d="${small ? 'M14 35v4a18 18 0 0 0 36 0v-4' : 'M14 31v8a18 18 0 0 0 36 0v-8'}"/>
    <circle cx="32" cy="39" r="${r}" fill="${DOT}" stroke="none"/>
  </g>
</svg>`;
};
const icons = {
  'icons/icon.svg': tile({ rx: 15, scale: 0.68, sw: 7, r: 6.5, note: 'app icon, rounded tile' }),
  'icons/icon-maskable.svg': tile({ rx: 0, scale: 0.6, sw: 7, r: 6.5, note: 'maskable icon: full bleed, mark inside the 80 % safe zone' }),
  'icons/favicon.svg': tile({ rx: 14, scale: 0.8, sw: 8, r: 7.5, small: true, note: 'favicon, small-size cut: heavier strokes, wider gap under the roof, for 16 px' }),
};
for (const [f, s] of Object.entries(icons)) write(f, s);

/* ---- animated standalone SVGs (CSS inside, usable in <img>) ---- */
const logoSrc = read('logo.js');
const SYMBOL = /const SYMBOL = `([\s\S]*?)`;/.exec(logoSrc)[1].trim();
const cssFor = state => LOGO_CSS.split('\n').filter(l => {
  if (/^\.afl\[data-state="(\w+)"\]/.test(l)) return l.includes(`"${state}"`);
  if (/data-interactive|:root|^\.afl svg|afl-wm|afl-text|^\/\* \((a|b|c|d)\)/.test(l)) return false;
  return true;
}).filter((l, _, all) => { const k = /^@keyframes ([\w-]+)/.exec(l); return !k || all.some(o => !o.startsWith('@keyframes') && o.includes(k[1] + ' ')); }).join('\n').replace(/@media \(hover:hover\)\{\n\}/, '').replace(/\n{2,}/g, '\n').trim();
const animated = (state, viewBox, note) => `
<svg xmlns="http://www.w3.org/2000/svg" viewBox="${viewBox}" class="afl" data-state="${state}" style="color:${INK};--afl-dot:${DOT}">
  <!-- ${BRAND.name} — ${note} Same geometry and CSS as logo.js; static under prefers-reduced-motion. -->
  <title>${BRAND.name}</title>
  <style>
${cssFor(state)}
  </style>
  ${SYMBOL.replace(/\n/g, '\n  ')}
</svg>`;
write('logo/symbol-intro.svg', animated('intro', '0 0 64 64', 'intro, plays once (1.6 s).'));
write('logo/symbol-loading.svg', animated('loading', '0 0 64 64', 'loading loop.'));
write('logo/symbol-alert.svg', animated('alert', '-10 -14 84 84', 'alert burst, plays once (0.9 s); padded viewBox for the sparks.'));

/* ---- index.html ---- */
const inlineLogo = logoSrc.replace(/^export default .*$/m, '').replace(/^export /gm, '');
const html = read('tools/index.template.html')
  .replace('/*__TOKENS__*/', () => read('tokens.css'))
  .replace('/*__LOGO_JS__*/', () => inlineLogo)
  .replace('/*__CONTRAST__*/', () => read('contrast.json').trim())
  .replace('/*__ICONS__*/', () => JSON.stringify(Object.fromEntries(Object.entries(icons).map(([k, v]) => [k.replace(/^icons\/|\.svg$/g, ''), v.trim()]))))
  .replaceAll('{{NAME}}', BRAND.name)
  .replaceAll('{{TAGLINE}}', BRAND.tagline);
write('index.html', html);
