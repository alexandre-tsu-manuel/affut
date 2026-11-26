// "Questions" tab: the answers of the ACTIVE profile and the formula they imply for that profile alone (each profile
// has its own formula; the other's answers never enter it). Screens, none ever locked, no amount of money asked anywhere:
//   "Ce qui compte"  every row with its state, rated by one tap on a 7-mark scale, or by dragging chips on a frieze
//                    (two views of the same number);
//   "Préciser"       a short batch of varied questions, the most useful first: the curve of a continuous criterion
//                    (two thresholds, points to drag), direct comparisons between two things;
//   "Bilan"          what the answers say, the formula they imply (apply / undo), the weight of the cost and of each
//                    family and criterion to adjust by hand with a live top 10;
//   "À deux"         the two profiles' formulas side by side (weights, both friezes on one axis, thresholds, cuts) and
//                    the flats both rank high or both starred. Information only: nothing there blends or changes anything.
// The arithmetic lives in questions.js (pure, unit-tested); this file only draws and saves.
import { h, fmt0, fmt1, euro, dayFmt } from './util.js';
import { isGone, goneWords } from './listkeep.js';
import { S, api, stateOf, setAnswer, applySettings, profileName, peer, peers, otherFormula, canScore, memberClass } from './store.js';
import { dest as hhDest, destinations, criteria, kind as householdKind } from './household.js';
import { LIKES, score, clone, costOf, effective, criteriaOf } from './scoring.js';
import { ROWS, ITEMS, GROUP_NAMES, LEVELS, POS_MAX, NUDGE, PAIR_ANSWERS, CURVES, CURVE_G, FAMILIES, itemOf, rowOf, itemsOf, resolve, rowState, levelOf, positionText, positionOf, pairKey, curvePoints, shapeAt, thresholds,
  deriveWeights, valuesOf, manualMarks, setWeight, FEATURES, BIPOLAR, likeText, likeStored, pointsOf, setPoint, positionsOfPoints, bisect, encodeChoices, decodeChoices, priceItems, basePrice, costSuggestion, startGap, scenarioOf, scenarioEuros, scenarioPrices, CHOICES, CHOICES_MAX, PROMPTS, catalog, nudgeWrite, suggestionWrite, suggestionText, chipsOf, APPEAL, appealText, chipCycle, reactionOf, sessionNudges, quarterWrite, targetLabel, implicitAppeal, agreement, pickMix, familyShares, shareFamilies, nextQuestions, precision, lanes, mustSuggestions, applyMust, rankChanges, sayings, euroEquivalent, setDestinations, hiddenQuestions, visibleRows } from './questions.js';
import { costText, surfaceText, photoBrowser, priceEl, factsText, sourceButtons } from './cards.js';
import { toast } from './ui.js';
import { weightSides, curveSides, cutSides, likeSides, rowSides, commonTop } from './duo.js';

const BATCH = 8;
const st = { notes: { loaded: false, off: false, list: [], themes: [] }, prompt: 0, draft: '', react: null, points: new Set(), price: null, pi: 0, view: 'rate', mode: 'list', scope: null, batch: null, qi: 0, undo: null, profile: null, open: new Set(), flash: null, chip: null, detail: new Set(), tweaked: null, askManual: null };
const mine = () => S.answers[S.profile] || {};
// The context of the texts (questions.js): who answers, and the household's destinations (their labels, whose trip).
const who = () => ({ me: S.me, dest: hhDest });
// The questions of the criteria the household turned off, or of destinations it does not score, are not asked.
let hidden = new Set();
const rowsShown = () => visibleRows(hidden);
// A formula as the score reads it (the household's destinations and criteria applied: scoring.js effective).
const eff = s => effective(s, S.household);
// The lines of the lens formula (the household's destinations, its criteria turned on: scoring.js criteriaOf).
const LINES = () => criteriaOf(S.settings);
const CRIT_LABEL = new Proxy({}, { get: (_, k) => (LINES().find(l => l[0] === k) || [k, String(k)])[1] });
const STATE_TEXT = { none: 'sans réponse', old: 'à confirmer', skipped: 'courbe passée', refine: 'courbe à régler', done: 'réglé' };
const plural = (n, one, many) => `${n} ${n > 1 ? many : one}`;
const low = s => (/^Châtelet/.test(s) ? s : s.charAt(0).toLowerCase() + s.slice(1));
const rather = vs => (/^[aeiouyhéèà]/i.test(vs) ? `plutôt qu'${vs}` : `plutôt que ${vs}`);
const pool = () => S.groups.filter(g => !g.result.cut && g.status !== 'removed' && stateOf(g).status !== 'ecarte');
const SVG = 'http://www.w3.org/2000/svg';
const svg = (tag, attrs = {}, ...kids) => { const e = document.createElementNS(SVG, tag); for (const [k, v] of Object.entries(attrs)) if (v != null) e.setAttribute(k, v); e.append(...kids); return e; };
// how much the listings in play differ on each criterion (standard deviation of its note among the 20 best)
function spreads() {
  const top = pool().slice().sort((a, b) => b.result.score - a.result.score).slice(0, 20), out = {};
  if (top.length < 3) return out;
  for (const [k] of LINES()) { const xs = top.map(g => (g.result.subs[k] ? g.result.subs[k].sub ?? 0 : 0)), m = xs.reduce((a, b) => a + b, 0) / xs.length; out[k] = 0.25 + Math.sqrt(xs.reduce((a, x) => a + (x - m) ** 2, 0) / xs.length); }
  return out;
}

