# Affût — identité visuelle

Ouvrir `index.html` (double-clic, aucun serveur) pour voir l'ensemble : nom, logo, animations, couleurs, typographie, composants.

## L'idée en quelques lignes

- **Le nom.** Être « à l'affût » : guetter sans bruit et partir le premier. Alternatives gardées : **Boucle** (les boucles de la Seine, la boucle de relevé toutes les 20 minutes) et **Vigie** (le poste de guet).
- **Le signe.** La lettre **û** du nom : l'accent circonflexe est un toit, le u les murs (et un méandre de Seine), le point ambre une fenêtre allumée, ou la pupille d'un œil aux aguets. Trois traits ronds et un point, lisible à 16 px.
- **Le mouvement.** Le point est vivant : il s'allume, regarde à gauche et à droite, émet des ondes de sonar ; le toit sursaute quand une pépite arrive.
- **Les couleurs.** « L'heure bleue » : un indigo de fin de journée (`#2A2473`), une seule lumière ambre (`#FFB000`), des gris qui tirent vers l'indigo.
- **Les caractères.** Bricolage Grotesque (titres, chiffres clés) et Figtree (texte, interface), tous deux sur Google Fonts.

## Fichiers

| Chemin | Contenu |
|---|---|
| `index.html` | Page de marque autonome (ne charge que Google Fonts). Générée, ne pas l'éditer à la main. |
| `tokens.css` | Variables CSS : clair sur `:root`, sombre sous `prefers-color-scheme: dark` et `:root[data-theme="dark"]`. |
| `logo.js` | Module ES sans dépendance : `mountLogo()`, la géométrie, le CSS d'animation, et **le nom** (`BRAND.name`). |
| `logo/symbol*.svg`, `logo/lockup*.svg` | Signe et logo horizontal : couleur, `-on-dark`, `-mono` (noir, `currentColor`), `-mono-white`. |
| `logo/symbol-intro.svg`, `-loading.svg`, `-alert.svg` | Versions animées autonomes (CSS embarqué, utilisables en `<img>`). |
| `icons/` | `favicon.svg` (coupe petite taille), `favicon-16/32.png`, `apple-touch-icon-180.png`, `icon-192/512.png`, `icon-maskable.svg` + `-192/512.png`, `icon.svg`. |
| `contrast.json` | Rapports de contraste calculés (les deux thèmes) et contrôle daltonisme des rampes. |
| `explorations/` | Les pistes de signe écartées, avec la raison (`NOTES.md`, `sheet.png`). |
| `shots/` | Captures de contrôle : page claire/sombre en 1400 et 390 px, images clés des animations, favicon agrandi. |
| `tools/` | `contrast.mjs`, `build.mjs`, `render.py`, `frames.py`, `shot.py`, gabarit `index.template.html`, venv Python. |

## Utiliser les tokens

```html
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Bricolage+Grotesque:opsz,wght@12..96,400..800&family=Figtree:wght@400..700&display=swap">
<link rel="stylesheet" href="brand/tokens.css">
```

```css
body  { background: var(--bg); color: var(--text); font: var(--fs-md)/var(--lh-normal) var(--font-text); }
h1    { font-family: var(--font-display); font-weight: var(--fw-display); letter-spacing: var(--tracking-display); }
.card { background: var(--surface-1); border-radius: var(--r-lg); box-shadow: var(--shadow-2); padding: var(--sp-6); }
```

- Thème : automatique selon le système ; forcer avec `<html data-theme="dark">` ou `data-theme="light"`.
- Score : `--score-1` (faible) à `--score-5` (excellent), une seule famille de teinte, pas de rouge contre vert. Seuils utilisés dans la démo : 45, 60, 72, 85. Au-delà de 85, ajouter le point `--accent` (la pépite).
- Bon / moyen / mauvais (`--good`, `--medium`, `--bad` et leurs fonds `-soft`) : toujours avec un mot ou une forme, jamais la couleur seule.
- Zones de trajet : `--zone-1` (moins de 10 min) à `--zone-5` (plus de 40 min), aplat à `--zone-fill-opacity`, **toujours cerné** de `--zone-outline` (les zones proches sont claires par construction).
- Mouvement : `--dur-1..4`, `--ease-out`, `--ease-spring` ; les durées passent à 0 sous `prefers-reduced-motion`.

## Utiliser le logo

