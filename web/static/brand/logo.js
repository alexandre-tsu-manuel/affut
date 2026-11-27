/* Affût — animated logo, drop-in ES module, no dependency.

   import { mountLogo } from './brand/logo.js';
   const logo = mountLogo(document.querySelector('#logo'), { state: 'intro', variant: 'lockup', size: 40 });
   logo.setState('loading');   // 'intro' | 'idle' | 'loading' | 'alert'
   logo.setState('alert');     // one-shot burst, comes back to the previous resting state

   The mark is a "û": a roof (the circumflex) over a "u" (walls, a loop of the Seine), with one lit
   point inside (the listing caught, the pupil of the eye on the lookout).
   Only transform, opacity and stroke-dashoffset are animated. Under prefers-reduced-motion the
   mark is static in every state. */

/* The one place where the name lives. Change it here, then run `node tools/build.mjs`.
   The hand-drawn wordmark only exists for "Affût"; any other name falls back to live text
   set in the display face (see wordmarkSVG). */
// i18n-ok-start: the brand's name and motto (brand identity, the same in every language; the page does not show the motto)
export const BRAND = {
  name: 'Affût',
  tagline: 'Les bons appartements, avant tout le monde.',
  alternatives: ['Boucle', 'Vigie'],
};

const DRAWN_NAME = 'Affût';
// i18n-ok-end
export const STATES = ['intro', 'idle', 'loading', 'alert'];

/* ---------- Geometry (64 x 64 grid, 7 px strokes, round caps) ---------- */
// Each stroke is split in two halves that start where the drawing starts (roof: the ridge,
// u: the bottom of the bowl) so the intro can draw them outwards. At rest the halves overlap
// exactly and are indistinguishable from the single-path version in logo/symbol.svg.
const SYMBOL = `
<g class="afl-eye">
  <circle class="afl-ring afl-ring1" cx="32" cy="39" r="6.5" pathLength="1"/>
  <circle class="afl-ring afl-ring2" cx="32" cy="39" r="6.5" pathLength="1"/>
</g>
<g class="afl-sparks">
  <path class="afl-s" d="M32-2v-6"/>
  <path class="afl-s" d="M13 3 9-2"/>
  <path class="afl-s" d="M51 3l4-5"/>
</g>
<path class="afl-s afl-u" pathLength="1" d="M32 57a18 18 0 0 1-18-18v-8"/>
<path class="afl-s afl-u" pathLength="1" d="M32 57a18 18 0 0 0 18-18v-8"/>
<g class="afl-roof">
  <path class="afl-s afl-r" pathLength="1" d="M32 6 8 24"/>
  <path class="afl-s afl-r" pathLength="1" d="M32 6 56 24"/>
</g>
<g class="afl-eye">
  <circle class="afl-dot" cx="32" cy="39" r="6.5"/>
</g>`;

// Hand-drawn wordmark "affût": monoline, 6 px strokes, x-height 28-60, drawn on the symbol's grid.
// The two f share one crossbar; the û repeats the symbol's roof-over-u without the point.
const WORDMARK = `
<g class="afl-w afl-l1"><circle class="afl-s" cx="16" cy="44" r="12.5"/><path class="afl-s" d="M28.5 31.5v25"/></g>
<g class="afl-w afl-l2"><path class="afl-s" d="M47.5 56.5V18a7 7 0 0 1 7-7h1"/><path class="afl-s" d="M68.5 56.5V18a7 7 0 0 1 7-7h1"/><path class="afl-s" d="M40.5 31.5h37"/></g>
<g class="afl-w afl-l3"><path class="afl-s" d="M86.5 20 103 8l16.500 12"/><path class="afl-s" d="M90.500 31.500V44a12.500 12.500 0 0 0 25 0V31.500"/></g>
<g class="afl-w afl-l4"><path class="afl-s" d="M134.500 17v31.500a8 8 0 0 0 8 8h2"/><path class="afl-s" d="M127.500 31.500h16"/></g>`.replace(/(\.\d)00(?!\d)/g, '$1');

const WORDMARK_X = 82;      // where the wordmark starts in the lockup
const WORDMARK_W = 148;     // drawn wordmark width