export function renderQuestions(root, ctx) {
  const draw = (keep = false) => {
    const f = keep && document.activeElement && root.contains(document.activeElement) ? document.activeElement.dataset.f : null;
    setDestinations(destinations()); hidden = hiddenQuestions(criteria(), destinations());
    root.replaceChildren(...(!canScore() ? needProfile() : st.view === 'summary' ? summary() : st.view === 'duo' ? duo() : st.view === 'refine' ? refine() : st.view === 'price' ? price() : st.view === 'react' ? react() : rate()));
    if (f) { const el = root.querySelector(`[data-f="${f}"]`); if (el) el.focus({ preventScroll: true }); }
    if (st.flash) {
      const el = root.querySelector(`[data-row="${st.flash}"]`); st.flash = null;
      if (el) { el.classList.add('flash'); el.scrollIntoView({ block: 'center' }); const b = el.querySelector('.qs-lv[tabindex="0"]'); if (b) b.focus({ preventScroll: true }); }
    } else if (!keep) window.scrollTo({ top: 0 });
  };
  const put = (key, value) => setAnswer(key, value);           // shown at once, saved behind (store.js rolls back on failure)
  const has = key => key in mine();
  const thr = () => { const res = resolve(mine()); return Object.fromEntries(Object.keys(CURVES).map(k => [k, res.curves[k] || thresholds(k, S.draft)])); };
  const go = (view, scope = null) => {
    if (view === 'react' && !st.notes.loaded) { loadNotes(false).then(() => go('react')); return; }       // which listings were seen comes with the notes
    st.view = view; st.scope = scope;
    if (view === 'refine') { st.batch = scope === 'cost' ? [{ type: 'curve', crit: 'cost', key: 'sk_cv_cost' }] : makeBatch(scope); st.qi = 0; }
    if (view === 'price') { st.price = priceItems(S.draft); st.pi = 0; }
    if (view === 'react') st.react = { keys: reactKeys(), i: 0, appeal: null, states: {}, order: [], text: '', done: [], recap: false };
    draw();
  };
  // every reaction of this profile so far (the latest per listing), and the listings to show next
  const reactions = p => { const by = new Map(); for (const n of st.notes.list) { const r = n.profile === p ? reactionOf(n) : null; if (r) by.set(r.key, r); } return [...by.values()]; };
  const seenKeys = () => st.notes.list.filter(n => n.profile === S.me && n.prompt.startsWith('listing:')).map(n => n.prompt.slice(8));
  function reactKeys() {
    // the listings the two profiles' own formulas rank most differently (g.other: the other profile's score) make good questions
    const live = S.groups.filter(g => !g.result.cut && g.status !== 'removed'), top = live.slice().sort((a, b) => b.result.score - a.result.score);
    const cands = [...top.slice(0, 120), ...top.slice(120).filter(g => stateOf(g).favourite || stateOf(g).status === 'ecarte')].map(g => { const sta = stateOf(g), chips = chipsOf(g.l, g.result, who());
      return { key: g.key, score: g.result.score, pros: chips.filter(c => c.good).length, cons: chips.filter(c => !c.good).length, diff: g.other ? Math.abs(g.result.score - g.other.score) : 0,
        flag: sta.status === 'ecarte' ? 'out' : sta.favourite ? 'fav' : null }; });
    return pickMix(cands, seenKeys(), 5).map(x => x.key);
  }
  const toRow = id => { st.flash = id; st.mode = 'list'; if (rowOf(id).multi) st.open.add(id); go('rate'); };

  // a viewer answers nothing: the questions set a member's own formula
  function needProfile() {
    return [h('div', { class: 'empty', id: 'q-readonly' }, h('strong', { text: 'Questions réservées aux membres' }),
      h('p', { text: `Chaque membre répond de son côté pour régler sa propre formule. Avec un accès en lecture seule, les annonces se voient avec la formule de ${profileName(S.profile)}.` }))];
  }
  function head() {
    const tab = (view, n, text) => h('button', { type: 'button', class: 'qs-step', id: `q-step-${view}`, 'aria-current': st.view === view || (view === 'summary' && st.view === 'price') || (view === 'refine' && st.view === 'react') ? 'step' : null, onclick: () => go(view) }, h('i', { text: n }), h('span', { text }));
    const p = precision(mine()), fill = h('i'); fill.style.transform = `scaleX(${p / 100})`;
    return [h('div', { class: 'qs-head' }, h('nav', { class: 'qs-steps', 'aria-label': 'Écrans' }, tab('rate', '1', 'Ce qui compte'), tab('refine', '2', 'Préciser'), tab('summary', '3', 'Bilan'), peer() ? tab('duo', '4', peers().length > 1 ? `Avec ${profileName(peer())}` : 'À deux') : null),
      h('span', { class: 'qs-prec', id: 'q-precision', title: 'Monte avec les lignes notées, les courbes réglées et les comparaisons' }, h('span', { text: `${profileName(S.profile)} · précision de ta formule ` }), h('b', { text: `${p} %` }), h('span', { class: 'bar' }, fill))),
    S.answersOff ? h('p', { class: 'callout', text: "Le serveur n'a pas encore été redémarré : tes réponses ne sont gardées que dans cet onglet pour le moment." }) : null,
    S.formulaOff && !S.answersOff ? h('p', { class: 'callout', id: 'q-formula-off', text: "Le serveur n'a pas encore été redémarré : en attendant, la formule est encore la même pour tous les membres. Tes réponses sont bien gardées ; ta propre formule en sera tirée après le redémarrage." }) : null];
  }
  // a weight set by hand does not follow the answers: say so when its criterion is answered again
  const touched = crit => { if (manualMarks(mine()).includes(crit)) st.askManual = crit; };
  function manualAsk() {
    const k = st.askManual;
    if (!k || !manualMarks(mine()).includes(k)) { st.askManual = null; return null; }
    return h('div', { class: 'callout qs-todo', id: 'q-manual-ask', role: 'status' },
      h('span', { text: `Le poids de « ${CRIT_LABEL[k]} » est réglé à la main : tes réponses ne le changent pas.` }),
      h('span', { class: 'qs-btns' },
        h('button', { class: 'btn small', type: 'button', id: 'q-manual-replace', text: 'Suivre mes réponses', onclick: async () => { await put('mw_' + k, 'skip'); st.askManual = null; draw(true); } }),
        h('button', { class: 'btn small ghost', type: 'button', id: 'q-manual-keep', text: 'Garder mon réglage', onclick: () => { st.askManual = null; draw(true); } })));
  }

  // ---- 1. what matters: the list
  async function setPos(key, pos, crit) { await put('iv_' + key, pos); touched(crit); draw(true); }
  function scale(row, item, x, name) {
    const key = item ? item.id : row.id, own = x && (x.src === 'own' || (!item && x.src !== 'row')), lvl = x ? levelOf(x.pos) : null, pick = lvl ?? 3;
    const g = h('div', { class: 'qs-scale' + (x && !own ? ' inh' : '') + (x && x.src === 'old' ? ' old' : ''), role: 'radiogroup', 'aria-label': name });
    LEVELS.forEach((label, l) => {
      const b = h('button', { type: 'button', class: 'qs-lv' + (lvl != null && l <= lvl ? ' on' : ''), role: 'radio', 'aria-checked': lvl === l ? 'true' : 'false', 'aria-label': label, title: label, tabindex: l === pick ? '0' : '-1', 'data-l': l, 'data-f': `lv:${key}:${l}` }, h('i'));
      b.addEventListener('click', () => {
        // a detailed line tapped again on its own mark follows its row again
        if (item && row.multi && x && x.src === 'own' && lvl === l) put('iv_' + key, null).then(() => draw(true)); else setPos(key, l * 100, row.crit);
      });
      g.append(b);
    });
    g.addEventListener('keydown', e => {
      const d = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1 }[e.key]; if (!d) return;
      const at = +(e.target.dataset.l ?? pick), to = Math.min(LEVELS.length - 1, Math.max(0, at + d));
      e.preventDefault(); if (to !== at) g.children[to].focus();
    });
    return g;
  }
  function rowEl(row, ans, res, t) {
    const c = who(), state = rowState(ans, row.id, res), x = res.rows[row.id], items = itemsOf(row.id), label = row.label(c), open = st.open.has(row.id), curve = itemOf(row.ref).curve;
    const canNudge = x && x.pos >= 50 && x.src !== 'old';
    const nudge = d => (canNudge ? h('button', { type: 'button', class: 'qs-nudge', 'data-nudge': d > 0 ? '+' : '-', 'data-f': `nd:${row.id}:${d}`, disabled: x.pos + d * NUDGE < 50 || x.pos + d * NUDGE > POS_MAX, 'aria-label': `${label} : ${d > 0 ? 'un peu plus' : 'un peu moins'}`,
      title: d > 0 ? 'Un peu plus' : 'Un peu moins', text: d > 0 ? '+' : '−', onclick: () => setPos(row.id, x.pos + d * NUDGE, row.crit) }) : null);
    const el = h('div', { class: 'qs-row', 'data-row': row.id, 'data-state': state },
      h('div', { class: 'qs-row-txt' }, h('b', { class: 'qs-label', text: label }), h('span', { class: 'qs-desc', text: row.desc(c, t) })),
      h('div', { class: 'qs-row-val' }, nudge(-1), h('span', { class: 'qs-val' + (x ? '' : ' none'), 'data-val': row.id, text: x ? positionText(x.pos) : 'à noter' }), nudge(1),
        state !== 'done' && state !== 'none' ? h('span', { class: 'qs-state ' + state, text: STATE_TEXT[state] }) : null),
      scale(row, null, x, label),
      x && (x.src === 'old' || row.multi || (curve && x.pos >= 50)) ? h('div', { class: 'qs-row-foot' },
        x.src === 'old' ? h('span', { class: 'qs-old' }, 'Repris de tes anciennes réponses. ', h('button', { type: 'button', class: 'qs-link', 'data-confirm': row.id, 'data-f': `ok:${row.id}`, text: 'confirmer', onclick: () => setPos(row.id, x.pos, row.crit) })) : null,
        row.multi ? h('button', { type: 'button', class: 'qs-link', 'aria-expanded': open ? 'true' : 'false', 'data-f': `more:${row.id}`, 'data-more': row.id, text: open ? 'replier' : 'détailler',
          onclick: () => { if (open) st.open.delete(row.id); else st.open.add(row.id); draw(true); } }) : null,
        curve && x.pos >= 50 ? h('button', { type: 'button', class: 'qs-link', 'data-curve': row.crit, 'data-f': `cv:${row.id}`, text: res.curves[row.crit] ? 'revoir la courbe' : 'régler la courbe', onclick: () => go('refine', row.id) }) : null) : null);
    const byPoints = st.points.has(row.id);
    if (row.multi && open && byPoints) {
      // the same values as 100 points to share out; the row keeps the total it had
      const vals = Object.fromEntries(items.map(it => [it.id, res.items[it.id] ? res.items[it.id].value : 0])), total = Object.values(vals).reduce((a, b) => a + b, 0), pts = pointsOf(total > 0 ? vals : Object.fromEntries(items.map(it => [it.id, 1])));
      const give = async (id, v) => { const pos = positionsOfPoints(setPoint(pts, id, v), total > 0 ? total : 4 * items.length); for (const it of items) await put('iv_' + it.id, pos[it.id]); touched(row.crit); draw(true); };
      el.append(h('div', { class: 'qs-subs pts', id: `q-subs-${row.id}` },
        h('p', { class: 'dim' }, 'Répartis 100 points entre ces situations. ', h('button', { type: 'button', class: 'qs-link', 'data-points-off': row.id, 'data-f': `pts:${row.id}`, text: 'revenir aux crans', onclick: () => { st.points.delete(row.id); draw(true); } })),
        items.map(it => h('div', { class: 'qs-pt', 'data-item': it.id }, h('span', { class: 'qs-sub-t' }, h('b', { text: it.label(c) }), h('small', { text: ` ${rather(it.vs(c, t[it.crit]))}` })),
          h('span', { class: 'qs-pt-ctl' },
            h('button', { type: 'button', class: 'qs-wstep', 'data-pt-step': '-', 'data-f': `pt-:${it.id}`, 'aria-label': `${it.label(c)} : 5 points de moins`, disabled: pts[it.id] <= 0, text: '−', onclick: () => give(it.id, pts[it.id] - 5) }),
            (() => { const i = h('input', { type: 'number', class: 'qs-num', min: 0, max: 100, step: 1, value: pts[it.id], inputmode: 'numeric', 'data-f': `ptn:${it.id}`, 'aria-label': `${it.label(c)} : points sur 100` }); i.addEventListener('change', () => { const v = parseFloat(i.value); if (Number.isFinite(v)) give(it.id, v); }); return i; })(),
            h('button', { type: 'button', class: 'qs-wstep', 'data-pt-step': '+', 'data-f': `pt+:${it.id}`, 'aria-label': `${it.label(c)} : 5 points de plus`, disabled: pts[it.id] >= 100, text: '+', onclick: () => give(it.id, pts[it.id] + 5) })))),
        h('p', { class: 'dim qs-pt-sum', text: `Total : ${Object.values(pts).reduce((a, b) => a + b, 0)} points.` })));
    } else if (row.multi && open) el.append(h('div', { class: 'qs-subs', id: `q-subs-${row.id}` }, h('p', { class: 'dim' }, 'Chaque ligne suit celle du dessus tant que tu ne la notes pas à part. ', x && x.pos >= 50 ? h('button', { type: 'button', class: 'qs-link', 'data-points': row.id, 'data-f': `pts:${row.id}`, text: 'répartir 100 points', onclick: () => { st.points.add(row.id); draw(true); } }) : null), items.map(it => {
      const ix = res.items[it.id];
      return h('div', { class: 'qs-sub', 'data-item': it.id }, h('span', { class: 'qs-sub-t' }, h('b', { text: it.label(c) }), h('small', { text: ` ${rather(it.vs(c, t[it.crit]))}` })),
        h('span', { class: 'qs-val' + (ix && ix.src === 'own' ? '' : ' none'), text: ix ? positionText(ix.pos) + (ix.src === 'own' ? '' : ' (suit la ligne)') : 'à noter' }), scale(row, it, ix, `${label} : ${it.label(c)}`));
    })));
    return el;
  }
  // ---- 1 bis. the same values on a frieze: chips dragged along one axis
  function frieze(title, id, chips, { readonly = false } = {}) {
    // chips: [{key, label, pos (null = not placed yet), cls, save(pos)}]
    const W = Math.max(280, Math.min(root.clientWidth || 360, 680) - 28), x = pos => pos / POS_MAX * W, LANE = 40;
    const placed = chips.filter(c => c.pos != null), wOf = c => Math.min(W, Math.round(c.label.length * 7.2) + 30);
    const lay = lanes(placed.map(c => ({ id: c.key, x: x(c.pos), w: wOf(c) })), W), nLanes = Math.max(1, ...Object.values(lay).map(l => l.lane + 1));
    const live = h('p', { class: 'qs-axis-live', 'aria-live': 'polite', text: '' });
    const area = h('div', { class: 'qs-axis-area' }); area.style.height = `${34 + nLanes * LANE}px`;
    const axis = h('div', { class: 'qs-axis-line' }, LEVELS.map((label, l) => { const t = h('i', { class: 'qs-tick', title: label }, [0, 3, 6].includes(l) ? h('span', { text: l === 0 ? 'égal' : low(label) }) : null); t.style.left = `${l / 6 * 100}%`; return t; }));
    area.append(axis);
    for (const c of placed) {
      const l = lay[c.key], chip = h(readonly ? 'span' : 'button', { class: 'qs-chip ' + (c.cls || ''), type: readonly ? null : 'button', 'data-chip': c.key, 'data-f': readonly ? null : `chip:${id}:${c.key}`, 'data-pos': c.pos,
        role: readonly ? null : 'slider', 'aria-valuemin': readonly ? null : 0, 'aria-valuemax': readonly ? null : POS_MAX, 'aria-valuenow': readonly ? null : c.pos, 'aria-valuetext': readonly ? null : positionText(c.pos), 'aria-label': readonly ? null : c.label, text: c.label });
      const lead = h('i', { class: 'qs-lead ' + (c.cls || '') });
      const place = pos => { chip.style.left = `${Math.min(Math.max(0, x(pos) - wOf(c) / 2), W - wOf(c))}px`; lead.style.left = `${x(pos)}px`; };
      chip.style.width = `${wOf(c)}px`; chip.style.top = `${34 + l.lane * LANE}px`; chip.style.left = `${l.left}px`; lead.style.left = `${x(c.pos)}px`; lead.style.height = `${22 + l.lane * LANE}px`;
      area.append(lead, chip);
      if (readonly) continue;
      let from = null, pos = c.pos;
      const say = () => { live.textContent = `${c.label} : ${positionText(pos)}`; chip.setAttribute('aria-valuenow', pos); chip.setAttribute('aria-valuetext', positionText(pos)); };
      chip.addEventListener('pointerdown', e => { from = { x: e.clientX, pos }; chip.setPointerCapture(e.pointerId); chip.classList.add('drag'); st.chip = c.key; });
      chip.addEventListener('pointermove', e => { if (!from) return; pos = Math.min(POS_MAX, Math.max(0, Math.round((from.pos + (e.clientX - from.x) / W * POS_MAX) / 5) * 5)); place(pos); say(); });
      const drop = () => { if (!from) return; const moved = pos !== from.pos; from = null; chip.classList.remove('drag'); if (moved) c.save(pos); else draw(true); };
      chip.addEventListener('pointerup', drop); chip.addEventListener('pointercancel', drop);
      chip.addEventListener('keydown', e => {
        const d = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1 }[e.key]; if (!d && e.key !== 'Home' && e.key !== 'End') return;
        e.preventDefault(); st.chip = c.key; c.save(e.key === 'Home' ? 0 : e.key === 'End' ? POS_MAX : Math.min(POS_MAX, Math.max(0, c.pos + d * (e.shiftKey ? 50 : 10))));
      });
      chip.addEventListener('focus', () => { live.textContent = `${c.label} : ${positionText(c.pos)}`; });
    }
    const tray = chips.filter(c => c.pos == null), active = placed.find(c => c.key === st.chip);
    return h('section', { class: 'qs-axis' + (readonly ? ' ro' : ''), id: `q-axis-${id}`, 'aria-label': title }, h('h3', { text: title }),
      !readonly && tray.length ? h('div', { class: 'qs-tray' }, h('span', { class: 'dim', text: 'À placer :' }), tray.map(c => h('button', { type: 'button', class: 'qs-chip wait', 'data-tray': c.key, 'data-f': `tray:${id}:${c.key}`, title: 'Placer sur la frise', text: c.label, onclick: () => { st.chip = c.key; c.save(300); } }))) : null,
      area,
      !readonly && active ? h('div', { class: 'qs-axis-tools' }, h('button', { type: 'button', class: 'qs-wstep', 'data-f': `ax-:${id}`, 'data-axis-step': '-', 'aria-label': `${active.label} : un peu moins`, text: '−', disabled: active.pos <= 0, onclick: () => active.save(Math.max(0, active.pos - NUDGE)) }),
        h('span', { class: 'qs-axis-cur' }, h('b', { text: active.label }), ` : ${positionText(active.pos)}`),
        h('button', { type: 'button', class: 'qs-wstep', 'data-f': `ax+:${id}`, 'data-axis-step': '+', 'aria-label': `${active.label} : un peu plus`, text: '+', disabled: active.pos >= POS_MAX, onclick: () => active.save(Math.min(POS_MAX, active.pos + NUDGE)) })) : null,
      readonly ? null : live);
  }
  function friezes(res) {
    const c = who(), chip = r => ({ key: r.id, label: r.label(c), pos: res.rows[r.id] ? res.rows[r.id].pos : null, cls: res.rows[r.id] && res.rows[r.id].src === 'old' ? 'old' : '', save: pos => setPos(r.id, pos, r.crit) });
    const top = rowsShown().filter(r => res.rows[r.id]).sort((a, b) => res.rows[b.id].pos - res.rows[a.id].pos).slice(0, 8);
    return [h('p', { class: 'dim', id: 'q-axis-help', text: 'Glisse chaque étiquette entre « égal » et « indispensable » : la distance entre deux étiquettes compte autant que leur ordre. Au clavier : flèches (Maj pour aller plus vite).' }),
      GROUP_NAMES.map(g => frieze(g, g.toLowerCase(), rowsShown().filter(r => r.group === g).map(chip))),
      top.length >= 3 ? frieze('Tout ensemble : ce qui compte le plus', 'top', top.map(chip)) : null];
  }
  // a like or a dislike: one continuous track from "rédhibitoire" to "j'adore"; not answered is not "égal"
  function likeRow(ft, res) {
    const x = res.likes[ft.id], on = x != null, val = h('span', { class: 'qs-val' + (on ? (x <= -0.5 ? ' neg' : '') : ' none'), 'data-val': 'f_' + ft.id, text: likeText(x) });
    const save = v => put('bp_' + ft.id, likeStored(v)).then(() => draw(true));
    const slider = h('input', { type: 'range', class: 'qs-like' + (on ? '' : ' unset'), min: -4, max: 4, step: 0.25, value: on ? x : 0, 'data-f': `bp:${ft.id}`, 'data-like': ft.id, 'aria-label': ft.label, 'aria-valuetext': likeText(x) });
    slider.addEventListener('input', () => { slider.classList.remove('unset'); val.classList.remove('none'); val.textContent = likeText(+slider.value); slider.setAttribute('aria-valuetext', likeText(+slider.value)); });
    let keyed = false;
    slider.addEventListener('keydown', () => { keyed = true; }); slider.addEventListener('pointerdown', () => { keyed = false; });
    slider.addEventListener('change', () => { const v = +slider.value, near = Math.round(v); save(!keyed && Math.abs(v - near) <= 0.25 ? near : v); });       // dragged, it snaps lightly to the nine marks; the keyboard gives the fine steps
    const stepBy = d => h('button', { type: 'button', class: 'qs-nudge', 'data-like-step': d > 0 ? '+' : '-', 'data-f': `bp${d}:${ft.id}`, 'aria-label': `${ft.label} : ${d > 0 ? 'un peu mieux' : 'un peu moins bien'}`, disabled: on && (d > 0 ? x >= 4 : x <= -4), text: d > 0 ? '+' : '−', onclick: () => save(Math.min(4, Math.max(-4, (on ? x : 0) + d * 0.5))) });
    return h('div', { class: 'qs-row like', 'data-row': 'f_' + ft.id, 'data-state': on ? 'done' : 'none' },
      h('div', { class: 'qs-row-txt' }, h('b', { class: 'qs-label', text: ft.label }), on ? h('button', { type: 'button', class: 'qs-link', 'data-like-clear': ft.id, 'data-f': `bpx:${ft.id}`, text: 'effacer ma réponse', onclick: () => put('bp_' + ft.id, null).then(() => draw(true)) }) : null),
      h('div', { class: 'qs-row-val' }, val),
      h('div', { class: 'qs-like-ctl' }, stepBy(-1), h('span', { class: 'qs-like-track' }, slider, h('span', { class: 'qs-like-marks', 'aria-hidden': 'true' }, BIPOLAR.map((_, i) => h('i', { class: i === 4 ? 'mid' : i === 0 ? 'stop' : '' })))), stepBy(1)));
  }
  function likes(res) {
    return h('section', { class: 'qs-group', 'aria-label': 'Ce qui te plaît ou te gêne', id: 'q-likes' }, h('h3', { text: 'Ce qui te plaît ou te gêne' }),
      h('p', { class: 'dim qs-like-help' }, h('span', { text: 'rédhibitoire' }), h('span', { text: 'égal' }), h('span', { text: "j'adore" })), FEATURES.map(ft => likeRow(ft, res)));
  }
  // ---- in your own words: stored by the dashboard, read later by a job that only suggests
  const send = (method, path, body) => api(path, { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const loadNotes = async (redraw = true) => {
    try { const r = await api('api/answer-notes'); st.notes = { loaded: true, off: false, list: r.notes || [], themes: r.themes || [] }; }
    catch { st.notes = { loaded: true, off: true, list: [], themes: [] }; }           // a server not restarted yet has no such endpoint
    // only that section is redrawn: a row being tapped while the notes arrive must not be replaced under the finger
    if (redraw && st.view === 'rate') { const el = root.querySelector('#q-words'); if (el) el.replaceWith(words()); }
  };
  function words() {
    if (!st.notes.loaded) { loadNotes(); return h('section', { class: 'qs-group', id: 'q-words' }, h('h3', { text: 'Avec tes mots' }), h('p', { class: 'dim', text: 'Chargement…' })); }
    if (st.notes.off) return h('section', { class: 'qs-group', id: 'q-words' }, h('h3', { text: 'Avec tes mots' }), h('p', { class: 'dim', id: 'q-words-off', text: 'Les réponses en texte libre et les réactions aux annonces seront disponibles après le redémarrage du serveur.' }));
    const c = who(), mineNotes = st.notes.list.filter(n => n.profile === S.me && !n.prompt.startsWith('listing:') || (n.profile === S.me && n.text));
    const area = h('textarea', { id: 'q-words-text', rows: 3, maxlength: 4000, placeholder: 'Écris comme ça vient.', 'aria-label': PROMPTS[st.prompt], 'data-f': 'words' }); area.value = st.draft;
    area.addEventListener('input', () => { st.draft = area.value; sendBtn.disabled = !area.value.trim(); });
    const sendBtn = h('button', { class: 'btn primary', type: 'button', id: 'q-words-send', disabled: !st.draft.trim(), text: 'Envoyer', onclick: async () => {
      const text = area.value.trim(); if (!text) return;
      try { await send('POST', 'api/answer-notes', { prompt: PROMPTS[st.prompt], text, catalog: catalog(c) }); st.draft = ''; toast('Noté. Une analyse proposera des ajustements dans l\'heure ; rien ne change sans toi.'); await loadNotes(false); }
      catch { toast("Le texte n'a pas pu être enregistré. Vérifie la connexion puis réessaie.", { error: true }); }
      draw(true); } });
    const decide = async (n, key, decision, write) => {
      try { if (write) await put(write.key, write.value); await send('PUT', `api/answer-notes/${n.id}/decisions`, { decisions: { [key]: decision } }); await loadNotes(false); } catch { toast("La décision n'a pas pu être enregistrée.", { error: true }); }
      draw(true); };
    const sugRow = (n, key, text, quote, write) => { const d = n.decisions[key];
      return h('li', { class: 'qs-sug-row' + (d ? ' ' + d : ''), 'data-sug': `${n.id}:${key}` }, h('span', {}, h('b', { text }), quote ? h('small', { text: ` « ${quote} »` }) : null),
        d ? h('span', { class: 'qs-tag' + (d === 'accepted' ? ' ok' : ''), text: d === 'accepted' ? 'accepté' : 'refusé' })
          : h('span', { class: 'qs-btns' }, h('button', { class: 'btn small', type: 'button', 'data-accept': key, 'data-f': `acc:${n.id}:${key}`, disabled: !write, text: 'Accepter', onclick: () => decide(n, key, 'accepted', write) }),
            h('button', { class: 'btn small ghost', type: 'button', 'data-reject': key, 'data-f': `rej:${n.id}:${key}`, text: 'Refuser', onclick: () => decide(n, key, 'rejected', null) }))); };
    const res = resolve(mine());
    const noteEl = n => { const r = n.result, rows = r ? [...r.adjustments.map((a, i) => sugRow(n, `a${i}`, suggestionText(a, c), a.quote, suggestionWrite(res, a))),
      ...r.filters.map((f, i) => sugRow(n, `f${i}`, `${suggestionText({ ...f, direction: 'more', strength: 3 }, c).split(' : ')[0]} : à mettre tout en haut de l'échelle (un filtre sera proposé)`, f.quote, suggestionWrite(res, f, true)))] : [];
      return h('div', { class: 'qs-note-card', 'data-note': n.id, 'data-status': n.status }, h('p', { class: 'qs-note-q dim', text: n.prompt.startsWith('listing:') ? 'À propos d\'une annonce' : n.prompt }), h('p', { class: 'qs-note-t', text: n.text }),
        n.status === 'pending' ? h('p', { class: 'qs-state refine', text: 'en attente d\'analyse (dans l\'heure)' }) : n.status === 'failed' ? h('p', { class: 'qs-state skipped', text: "l'analyse n'a pas abouti ; elle sera retentée" })
          : rows.length ? [h('p', { class: 'dim', text: 'Ce que l\'analyse en retient. Accepter déplace la ligne d\'un cran ou plus ; rien n\'est appliqué sans toi.' }), h('ul', { class: 'qs-sugs' }, rows)]
            : h('p', { class: 'dim', text: r && r.new_themes.length ? 'Rien qui touche une ligne existante ; voir les idées de critères ci-dessous.' : 'Rien à ajuster d\'après ce texte.' }),
        h('button', { type: 'button', class: 'qs-link', 'data-note-del': n.id, text: 'supprimer ce texte', onclick: async () => { try { await api(`api/answer-notes/${n.id}`, { method: 'DELETE' }); await loadNotes(false); } catch { /* shown as still there */ } draw(true); } })); };
    return h('section', { class: 'qs-group', 'aria-label': 'Avec tes mots', id: 'q-words' }, h('h3', { text: 'Avec tes mots' }),
      h('div', { class: 'qs-row words' },
        h('div', { class: 'qs-opts', role: 'radiogroup', 'aria-label': 'Question' }, PROMPTS.map((q, i) => h('button', { type: 'button', class: 'qs-opt', role: 'radio', 'aria-checked': st.prompt === i ? 'true' : 'false', 'data-prompt': i, 'data-f': `pr:${i}`, text: q, onclick: () => { st.prompt = i; draw(true); } }))),
        area, h('div', { class: 'qs-btns' }, sendBtn, h('span', { class: 'dim', text: 'Seul ce texte est envoyé à l\'analyse (un modèle d\'IA), jamais les annonces ni vos noms.' }))),
      h('div', { class: 'qs-row words' }, h('div', { class: 'qs-row-txt' }, h('b', { class: 'qs-label', text: 'Réagir à de vraies annonces' }), h('span', { class: 'qs-desc', text: 'Cinq annonces au plus : pour chacune, dis d\'un tap ce qui te plaît et ce qui te gêne.' })),
        h('button', { class: 'btn', type: 'button', id: 'q-react-open', text: 'Commencer', onclick: () => go('react') })),
      mineNotes.slice().reverse().map(noteEl),
      st.notes.themes.length ? h('div', { class: 'qs-row words', id: 'q-themes' }, h('div', { class: 'qs-row-txt' }, h('b', { class: 'qs-label', text: 'Idées de critères qui n\'existent pas encore' }), h('span', { class: 'qs-desc', text: 'Ce que vos textes évoquent et que le classement ne sait pas encore noter.' })),
        h('ul', { class: 'qs-themes' }, st.notes.themes.map(t => h('li', {}, h('b', { text: t.label }), t.count > 1 ? ` (${t.count} fois)` : '', t.quotes[0] ? h('small', { class: 'dim', text: ` « ${t.quotes[0]} »` }) : null)))) : null);
  }
  // ---- reaction to a real listing: first how tempting it is (the score stays hidden), then only what counted
  function react() {
    const R = st.react || { keys: [], i: 0, states: {}, order: [], done: [], recap: true }, key = R.keys[R.i], g = key && !R.recap ? S.byKey.get(key) : null, kids = [head()], c = who();
    if (!g) {
      // the recap: what the reactions of this session would change, to apply or not. Never silent.
      const nudges = sessionNudges(R.done), res = resolve(mine()), n = R.done.length;
      const apply = async () => { for (const x of nudges) { const w = quarterWrite(resolve(mine()), x.target, x.steps); await put(w.key, w.value); } toast('Lignes ajustées d\'après tes réactions. Le bilan en tient compte.'); go('summary'); };
      kids.push(h('div', { class: 'qs-card', id: 'q-react-end' }, h('p', { class: 'qs-kicker', text: n ? plural(n, 'réaction enregistrée', 'réactions enregistrées') : 'Réactions aux annonces' }),
        h('h2', { text: nudges.length ? `Voici ce que ${n > 1 ? `tes ${n} réactions changeraient` : 'ta réaction changerait'}` : n ? 'Rien à ajuster pour l\'instant' : R.keys.length ? 'Aucune réaction cette fois' : 'Pas d\'annonce à montrer pour l\'instant' }),
        nudges.length ? [h('p', { text: 'Là où tu étais loin de ta formule, ce que tu as touché dit quelles lignes bouger, par petits pas. Rien n\'est encore changé.' }),
          h('ul', { class: 'qs-sugs', id: 'q-recap' }, nudges.map(x => { const w = quarterWrite(res, x.target, x.steps);
            return h('li', { class: 'qs-sug-row', 'data-recap': w.key }, h('b', { text: targetLabel(x.target, c) }), h('span', { text: `${x.target.feature ? (x.steps > 0 ? 'te plaît' : 'te gêne') : 'compte'} ${Math.abs(x.steps) >= 3 ? 'nettement' : 'un peu'} ${x.target.feature || x.steps > 0 ? 'plus' : 'moins'}` },
              h('small', { class: 'dim', text: ` (${Math.abs(x.steps)} quart${Math.abs(x.steps) > 1 ? 's' : ''} de cran)` }))); }))]
          : h('p', { text: n ? 'Tes réactions sont gardées : elles servent à mesurer, dans le bilan, si ta formule te ressemble. Aucune ligne ne bouge sans que tu aies touché ce qui a compté sur une annonce où tu étais loin de ta formule.'
            : R.keys.length ? 'Les annonces passées ne reviendront pas.' : 'Tu as déjà réagi aux annonces les plus parlantes. De nouvelles viendront avec les prochaines collectes.' }),
        h('div', { class: 'qs-btns' }, nudges.length ? h('button', { class: 'btn primary', type: 'button', id: 'q-recap-apply', text: 'Appliquer ces ajustements', onclick: apply }) : null,
          h('button', { class: nudges.length ? 'btn' : 'btn primary', type: 'button', id: 'q-recap-cancel', text: nudges.length ? 'Ne rien changer' : 'Voir le bilan', onclick: () => go('summary') }),
          h('button', { class: 'btn ghost', type: 'button', id: 'q-react-again', text: 'Encore des annonces', onclick: () => go('react') }))));
      return [h('div', { class: 'qs', id: 'q-react' }, kids)];
    }
    const chips = chipsOf(g.l, g.result, who()), answered = R.appeal != null, sc = g.result.score, gap = answered ? R.appeal * 100 - sc : 0;
    const fill = h('i'); fill.style.transform = `scaleX(${R.i / R.keys.length})`;
    const record = async skipped => {
      const pros = R.order.filter(id => R.states[id] === 'pro'), cons = R.order.filter(id => R.states[id] === 'con');
      const data = skipped ? { skipped: true, score: Math.round(sc * 10) / 10 } : { appeal: R.appeal, pros, cons, score: Math.round(sc * 10) / 10 };
      try {
        const saved = await send('POST', 'api/answer-notes', { prompt: 'listing:' + key, text: skipped ? '' : (R.text || '').trim(), catalog: skipped ? [] : catalog(c), data });
        // a server started before this version keeps the note but not the reaction itself: say so, once
        if (!skipped && !('data' in saved) && !R.warned) { R.warned = true; toast("Le serveur doit être redémarré pour garder tes réactions : pour l'instant l'annonce est seulement marquée comme vue.", { error: true }); }
        await loadNotes(false);
      } catch { toast("La réaction n'a pas pu être enregistrée.", { error: true }); }
      if (!skipped) R.done.push({ reaction: { key, appeal: R.appeal, pros, cons, score: sc }, chips });
      R.i++; R.appeal = null; R.states = {}; R.order = []; R.text = ''; if (R.i >= R.keys.length) R.recap = true; draw(); };
    // the listing as on the list: photos first, price, facts, links. No score before the answer.
    const ad = h('article', { class: 'card qs-ad', 'data-key': key }, h('div', { class: 'card-main' }, photoBrowser(g), h('div', { class: 'body' },
      h('div', { class: 'head' }, h('div', { class: 'head-txt' }, priceEl(g.l), h('div', { class: 'facts-line' }, factsText(g.l).map(t => h('span', { text: t })), h('span', { class: 'city', text: [g.l.city, g.l.postal_code].filter(Boolean).join(' ') || 'Ville ?' })))),
      g.l.ai && g.l.ai.summary ? h('div', { class: 'ai-sum', text: g.l.ai.summary }) : g.l.title ? h('div', { class: 'ai-sum', text: g.l.title }) : null,
      h('div', { class: 'actions' }, h('button', { class: 'btn', type: 'button', id: 'q-react-detail', text: 'Détail', onclick: () => ctx.openDetails(g) }),
        // one link to the original ad (the first publication with a link); the others are in the detail
        (() => { const all = sourceButtons(g), a = all.find(x => x.tagName === 'A') || all[0]; if (a && a.tagName === 'A') a.textContent = "Voir l'annonce d'origine"; return a; })()))));
    const val = h('b', { class: 'qs-val' + (answered ? '' : ' none'), id: 'q-appeal-val', text: answered ? appealText(R.appeal) : 'à toi de dire' });
    const slider = h('input', { type: 'range', class: 'qs-like qs-appeal' + (answered ? '' : ' unset'), id: 'q-appeal', min: 0, max: 100, step: 1, value: answered ? Math.round(R.appeal * 100) : 50, 'data-f': 'appeal', 'aria-label': 'Cette annonce te tente ?', 'aria-valuetext': appealText(R.appeal) });
    slider.addEventListener('input', () => { slider.classList.remove('unset'); val.classList.remove('none'); val.textContent = appealText(+slider.value / 100); slider.setAttribute('aria-valuetext', appealText(+slider.value / 100)); });
    slider.addEventListener('change', () => { R.appeal = +slider.value / 100; draw(true); });
    const area = h('textarea', { id: 'q-react-text', rows: 2, maxlength: 4000, placeholder: 'Autre chose sur cette annonce ? (facultatif)', 'aria-label': 'Autre chose sur cette annonce', 'data-f': 'reacttext' }); area.value = R.text || ''; area.addEventListener('input', () => { R.text = area.value; });
    kids.push(h('div', { class: 'qs-top' }, h('span', { class: 'qs-count', id: 'q-step', text: `Annonce ${R.i + 1} sur ${R.keys.length}` }), h('span', { class: 'bar' }, fill)), ad,
      h('div', { class: 'qs-card', 'data-q': 'react', 'data-key': key, id: 'q-card' },
        h('h2', { id: 'q-ask', tabindex: '-1', text: 'Cette annonce te tente ?' }),
        h('div', { class: 'qs-appeal-wrap' }, h('div', { class: 'qs-appeal-val' }, val), h('span', { class: 'qs-like-track' }, slider, h('span', { class: 'qs-like-marks', 'aria-hidden': 'true' }, APPEAL.map(() => h('i')))),
          h('div', { class: 'qs-appeal-marks', 'aria-hidden': 'true' }, APPEAL.map(t => h('span', { text: t.charAt(0).toLowerCase() + t.slice(1) })))),
        answered ? [
          h('p', { class: 'qs-reveal', id: 'q-reveal', role: 'status', text: `Ta formule la notait ${Math.round(sc)} sur 100 : ${Math.abs(gap) < 15 ? 'vous êtes à peu près d\'accord' : gap < 0 ? 'tu es moins emballé qu\'elle' : 'tu es plus emballé qu\'elle'}.` }),
          h('p', { class: 'qs-q', id: 'q-chips-help', text: 'Touche seulement ce qui a compté.' }),
          h('p', { class: 'dim', text: 'Un tap : ça me plaît. Deux taps : ça me gêne. Trois : rien.' }),
          h('div', { class: 'qs-chips2', id: 'q-chips', role: 'group', 'aria-labelledby': 'q-chips-help' }, chips.map(ch => { const s2 = R.states[ch.id] || null;
            return h('button', { type: 'button', class: 'qs-chip2' + (s2 ? ' ' + s2 : ''), 'data-chip': ch.id, 'data-state': s2 || 'none', 'data-f': `chip:${ch.id}`, 'aria-label': `${ch.text} : ${s2 === 'pro' ? 'ça me plaît' : s2 === 'con' ? 'ça me gêne' : 'sans avis'}`,
              onclick: () => { const nx = chipCycle(s2); R.states[ch.id] = nx; R.order = R.order.filter(id => id !== ch.id); if (nx) R.order.push(ch.id); draw(true); } }, s2 ? h('b', { text: s2 === 'pro' ? '+ ' : '− ' }) : null, ch.text); })),
          area] : h('p', { class: 'dim', id: 'q-appeal-hint', text: 'Glisse le curseur à ton impression d\'ensemble, sans réfléchir aux critères.' })),
      h('div', { class: 'qs-nav' }, answered ? h('button', { class: 'btn primary', type: 'button', id: 'q-react-next', text: R.i + 1 < R.keys.length ? 'Annonce suivante' : 'Terminer', onclick: () => record(false) }) : null,
        h('button', { class: 'btn ghost', type: 'button', id: 'q-react-skip', text: 'Passer', onclick: () => record(true) }), h('button', { class: 'btn', type: 'button', id: 'q-stop', text: 'Ça suffit', onclick: () => { R.recap = true; draw(); } })));
    return [h('div', { class: 'qs', id: 'q-react' }, kids)];
  }
  function rate() {
    const ans = mine(), res = resolve(ans), t = thr();
    const open = rowsShown().filter(r => rowState(ans, r.id, res) === 'none'), old = rowsShown().filter(r => rowState(ans, r.id, res) === 'old'), todo = open.length + res.skipped.length;
    const rated = rowsShown().length - open.length;
    const resume = () => { if (open.length) { st.flash = open[0].id; st.mode = 'list'; draw(true); } else go('refine', 'skipped'); };
    const seg = (mode, text) => h('button', { type: 'button', role: 'tab', id: `q-mode-${mode}`, 'aria-selected': st.mode === mode ? 'true' : 'false', text, onclick: () => { st.mode = mode; draw(); } });
    const fill = h('i'); fill.style.transform = `scaleX(${rated / rowsShown().length})`;
    return [h('div', { class: 'qs' }, head(),
      h('p', { class: 'qs-intro', id: 'q-intro' }, h('strong', { text: "Un tap par ligne, à l'instinct. " }), 'Tes réponses servent à comparer les critères entre eux : ceux que tu notes se partagent le poids qu\'ils ont déjà. Le poids du coût se règle à part, dans le bilan. Tout se change à tout moment.'),
      rated && todo ? h('div', { class: 'callout qs-todo', id: 'q-todo' },
        h('span', {}, h('b', { text: `${plural(todo, 'question passée', 'questions passées')} ou sans réponse` }), open.length ? ` : ${open.map(r => low(r.label(who()))).join(', ')}.` : '.'),
        h('button', { class: 'btn small', type: 'button', id: 'q-resume', text: todo > 1 ? `Reprendre les ${todo} questions passées` : 'Reprendre la question passée', onclick: resume })) : null,
      old.length ? h('p', { class: 'callout', id: 'q-old' }, `${plural(old.length, 'ligne reprise', 'lignes reprises')} de tes anciennes réponses en euros, traduites sur la nouvelle échelle : confirme-les ou change-les.`) : null,
      manualAsk(),
      h('div', { class: 'qs-bar' }, h('div', { class: 'seg', role: 'tablist', 'aria-label': 'Présentation' }, seg('list', 'Liste'), seg('axis', 'Frise')),
        h('span', { class: 'qs-legend', 'aria-hidden': 'true' }, h('span', { text: 'égal' }), h('span', { class: 'qs-scale demo' }, LEVELS.map((_, l) => h('span', { class: 'qs-lv on', 'data-l': l }, h('i')))), h('span', { text: 'indispensable' }))),
      st.mode === 'axis' ? friezes(res) : [GROUP_NAMES.map(g => h('section', { class: 'qs-group', 'aria-label': g }, h('h3', { text: g }), rowsShown().filter(r => r.group === g).map(r => rowEl(r, ans, res, t)))), likes(res), words()],
      h('div', { class: 'qs-foot' },
        h('span', { class: 'qs-prog' }, h('b', { id: 'q-count', text: `${rated} sur ${rowsShown().length}` }), h('span', { class: 'bar' }, fill)),
        h('button', { class: 'btn', type: 'button', id: 'q-to-summary', text: 'Bilan', onclick: () => go('summary') }),
        h('button', { class: 'btn primary', type: 'button', id: 'q-to-refine', disabled: !res.any, text: 'Préciser', onclick: () => go('refine') })))];
  }

  // ---- 2. a short batch of varied questions
  function makeBatch(scope) {
    const ans = mine(), res = resolve(ans);
    if (scope === 'skipped') return nextQuestions(ans, { n: 40, skipped: true, spread: spreads(), hidden });
    if (scope) {
      const row = rowOf(scope), mineIds = itemsOf(scope).map(i => i.id);
      return [...(itemOf(row.ref).curve ? [{ type: 'curve', crit: row.crit, key: 'sk_cv_' + row.crit }] : []),
        ...res.pairs.filter(p => mineIds.includes(p.a) || mineIds.includes(p.b)).map(p => ({ type: 'pair', a: p.a, b: p.b, key: p.key })),
        ...nextQuestions(ans, { n: 4, row: scope, spread: spreads(), hidden }).filter(q => q.type === 'pair')];
    }
    return nextQuestions(ans, { n: BATCH, spread: spreads(), hidden });
  }
  // the curve of a continuous criterion: two thresholds to pick, points to drag
  function curveCard(k) {
    const c = who(), def = CURVES[k], res = resolve(mine()), saved = res.curves[k], cur = saved || thresholds(k, S.draft), o = peer(), theirs = o ? resolve(S.answers[o] || {}).curves[k] : null;
    const detail = st.detail.has(k) || !!(saved && saved.ys), u = v => (def.unit === '€' ? `${fmt0(v)} €` : `${fmt1(v)} ${def.unit}`);
    const tick = def.half ? (cur.comfort + cur.bother) / 2 : cur.bother;            // the second anchor as it was asked
    // before any answer the sketch shows the curve in force (not answering changes nothing)
    const pts = saved ? curvePoints(cur.comfort, cur.bother, saved.ys) : (S.draft[k].curve || null);
    const xs = [...def.comfort, ...(def.half ? [] : def.bother), cur.comfort, cur.bother, ...(theirs ? [theirs.comfort, theirs.bother] : [])], x0 = Math.min(...xs), x1 = Math.max(...xs), Wd = 320, Hd = 150, L = 14, Rr = 14, T = 16, B = 30;
    const X = v => L + (v - x0) / (x1 - x0) * (Wd - L - Rr), Y = y => T + (1 - y) * (Hd - T - B);
    const itemRef = ITEMS.find(i => i.crit === k && i.curve), noteAt = v => { const p = pts || curvePoints(cur.comfort, cur.bother); let lo = p[0], hi = p[p.length - 1]; if (v <= lo[0]) return lo[1]; if (v >= hi[0]) return hi[1];
      for (let i = 1; i < p.length; i++) if (v <= p[i][0]) { lo = p[i - 1]; hi = p[i]; break; } return lo[1] + (hi[1] - lo[1]) * (v - lo[0]) / (hi[0] - lo[0]); };
    const path = p => { const q = p || curvePoints(cur.comfort, cur.bother); return [[x0, q[0][1]], ...q, [x1, q[q.length - 1][1]]].map(([a, b], i) => `${i ? 'L' : 'M'}${X(a).toFixed(1)},${Y(b).toFixed(1)}`).join(' '); };
    const mid = (cur.comfort + cur.bother) / 2;
    const g = svg('svg', { viewBox: `0 0 ${Wd} ${Hd}`, class: 'qs-curve', role: 'img', 'aria-label': `Note de ${CRIT_LABEL[k]} : 100 % à ${u(cur.comfort)}, ${Math.round(noteAt(mid) * 100)} % à ${u(mid)}, 0 % à ${u(cur.bother)}` },
      svg('line', { x1: L, x2: Wd - Rr, y1: Y(0), y2: Y(0), class: 'ax' }), svg('line', { x1: L, x2: Wd - Rr, y1: Y(1), y2: Y(1), class: 'ax top' }),
      theirs ? svg('path', { d: path(curvePoints(theirs.comfort, theirs.bother, theirs.ys)), class: 'other' }) : null,
      svg('path', { d: path(pts), class: 'line' }));
    const lab = (v, y, text, cls) => { const t = svg('text', { x: Math.min(Wd - 4, Math.max(4, X(v))), y, class: 'lab ' + (cls || ''), 'text-anchor': X(v) < 40 ? 'start' : X(v) > Wd - 40 ? 'end' : 'middle' }); t.textContent = text; return t; };
    g.append(svg('line', { x1: X(cur.comfort), x2: X(cur.comfort), y1: Y(1), y2: Y(0), class: 'guide' }), svg('line', { x1: X(cur.bother), x2: X(cur.bother), y1: Y(1), y2: Y(0), class: 'guide' }),
      lab(cur.comfort, Hd - 14, u(cur.comfort), 'x'), lab(cur.bother, Hd - 14, u(cur.bother), 'x'), lab(cur.comfort, Hd - 2, '100 %', 'dim'), lab(cur.bother, Hd - 2, '0 %', 'dim'));
    const store = async (comfort, second, ys) => {            // second: the bother threshold, or for the cost the "starts to hurt" anchor
      await put('tc_' + k, comfort); await put('tg_' + k, second);
      for (let n = 0; n < 3; n++) { const key = `cp_${k}_${n + 1}`; if (ys) await put(key, Math.round(ys[n] * 100)); else if (has(key)) await put(key, null); }
      if (has('sk_cv_' + k)) await put('sk_cv_' + k, null);
      touched(k); draw(true);
    };
    if (detail) {
      // three points to drag up and down, kept rising from the bother end to the comfort end
      const ys = saved && saved.ys ? saved.ys.slice() : CURVE_G.map(shapeAt), line = g.querySelector('.line');
      CURVE_G.forEach((gg, n) => {
        const xv = cur.bother + (cur.comfort - cur.bother) * gg, dot = svg('circle', { cx: X(xv), cy: Y(ys[n]), r: 9, class: 'pt', tabindex: 0, role: 'slider', 'data-pt': n, 'data-f': `pt:${k}:${n}`, 'aria-label': `Note à ${u(xv)}`, 'aria-valuemin': 0, 'aria-valuemax': 100, 'aria-valuenow': Math.round(ys[n] * 100) });
        const lim = y => Math.min(n < 2 ? ys[n + 1] : 1, Math.max(n ? ys[n - 1] : 0, y));
        const show = () => { dot.setAttribute('cy', Y(ys[n])); dot.setAttribute('aria-valuenow', Math.round(ys[n] * 100)); line.setAttribute('d', path(curvePoints(cur.comfort, cur.bother, ys))); note.textContent = `Note à ${u(xv)} : ${Math.round(ys[n] * 100)} %`; };
        let drag = false;
        dot.addEventListener('pointerdown', e => { drag = true; dot.setPointerCapture(e.pointerId); e.preventDefault(); });
        dot.addEventListener('pointermove', e => { if (!drag) return; const r = g.getBoundingClientRect(), y = 1 - ((e.clientY - r.top) / r.height * Hd - T) / (Hd - T - B); ys[n] = lim(Math.round(y * 20) / 20); show(); });
        const end = () => { if (!drag) return; drag = false; store(cur.comfort, tick, ys); };
        dot.addEventListener('pointerup', end); dot.addEventListener('pointercancel', end);
        dot.addEventListener('keydown', e => { const d = { ArrowUp: 1, ArrowRight: 1, ArrowDown: -1, ArrowLeft: -1 }[e.key]; if (!d) return; e.preventDefault(); ys[n] = lim(Math.round((ys[n] + d * 0.05) * 20) / 20); store(cur.comfort, tick, ys); });
        g.append(dot);
      });
    } else { const m = svg('circle', { cx: X(mid), cy: Y(noteAt(mid)), r: 4, class: 'mid' }); g.append(m, (() => { const up = cur.comfort > cur.bother, t = svg('text', { x: X(mid) + (up ? -10 : 10), y: Y(noteAt(mid)) - 8, class: 'lab m', 'text-anchor': up ? 'end' : 'start' }); t.textContent = `${Math.round(noteAt(mid) * 100)} % à ${u(mid)}`; return t; })()); }
    const note = h('p', { class: 'qs-curve-note dim', 'aria-live': 'polite', text: detail ? 'Glisse un point vers le haut ou le bas (au clavier : flèches).' : '' });
    const bad = (name, v, other) => ((name === 'comfort') === (def.comfort[0] > def.bother[0]) ? v <= other : v >= other);
    const give = (name, v) => (name === 'comfort' ? store(v, tick, saved ? saved.ys : null) : store(cur.comfort, v, saved ? saved.ys : null));
    // a short list, or any number typed: either way an anchor of the curve, never the end of a straight ramp
    const pick = (name, q, options, value, other) => { const typed = saved && !options.includes(value);
      const num = h('input', { type: 'number', class: 'qs-num', id: `q-num-${name}`, inputmode: 'numeric', step: def.unit === '€' ? 50 : 1, min: 0, placeholder: 'autre', value: typed ? value : null, 'data-f': `num:${name}:${k}`, 'aria-label': `${q} Autre valeur, en ${def.unit === '€' ? 'euros' : def.unit}` });
      num.addEventListener('change', () => { const v = parseFloat(num.value); if (Number.isFinite(v) && v > 0 && !bad(name, v, other)) give(name, Math.round(v)); else { num.value = ''; note.textContent = name === 'comfort' ? 'Cette valeur doit rester du bon côté de la seconde.' : 'Cette valeur doit rester du bon côté de la première.'; } });
      return h('div', { class: 'qs-pick' }, h('p', { class: 'qs-q', id: `q-${name}-${k}`, text: q }),
        h('div', { class: 'qs-opts', role: 'radiogroup', 'aria-labelledby': `q-${name}-${k}` }, options.map(v => h('button', { type: 'button', class: 'qs-opt', role: 'radio', 'aria-checked': saved && value === v ? 'true' : 'false', 'data-f': `${name}:${k}:${v}`, [`data-${name}`]: v,
          disabled: bad(name, v, other), text: u(v), onclick: () => give(name, v) })), h('span', { class: 'qs-num-wrap' + (typed ? ' on' : '') }, num, h('span', { text: def.unit }))));
    };
    return h('div', { class: 'qs-card', 'data-q': 'curve', 'data-crit': k, id: 'q-card' },
      h('p', { class: 'qs-kicker', text: itemRef ? rowOf(itemRef.row).label(c) : 'Le coût total par mois' }), h('h2', { id: 'q-ask', tabindex: '-1', text: 'Où est la limite ?' }),
      def.note ? h('p', { class: 'qs-context', text: def.note }) : null,
      pick('comfort', def.comfortQ(c), def.comfort, cur.comfort, tick), pick('bother', def.botherQ(c), def.bother, tick, cur.comfort),
      h('div', { class: 'qs-curve-wrap' }, g, note,
        h('p', { class: 'dim qs-curve-cap', id: 'q-curve-cap', text: saved ? `${def.half ? `Un quart de la note est perdu à ${u(tick)} ; elle tombe à zéro à ${u(cur.bother)}, de plus en plus vite.` : `Entre les deux, la gêne s'accélère en approchant de ${u(cur.bother)}.`}${theirs ? ` En pointillé : la courbe de ${profileName(o)}.` : ''}` : "Avant ta réponse : la courbe utilisée aujourd'hui. Sans réponse, rien ne change." })),
      h('div', { class: 'qs-btns' },
        h('button', { type: 'button', class: 'qs-link', id: 'q-curve-detail', 'aria-pressed': detail ? 'true' : 'false', 'data-f': `det:${k}`, text: detail ? 'forme par défaut' : 'ajuster la forme',
          onclick: async () => { if (detail) { st.detail.delete(k); if (saved) await store(cur.comfort, tick, null); else draw(true); } else { st.detail.add(k); if (!saved) await store(cur.comfort, tick, null); else draw(true); } } }),
        saved ? h('button', { type: 'button', class: 'qs-link', id: 'q-curve-reset', 'data-f': `rst:${k}`, text: 'oublier ma réponse', onclick: async () => { st.detail.delete(k); for (const key of ['tc_' + k, 'tg_' + k, `cp_${k}_1`, `cp_${k}_2`, `cp_${k}_3`]) if (has(key)) await put(key, null); draw(true); } }) : null));
  }
  function pairCard(q, next) {
    const c = who(), t = thr(), key = pairKey(q.a, q.b), cur = has(key) ? mine()[key].value : null, A = itemOf(q.a), Bi = itemOf(q.b);
    const side = (letter, it) => h('div', { class: 'qs-side', 'data-side': letter }, h('i', { class: 'qs-letter', text: letter }), h('b', { text: it.label(c) }), h('small', { text: rather(it.vs(c, t[it.crit])) }));
    let busy = false;
    const answer = async (v, btn) => { if (busy) return; busy = true; btn.setAttribute('aria-pressed', 'true'); await put(key, v); touched(A.crit); touched(Bi.crit); setTimeout(next, 170); };
    return h('div', { class: 'qs-card', 'data-q': 'pair', 'data-pair': key, id: 'q-card' },
      h('p', { class: 'qs-kicker', text: A.crit === Bi.crit ? CRIT_LABEL[A.crit] : 'Entre deux critères' }), h('h2', { id: 'q-ask', tabindex: '-1', text: 'Qu\'est-ce qui compte le plus pour toi ?' }),
      h('div', { class: 'qs-sides' }, side('A', A), side('B', Bi)),
      h('div', { class: 'qs-five', role: 'group', 'aria-labelledby': 'q-ask' }, PAIR_ANSWERS.map((label, i) => { const b = h('button', { type: 'button', class: 'qs-ans', 'data-v': i + 1, 'data-f': `pa:${i + 1}`, 'aria-pressed': cur === i + 1 ? 'true' : 'false' }, label.split(', ').map((s, n) => h(n ? 'small' : 'b', { text: s })));
        b.addEventListener('click', () => answer(i + 1, b)); return b; })),
      cur === 0 ? h('p', { class: 'qs-state skipped', text: 'passée' }) : null);
  }
  function refine() {
    const ans = mine(), res = resolve(ans), batch = st.batch || [], kids = [head()];
    const q = batch[st.qi];
    const answered = x => (x.type === 'curve' ? !!res.curves[x.crit] : Number.isInteger((ans[x.key] || {}).value) && ans[x.key].value > 0);
    if (!q) {
      const more = nextQuestions(ans, { n: BATCH, spread: spreads(), hidden }).length, n = batch.filter(answered).length;
      kids.push(h('div', { class: 'qs-card qs-end', id: 'q-refine-end' },
        h('h2', { text: !batch.length ? (res.any ? 'Rien de plus à préciser pour l\'instant' : 'Commence par « Ce qui compte »') : 'Série terminée' }),
        h('p', { text: !batch.length ? (res.any ? 'Tes comparaisons et tes courbes sont à jour. Tu peux revoir une réponse depuis la liste, à tout moment.' : "Les questions de cet écran portent sur ce que tu as noté à l'écran 1.")
          : `${plural(n, 'réponse', 'réponses')} sur ${batch.length} dans cette série. Le bilan en tient déjà compte.` }),
        manualAsk(),
        h('div', { class: 'qs-btns' },
          more ? h('button', { class: 'btn primary', type: 'button', id: 'q-more', text: `Encore ${Math.min(BATCH, more)}`, onclick: () => go('refine') }) : null,
          h('button', { class: more ? 'btn' : 'btn primary', type: 'button', id: 'q-enough', text: more ? 'Ça suffit, voir le bilan' : 'Voir le bilan', onclick: () => go('summary') }),
          batch.length ? h('button', { class: 'btn ghost', type: 'button', id: 'q-review', text: 'Revoir cette série', onclick: () => { st.qi = 0; draw(); } }) : h('button', { class: 'btn ghost', type: 'button', text: 'Retour à la liste', onclick: () => go('rate') }))));
      return [h('div', { class: 'qs' }, kids)];
    }
    const move = d => { st.qi = Math.max(0, st.qi + d); draw(); };
    const skip = async () => { if (!answered(q) && !has(q.key)) await put(q.key, q.type === 'pair' ? 0 : 1); move(1); };
    const fill = h('i'); fill.style.transform = `scaleX(${st.qi / batch.length})`;
    kids.push(h('div', { class: 'qs-top' }, h('span', { class: 'qs-count', id: 'q-step', text: `${st.scope === 'cost' ? 'Le coût · ' : st.scope && st.scope !== 'skipped' ? rowOf(st.scope).label(who()) + ' · ' : st.scope === 'skipped' ? 'Questions passées · ' : ''}Question ${st.qi + 1} sur ${batch.length}` }), h('span', { class: 'bar' }, fill)),
      manualAsk(), q.type === 'curve' ? curveCard(q.crit) : pairCard(q, () => move(1)),
      h('div', { class: 'qs-nav' },
        h('button', { class: 'btn ghost', type: 'button', id: 'q-prev', disabled: st.qi === 0, text: 'Précédente', onclick: () => move(-1) }),
        answered(q) ? h('button', { class: 'btn primary', type: 'button', id: 'q-next', text: st.qi + 1 < batch.length ? 'Suivante' : 'Terminer', onclick: () => move(1) })
          : h('button', { class: 'btn ghost', type: 'button', id: 'q-skip', text: 'Passer', onclick: skip }),
        h('button', { class: 'btn', type: 'button', id: 'q-stop', text: 'Ça suffit', onclick: () => go('summary') })));
    const wrap = h('div', { class: 'qs', id: 'q-refine' }, kids);
    if (q.type === 'pair') wrap.addEventListener('keydown', e => { if (e.ctrlKey || e.metaKey || e.altKey || !/^[1-5]$/.test(e.key)) return; const b = wrap.querySelector(`.qs-ans[data-v="${e.key}"]`); if (b) { e.preventDefault(); b.click(); } });
    setTimeout(() => { const t = wrap.querySelector('#q-ask'); if (t && root.contains(t) && (!document.activeElement || document.activeElement === document.body)) t.focus({ preventScroll: true }); }, 0);
    return [wrap];
  }

  // ---- 2 bis. either/or price scenarios: their only effect is to suggest a weight for the cost
  function price() {
    const c = who(), t = thr(), ids = st.price || [], id = ids[st.pi], kids = [head()], now = familyShares(S.draft.weights)['Coût'];
    const sug = costSuggestion(mine(), S.draft);
    if (!id) {
      kids.push(h('div', { class: 'qs-card qs-end', id: 'q-price-end' }, h('h2', { text: sug ? `Le coût pèserait ${sug.atMost ? 'au plus ' : ''}environ ${fmt1(sug.pct)} % de la note` : 'Aucun choix pour le moment' }),
        h('p', { text: sug ? `C'est ce que disent ${plural(sug.n, 'scénario auquel tu as répondu', 'scénarios auxquels tu as répondu')}. Aujourd'hui le coût pèse ${fmt1(now)} % dans ta formule.${sug.atMost ? " Tu as pris l'appartement le plus cher jusqu'au plus grand écart proposé : la vraie valeur est peut-être plus basse encore." : ''} Ce n'est qu'une proposition : rien ne change sans toi.` : 'Réponds à un scénario au moins pour avoir une proposition.' }),
        h('div', { class: 'qs-btns' },
          sug && Math.abs(sug.pct - now) >= 0.5 ? h('button', { class: 'btn primary', type: 'button', id: 'q-price-apply', text: `Mettre le coût à ${fmt1(sug.pct)} %`, onclick: async () => {
            const before = clone(S.draft), next = clone(S.draft); next.weights = shareFamilies(S.draft.weights, 'Coût', sug.pct);
            try { await applySettings(next); st.undo = { settings: before }; ctx.settingsApplied(); toast('Poids du coût réglé dans ta formule. Tes annonces sont reclassées.'); } catch { S.draft = before; ctx.settingsApplied(); toast("Le réglage n'a pas pu être enregistré.", { error: true }); }
            go('summary'); } }) : null,
          h('button', { class: sug && Math.abs(sug.pct - now) >= 0.5 ? 'btn' : 'btn primary', type: 'button', id: 'q-price-leave', text: 'Retour au bilan', onclick: () => go('summary') }),
          ids.length ? h('button', { class: 'btn ghost', type: 'button', id: 'q-price-review', text: 'Revoir mes choix', onclick: () => { st.pi = 0; draw(); } }) : null)));
      return [h('div', { class: 'qs' }, kids)];
    }
    const it = itemOf(id), a = mine(), choices = decodeChoices((a['rc_' + id] || {}).value), start = Number.isInteger((a['rs_' + id] || {}).value) ? a['rs_' + id].value : startGap(scenarioEuros(id, S.draft)), sc = scenarioOf(id, S.draft, c);
    const b = bisect(start, choices, st.priceMore === id ? CHOICES_MAX : Math.max(CHOICES, choices.length)), base = basePrice(pool().map(g => costOf(g.l, S.settings).total));
    const move = d => { st.pi = Math.max(0, st.pi + d); draw(); };
    let busy = false;
    const store = async list => { if (!has('rs_' + id)) await put('rs_' + id, start); await put('rc_' + id, list.length ? encodeChoices(list) : null); };
    const choose = async (ch, btn) => { if (busy) return; busy = true; if (btn) btn.classList.add('picked'); await store([...choices, ch]); setTimeout(() => draw(), 160); };
    const opt = (letter, text, vs, amount, extra) => { const btn = h('button', { type: 'button', class: 'qs-flat', id: `q-flat-${letter.toLowerCase()}`, 'data-f': `flat:${letter}` }, h('i', { class: 'qs-letter', text: letter }), h('b', { text }), vs ? h('small', { text: vs }) : null,
      h('span', { class: 'qs-flat-price' }, h('b', { text: euro(amount) }), ' par mois'), extra ? h('span', { class: 'qs-tag', text: extra }) : null); btn.addEventListener('click', () => choose(letter, btn)); return btn; };
    const fill = h('i'); fill.style.transform = `scaleX(${st.pi / ids.length})`;
    const pr = scenarioPrices(base, b.gap || 0, S.draft);
    kids.push(h('div', { class: 'qs-top' }, h('span', { class: 'qs-count', id: 'q-step', text: `Le prix face au reste · Scénario ${st.pi + 1} sur ${ids.length}` }), h('span', { class: 'bar' }, fill)),
      h('div', { class: 'qs-card', 'data-q': 'price', 'data-item': id, id: 'q-card' }, h('p', { class: 'qs-kicker', text: 'Deux appartements identiques, sauf sur ce point et sur le prix' }),
        b.done
          ? [h('h2', { id: 'q-ask', tabindex: '-1', text: 'Noté' }), h('p', { id: 'q-price-result', text: b.equal ? `Pour toi, l'écart juste est d'environ ${euro(b.lo)} par mois.` : b.loSet && b.hiSet ? `Pour toi, l'écart juste est entre ${fmt0(b.lo)} et ${euro(b.hi)} par mois.` : b.atLeast ? `Pour toi, cela vaut au moins ${euro(b.lo)} par mois : tu as pris A à chaque fois.` : `Pour toi, cela vaut moins de ${euro(b.hi)} par mois.` }),
            h('div', { class: 'qs-btns' }, b.more ? h('button', { class: 'btn', type: 'button', id: 'q-price-more', text: 'Affiner encore', onclick: () => { st.priceMore = id; draw(); } }) : null,
              h('button', { class: 'btn ghost', type: 'button', id: 'q-price-redo', text: 'Refaire ces choix', onclick: async () => { st.priceMore = null; await store([]); draw(); } }))]
          : [h('h2', { id: 'q-ask', tabindex: '-1', text: 'Tu prends lequel ?' }),
            h('div', { class: 'qs-flats', role: 'group', 'aria-labelledby': 'q-ask' }, opt('A', sc.better, null, pr.a, `${fmt0(b.gap)} € de plus`), opt('B', sc.worse, null, pr.b, null)),
            (() => { const e = h('button', { type: 'button', class: 'qs-equal', id: 'q-flat-e', 'data-f': 'flat:E', text: 'Égal, je ne sais pas' }); e.addEventListener('click', () => choose('E', e)); return e; })(),
            h('p', { class: 'dim', id: 'q-price-n', text: `Choix ${b.n + 1} sur ${Math.max(CHOICES, choices.length + 1)} au plus. Ces choix ne changent rien tout seuls : ils servent à proposer un poids pour le coût.` })]),
      h('div', { class: 'qs-nav' }, h('button', { class: 'btn ghost', type: 'button', id: 'q-prev', disabled: st.pi === 0, text: 'Précédent', onclick: () => move(-1) }),
        h('button', { class: b.done ? 'btn primary' : 'btn ghost', type: 'button', id: 'q-next', text: st.pi + 1 < ids.length ? (b.done ? 'Suivant' : 'Passer') : 'Terminer', onclick: () => move(1) }),
        h('button', { class: 'btn', type: 'button', id: 'q-stop', text: 'Voir la proposition', onclick: () => { st.pi = ids.length; draw(); } })));
    const wrap = h('div', { class: 'qs', id: 'q-price' }, kids);
    wrap.addEventListener('keydown', e => { if (b.done || e.ctrlKey || e.metaKey || e.altKey) return; const ch = { a: 'A', b: 'B', e: 'E' }[e.key.toLowerCase()]; if (ch) { e.preventDefault(); choose(ch, wrap.querySelector(`#q-flat-${ch.toLowerCase()}`)); } });
    setTimeout(() => { const t = wrap.querySelector('#q-ask'); if (t && root.contains(t) && (!document.activeElement || document.activeElement === document.body)) t.focus({ preventScroll: true }); }, 0);
    return [wrap];
  }

  // ---- 3. what the answers say and change
  const sameFormula = (a, b, shaped) => LINES().every(([k]) => Math.abs((a.weights[k] || 0) - b.weights[k]) < 0.01) && shaped.every(k => JSON.stringify(a[k]) === JSON.stringify(b[k]));
  const ranksOf = settings => { const e = eff(settings), rows = pool().map(g => [g.key, score(g.l, e).score]).sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1)); return new Map(rows.map(([k], i) => [k, i + 1])); };
  const movedBetween = (a, b) => { let n = 0; for (const [key, r] of b) if (a.get(key) !== r) n++; return n; };
  function top10(before, after, title) {
    const p = pool(), by = new Map(p.map(g => [g.key, g]));
    const rc = rankChanges(p.map(g => ({ key: g.key, before: before ? score(g.l, eff(before)).score : g.result.score, after: score(g.l, eff(after)).score })));
    if (!rc.top.length) return h('div', { id: 'q-top10-wrap' });
    const line = t => { const g = by.get(t.key), cls = t.delta > 0 ? 'up' : t.delta < 0 ? 'down' : '';
      return h('li', {}, h('button', { class: 'qs-rank', type: 'button', 'data-key': t.key, onclick: () => ctx.openDetails(g) }, h('b', { text: t.rank }), h('span', { class: 'qs-rank-txt', text: [costText(g.l), surfaceText(g.l), g.l.city].filter(Boolean).join(', ') }),
        h('span', { class: 'qs-delta ' + cls, text: t.entered ? `entre, était ${t.was}e` : t.delta > 0 ? `▲ ${t.delta}` : t.delta < 0 ? `▼ ${-t.delta}` : '=' }))); };
    return h('div', { id: 'q-top10-wrap' }, h('h3', { text: title }), h('ol', { class: 'qs-top10', id: 'q-top10' }, rc.top.map(line)),
      rc.out.length ? h('p', { class: 'dim', id: 'q-out', text: `Sort${rc.out.length > 1 ? 'ent' : ''} des 10 premières : ${rc.out.map(x => { const g = by.get(x.key); return `${costText(g.l)} à ${g.l.city || '?'} (${x.was}e, devient ${x.rank}e)`; }).join(' ; ')}.` }) : null);
  }
  function shapeLines(d) {
    const pc = v => `${Math.round(v * 100)} %`, n = d.settings, out = [], c = who();
    for (const k of d.shaped) {
      if (k in CURVES && n[k].curve) { const t = thresholds(k, n), u = CURVES[k].unit === '€' ? '€' : CURVES[k].unit, mid = (t.comfort + t.bother) / 2, cv = n[k].curve, at = cv.find(p => p[0] === mid);
        out.push(`${CRIT_LABEL[k]} : note pleine jusqu'à ${t.comfort} ${u}, nulle à ${t.bother} ${u}${at ? `, ${pc(at[1])} à mi-chemin (${fmt1(mid)} ${u})` : ''}.`); }
      if (k === 'outdoor') out.push(`Extérieur : balcon ${pc(n.outdoor.balcony)}, terrasse ${pc(n.outdoor.terrace)}, jardin ${pc(n.outdoor.garden)}, jardin sûr pour les chats ${pc(n.outdoor.cat_safe)} de la note.`);
      if (k === 'parking') out.push(`Parking : place incluse 100 %, place en option ${pc(n.parking.optional)}, stationnement facile dans la rue ${pc(n.parking.nearby)}.`);
      if (k === 'layout') out.push(`Agencement : chambre ${pc(n.layout.bedroom)}, bureau ${pc(n.layout.office)}, grand séjour ${pc(n.layout.living)}, WC séparés ${pc(n.layout.wc)} de la note.`);
      if (k === 'aesthetic') out.push(`Esthétique (quand il n'y a ni note tirée des photos ni estimation) : parquet ou stratifié +${Math.round(n.aesthetic.parquet * 100)} points, récent ou rénové +${Math.round(n.aesthetic.recent * 100)}, immeuble ancien ${Math.round(n.aesthetic.old * 100)}.`);
      if (k === 'summer') out.push(`Confort d'été : climatisation 100 % ; sans climatisation, DPE B ${pc(n.summer.dpe.B)}, DPE E ${pc(n.summer.dpe.E)} ; dernier étage ${Math.round(n.summer.top_floor * 100)} points, traversant +${Math.round(n.summer.through * 100)}.`);
      if (k === 'safety') out.push(`Sécurité : les violences comptent pour ${pc(n.safety.w_violence)}, les vols pour ${pc(1 - n.safety.w_violence)}.`);
      if (k === 'paris' && !n.paris.curve) out.push('Accès Paris : le temps compté est celui à pied, bus et transports compris ; le vélo est affiché, jamais noté.');
    }
    for (const [k, label] of LIKES) if (d.likes && k in d.likes) out.push(`${label.charAt(0).toUpperCase()}${label.slice(1)} : ${d.likes[k] > 0 ? '+' : d.likes[k] < 0 ? '−' : ''}${fmt1(Math.abs(d.likes[k]))} point${Math.abs(d.likes[k]) >= 2 ? 's' : ''} sur la note de l'annonce.`);
    void c; return out;
  }
  function fitBlock() {
    const box = (...kids) => h('div', { class: 'qs-fit', id: 'q-agree' }, h('h3', { text: 'Ta formule te ressemble-t-elle ?' }), kids);
    if (!st.notes.loaded) { loadNotes(false).then(() => { const el = root.querySelector('#q-agree'); if (el && st.view === 'summary') el.replaceWith(fitBlock()); }); return box(h('p', { class: 'dim', text: 'Chargement…' })); }
    if (st.notes.off) return box(h('p', { class: 'dim', text: 'Disponible après le redémarrage du serveur.' }));
    const mineR = reactions(S.profile), keys = new Set(mineR.map(r => r.key)), pts = [];
    for (const r of mineR) { const g = S.byKey.get(r.key); pts.push({ key: r.key, appeal: r.appeal, score: g ? g.result.score : r.score }); }
    let implied = 0;
    for (const g of S.groups) { if (keys.has(g.key) || g.status === 'removed') continue; const sta = stateOf(g), a = implicitAppeal(sta.status, sta.favourite); if (a != null) { pts.push({ key: g.key, appeal: a, score: g.result.score, implied: true }); implied++; } }
    const ag = agreement(pts), open = h('button', { class: 'btn small', type: 'button', id: 'q-agree-react', text: mineR.length ? 'Réagir à d\'autres annonces' : 'Réagir à des annonces', onclick: () => go('react') });
    if (ag.pct == null) return box(h('p', { id: 'q-agree-text', text: `Réagis à au moins trois annonces pour le savoir${pts.length ? ` (${pts.length} pour l'instant)` : ''} : tu dis si chacune te tente, et on regarde si ta formule les range comme toi.` }), open);
    const line = p => { const g = S.byKey.get(p.key), what = g ? [costText(g.l), surfaceText(g.l), g.l.city].filter(Boolean).join(', ') : 'annonce disparue';
      return h('li', {}, g ? h('button', { type: 'button', class: 'qs-link', 'data-surprise': p.key, text: what, onclick: () => ctx.openDetails(g) }) : h('span', { text: what }),
        ` : ${p.implied ? 'd\'après ton favori ou son statut, ' : ''}« ${appealText(p.appeal).toLowerCase()} » pour toi, ${Math.round(p.score)} sur 100 pour ta formule.`); };
    return box(h('p', { id: 'q-agree-text' }, h('b', { text: `Sur tes ${plural(ag.n, 'réaction', 'réactions')}, ta formule et toi êtes d'accord à ${ag.pct} %.` }),
      ` C'est la part des paires d'annonces qu'elle range dans le même ordre que toi${implied ? ` (dont ${plural(implied, 'signal tiré', 'signaux tirés')} de tes favoris et des statuts)` : ''}. 50 % : le hasard.`),
      ag.surprises.length ? [h('p', { class: 'dim', text: 'Les plus grosses surprises :' }), h('ul', { class: 'qs-dis', id: 'q-surprises' }, ag.surprises.map(line))] : null, open);
  }
  function summary() {
    // everything here is the ACTIVE profile's: its answers, its marks, its formula. The other profile's never enter.
    const c = who(), marks = manualMarks(mine()), own = valuesOf(mine()), d = deriveWeights(own, S.draft, marks);
    const next = d.settings, same = sameFormula(S.draft, next, [...d.shaped, 'likes']), o = peer(), res = own.res, kids = [head()];
    const wsum = LINES().reduce((a, [k]) => a + (S.draft.weights[k] || 0), 0) || 1, cur = Object.fromEntries(LINES().map(([k]) => [k, (S.draft.weights[k] || 0) / wsum * 100]));

    const save = async (settings, undo, done) => {
      const before = clone(S.draft);
      try { await applySettings(settings); st.undo = undo ? { settings: before, ...undo } : null; ctx.settingsApplied(); if (done) toast(done); }
      catch { S.draft = before; ctx.settingsApplied(); toast("La formule n'a pas pu être enregistrée. Vérifiez la connexion puis réessayez.", { error: true }); }
      draw(true);
    };
    const undo = async () => { const u = st.undo; for (const [k, was] of Object.entries(u.marks || {})) await put('mw_' + k, was ? 1 : 'skip'); st.tweaked = null; await save(u.settings, null, 'Formule précédente rétablie.'); };

    // 3a. in plain words; each name re-opens its row
    const says = sayings(res, c);
    kids.push(h('h2', { class: 'qs-title', text: `Pour toi, ${profileName(S.profile)}` }));
    if (says.length) {
      kids.push(h('ul', { class: 'qs-says', id: 'q-says' }, says.map(s => {
        if (s.feature) return h('li', { class: 'detail', 'data-feature': s.feature }, h('span', { text: s.text + ' ' }), h('button', { type: 'button', class: 'qs-link', 'data-edit': 'f_' + s.feature, text: 'modifier', onclick: () => { st.flash = 'f_' + s.feature; st.mode = 'list'; go('rate'); } }));
        if (s.detail) return h('li', { class: 'detail', 'data-row': s.rows[0] }, h('span', { text: s.text + ' ' }), h('button', { type: 'button', class: 'qs-link', 'data-edit': s.rows[0], text: 'modifier', onclick: () => toRow(s.rows[0]) }));
        return h('li', { 'data-level': s.level }, h('b', { text: `${LEVELS[s.level]}${s.level ? ' pour toi' : ''} : ` }),
          s.rows.map((id, i) => [i ? ', ' : null, h('button', { type: 'button', class: 'qs-link', 'data-edit': id, title: 'Modifier', 'aria-label': `${rowOf(id).label(c)} : modifier`, text: low(rowOf(id).label(c)), onclick: () => toRow(id) })]), '.');
      })), h('p', { class: 'dim', text: 'Touche un critère pour le modifier.' }));
      const bad = own.contradictions || [];
      if (bad.length) kids.push(h('div', { class: 'callout qs-todo', id: 'q-contra' }, h('span', {}, h('b', { text: 'Réponses contradictoires : ' }), `${plural(bad.length, 'comparaison ne tient pas', 'comparaisons ne tiennent pas')} avec les autres (${bad.slice(0, 3).map(key => { const [a, b] = key.slice(3).split('__'); return `${low(itemOf(a).label(c))} / ${low(itemOf(b).label(c))}`; }).join(' ; ')}). Ta formule prend le milieu entre elles.`),
        h('button', { class: 'btn small', type: 'button', id: 'q-contra-fix', text: 'Revoir', onclick: () => { st.view = 'refine'; st.scope = null; st.batch = bad.map(key => { const [a, b] = key.slice(3).split('__'); return { type: 'pair', a, b, key }; }); st.qi = 0; draw(); } })));
    } else kids.push(h('p', { id: 'q-says', text: "Tu n'as encore rien noté : commence par « Ce qui compte », une minute suffit." }), h('button', { class: 'btn primary', type: 'button', id: 'q-start', text: 'Noter ce qui compte', onclick: () => go('rate') }));

    // 3a bis. does the formula rank the listings as this person does?
    kids.push(fitBlock());
    // 3b. this profile's own formula, from its answers alone
    kids.push(h('h2', { class: 'qs-title', id: 'q-formula-title', text: `La formule de ${profileName(S.profile)}` }),
      h('p', { id: 'q-basis', text: !own.any ? 'Aucune réponse pour le moment : ta formule reste celle de tes réglages. Les poids se règlent quand même à la main ci-dessous.'
        : `Tes réponses servent à comparer les critères entre eux : ceux qui ont une réponse se partagent le poids qu'ils avaient déjà (${fmt1(d.mass / wsum * 100)} points sur 100). Seules tes réponses comptent${o ? ` : celles de ${profileName(o)} règlent sa formule, jamais la tienne` : ''}. Le poids du coût se règle à part, juste dessous.` }),
      own.any && d.single ? h('p', { class: 'callout', id: 'q-single', text: d.answered.length ? `Un seul critère a une réponse (${CRIT_LABEL[d.answered[0]]}) : il n'y a rien à repartager. Réponds à au moins deux critères pour que le classement change.` : 'Réponds à au moins deux critères pour que le classement change.' }) : null);
    // while the server still has one formula for everybody, a formula drawn from one profile's answers is not written into it
    const can = own.any && !same && !S.formulaOff;
    const applyBtn = h('button', { class: 'btn primary', type: 'button', id: 'q-apply', disabled: !can, text: own.any && same && !d.single ? 'Formule déjà active' : 'Appliquer cette formule' });
    applyBtn.addEventListener('click', () => save(next, {}, `Ta formule est appliquée : tes annonces sont reclassées.${o ? ` Rien ne change pour ${profileName(o)}.` : ''}`));
    kids.push(h('div', { class: 'qs-actions' }, applyBtn, st.undo ? h('button', { class: 'btn', type: 'button', id: 'q-undo', text: 'Annuler', onclick: undo }) : null,
      can ? h('span', { class: 'dim', id: 'q-pending', text: `${plural(LINES().filter(([k]) => Math.abs(S.draft.weights[k] - next.weights[k]) >= 0.01).length, 'poids changerait', 'poids changeraient')}${[...d.shaped, 'likes'].some(k => JSON.stringify(S.draft[k]) !== JSON.stringify(next[k])) ? ', et la forme de certaines notes' : ''}.` })
        : own.any && same && !d.single ? h('span', { class: 'dim', id: 'q-active', text: 'Tes annonces sont classées avec cette formule.' }) : null));

    // 3c. weights by hand: families (the cost first), then each criterion; a change applies at once
    let topEl = top10(null, next, can ? 'Les 10 premières avec cette formule' : 'Les 10 premières'), base0 = null;
    const preview = (weights, liveEl) => {
      base0 ||= ranksOf(S.draft);
      const t = clone(S.draft); t.weights = weights;
      const moved = movedBetween(base0, ranksOf(t));
      liveEl.textContent = moved ? `${plural(moved, 'annonce change', 'annonces changent')} de rang` : 'aucun rang ne change';
      const el = top10(S.draft, t, 'Les 10 premières avec ce réglage'); topEl.replaceWith(el); topEl = el;
    };
    const commit = async (weights, id, mark) => {
      const t = clone(S.draft); t.weights = weights;
      st.tweaked = { id, moved: movedBetween(ranksOf(S.draft), ranksOf(t)) };
      const was = mark ? marks.includes(mark) : null;
      if (mark && !was) await put('mw_' + mark, 1);
      await save(t, mark ? { marks: { [mark]: was } } : {}, null);
    };
    const control = ({ id, label, value, max, make, mark, note }) => {
      const v = Math.round(value * 2) / 2, out = h('output', { class: 'qs-wval', for: `qw-${id}`, text: fmt1(v) });
      const live = h('span', { class: 'qs-wlive', 'aria-live': 'polite', text: st.tweaked && st.tweaked.id === id ? (st.tweaked.moved ? `${plural(st.tweaked.moved, 'annonce a', 'annonces ont')} changé de rang` : "aucun rang n'a changé") : '' });
      const slider = h('input', { type: 'range', min: 0, max, step: 0.5, value: v, id: `qw-${id}`, 'data-f': `w:${id}`, 'aria-label': `${label}, sur 100` });
      const fillTo = x => slider.style.setProperty('--fill', `${x / max * 100}%`); fillTo(v);
      slider.addEventListener('input', () => { out.textContent = fmt1(+slider.value); fillTo(+slider.value); preview(make(+slider.value), live); });
      slider.addEventListener('change', () => commit(make(+slider.value), id, mark));
      const stepBy = dir => () => { const to = Math.min(100, Math.max(0, v + dir * 0.5)); if (to !== v) commit(make(to), id, mark); };
      return h('div', { class: 'qs-wrow' + (mark && marks.includes(mark) ? ' manual' : ''), 'data-k': id },
        h('span', { class: 'qs-wname', text: label }),
        h('span', { class: 'qs-wctl' },
          h('button', { type: 'button', class: 'qs-wstep', 'data-f': `w-:${id}`, 'data-step': '-', 'aria-label': `${label} : baisser`, disabled: v <= 0, text: '−', onclick: stepBy(-1) }), slider,
          h('button', { type: 'button', class: 'qs-wstep', 'data-f': `w+:${id}`, 'data-step': '+', 'aria-label': `${label} : monter`, disabled: v >= 100, text: '+', onclick: stepBy(1) }), out),
        h('span', { class: 'qs-wnote' }, note, live));
    };
    const fam = familyShares(S.draft.weights);
    kids.push(h('h3', { text: 'Le prix face au reste' }),
      h('p', { class: 'dim', id: 'q-fam-help', text: 'Cent points à répartir entre quatre familles. Bouger une famille resserre ou desserre les trois autres ; à l\'intérieur, les critères gardent leurs proportions. Ton classement suit tout de suite ; celui de l\'autre profil ne bouge pas.' }),
      h('div', { class: 'qs-weights fam', id: 'q-families' }, [FAMILIES[2], FAMILIES[0], FAMILIES[1], FAMILIES[3]].map(([f]) => control({ id: 'fam-' + (f === 'Coût' ? 'cout' : f.toLowerCase()), label: f === 'Coût' ? 'Poids du coût dans la note' : f, value: fam[f], max: 100,
        make: v => shareFamilies(S.draft.weights, f, v), note: f === 'Coût' ? null : h('span', { class: 'dim', text: FAMILIES.find(x => x[0] === f)[1].map(k => low(CRIT_LABEL[k])).join(', ') }) }))),
      (() => { const sug = costSuggestion(mine(), S.draft), now = fam['Coût'];
        return h('div', { class: 'qs-cost-more', id: 'q-cost-more' },
          sug && Math.abs(sug.pct - now) >= 0.5 ? h('div', { class: 'callout qs-todo', id: 'q-cost-sug' }, h('span', { text: `D'après ${plural(sug.n, 'scénario de prix répondu', 'scénarios de prix répondus')}, le coût pèserait ${sug.atMost ? 'au plus ' : ''}environ ${fmt1(sug.pct)} % de la note (aujourd'hui ${fmt1(now)} %).` }),
            h('button', { class: 'btn small', type: 'button', id: 'q-cost-apply', text: 'Appliquer', onclick: () => commit(shareFamilies(S.draft.weights, 'Coût', sug.pct), 'fam-cout', null) })) : null,
          h('p', { class: 'qs-btns' }, householdKind() === 'buy' ? null : h('button', { type: 'button', class: 'qs-link', id: 'q-price-open', text: sug ? 'revoir les scénarios de prix' : 'trouver ce poids par quelques choix concrets', onclick: () => go('price') }),
            h('button', { type: 'button', class: 'qs-link', id: 'q-cost-curve', text: own.curves.cost ? 'revoir la courbe du coût' : 'régler la courbe du coût', onclick: () => go('refine', 'cost') }))); })(),
      h('h3', { text: 'Critère par critère' }),
      h('p', { class: 'dim', id: 'q-weights-help', text: 'Un poids réglé ici reste comme tu l\'as mis : tes réponses ne le bougent plus. En petit, ce que le critère vaut en euros avec ces poids, pour information.' }),
      h('div', { class: 'qs-weights', id: 'q-weights' }, LINES().filter(([k]) => k !== 'cost').map(([k, label]) => {
        const manual = marks.includes(k), ref = ROWS.find(r => r.crit === k), eq = ref ? euroEquivalent(ref.ref, S.draft) : null, differs = !manual && Math.abs(S.draft.weights[k] - next.weights[k]) >= 0.01;
        return control({ id: k, label, value: cur[k], max: Math.max(40, Math.ceil(cur[k] / 10) * 10), make: v => setWeight(S.draft.weights, k, v), mark: k, note: [
          manual ? [h('span', { class: 'qs-tag hand', text: 'ajusté à la main' }), h('button', { type: 'button', class: 'qs-link', 'data-release': k, 'data-f': `rel:${k}`, text: 'revenir à la valeur déduite',
            onclick: async () => { await put('mw_' + k, 'skip'); st.tweaked = null; const d2 = deriveWeights(own, S.draft, marks.filter(x => x !== k)); if (d2.single || !d2.answered.includes(k)) { st.undo = null; draw(true); } else await save(d2.settings, { marks: { [k]: true } }, `« ${label} » suit de nouveau tes réponses.`); } })]
            : differs ? h('span', { class: 'qs-wder', text: `d'après tes réponses : ${fmt1(next.weights[k] / wsum * 100)}` }) : null,
          eq != null && ref ? h('span', { class: 'dim qs-eq', text: `${low(itemOf(ref.ref).label(c))} ≈ ${euro(Math.round(eq / 5) * 5)} par mois` }) : null] });
      })),
      h('p', { class: 'dim qs-wsum', id: 'q-wsum', text: `Total : ${fmt1(LINES().reduce((a, [k]) => a + Math.round(cur[k] * 2) / 2, 0))} sur 100, dont ${fmt1(cur.cost)} pour le coût. Si les équivalents en euros te semblent trop hauts ou trop bas dans l'ensemble, c'est le poids du coût qu'il faut bouger.` }));
    kids.push(topEl);

    // 3d. the other profile: its own formula, never mixed with this one; the side-by-side screen shows both
    if (o && !S.formulaOff) kids.push(h('h3', { text: `Et ${profileName(o)} ?` }),
      h('p', { class: 'dim', id: 'q-dis', text: `${profileName(o)} a sa propre formule, réglée par ses propres réponses. Les deux ne sont jamais mélangées : chacun son score, et vous vous mettez d'accord entre vous.` }),
      h('button', { class: 'btn', type: 'button', id: 'q-to-duo', text: 'Voir vos deux formules côte à côte', onclick: () => go('duo') }));

    // 3e. hard filters suggested by "indispensable": shown, never applied alone
    const sug = mustSuggestions(mine(), S.draft);
    if (sug.length) kids.push(h('h3', { text: 'Filtres proposés' }), h('p', { class: 'dim', text: `« Indispensable » pèse lourd dans ton score, sans rien exclure. Pour écarter vraiment les annonces, active le filtre : il ne vaut que pour toi${o ? `, ${profileName(o)} continue de les voir` : ''}.` }),
      h('div', { class: 'qs-sug', id: 'q-sug' }, sug.map(x => h('div', { class: 'callout qs-todo' }, h('span', { text: `${x.q.must.text} (indispensable pour toi).` }),
        x.active ? h('span', { class: 'badge good', text: 'filtre actif' })
          : h('button', { class: 'btn small', type: 'button', 'data-must': x.q.id, text: 'Activer ce filtre', onclick: () => save(applyMust(x.q, S.draft), {}, 'Filtre activé pour toi. Il se règle dans « Réglages du score », Seuils éliminatoires.') })))));

    // 3f. folded: the notes the answers reshape, and how it is computed
    const shapes = shapeLines(d);
    if (shapes.length || Object.keys(d.likes || {}).length) kids.push(h('details', { class: 'fold', id: 'q-shapes' }, h('summary', { text: 'Ce que tes réponses changent aux notes' }),
      h('p', { text: "Tes réponses ne règlent pas que les poids : elles disent aussi comment la note d'un critère se construit." }), h('ul', {}, shapes.map(t => h('li', { text: t })))));
    kids.push(h('details', { class: 'fold', id: 'q-how' }, h('summary', { text: 'Comment cette formule est calculée' }),
      h('p', { text: `L'échelle va de « ${low(LEVELS[0])} » à « ${low(LEVELS[6])} » : un cran de plus vaut deux fois plus. Une comparaison « nettement » vaut trois fois plus, « un peu » une fois et demie ; elles sont ajustées ensemble avec tes notes.` }),
      h('p', { text: "Rien n'est mesuré en euros. Les critères qui ont une réponse se partagent le poids qu'ils avaient déjà, en proportion de ce qu'ils valent pour toi (rapporté à l'écart de note que fait chaque chose). Les autres critères, et le coût, gardent exactement leur poids. Avec un seul critère répondu, rien ne bouge." }),
      h('p', { text: "Deux profils, deux formules : chacune est calculée de cette façon à partir des seules réponses de son profil. Elles ne sont jamais combinées, ni les valeurs, ni les seuils des courbes." }),
      h('p', { text: "Une courbe : note pleine jusqu'au seuil « ça ne dérange pas », nulle au seuil « franchement pénible » ; entre les deux, la perte grandit comme le carré du chemin parcouru (aller de mi-chemin au seuil pénible coûte trois fois plus que la première moitié), sauf si tu ajustes la forme." }),
      h('p', { text: 'Les curseurs de « Réglages du score » montrent les mêmes poids, ceux de ta formule : régler ici ou là-bas revient au même. Les équivalents en euros sont une lecture de la formule, jamais une donnée.' })));
    return [h('div', { class: 'qs wide', id: 'q-summary' }, kids)];
  }

  // ---- 4. the two formulas side by side, and the flats both rank high. Information only: no button here changes a formula.
  function duo() {
    const o = peer(), B = otherFormula(), kids = [head()], c = who();
    if (!o || !B) return [h('div', { class: 'qs wide', id: 'q-duo' }, kids, h('p', { class: 'callout', id: 'q-duo-off', text: S.formulaOff ? "Disponible après le redémarrage du serveur : pour l'instant la formule est encore la même pour tous les membres." : 'Il faut au moins deux membres qui notent pour comparer des formules.' }))];
    const me = S.profile, A = S.settings, nm = profileName(me), no = profileName(o), tag = p => h('span', { class: `qs-duo-who ${memberClass(p)}` }, h('i', { 'aria-hidden': 'true' }), profileName(p));
    kids.push(h('h2', { class: 'qs-title', id: 'q-duo-title', text: 'Vos deux formules côte à côte' }),
      h('p', { id: 'q-duo-intro', text: `Chacun a sa formule et son score. Cette page les pose l'une à côté de l'autre, pour information : rien ici ne les rapproche, ne les mélange ni ne les modifie. Vous vous mettez d'accord entre vous.` }),
      h('p', { class: 'qs-duo-legend', id: 'q-duo-legend' }, tag(me), tag(o)));
    // weights: each formula out of 100 on its own total, the same scale for both bars
    const ws = weightSides(A, B), top = Math.max(1, ...ws.map(w => Math.max(w.a, w.b)));
    const bar = (v, p, name) => { const f = h('i'); f.style.transform = `scaleX(${v / top})`; return h('span', { class: `qs-duo-bar ${memberClass(p)}`, role: 'img', 'aria-label': `${name} : ${fmt1(Math.round(v * 2) / 2)} sur 100` }, h('span', { class: 'bar' }, f), h('b', { text: fmt1(Math.round(v * 2) / 2) })); };
    kids.push(h('h3', { text: 'Le poids de chaque critère, sur 100' }),
      h('div', { class: 'qs-duo-w', id: 'q-duo-weights' }, ws.map(w => h('div', { class: 'qs-duo-row', 'data-k': w.key }, h('span', { class: 'qs-duo-name', text: w.label }), h('span', { class: 'qs-duo-bars' }, bar(w.a, me, nm), bar(w.b, o, no))))));
    // what matters to each, both on the same friezes (one per group), in two colours
    const sides = rowSides({ [me]: S.answers[me] || {}, [o]: S.answers[o] || {} });
    kids.push(h('h3', { text: 'Ce qui compte pour chacun, sur la même frise' }));
    if (sides.length) kids.push(h('div', { id: 'q-duo-friezes' }, GROUP_NAMES.map(gname => { const chips = sides.filter(x => rowOf(x.id).group === gname).flatMap(x => [me, o].filter(p => p in x.pos).map(p => ({ key: `${x.id}:${p}`, label: `${profileName(p).charAt(0)} · ${rowOf(x.id).label(c)}`, pos: x.pos[p], cls: memberClass(p) })));
      return chips.length ? frieze(gname, 'both-' + gname.toLowerCase(), chips, { readonly: true }) : null; })));
    else kids.push(h('p', { class: 'dim', id: 'q-duo-friezes', text: "Aucun de vous deux n'a encore noté de ligne dans « Ce qui compte »." }));
    for (const p of [me, o]) if (!sides.some(x => p in x.pos)) kids.push(h('p', { class: 'dim', text: `${profileName(p)} n'a encore rien noté : sa formule est celle de ses réglages.` }));
    // thresholds of the continuous criteria
    const unit = (v, u) => (u === '€' ? `${fmt0(v)} €` : `${fmt1(v)} ${u}`), span = (t, u) => `note pleine à ${unit(t.comfort, u)}, nulle à ${unit(t.bother, u)}`;
    kids.push(h('h3', { text: 'Les seuils des courbes' }), h('ul', { class: 'qs-dis', id: 'q-duo-curves' }, curveSides(A, B).map(x => h('li', { 'data-k': x.key }, h('b', { text: `${CRIT_LABEL[x.key]} : ` }),
      x.same ? `la même pour vous deux, ${span(x.a, x.unit)}.` : `${nm}, ${span(x.a, x.unit)} ; ${no}, ${span(x.b, x.unit)}.`))));
    // hard cuts: each profile's own; a flat one excludes stays visible for the other
    const cuts = cutSides(A, B), cell = t => h('td', { class: t ? '' : 'none', text: t || 'pas de seuil' });
    kids.push(h('h3', { text: 'Les seuils éliminatoires' }), h('p', { class: 'dim', text: `Une annonce exclue par les seuils de l'un reste visible pour l'autre, avec la mention « exclu par ses seuils ».` }),
      h('div', { class: 'qs-duo-scroll' }, h('table', { class: 'qs-duo-cuts', id: 'q-duo-cuts' }, h('thead', {}, h('tr', {}, h('th', { scope: 'col', text: nm }), h('th', { scope: 'col', text: no }))),
        h('tbody', {}, cuts.map(x => h('tr', { 'data-k': x.key, class: x.same ? 'same' : 'diff' }, cell(x.a), cell(x.b)))))));
    const lk = likeSides(A, B), pts = v => (v ? `${v > 0 ? '+' : '−'}${fmt1(Math.abs(v))}` : '0');
    if (lk.length) kids.push(h('h3', { text: 'Goûts : bonus et malus, en points sur la note' }), h('ul', { class: 'qs-dis', id: 'q-duo-likes' }, lk.map(x => h('li', {}, h('b', { text: `${x.label.charAt(0).toUpperCase()}${x.label.slice(1)} : ` }), `${nm} ${pts(x.a)}, ${no} ${pts(x.b)}.`))));

    // the meeting point: the flats that are in both top-N and / or starred by both
    let n = 20; try { const v = parseInt(localStorage.getItem('appart.commonN'), 10); if (v >= 5 && v <= 200) n = v; } catch { /* default */ }
    const rows = S.groups.filter(g => g.other).map(g => { const sta = stateOf(g); return { key: g.key, mine: g.result.score, theirs: g.other.score, cutMine: g.result.cut, cutTheirs: g.other.cut, favMine: sta.favourite, favTheirs: sta.favs.includes(o), off: g.status === 'removed' || sta.status === 'ecarte' }; });
    // withdrawn flats (never in a top; listed when starred by both) are hidden until asked for, then come last, dimmed
    const every = commonTop(rows, n), goneOf = x => isGone(S.byKey.get(x.key)), wGone = goneWords(every.filter(goneOf).length, !!st.commonGone);
    const common = [...every.filter(x => !goneOf(x)), ...(st.commonGone ? every.filter(goneOf) : [])];
    const num = h('input', { type: 'number', class: 'qs-num', id: 'q-common-n', min: 5, max: 200, step: 5, value: n, inputmode: 'numeric', 'data-f': 'common-n', 'aria-label': 'Taille des deux classements comparés' });
    num.addEventListener('change', () => { const v = Math.min(200, Math.max(5, Math.round(parseFloat(num.value) || 20))); try { localStorage.setItem('appart.commonN', String(v)); } catch { /* not kept */ } draw(true); });
    const rk = (r, sc, cut) => (r != null ? `${r}${r === 1 ? 'er' : 'e'} (${Math.round(sc)})` : cut ? 'exclu par ses seuils' : 'hors classement');
    kids.push(h('h2', { class: 'qs-title', id: 'q-common-title', text: 'Vos coups de cœur communs' }),
      h('p', { id: 'q-common-intro' }, 'Les annonces qui sont à la fois dans les ', num, ` premières de ${nm} et dans les ${n} premières de ${no}, chacun avec sa formule, et celles que vous avez tous les deux en favori. C'est la liste dont partir pour vous mettre d'accord.`),
      common.length ? h('ol', { class: 'qs-common', id: 'q-common' }, common.map(x => { const g = S.byKey.get(x.key), sta = stateOf(g);
        return h('li', { 'data-key': x.key, class: (x.fav ? 'fav' : '') + (isGone(g) ? ' is-removed' : '') }, h('button', { class: 'qs-common-btn', type: 'button', onclick: () => ctx.openDetails(g) },
          h('span', { class: 'qs-common-what', text: [costText(g.l), surfaceText(g.l), g.l.city].filter(Boolean).join(', ') }),
          h('span', { class: 'qs-common-ranks' }, h('span', { class: `qs-duo-who ${memberClass(me)}` }, h('i', { 'aria-hidden': 'true' }), `${nm} : ${rk(x.rankMine, g.result.score, g.result.cut)}`), h('span', { class: `qs-duo-who ${memberClass(o)}` }, h('i', { 'aria-hidden': 'true' }), `${no} : ${rk(x.rankTheirs, g.other.score, g.other.cut)}`),
            x.fav ? h('span', { class: 'qs-tag ok', text: '★ favori des deux' }) : sta.favourite ? h('span', { class: 'qs-tag', text: `★ favori de ${nm}` }) : sta.favs.includes(o) ? h('span', { class: 'qs-tag', text: `★ favori de ${no}` }) : null,
            isGone(g) ? h('span', { class: 'qs-tag gone', text: `retirée le ${dayFmt(g.removedAt)}` }) : null))); }))
        : h('p', { class: 'callout', id: 'q-common', text: `Aucune annonce n'est à la fois dans vos deux ${n} premières, ni en favori chez vous deux. Essayez un nombre plus grand.` }),
      common.length ? h('p', { class: 'dim', id: 'q-common-count', text: `${plural(common.length, 'annonce', 'annonces')}, dont ${common.filter(x => x.top).length} dans vos deux ${n} premières et ${common.filter(x => x.fav).length} en favori chez vous deux. Les favoris des deux d'abord, puis par rang chez celui qui la classe le moins bien.` }) : null,
      wGone ? h('p', { class: 'gone-line', id: 'q-common-gone' }, `${wGone.text} — `, h('button', { type: 'button', id: 'q-common-gone-toggle', 'data-f': 'common-gone', text: wGone.action, onclick: () => { st.commonGone = !st.commonGone; draw(true); } })) : null);
    return [h('div', { class: 'qs wide', id: 'q-duo' }, kids)];
  }

  if (st.profile !== S.profile || !root.children.length) { st.profile = S.profile; st.view = 'rate'; st.scope = null; st.open = new Set(); st.detail = new Set(); st.askManual = null; st.tweaked = null; st.chip = null; st.points = new Set(); st.price = null; st.priceMore = null; st.notes = { loaded: false, off: false, list: [], themes: [] }; st.react = null; st.draft = ''; }
  draw();
}
