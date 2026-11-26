// Small SVG charts (line, columns, step curves) with a crosshair, a tooltip, keyboard access and a table view.
import { h } from './util.js';
import { nearest } from './series.js';
const NS = 'http://www.w3.org/2000/svg';
const s = (tag, attrs, text) => { const e = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(attrs || {})) e.setAttribute(k, v); if (text != null) e.textContent = text; return e; };
function niceMax(v) {
  if (v <= 0) return 1;
  const p = 10 ** Math.floor(Math.log10(v)), m = v / p;
  return (m <= 1 ? 1 : m <= 2 ? 2 : m <= 5 ? 5 : 10) * p;
}

// cfg: {type: 'line'|'columns'|'steps', series: [{name, color, points: [{x, y}], at?: x => y, dash?}], xFmt, yFmt, yMax?, xMax?, label,
//       ticks?: [x] (steps: the graduations of the time axis; a curve is cut at xMax, never squeezed against it),
//       shadeFrom?: x (steps: the part of the axis beyond x is greyed: shown, but not supported by enough data),
//       xTip?: x => exact wording of the point, tipRows?: x => [{color, label, value}] (replaces the rows of the tooltip)}
// Readout: the crosshair snaps to the nearest point under the pointer (mouse: while hovering; touch: tap or drag, and
// it stays until a tap elsewhere); with the keyboard the chart takes the focus and the arrows move point by point.
const pinned = new Set();          // charts whose readout was opened by touch: closed by a tap anywhere else
if (typeof document !== 'undefined') document.addEventListener('pointerdown', e => { for (const c of pinned) if (!c.el.contains(e.target)) { c.hide(); pinned.delete(c); } }, true);
export function chart(el, cfg) {
  el.classList.add('chart');
  const render = () => {
    const W = Math.max(240, el.clientWidth), H = cfg.height || 190;
    const endLabels = cfg.type !== 'columns' && cfg.series.length > 1 && cfg.series.length <= 4 && W > 420;
    const m = { l: 38, r: endLabels ? 92 : 12, t: 10, b: 22 };
    const xs = [...new Set(cfg.series.flatMap(se => se.points.map(p => p.x)))].sort((a, b) => a - b);
    const x0 = cfg.type === 'steps' ? 0 : xs[0], x1 = cfg.xMax ?? xs[xs.length - 1];
    const yMax = cfg.yMax ?? niceMax(Math.max(cfg.intY ? 4 : 1, ...cfg.series.flatMap(se => se.points.map(p => p.y))));
    const band = (W - m.l - m.r) / Math.max(1, cfg.type === 'columns' ? xs.length : 1);
    const X = cfg.type === 'columns' ? x => m.l + band * (xs.indexOf(x) + 0.5) : x => m.l + (x1 === x0 ? 0.5 : (x - x0) / (x1 - x0)) * (W - m.l - m.r);
    const Y = y => m.t + (1 - y / yMax) * (H - m.t - m.b);
    const svg = s('svg', { viewBox: `0 0 ${W} ${H}`, height: H, role: 'img', tabindex: 0, 'aria-label': `${cfg.label}. Flèches gauche et droite : lire les valeurs point par point.` });
    for (let i = 0; i <= 4; i++) {
      const v = yMax * i / 4;
      if (cfg.intY && !Number.isInteger(v)) continue;
      svg.append(s('line', { class: i ? 'grid' : 'axis', x1: m.l, x2: W - m.r, y1: Y(v), y2: Y(v) }), s('text', { x: m.l - 6, y: Y(v) + 4, 'text-anchor': 'end' }, cfg.yFmt(v)));
    }
    const nT = cfg.type === 'steps' ? (W < 420 ? 3 : 6) : Math.min(xs.length, W < 420 ? 3 : 5), ticks = [];
    if (cfg.type === 'steps' && cfg.ticks) { const ts = cfg.ticks.filter(t => t >= x0 && t <= x1), every = Math.ceil(ts.length / (nT + 1)); ts.forEach((t, i) => { if (i % every === 0) ticks.push(t); }); }
    else if (cfg.type === 'steps') for (let i = 0; i <= nT; i++) ticks.push(Math.round(x0 + (x1 - x0) * i / nT));
    else for (let i = 0; i < nT; i++) ticks.push(xs[Math.round(i * (xs.length - 1) / Math.max(1, nT - 1))]);
    for (const t of [...new Set(ticks)]) svg.append(s('text', { x: X(t), y: H - 6, 'text-anchor': 'middle' }, cfg.xFmt(t)));
    // marks: x values flagged under the axis (e.g. initial stock discovered there, which the columns do not count)
    for (const x of cfg.marks || []) if (xs.includes(x)) { const px = X(x), y = Y(0); svg.append(s('path', { class: 'mark', d: `M${px - 4},${y + 1.5}L${px + 4},${y + 1.5}L${px},${y + 7}Z` })); }
    if (cfg.type === 'steps' && cfg.shadeFrom != null && cfg.shadeFrom < x1) svg.append(s('rect', { class: 'shade', x: X(Math.max(x0, cfg.shadeFrom)), y: m.t, width: X(x1) - X(Math.max(x0, cfg.shadeFrom)), height: H - m.t - m.b }));
    const cross = s('line', { class: 'cross', y1: m.t, y2: H - m.b, visibility: 'hidden' });
    svg.append(cross);
    const bars = [];
    cfg.series.forEach(se => {
      if (cfg.type === 'columns') {
        const w = Math.max(2, Math.min(24, band - 2));
        for (const p of se.points) {
          if (p.y <= 0) { bars.push(null); continue; }
          const x = X(p.x) - w / 2, y = Y(p.y), r = Math.min(4, w / 2, Y(0) - y);
          const b = s('path', { d: `M${x},${Y(0)}V${y + r}q0,${-r} ${r},${-r}h${w - 2 * r}q${r},0 ${r},${r}V${Y(0)}Z`, fill: se.color });
          bars.push(b); svg.append(b);
        }
      } else {
        let d = '';
        if (cfg.type === 'steps') { d = `M${X(0)},${Y(1)}`; for (const p of se.points) { if (p.x > x1) break; d += `H${X(p.x)}V${Y(p.y)}`; } d += `H${X(Math.min(se.end ?? x1, x1))}`; }
        else se.points.forEach((p, i) => { d += `${i ? 'L' : 'M'}${X(p.x)},${Y(p.y)}`; });
        svg.append(s('path', { d, fill: 'none', stroke: se.color, 'stroke-width': 2, 'stroke-linejoin': 'round', 'stroke-linecap': 'round', ...(se.dash ? { 'stroke-dasharray': '5 4' } : {}) }));
        if (cfg.type === 'line' && se.points.length) { const p = se.points[se.points.length - 1]; svg.append(s('circle', { cx: X(p.x), cy: Y(p.y), r: 4, fill: se.color, stroke: 'var(--surface)', 'stroke-width': 2 })); }
      }
    });
    if (endLabels) {
      const ends = cfg.series.map(se => ({ se, x: Math.min(X(Math.min(se.end ?? x1, x1)), W - m.r), y: Y(se.at ? se.at(Math.min(se.end ?? x1, x1)) : se.points[se.points.length - 1].y) })).sort((a, b) => a.y - b.y);
      const clash = ends.some((e, i) => i && e.y - ends[i - 1].y < 13);
      if (!clash) for (const e of ends) svg.append(s('text', { class: 'endlabel', x: e.x + 8, y: e.y + 4 }, e.se.name.length > 13 ? e.se.name.slice(0, 12) + '…' : e.se.name));
    }
    const tip = h('div', { class: 'chart-tip', role: 'status', hidden: true });
    const dots = cfg.series.map(se => { const c = s('circle', { r: 4, fill: se.color, stroke: 'var(--surface)', 'stroke-width': 2, visibility: 'hidden' }); if (cfg.type !== 'columns') svg.append(c); return c; });
    let idx = -1;
    // step curves: every whole day and every moment a curve steps down, so each exact value can be read
    const hoverXs = cfg.type === 'steps' ? [...new Set([...Array.from({ length: Math.floor(x1) + 1 }, (_, i) => i), ...(cfg.ticks || []).filter(x => x <= x1), ...xs.filter(x => x <= x1)])].sort((a, b) => a - b) : xs;
    const hoverPx = hoverXs.map(X);
    const show = i => {
      idx = Math.max(0, Math.min(hoverXs.length - 1, i));
      const x = hoverXs[idx], px = X(x);
      if (cfg.type === 'columns') bars.forEach((b, k) => b && b.setAttribute('opacity', k % xs.length === idx ? 1 : 0.55));
      else { cross.setAttribute('x1', px); cross.setAttribute('x2', px); cross.setAttribute('visibility', 'visible'); }
      tip.replaceChildren(h('div', { class: 'tt-x', text: cfg.xTip ? cfg.xTip(x) : cfg.xFmt(x) }));
      const row = (color, value, label) => { const key = h('i', { class: 'linekey' }); key.style.borderTopColor = color; tip.append(h('div', { class: 'tt-row' }, key, h('b', { text: value }), h('span', { text: label }))); };
      cfg.series.forEach((se, k) => {
        const p = se.at ? { y: se.at(x) } : se.points.find(q => q.x === x);
        if (!p || (se.end != null && x > se.end)) { dots[k].setAttribute('visibility', 'hidden'); return; }
        dots[k].setAttribute('cx', px); dots[k].setAttribute('cy', Y(p.y)); dots[k].setAttribute('visibility', 'visible');
        if (!cfg.tipRows) row(se.color, (cfg.yTip || cfg.yFmt)(p.y), se.name);
      });
      if (cfg.tipRows) for (const r of cfg.tipRows(x)) row(r.color, r.value, r.label);
      el.dataset.at = String(x);
      tip.hidden = false;
      const tw = tip.offsetWidth;
      const cw = el.clientWidth || W;
      tip.style.left = Math.max(0, Math.min(cw - tw, px + (px + tw + 16 > cw ? -tw - 10 : 10))) + 'px';
      tip.style.top = m.t + 'px';
    };
    const hide = () => { tip.hidden = true; delete el.dataset.at; cross.setAttribute('visibility', 'hidden'); dots.forEach(d => d.setAttribute('visibility', 'hidden')); bars.forEach(b => b && b.setAttribute('opacity', 1)); };
    const me = { el, hide };
    const at = e => { const r = svg.getBoundingClientRect(); show(nearest(hoverPx, (e.clientX - r.left) * (W / r.width))); };
    svg.addEventListener('pointermove', e => { if (e.pointerType === 'mouse' || e.buttons || e.pressure > 0) at(e); });
    svg.addEventListener('pointerdown', e => { el.classList.add('by-pointer'); at(e); if (e.pointerType === 'mouse') pinned.delete(me); else pinned.add(me); });
    svg.addEventListener('pointerleave', e => { if (e.pointerType === 'mouse' && !pinned.has(me)) hide(); });
    svg.addEventListener('blur', () => { if (!pinned.has(me)) hide(); });
    svg.addEventListener('keydown', e => {
      el.classList.remove('by-pointer');            // the focus outline is for the keyboard, not for a tap
      const to = { ArrowRight: idx + 1, ArrowLeft: idx < 0 ? hoverXs.length - 1 : idx - 1, Home: 0, End: hoverXs.length - 1 }[e.key];
      if (to === undefined) { if (e.key === 'Escape') hide(); return; }
      show(to); e.preventDefault();
    });
    el.replaceChildren(svg, tip);
  };
  render();
  let w = el.clientWidth;
  new ResizeObserver(() => { if (Math.abs(el.clientWidth - w) > 4) { w = el.clientWidth; render(); } }).observe(el);
}

export function legend(series) {
  return h('div', { class: 'legend-row' }, series.map(se => { const k = h('i', { class: 'linekey' }); k.style.borderTopColor = se.color; return h('span', { class: 'key' }, k, se.name); }));
}
export function tableView(headers, rows, summary = 'Voir les données en tableau') {
  return h('details', { class: 'tableview' }, h('summary', { text: summary }),
    h('div', { class: 'tbl-wrap' }, h('table', {}, h('thead', {}, h('tr', {}, headers.map((t, i) => h('th', { class: i ? 'num' : '', text: t })))),
      h('tbody', {}, rows.map(r => h('tr', {}, r.map((c, i) => h('td', { class: i ? 'num' : '', text: c }))))))));
}
