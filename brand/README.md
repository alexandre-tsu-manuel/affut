# Affût: visual identity

Open `index.html` (double-click, no server needed) to see everything: name, logo, animations, colours, typography,
components.

## The idea in a few lines

- **The name.** To be "à l'affût": to watch silently and be the first to move. Alternatives kept in reserve:
  **Boucle** ("loop": a river's meanders, and the collection loop that runs every 20 minutes) and **Vigie**
  ("lookout": the watch post).
- **The sign.** The letter **û** of the name: the circumflex is a roof, the u the walls (and a river meander), the
  amber dot a lit window, or the pupil of a watchful eye. Three rounded strokes and a dot, legible at 16 px.
- **The motion.** The dot is alive: it lights up, looks left and right, sends out sonar waves; the roof jumps when a
  gem (a top-scoring listing) comes in.
- **The colours.** "The blue hour": an end-of-day indigo (`#2A2473`), a single amber light (`#FFB000`), greys that
  lean towards indigo.
- **The typefaces.** Bricolage Grotesque (headings, key figures) and Figtree (text, interface), both on Google Fonts.

## Files

| Path | Contents |
|---|---|
| `index.html` | Self-contained brand page (loads only Google Fonts). Generated; do not edit it by hand. |
| `tokens.css` | CSS variables: light on `:root`, dark under `prefers-color-scheme: dark` and `:root[data-theme="dark"]`. |
| `logo.js` | Dependency-free ES module: `mountLogo()`, the geometry, the animation CSS, and **the name** (`BRAND.name`). |
| `logo/symbol*.svg`, `logo/lockup*.svg` | Sign and horizontal logo: colour, `-on-dark`, `-mono` (black, `currentColor`), `-mono-white`. |
| `logo/symbol-intro.svg`, `-loading.svg`, `-alert.svg` | Self-contained animated versions (embedded CSS, usable in `<img>`). |
| `icons/` | `favicon.svg` (small-size cut), `favicon-16/32.png`, `apple-touch-icon-180.png`, `icon-192/512.png`, `icon-maskable.svg` + `-192/512.png`, `icon.svg`. |
| `contrast.json` | Computed contrast ratios (both themes) and colour-blindness check of the ramps. |
| `explorations/` | The rejected sign ideas, with the reason (`NOTES.md`, `sheet.png`). |
| `shots/` | Check screenshots: light/dark page at 1400 and 390 px, key frames of the animations, enlarged favicon. |
| `tools/` | `contrast.mjs`, `build.mjs`, `render.py`, `frames.py`, `shot.py`, template `index.template.html`, Python venv. |

## Using the tokens

```html
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Bricolage+Grotesque:opsz,wght@12..96,400..800&family=Figtree:wght@400..700&display=swap">
<link rel="stylesheet" href="brand/tokens.css">
```

```css
body  { background: var(--bg); color: var(--text); font: var(--fs-md)/var(--lh-normal) var(--font-text); }
h1    { font-family: var(--font-display); font-weight: var(--fw-display); letter-spacing: var(--tracking-display); }
.card { background: var(--surface-1); border-radius: var(--r-lg); box-shadow: var(--shadow-2); padding: var(--sp-6); }
```

- Theme: follows the system automatically; force it with `<html data-theme="dark">` or `data-theme="light"`.
- Score: `--score-1` (weak) to `--score-5` (excellent), a single hue family, no red against green. Thresholds used in
  the demo: 45, 60, 72, 85. Above 85, add the `--accent` dot (the gem).
- Good / medium / bad (`--good`, `--medium`, `--bad` and their `-soft` backgrounds): always with a word or a shape,
  never colour alone.
- Travel zones: `--zone-1` (under 10 min) to `--zone-5` (over 40 min), filled at `--zone-fill-opacity`, **always
  outlined** with `--zone-outline` (the near zones are light by design).
- Motion: `--dur-1..4`, `--ease-out`, `--ease-spring`; durations drop to 0 under `prefers-reduced-motion`.

## Using the logo

```js
import { mountLogo } from './brand/logo.js';

const logo = mountLogo(document.querySelector('#logo'), {
  variant: 'lockup',   // 'symbol' (default) or 'lockup'
  state: 'intro',      // 'intro' | 'idle' | 'loading' | 'alert'
  size: 40,            // height in px; null = height set by your CSS on .afl
  mono: false,         // true: a single colour
  interactive: true,   // hover and press
  onEnd: s => {},      // end of a one-off state (intro, alert)
});
logo.setState('loading');  // loops, during a collection run
logo.setState('alert');    // 0.9 s, then back to the previous resting state (idle or loading)
logo.replay();
```

- `intro` (1.6 s) and `alert` (0.9 s) are one-off and return to rest on their own; `idle` is the static sign;
  `loading` loops.
- Colours: the logo reads `--logo-ink` and `--logo-dot` (defined in `tokens.css`); without the tokens, it has its own
  light and dark values. On a fixed background: `style="--logo-ink:#fff; --logo-dot:#FFB000"` on the parent.
- Only `transform`, `opacity` and `stroke-dashoffset` are animated. Under `prefers-reduced-motion`, every state shows
  the static sign.
- Without modules (page opened over `file://`): see how `tools/build.mjs` inlines `logo.js` into `index.html`.

Favicon and icons:

```html
<link rel="icon" href="brand/icons/favicon.svg" type="image/svg+xml">
<link rel="icon" href="brand/icons/favicon-32.png" sizes="32x32">
<link rel="apple-touch-icon" href="brand/icons/apple-touch-icon-180.png">
<!-- manifest: icon-192.png, icon-512.png, and icon-maskable-192/512.png with "purpose": "maskable" -->
```

## Changing the name

The name lives in a single place: `BRAND.name` at the top of `logo.js`. Then:

```sh
node tools/contrast.mjs && node tools/build.mjs && tools/.venv/bin/python tools/render.py
```

The hand-drawn word exists only for "Affût". With another name, the horizontal logo sets the word in Bricolage
Grotesque (live text, so it depends on the font): the word will have to be redrawn. The û sign loses its reading as a
letter but keeps the roof, the loop and the dot. The presentation texts of `tools/index.template.html` and this README
name Affût explicitly.

## Contrast (computed by `tools/contrast.mjs`, full detail in `contrast.json` and on the page)

| Use | Light | Dark | Threshold |
|---|---|---|---|
| Text on the page (`--text` / `--bg`) | 15.66 | 16.31 | 4.5 |
| Text on a card (`--text` / `--surface-1`) | 16.87 | 14.96 | 4.5 |
| Secondary text on the page | 7.81 | 10.26 | 4.5 |
| Caption (`--text-3`) on the page / on a card | 5.09 / 5.48 | 7.12 / 6.53 | 4.5 |
| Link and action indigo on the page | 6.54 | 7.76 | 4.5 |
| Primary button text (`--on-brand` / `--brand`) | 7.04 | 7.76 | 4.5 |
| Text on amber (`--on-accent` / `--accent`) | 8.93 | 9.86 | 4.5 |
| Good / medium / bad on a card | 5.70 / 5.38 / 6.71 | 9.63 / 10.26 / 7.96 | 4.5 |
| Warning / information on a card | 5.50 / 5.72 | 8.78 / 8.18 | 4.5 |
| Logo (`--brand-ink`) on the page | 12.20 | 14.75 | 3 |
| Control outline (`--border-strong`) on the page | 3.57 | 4.68 | 3 |

Every requirement passes in both themes (otherwise the script exits with an error). Two values are only indicative,
by choice: the fills of the near zones and the amber dot on a light background (1.70) never carry information on
their own; the zones are outlined, and the dot always comes with the strokes of the sign.

Colour blindness: the score and zone ramps have strictly monotonic lightness, and the smallest difference between
neighbouring steps stays above ΔE 10 under simulated protanopia, deuteranopia and tritanopia (Machado matrices, 2009).

## Checking

```sh
tools/.venv/bin/python tools/frames.py   # key frames of each state, end of animation = static sign, reduced motion
tools/.venv/bin/python tools/shot.py index.html shots/page-desktop-dark.png 1400 900 dark 2500
```