```js
import { mountLogo } from './brand/logo.js';

const logo = mountLogo(document.querySelector('#logo'), {
  variant: 'lockup',   // 'symbol' (défaut) ou 'lockup'
  state: 'intro',      // 'intro' | 'idle' | 'loading' | 'alert'
  size: 40,            // hauteur en px ; null = hauteur fixée par votre CSS sur .afl
  mono: false,         // true : une seule couleur
  interactive: true,   // survol et appui
  onEnd: s => {},      // fin d'un état ponctuel (intro, alert)
});
logo.setState('loading');  // boucle, pendant un relevé
logo.setState('alert');    // 0,9 s, puis retour à l'état de repos précédent (idle ou loading)
logo.replay();
```

- `intro` (1,6 s) et `alert` (0,9 s) sont ponctuels et reviennent seuls au repos ; `idle` est le signe fixe ; `loading` boucle.
- Couleurs : le logo lit `--logo-ink` et `--logo-dot` (définis dans `tokens.css`) ; sans les tokens, il a ses propres valeurs claires et sombres. Sur un fond imposé : `style="--logo-ink:#fff; --logo-dot:#FFB000"` sur le parent.
- Seuls `transform`, `opacity` et `stroke-dashoffset` sont animés. Sous `prefers-reduced-motion`, tous les états affichent le signe fixe.
- Sans module (page ouverte en `file://`) : voir comment `tools/build.mjs` insère `logo.js` en ligne dans `index.html`.

Favicon et icônes :

```html
<link rel="icon" href="brand/icons/favicon.svg" type="image/svg+xml">
<link rel="icon" href="brand/icons/favicon-32.png" sizes="32x32">
<link rel="apple-touch-icon" href="brand/icons/apple-touch-icon-180.png">
<!-- manifest : icon-192.png, icon-512.png, et icon-maskable-192/512.png avec "purpose": "maskable" -->
```

## Changer le nom

Le nom vit à un seul endroit : `BRAND.name` en tête de `logo.js`. Puis :

```sh
node tools/contrast.mjs && node tools/build.mjs && tools/.venv/bin/python tools/render.py
```

Le mot dessiné à la main n'existe que pour « Affût ». Avec un autre nom, le logo horizontal compose le mot en Bricolage Grotesque (texte vivant, donc dépendant de la police) : il faudra redessiner le mot. Le signe û, lui, perd sa lecture « lettre » mais garde le toit, la boucle et le point. Les textes de présentation de `tools/index.template.html` et ce README citent Affût en dur.

## Contrastes (calculés par `tools/contrast.mjs`, détail complet dans `contrast.json` et sur la page)

| Usage | Clair | Sombre | Seuil |
|---|---|---|---|
| Texte sur la page (`--text` / `--bg`) | 15,66 | 16,31 | 4,5 |
| Texte sur une carte (`--text` / `--surface-1`) | 16,87 | 14,96 | 4,5 |
| Texte secondaire sur la page | 7,81 | 10,26 | 4,5 |
| Légende (`--text-3`) sur la page / sur une carte | 5,09 / 5,48 | 7,12 / 6,53 | 4,5 |
| Lien et indigo d'action sur la page | 6,54 | 7,76 | 4,5 |
| Texte du bouton principal (`--on-brand` / `--brand`) | 7,04 | 7,76 | 4,5 |
| Texte sur ambre (`--on-accent` / `--accent`) | 8,93 | 9,86 | 4,5 |
| Bon / moyen / mauvais sur une carte | 5,70 / 5,38 / 6,71 | 9,63 / 10,26 / 7,96 | 4,5 |
| Avertissement / information sur une carte | 5,50 / 5,72 | 8,78 / 8,18 | 4,5 |
| Logo (`--brand-ink`) sur la page | 12,20 | 14,75 | 3 |
| Contour de contrôle (`--border-strong`) sur la page | 3,57 | 4,68 | 3 |

Toutes les exigences passent dans les deux thèmes (le script sort en erreur sinon). Deux valeurs sont seulement indicatives, par choix : les aplats des zones proches et le point ambre sur fond clair (1,70) ne portent jamais seuls une information ; les zones sont cernées, le point est toujours accompagné des traits du signe.

Daltonisme : les rampes de score et de zones ont une clarté strictement monotone, et l'écart minimal entre pas voisins reste au-dessus de ΔE 10 en protanopie, deutéranopie et tritanopie simulées (matrices de Machado, 2009).

## Vérifier

```sh
tools/.venv/bin/python tools/frames.py   # images clés de chaque état, fin d'animation = signe fixe, mouvement réduit
tools/.venv/bin/python tools/shot.py index.html shots/page-desktop-dark.png 1400 900 dark 2500
```