function esc(s) {
  return String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

/** Wordmark markup and its width, for the current BRAND.name. */
export function wordmarkSVG(name = BRAND.name) {
  if (name === DRAWN_NAME) return { markup: `<g class="afl-wm">${WORDMARK}</g>`, width: WORDMARK_W };
  const text = name.toLowerCase();
  return {
    markup: `<g class="afl-wm"><text class="afl-w afl-l1 afl-text" x="0" y="57" font-family="'Bricolage Grotesque','Avenir Next','Segoe UI',system-ui,sans-serif" font-weight="700" font-size="54" letter-spacing="-1">${esc(text)}</text></g>`,      // i18n-ok: SVG markup (a font list), not text
    width: Math.ceil(text.length * 30 + 6),
  };
}

/** Inline SVG markup. variant: 'symbol' | 'lockup'. Colours come from CSS (currentColor + --afl-dot). */
export function logoSVG({ variant = 'symbol', label = BRAND.name, name = BRAND.name } = {}) {
  let w = 64, body = SYMBOL;
  if (variant === 'lockup') {
    const wm = wordmarkSVG(name);
    w = WORDMARK_X + wm.width + 2;
    body += `\n<g transform="translate(${WORDMARK_X} 0)">${wm.markup}</g>`;
  }
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${w} 64" role="img" aria-label="${esc(label)}" focusable="false">${body}\n</svg>`;
}

/* ---------- Styles ---------- */
export const LOGO_CSS = `
.afl{display:inline-block;line-height:0;vertical-align:middle;color:var(--logo-ink,#2A2473);--afl-dot:var(--logo-dot,#FFB000);-webkit-tap-highlight-color:transparent}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]) .afl{color:var(--logo-ink,#E4E1FF);--afl-dot:var(--logo-dot,#FFBE2E)}}
:root[data-theme="dark"] .afl{color:var(--logo-ink,#E4E1FF);--afl-dot:var(--logo-dot,#FFBE2E)}
.afl[data-mono]{--afl-dot:currentColor!important}
.afl svg{display:block;height:100%;width:auto;overflow:visible}
.afl-s{fill:none;stroke:currentColor;stroke-width:7;stroke-linecap:round;stroke-linejoin:round}
.afl-wm .afl-s{stroke-width:6}
.afl-text{fill:currentColor}
.afl-dot{fill:var(--afl-dot)}
.afl-ring{fill:none;stroke:var(--afl-dot);stroke-width:2.5;vector-effect:non-scaling-stroke;opacity:0}
.afl-sparks{opacity:0;transform-origin:32px 18px}
.afl-sparks .afl-s{stroke:var(--afl-dot);stroke-width:4}
.afl-dot,.afl-ring,.afl-roof{transform-box:fill-box;transform-origin:center}

/* (d) hover and press */
.afl[data-interactive]{cursor:pointer}
.afl[data-interactive] svg,.afl[data-interactive] .afl-roof,.afl[data-interactive] .afl-dot{transition:transform .22s cubic-bezier(.34,1.56,.64,1)}
@media (hover:hover){
  .afl[data-interactive]:hover .afl-roof{transform:translateY(-3px)}
  .afl[data-interactive]:hover .afl-dot{transform:scale(1.16)}
}
.afl[data-interactive]:active svg{transform:scale(.94)}
.afl[data-interactive]:active .afl-roof{transform:translateY(1.5px)}
.afl[data-interactive]:active .afl-dot{transform:scale(.9)}
.afl[data-interactive]:focus-visible{outline:2px solid currentColor;outline-offset:4px;border-radius:6px}

/* (a) intro, 1.6 s: the u is drawn from its base, the point lights up, the roof lands, one ping */
.afl[data-state="intro"] .afl-u{stroke-dasharray:1.02 2;animation:afl-draw .55s cubic-bezier(.65,0,.35,1) both}
.afl[data-state="intro"] .afl-dot{animation:afl-pop .5s cubic-bezier(.34,1.56,.64,1) .3s both}
.afl[data-state="intro"] .afl-r{stroke-dasharray:1.02 2;animation:afl-draw .34s cubic-bezier(.16,1,.3,1) .55s both}
.afl[data-state="intro"] .afl-roof{animation:afl-land .6s cubic-bezier(.3,0,.3,1) .55s both}
.afl[data-state="intro"] .afl-ring1{animation:afl-ping .65s cubic-bezier(.16,1,.3,1) .95s}
.afl[data-state="intro"] .afl-w{animation:afl-rise .5s cubic-bezier(.16,1,.3,1) both}
.afl[data-state="intro"] .afl-l1{animation-delay:.7s}
.afl[data-state="intro"] .afl-l2{animation-delay:.78s}
.afl[data-state="intro"] .afl-l3{animation-delay:.86s}
.afl[data-state="intro"] .afl-l4{animation-delay:.94s}

/* (b) loading, loop: the point looks left and right and sends sonar rings */
.afl[data-state="loading"] .afl-eye{animation:afl-scan 3.2s cubic-bezier(.65,0,.35,1) infinite}
.afl[data-state="loading"] .afl-ring{animation:afl-sonar 1.6s cubic-bezier(.2,.6,.35,1) infinite}
.afl[data-state="loading"] .afl-ring2{animation-delay:.8s}

/* (c) alert, 0.9 s one-shot: the roof jumps, the point flares, two rings and three sparks */
.afl[data-state="alert"] .afl-roof{animation:afl-hop .8s cubic-bezier(.3,0,.3,1) both}
.afl[data-state="alert"] .afl-dot{animation:afl-flare .7s cubic-bezier(.34,1.56,.64,1) both}
.afl[data-state="alert"] .afl-ring1{animation:afl-burst .7s cubic-bezier(.16,1,.3,1)}
.afl[data-state="alert"] .afl-ring2{animation:afl-burst .7s cubic-bezier(.16,1,.3,1) .16s}
.afl[data-state="alert"] .afl-sparks{animation:afl-spark .55s cubic-bezier(.16,1,.3,1) .12s}

@keyframes afl-draw{0%{stroke-dashoffset:1.02;opacity:0}6%{opacity:1}100%{stroke-dashoffset:0;opacity:1}}
@keyframes afl-pop{0%{transform:scale(0)}100%{transform:scale(1)}}
@keyframes afl-land{0%{transform:translateY(-11px)}55%{transform:translateY(2px)}78%{transform:translateY(-.8px)}100%{transform:translateY(0)}}
@keyframes afl-ping{0%{transform:scale(1);opacity:.9}100%{transform:scale(4.4);opacity:0}}
@keyframes afl-rise{0%{transform:translateX(-7px);opacity:0}100%{transform:translateX(0);opacity:1}}
@keyframes afl-scan{0%,100%{transform:translateX(0)}22%,36%{transform:translateX(-3.5px)}64%,78%{transform:translateX(3.5px)}}
@keyframes afl-sonar{0%{transform:scale(1);opacity:0}12%{opacity:.85}100%{transform:scale(3.6);opacity:0}}
@keyframes afl-hop{0%{transform:translateY(0) rotate(0)}28%{transform:translateY(-8px) rotate(-5deg)}58%{transform:translateY(2px) rotate(0)}80%{transform:translateY(-1px)}100%{transform:translateY(0)}}
@keyframes afl-flare{0%{transform:scale(1)}35%{transform:scale(1.5)}100%{transform:scale(1)}}
@keyframes afl-burst{0%{transform:scale(1);opacity:1}100%{transform:scale(5.2);opacity:0}}
@keyframes afl-spark{0%{transform:scale(.55);opacity:0}30%{opacity:1}100%{transform:scale(1.3);opacity:0}}

/* Reduced motion: the static mark, in every state */
@media (prefers-reduced-motion:reduce){
  .afl *,.afl svg{animation:none!important;transition:none!important;stroke-dasharray:none!important}
  .afl svg,.afl .afl-roof,.afl .afl-dot,.afl .afl-eye{transform:none!important}
  .afl .afl-ring,.afl .afl-sparks{opacity:0!important}
}
`;

const STYLE_ID = 'affut-logo-css';
const DURATION = { intro: 1650, alert: 950 }; // ms, one-shot states

function injectCSS(doc) {
  if (doc.getElementById(STYLE_ID)) return;
  const style = doc.createElement('style');
  style.id = STYLE_ID;
  style.textContent = LOGO_CSS;
  doc.head.appendChild(style);
}

/**
 * Mounts the logo into `target` (its content is replaced).
 * @param {Element} target
 * @param {object} [opts]
 * @param {'intro'|'idle'|'loading'|'alert'} [opts.state='idle']
 * @param {'symbol'|'lockup'} [opts.variant='symbol']
 * @param {number|null} [opts.size=48]     height in px; null lets your CSS set the height of `.afl`
 * @param {boolean} [opts.mono=false]      one colour (the point takes the stroke colour)
 * @param {boolean} [opts.interactive=true] hover / press micro-interaction
 * @param {string} [opts.label]            accessible name
 * @param {(state:string)=>void} [opts.onEnd] called when a one-shot state (intro, alert) has finished
 * @returns {{el:HTMLElement, state:string, setState:(s:string)=>void, replay:()=>void, destroy:()=>void}}
 */
export function mountLogo(target, opts = {}) {
  const { state = 'idle', variant = 'symbol', size = 48, mono = false, interactive = true, label = BRAND.name, onEnd } = opts;
  const doc = target.ownerDocument;
  injectCSS(doc);

  const el = doc.createElement('span');
  el.className = 'afl';
  el.dataset.variant = variant;
  if (mono) el.dataset.mono = '';
  if (interactive) el.dataset.interactive = '';
  if (size != null) el.style.height = size + 'px';
  el.innerHTML = logoSVG({ variant, label });
  target.replaceChildren(el);

  let timer = 0;
  let resting = 'idle';
  const api = {
    el,
    state: 'idle',
    setState(next) {
      if (!STATES.includes(next)) throw new Error(`logo state must be one of ${STATES.join(', ')}`);
      clearTimeout(timer);
      if (next === 'idle' || next === 'loading') resting = next;
      // restart the CSS animations even when the same state is set twice
      el.dataset.state = '';
      void el.getBoundingClientRect();
      el.dataset.state = next;
      api.state = next;
      if (DURATION[next]) {
        timer = setTimeout(() => {
          el.dataset.state = resting;
          api.state = resting;
          if (onEnd) onEnd(next);
        }, DURATION[next]);
      }
    },
    replay() { api.setState(api.state === 'idle' ? 'intro' : api.state); },
    destroy() { clearTimeout(timer); el.remove(); },
  };
  api.setState(state);
  return api;
}

export default mountLogo;
