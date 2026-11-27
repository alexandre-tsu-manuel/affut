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
import { t } from './i18n.js';
import { isGone, goneWords } from './listkeep.js';
import { S, api, stateOf, setAnswer, applySettings, profileName, peer, peers, otherFormula, canScore, memberClass } from './store.js';
import { dest as hhDest, destinations, criteria, kind as householdKind } from './household.js';
import { regionHubs } from './journey.js';
import { LIKES, score, clone, costOf, effective, criteriaOf } from './scoring.js';
import { ROWS, ITEMS, GROUP_NAMES, LEVELS, POS_MAX, NUDGE, PAIR_ANSWERS, CURVES, CURVE_G, FAMILIES, groupName, itemOf, rowOf, itemsOf, resolve, rowState, levelOf, positionText, positionOf, pairKey, curvePoints, shapeAt, thresholds,
  deriveWeights, valuesOf, manualMarks, setWeight, FEATURES, BIPOLAR, likeText, likeStored, pointsOf, setPoint, positionsOfPoints, bisect, encodeChoices, decodeChoices, priceItems, basePrice, costSuggestion, startGap, scenarioOf, scenarioEuros, scenarioPrices, CHOICES, CHOICES_MAX, PROMPTS, catalog, nudgeWrite, suggestionWrite, suggestionText, suggestionLabel, chipsOf, APPEAL, appealText, chipCycle, reactionOf, sessionNudges, quarterWrite, targetLabel, implicitAppeal, agreement, pickMix, familyShares, shareFamilies, nextQuestions, precision, lanes, mustSuggestions, applyMust, rankChanges, sayings, euroEquivalent, setDestinations, hiddenQuestions, visibleRows } from './questions.js';
import { costText, surfaceText, photoBrowser, priceEl, factsText, sourceButtons } from './cards.js';
import { toast } from './ui.js';
import { weightSides, curveSides, cutSides, likeSides, rowSides, commonTop } from './duo.js';

const BATCH = 8;
const st = { notes: { loaded: false, off: false, list: [], themes: [] }, prompt: 0, draft: '', react: null, points: new Set(), price: null, pi: 0, view: 'rate', mode: 'list', scope: null, batch: null, qi: 0, undo: null, profile: null, open: new Set(), flash: null, chip: null, detail: new Set(), tweaked: null, askManual: null };
const mine = () => S.answers[S.profile] || {};
const COST_FAMILY = FAMILIES[2][0];                         // the family of the cost: a stable value of questions.js (groupName() says it)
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
// an amount of euros as the axes write it: the number, then the sign (€1,250 in English)
const eur = v => t('questionsview.eur', { v: fmt0(v) });
const stateText = s => t(`questionsview.state.${s}`);
// a count in words: `key` has the plural forms ({n} in the text)
const plural = (n, key) => t(key, { n });
// Lower-case first letter, except for a label that starts with a proper name (a destination of the household, a hub
// of the region).
const properNames = () => [...destinations().map(d => d && d.label), ...regionHubs().flatMap(x => [x.name, x.short])].filter(n => typeof n === 'string' && n);
const low = s => (properNames().some(n => s.startsWith(n)) ? s : s.charAt(0).toLowerCase() + s.slice(1));
const rather = vs => t(/^[aeiouyhéèà]/i.test(vs) ? 'questionsview.ratherVowel' : 'questionsview.rather', { vs });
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
    return [h('div', { class: 'empty', id: 'q-readonly' }, h('strong', { text: t('questionsview.readonly.title') }),
      h('p', { text: t('questionsview.readonly.text', { name: profileName(S.profile) }) }))];
  }
  function head() {
    const tab = (view, n, text) => h('button', { type: 'button', class: 'qs-step', id: `q-step-${view}`, 'aria-current': st.view === view || (view === 'summary' && st.view === 'price') || (view === 'refine' && st.view === 'react') ? 'step' : null, onclick: () => go(view) }, h('i', { text: n }), h('span', { text }));
    const p = precision(mine()), fill = h('i'); fill.style.transform = `scaleX(${p / 100})`;
    return [h('div', { class: 'qs-head' }, h('nav', { class: 'qs-steps', 'aria-label': t('questionsview.steps') }, tab('rate', '1', t('questionsview.step.rate')), tab('refine', '2', t('questionsview.step.refine')), tab('summary', '3', t('questionsview.step.summary')), peer() ? tab('duo', '4', peers().length > 1 ? t('questionsview.step.duoWith', { name: profileName(peer()) }) : t('questionsview.step.duo')) : null),
      h('span', { class: 'qs-prec', id: 'q-precision', title: t('questionsview.precision.title') }, h('span', { text: t('questionsview.precision.label', { name: profileName(S.profile) }) }), h('b', { text: t('questionsview.pct', { v: String(p) }) }), h('span', { class: 'bar' }, fill))),
    S.answersOff ? h('p', { class: 'callout', text: t('questionsview.answersOff') }) : null,
    S.formulaOff && !S.answersOff ? h('p', { class: 'callout', id: 'q-formula-off', text: t('questionsview.formulaOff') }) : null];
  }
  // a weight set by hand does not follow the answers: say so when its criterion is answered again
  const touched = crit => { if (manualMarks(mine()).includes(crit)) st.askManual = crit; };
  function manualAsk() {
    const k = st.askManual;
    if (!k || !manualMarks(mine()).includes(k)) { st.askManual = null; return null; }
    return h('div', { class: 'callout qs-todo', id: 'q-manual-ask', role: 'status' },
      h('span', { text: t('questionsview.manual.text', { label: CRIT_LABEL[k] }) }),
      h('span', { class: 'qs-btns' },
        h('button', { class: 'btn small', type: 'button', id: 'q-manual-replace', text: t('questionsview.manual.follow'), onclick: async () => { await put('mw_' + k, 'skip'); st.askManual = null; draw(true); } }),
        h('button', { class: 'btn small ghost', type: 'button', id: 'q-manual-keep', text: t('questionsview.manual.keep'), onclick: () => { st.askManual = null; draw(true); } })));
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
  function rowEl(row, ans, res, th) {
    const c = who(), state = rowState(ans, row.id, res), x = res.rows[row.id], items = itemsOf(row.id), label = row.label(c), open = st.open.has(row.id), curve = itemOf(row.ref).curve;
    const canNudge = x && x.pos >= 50 && x.src !== 'old';
    const nudge = d => (canNudge ? h('button', { type: 'button', class: 'qs-nudge', 'data-nudge': d > 0 ? '+' : '-', 'data-f': `nd:${row.id}:${d}`, disabled: x.pos + d * NUDGE < 50 || x.pos + d * NUDGE > POS_MAX, 'aria-label': t(d > 0 ? 'questionsview.nudge.moreOf' : 'questionsview.nudge.lessOf', { label }),
      title: t(d > 0 ? 'questionsview.nudge.more' : 'questionsview.nudge.less'), text: d > 0 ? '+' : '−', onclick: () => setPos(row.id, x.pos + d * NUDGE, row.crit) }) : null);
    const el = h('div', { class: 'qs-row', 'data-row': row.id, 'data-state': state },
      h('div', { class: 'qs-row-txt' }, h('b', { class: 'qs-label', text: label }), h('span', { class: 'qs-desc', text: row.desc(c, th) })),
      h('div', { class: 'qs-row-val' }, nudge(-1), h('span', { class: 'qs-val' + (x ? '' : ' none'), 'data-val': row.id, text: x ? positionText(x.pos) : t('questionsview.toRate') }), nudge(1),
        state !== 'done' && state !== 'none' ? h('span', { class: 'qs-state ' + state, text: stateText(state) }) : null),
      scale(row, null, x, label),
      x && (x.src === 'old' || row.multi || (curve && x.pos >= 50)) ? h('div', { class: 'qs-row-foot' },
        x.src === 'old' ? h('span', { class: 'qs-old' }, t('questionsview.old.taken'), h('button', { type: 'button', class: 'qs-link', 'data-confirm': row.id, 'data-f': `ok:${row.id}`, text: t('questionsview.old.confirm'), onclick: () => setPos(row.id, x.pos, row.crit) })) : null,
        row.multi ? h('button', { type: 'button', class: 'qs-link', 'aria-expanded': open ? 'true' : 'false', 'data-f': `more:${row.id}`, 'data-more': row.id, text: t(open ? 'questionsview.row.fold' : 'questionsview.row.detail'),
          onclick: () => { if (open) st.open.delete(row.id); else st.open.add(row.id); draw(true); } }) : null,
        curve && x.pos >= 50 ? h('button', { type: 'button', class: 'qs-link', 'data-curve': row.crit, 'data-f': `cv:${row.id}`, text: t(res.curves[row.crit] ? 'questionsview.row.curveAgain' : 'questionsview.row.curveSet'), onclick: () => go('refine', row.id) }) : null) : null);
    const byPoints = st.points.has(row.id);
    if (row.multi && open && byPoints) {
      // the same values as 100 points to share out; the row keeps the total it had
      const vals = Object.fromEntries(items.map(it => [it.id, res.items[it.id] ? res.items[it.id].value : 0])), total = Object.values(vals).reduce((a, b) => a + b, 0), pts = pointsOf(total > 0 ? vals : Object.fromEntries(items.map(it => [it.id, 1])));
      const give = async (id, v) => { const pos = positionsOfPoints(setPoint(pts, id, v), total > 0 ? total : 4 * items.length); for (const it of items) await put('iv_' + it.id, pos[it.id]); touched(row.crit); draw(true); };
      el.append(h('div', { class: 'qs-subs pts', id: `q-subs-${row.id}` },
        h('p', { class: 'dim' }, t('questionsview.points.help'), h('button', { type: 'button', class: 'qs-link', 'data-points-off': row.id, 'data-f': `pts:${row.id}`, text: t('questionsview.points.off'), onclick: () => { st.points.delete(row.id); draw(true); } })),
        items.map(it => h('div', { class: 'qs-pt', 'data-item': it.id }, h('span', { class: 'qs-sub-t' }, h('b', { text: it.label(c) }), h('small', { text: ` ${rather(it.vs(c, th[it.crit]))}` })),
          h('span', { class: 'qs-pt-ctl' },
            h('button', { type: 'button', class: 'qs-wstep', 'data-pt-step': '-', 'data-f': `pt-:${it.id}`, 'aria-label': t('questionsview.points.minus', { label: it.label(c) }), disabled: pts[it.id] <= 0, text: '−', onclick: () => give(it.id, pts[it.id] - 5) }),
            (() => { const i = h('input', { type: 'number', class: 'qs-num', min: 0, max: 100, step: 1, value: pts[it.id], inputmode: 'numeric', 'data-f': `ptn:${it.id}`, 'aria-label': t('questionsview.points.of100', { label: it.label(c) }) }); i.addEventListener('change', () => { const v = parseFloat(i.value); if (Number.isFinite(v)) give(it.id, v); }); return i; })(),
            h('button', { type: 'button', class: 'qs-wstep', 'data-pt-step': '+', 'data-f': `pt+:${it.id}`, 'aria-label': t('questionsview.points.plus', { label: it.label(c) }), disabled: pts[it.id] >= 100, text: '+', onclick: () => give(it.id, pts[it.id] + 5) })))),
        h('p', { class: 'dim qs-pt-sum', text: t('questionsview.points.total', { v: String(Object.values(pts).reduce((a, b) => a + b, 0)) }) })));
    } else if (row.multi && open) el.append(h('div', { class: 'qs-subs', id: `q-subs-${row.id}` }, h('p', { class: 'dim' }, t('questionsview.sub.help'), x && x.pos >= 50 ? h('button', { type: 'button', class: 'qs-link', 'data-points': row.id, 'data-f': `pts:${row.id}`, text: t('questionsview.points.on'), onclick: () => { st.points.add(row.id); draw(true); } }) : null), items.map(it => {
      const ix = res.items[it.id];
      return h('div', { class: 'qs-sub', 'data-item': it.id }, h('span', { class: 'qs-sub-t' }, h('b', { text: it.label(c) }), h('small', { text: ` ${rather(it.vs(c, th[it.crit]))}` })),
        h('span', { class: 'qs-val' + (ix && ix.src === 'own' ? '' : ' none'), text: ix ? (ix.src === 'own' ? positionText(ix.pos) : t('questionsview.sub.follows', { pos: positionText(ix.pos) })) : t('questionsview.toRate') }), scale(row, it, ix, t('questionsview.labelOf', { label, of: it.label(c) })));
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
    const axis = h('div', { class: 'qs-axis-line' }, LEVELS.map((label, l) => { const tk = h('i', { class: 'qs-tick', title: label }, [0, 3, 6].includes(l) ? h('span', { text: l === 0 ? t('questionsview.scale.low') : low(label) }) : null); tk.style.left = `${l / 6 * 100}%`; return tk; }));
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
      const say = () => { live.textContent = t('questionsview.labelOf', { label: c.label, of: positionText(pos) }); chip.setAttribute('aria-valuenow', pos); chip.setAttribute('aria-valuetext', positionText(pos)); };
      chip.addEventListener('pointerdown', e => { from = { x: e.clientX, pos }; chip.setPointerCapture(e.pointerId); chip.classList.add('drag'); st.chip = c.key; });
      chip.addEventListener('pointermove', e => { if (!from) return; pos = Math.min(POS_MAX, Math.max(0, Math.round((from.pos + (e.clientX - from.x) / W * POS_MAX) / 5) * 5)); place(pos); say(); });
      const drop = () => { if (!from) return; const moved = pos !== from.pos; from = null; chip.classList.remove('drag'); if (moved) c.save(pos); else draw(true); };
      chip.addEventListener('pointerup', drop); chip.addEventListener('pointercancel', drop);
      chip.addEventListener('keydown', e => {
        const d = { ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1 }[e.key]; if (!d && e.key !== 'Home' && e.key !== 'End') return;
        e.preventDefault(); st.chip = c.key; c.save(e.key === 'Home' ? 0 : e.key === 'End' ? POS_MAX : Math.min(POS_MAX, Math.max(0, c.pos + d * (e.shiftKey ? 50 : 10))));
      });
      chip.addEventListener('focus', () => { live.textContent = t('questionsview.labelOf', { label: c.label, of: positionText(c.pos) }); });
    }
    const tray = chips.filter(c => c.pos == null), active = placed.find(c => c.key === st.chip);
    return h('section', { class: 'qs-axis' + (readonly ? ' ro' : ''), id: `q-axis-${id}`, 'aria-label': title }, h('h3', { text: title }),
      !readonly && tray.length ? h('div', { class: 'qs-tray' }, h('span', { class: 'dim', text: t('questionsview.axis.tray') }), tray.map(c => h('button', { type: 'button', class: 'qs-chip wait', 'data-tray': c.key, 'data-f': `tray:${id}:${c.key}`, title: t('questionsview.axis.place'), text: c.label, onclick: () => { st.chip = c.key; c.save(300); } }))) : null,
      area,
      !readonly && active ? h('div', { class: 'qs-axis-tools' }, h('button', { type: 'button', class: 'qs-wstep', 'data-f': `ax-:${id}`, 'data-axis-step': '-', 'aria-label': t('questionsview.nudge.lessOf', { label: active.label }), text: '−', disabled: active.pos <= 0, onclick: () => active.save(Math.max(0, active.pos - NUDGE)) }),
        h('span', { class: 'qs-axis-cur' }, h('b', { text: active.label }), t('questionsview.axis.cur', { pos: positionText(active.pos) })),
        h('button', { type: 'button', class: 'qs-wstep', 'data-f': `ax+:${id}`, 'data-axis-step': '+', 'aria-label': t('questionsview.nudge.moreOf', { label: active.label }), text: '+', disabled: active.pos >= POS_MAX, onclick: () => active.save(Math.min(POS_MAX, active.pos + NUDGE)) })) : null,
      readonly ? null : live);
  }
  function friezes(res) {
    const c = who(), chip = r => ({ key: r.id, label: r.label(c), pos: res.rows[r.id] ? res.rows[r.id].pos : null, cls: res.rows[r.id] && res.rows[r.id].src === 'old' ? 'old' : '', save: pos => setPos(r.id, pos, r.crit) });
    const top = rowsShown().filter(r => res.rows[r.id]).sort((a, b) => res.rows[b.id].pos - res.rows[a.id].pos).slice(0, 8);
    return [h('p', { class: 'dim', id: 'q-axis-help', text: t('questionsview.axis.help') }),
      GROUP_NAMES.map(g => frieze(groupName(g), g.toLowerCase(), rowsShown().filter(r => r.group === g).map(chip))),
      top.length >= 3 ? frieze(t('questionsview.axis.top'), 'top', top.map(chip)) : null];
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
    const stepBy = d => h('button', { type: 'button', class: 'qs-nudge', 'data-like-step': d > 0 ? '+' : '-', 'data-f': `bp${d}:${ft.id}`, 'aria-label': t(d > 0 ? 'questionsview.like.better' : 'questionsview.like.worse', { label: ft.label }), disabled: on && (d > 0 ? x >= 4 : x <= -4), text: d > 0 ? '+' : '−', onclick: () => save(Math.min(4, Math.max(-4, (on ? x : 0) + d * 0.5))) });
    return h('div', { class: 'qs-row like', 'data-row': 'f_' + ft.id, 'data-state': on ? 'done' : 'none' },
      h('div', { class: 'qs-row-txt' }, h('b', { class: 'qs-label', text: ft.label }), on ? h('button', { type: 'button', class: 'qs-link', 'data-like-clear': ft.id, 'data-f': `bpx:${ft.id}`, text: t('questionsview.like.clear'), onclick: () => put('bp_' + ft.id, null).then(() => draw(true)) }) : null),
      h('div', { class: 'qs-row-val' }, val),
      h('div', { class: 'qs-like-ctl' }, stepBy(-1), h('span', { class: 'qs-like-track' }, slider, h('span', { class: 'qs-like-marks', 'aria-hidden': 'true' }, BIPOLAR.map((_, i) => h('i', { class: i === 4 ? 'mid' : i === 0 ? 'stop' : '' })))), stepBy(1)));
  }
  function likes(res) {
    return h('section', { class: 'qs-group', 'aria-label': t('questionsview.likes.title'), id: 'q-likes' }, h('h3', { text: t('questionsview.likes.title') }),
      h('p', { class: 'dim qs-like-help' }, h('span', { text: t('questionsview.likes.low') }), h('span', { text: t('questionsview.scale.low') }), h('span', { text: t('questionsview.likes.high') })), FEATURES.map(ft => likeRow(ft, res)));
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
    if (!st.notes.loaded) { loadNotes(); return h('section', { class: 'qs-group', id: 'q-words' }, h('h3', { text: t('questionsview.words.title') }), h('p', { class: 'dim', text: t('questionsview.loading') })); }
    if (st.notes.off) return h('section', { class: 'qs-group', id: 'q-words' }, h('h3', { text: t('questionsview.words.title') }), h('p', { class: 'dim', id: 'q-words-off', text: t('questionsview.words.off') }));
    const c = who(), mineNotes = st.notes.list.filter(n => n.profile === S.me && !n.prompt.startsWith('listing:') || (n.profile === S.me && n.text));
    const area = h('textarea', { id: 'q-words-text', rows: 3, maxlength: 4000, placeholder: t('questionsview.words.placeholder'), 'aria-label': PROMPTS[st.prompt], 'data-f': 'words' }); area.value = st.draft;
    area.addEventListener('input', () => { st.draft = area.value; sendBtn.disabled = !area.value.trim(); });
    const sendBtn = h('button', { class: 'btn primary', type: 'button', id: 'q-words-send', disabled: !st.draft.trim(), text: t('questionsview.words.send'), onclick: async () => {
      const text = area.value.trim(); if (!text) return;
      try { await send('POST', 'api/answer-notes', { prompt: PROMPTS[st.prompt], text, catalog: catalog(c) }); st.draft = ''; toast(t('questionsview.words.sent')); await loadNotes(false); }
      catch { toast(t('questionsview.words.sendFailed'), { error: true }); }
      draw(true); } });
    const decide = async (n, key, decision, write) => {
      try { if (write) await put(write.key, write.value); await send('PUT', `api/answer-notes/${n.id}/decisions`, { decisions: { [key]: decision } }); await loadNotes(false); } catch { toast(t('questionsview.words.decideFailed'), { error: true }); }
      draw(true); };
    const sugRow = (n, key, text, quote, write) => { const d = n.decisions[key];
      return h('li', { class: 'qs-sug-row' + (d ? ' ' + d : ''), 'data-sug': `${n.id}:${key}` }, h('span', {}, h('b', { text }), quote ? h('small', { text: t('questionsview.quote', { quote }) }) : null),
        d ? h('span', { class: 'qs-tag' + (d === 'accepted' ? ' ok' : ''), text: t(d === 'accepted' ? 'questionsview.sug.accepted' : 'questionsview.sug.rejected') })
          : h('span', { class: 'qs-btns' }, h('button', { class: 'btn small', type: 'button', 'data-accept': key, 'data-f': `acc:${n.id}:${key}`, disabled: !write, text: t('questionsview.sug.accept'), onclick: () => decide(n, key, 'accepted', write) }),
            h('button', { class: 'btn small ghost', type: 'button', 'data-reject': key, 'data-f': `rej:${n.id}:${key}`, text: t('questionsview.sug.reject'), onclick: () => decide(n, key, 'rejected', null) }))); };
    const res = resolve(mine());
    const noteEl = n => { const r = n.result, rows = r ? [...r.adjustments.map((a, i) => sugRow(n, `a${i}`, suggestionText(a, c), a.quote, suggestionWrite(res, a))),
      ...r.filters.map((f, i) => sugRow(n, `f${i}`, t('questionsview.sug.filter', { label: suggestionLabel(f, c) }), f.quote, suggestionWrite(res, f, true)))] : [];
      return h('div', { class: 'qs-note-card', 'data-note': n.id, 'data-status': n.status }, h('p', { class: 'qs-note-q dim', text: n.prompt.startsWith('listing:') ? t('questionsview.note.aboutListing') : n.prompt }), h('p', { class: 'qs-note-t', text: n.text }),
        n.status === 'pending' ? h('p', { class: 'qs-state refine', text: t('questionsview.note.pending') }) : n.status === 'failed' ? h('p', { class: 'qs-state skipped', text: t('questionsview.note.failed') })
          : rows.length ? [h('p', { class: 'dim', text: t('questionsview.note.sugs') }), h('ul', { class: 'qs-sugs' }, rows)]
            : h('p', { class: 'dim', text: t(r && r.new_themes.length ? 'questionsview.note.onlyThemes' : 'questionsview.note.nothing') }),
        h('button', { type: 'button', class: 'qs-link', 'data-note-del': n.id, text: t('questionsview.note.delete'), onclick: async () => { try { await api(`api/answer-notes/${n.id}`, { method: 'DELETE' }); await loadNotes(false); } catch { /* shown as still there */ } draw(true); } })); };
    return h('section', { class: 'qs-group', 'aria-label': t('questionsview.words.title'), id: 'q-words' }, h('h3', { text: t('questionsview.words.title') }),
      h('div', { class: 'qs-row words' },
        h('div', { class: 'qs-opts', role: 'radiogroup', 'aria-label': t('questionsview.words.question') }, PROMPTS.map((q, i) => h('button', { type: 'button', class: 'qs-opt', role: 'radio', 'aria-checked': st.prompt === i ? 'true' : 'false', 'data-prompt': i, 'data-f': `pr:${i}`, text: q, onclick: () => { st.prompt = i; draw(true); } }))),
        area, h('div', { class: 'qs-btns' }, sendBtn, h('span', { class: 'dim', text: t('questionsview.words.privacy') }))),
      h('div', { class: 'qs-row words' }, h('div', { class: 'qs-row-txt' }, h('b', { class: 'qs-label', text: t('questionsview.react.title') }), h('span', { class: 'qs-desc', text: t('questionsview.react.desc') })),
        h('button', { class: 'btn', type: 'button', id: 'q-react-open', text: t('questionsview.react.start'), onclick: () => go('react') })),
      mineNotes.slice().reverse().map(noteEl),
      st.notes.themes.length ? h('div', { class: 'qs-row words', id: 'q-themes' }, h('div', { class: 'qs-row-txt' }, h('b', { class: 'qs-label', text: t('questionsview.themes.title') }), h('span', { class: 'qs-desc', text: t('questionsview.themes.desc') })),
        h('ul', { class: 'qs-themes' }, st.notes.themes.map(tm => h('li', {}, h('b', { text: tm.label }), tm.count > 1 ? t('questionsview.themes.count', { n: String(tm.count) }) : '', tm.quotes[0] ? h('small', { class: 'dim', text: t('questionsview.quote', { quote: tm.quotes[0] }) }) : null)))) : null);
  }
  // ---- reaction to a real listing: first how tempting it is (the score stays hidden), then only what counted
  function react() {
    const R = st.react || { keys: [], i: 0, states: {}, order: [], done: [], recap: true }, key = R.keys[R.i], g = key && !R.recap ? S.byKey.get(key) : null, kids = [head()], c = who();
    if (!g) {
      // the recap: what the reactions of this session would change, to apply or not. Never silent.
      const nudges = sessionNudges(R.done), res = resolve(mine()), n = R.done.length;
      const apply = async () => { for (const x of nudges) { const w = quarterWrite(resolve(mine()), x.target, x.steps); await put(w.key, w.value); } toast(t('questionsview.recap.applied')); go('summary'); };
      kids.push(h('div', { class: 'qs-card', id: 'q-react-end' }, h('p', { class: 'qs-kicker', text: n ? plural(n, 'questionsview.recap.count') : t('questionsview.recap.kicker') }),
        h('h2', { text: nudges.length ? plural(n, 'questionsview.recap.would') : t(n ? 'questionsview.recap.nothing' : R.keys.length ? 'questionsview.recap.none' : 'questionsview.recap.noListing') }),
        nudges.length ? [h('p', { text: t('questionsview.recap.help') }),
          h('ul', { class: 'qs-sugs', id: 'q-recap' }, nudges.map(x => { const w = quarterWrite(res, x.target, x.steps);
            return h('li', { class: 'qs-sug-row', 'data-recap': w.key }, h('b', { text: targetLabel(x.target, c) }), h('span', { text: t(`questionsview.recap.${x.target.feature ? (x.steps > 0 ? 'likeMore' : 'likeLess') : x.steps > 0 ? 'more' : 'less'}${Math.abs(x.steps) >= 3 ? 'Much' : ''}`) },
              h('small', { class: 'dim', text: plural(Math.abs(x.steps), 'questionsview.recap.quarters') }))); }))]
          : h('p', { text: t(n ? 'questionsview.recap.kept' : R.keys.length ? 'questionsview.recap.skipped' : 'questionsview.recap.allSeen') }),
        h('div', { class: 'qs-btns' }, nudges.length ? h('button', { class: 'btn primary', type: 'button', id: 'q-recap-apply', text: t('questionsview.recap.apply'), onclick: apply }) : null,
          h('button', { class: nudges.length ? 'btn' : 'btn primary', type: 'button', id: 'q-recap-cancel', text: t(nudges.length ? 'questionsview.recap.cancel' : 'questionsview.toSummary'), onclick: () => go('summary') }),
          h('button', { class: 'btn ghost', type: 'button', id: 'q-react-again', text: t('questionsview.recap.again'), onclick: () => go('react') }))));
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
        if (!skipped && !('data' in saved) && !R.warned) { R.warned = true; toast(t('questionsview.react.oldServer'), { error: true }); }
        await loadNotes(false);
      } catch { toast(t('questionsview.react.failed'), { error: true }); }
      if (!skipped) R.done.push({ reaction: { key, appeal: R.appeal, pros, cons, score: sc }, chips });
      R.i++; R.appeal = null; R.states = {}; R.order = []; R.text = ''; if (R.i >= R.keys.length) R.recap = true; draw(); };
    // the listing as on the list: photos first, price, facts, links. No score before the answer.
    const ad = h('article', { class: 'card qs-ad', 'data-key': key }, h('div', { class: 'card-main' }, photoBrowser(g), h('div', { class: 'body' },
      h('div', { class: 'head' }, h('div', { class: 'head-txt' }, priceEl(g.l), h('div', { class: 'facts-line' }, factsText(g.l).map(x => h('span', { text: x })), h('span', { class: 'city', text: [g.l.city, g.l.postal_code].filter(Boolean).join(' ') || t('questionsview.react.noCity') })))),
      g.l.ai && g.l.ai.summary ? h('div', { class: 'ai-sum', text: g.l.ai.summary }) : g.l.title ? h('div', { class: 'ai-sum', text: g.l.title }) : null,
      h('div', { class: 'actions' }, h('button', { class: 'btn', type: 'button', id: 'q-react-detail', text: t('questionsview.react.detail'), onclick: () => ctx.openDetails(g) }),
        // one link to the original ad (the first publication with a link); the others are in the detail
        (() => { const all = sourceButtons(g), a = all.find(x => x.tagName === 'A') || all[0]; if (a && a.tagName === 'A') a.textContent = t('questionsview.react.original'); return a; })()))));
    const val = h('b', { class: 'qs-val' + (answered ? '' : ' none'), id: 'q-appeal-val', text: answered ? appealText(R.appeal) : t('questionsview.react.yourCall') });
    const slider = h('input', { type: 'range', class: 'qs-like qs-appeal' + (answered ? '' : ' unset'), id: 'q-appeal', min: 0, max: 100, step: 1, value: answered ? Math.round(R.appeal * 100) : 50, 'data-f': 'appeal', 'aria-label': t('questionsview.react.ask'), 'aria-valuetext': appealText(R.appeal) });
    slider.addEventListener('input', () => { slider.classList.remove('unset'); val.classList.remove('none'); val.textContent = appealText(+slider.value / 100); slider.setAttribute('aria-valuetext', appealText(+slider.value / 100)); });
    slider.addEventListener('change', () => { R.appeal = +slider.value / 100; draw(true); });
    const area = h('textarea', { id: 'q-react-text', rows: 2, maxlength: 4000, placeholder: t('questionsview.react.textPlaceholder'), 'aria-label': t('questionsview.react.textLabel'), 'data-f': 'reacttext' }); area.value = R.text || ''; area.addEventListener('input', () => { R.text = area.value; });
    kids.push(h('div', { class: 'qs-top' }, h('span', { class: 'qs-count', id: 'q-step', text: t('questionsview.react.step', { i: String(R.i + 1), n: String(R.keys.length) }) }), h('span', { class: 'bar' }, fill)), ad,
      h('div', { class: 'qs-card', 'data-q': 'react', 'data-key': key, id: 'q-card' },
        h('h2', { id: 'q-ask', tabindex: '-1', text: t('questionsview.react.ask') }),
        h('div', { class: 'qs-appeal-wrap' }, h('div', { class: 'qs-appeal-val' }, val), h('span', { class: 'qs-like-track' }, slider, h('span', { class: 'qs-like-marks', 'aria-hidden': 'true' }, APPEAL.map(() => h('i')))),
          h('div', { class: 'qs-appeal-marks', 'aria-hidden': 'true' }, APPEAL.map(x => h('span', { text: x.charAt(0).toLowerCase() + x.slice(1) })))),
        answered ? [
          h('p', { class: 'qs-reveal', id: 'q-reveal', role: 'status', text: t(Math.abs(gap) < 15 ? 'questionsview.react.agree' : gap < 0 ? 'questionsview.react.less' : 'questionsview.react.more', { v: String(Math.round(sc)) }) }),
          h('p', { class: 'qs-q', id: 'q-chips-help', text: t('questionsview.react.chipsHelp') }),
          h('p', { class: 'dim', text: t('questionsview.react.taps') }),
          h('div', { class: 'qs-chips2', id: 'q-chips', role: 'group', 'aria-labelledby': 'q-chips-help' }, chips.map(ch => { const s2 = R.states[ch.id] || null;
            return h('button', { type: 'button', class: 'qs-chip2' + (s2 ? ' ' + s2 : ''), 'data-chip': ch.id, 'data-state': s2 || 'none', 'data-f': `chip:${ch.id}`, 'aria-label': t('questionsview.labelOf', { label: ch.text, of: t(s2 === 'pro' ? 'questionsview.chip.pro' : s2 === 'con' ? 'questionsview.chip.con' : 'questionsview.chip.none') }),
              onclick: () => { const nx = chipCycle(s2); R.states[ch.id] = nx; R.order = R.order.filter(id => id !== ch.id); if (nx) R.order.push(ch.id); draw(true); } }, s2 ? h('b', { text: s2 === 'pro' ? '+ ' : '− ' }) : null, ch.text); })),
          area] : h('p', { class: 'dim', id: 'q-appeal-hint', text: t('questionsview.react.hint') })),
      h('div', { class: 'qs-nav' }, answered ? h('button', { class: 'btn primary', type: 'button', id: 'q-react-next', text: t(R.i + 1 < R.keys.length ? 'questionsview.react.next' : 'questionsview.finish'), onclick: () => record(false) }) : null,
        h('button', { class: 'btn ghost', type: 'button', id: 'q-react-skip', text: t('questionsview.skip'), onclick: () => record(true) }), h('button', { class: 'btn', type: 'button', id: 'q-stop', text: t('questionsview.enough'), onclick: () => { R.recap = true; draw(); } })));
    return [h('div', { class: 'qs', id: 'q-react' }, kids)];
  }
  function rate() {
    const ans = mine(), res = resolve(ans), th = thr();
    const open = rowsShown().filter(r => rowState(ans, r.id, res) === 'none'), old = rowsShown().filter(r => rowState(ans, r.id, res) === 'old'), todo = open.length + res.skipped.length;
    const rated = rowsShown().length - open.length;
    const resume = () => { if (open.length) { st.flash = open[0].id; st.mode = 'list'; draw(true); } else go('refine', 'skipped'); };
    const seg = (mode, text) => h('button', { type: 'button', role: 'tab', id: `q-mode-${mode}`, 'aria-selected': st.mode === mode ? 'true' : 'false', text, onclick: () => { st.mode = mode; draw(); } });
    const fill = h('i'); fill.style.transform = `scaleX(${rated / rowsShown().length})`;
    return [h('div', { class: 'qs' }, head(),
      h('p', { class: 'qs-intro', id: 'q-intro' }, h('strong', { text: t('questionsview.intro.lead') }), t('questionsview.intro.text')),
      rated && todo ? h('div', { class: 'callout qs-todo', id: 'q-todo' },
        h('span', {}, h('b', { text: plural(todo, 'questionsview.todo.count') }), open.length ? t('questionsview.todo.list', { rows: open.map(r => low(r.label(who()))).join(', ') }) : '.'),
        h('button', { class: 'btn small', type: 'button', id: 'q-resume', text: plural(todo, 'questionsview.todo.resume'), onclick: resume })) : null,
      old.length ? h('p', { class: 'callout', id: 'q-old' }, plural(old.length, 'questionsview.old.count')) : null,
      manualAsk(),
      h('div', { class: 'qs-bar' }, h('div', { class: 'seg', role: 'tablist', 'aria-label': t('questionsview.mode') }, seg('list', t('questionsview.mode.list')), seg('axis', t('questionsview.mode.axis'))),
        h('span', { class: 'qs-legend', 'aria-hidden': 'true' }, h('span', { text: t('questionsview.scale.low') }), h('span', { class: 'qs-scale demo' }, LEVELS.map((_, l) => h('span', { class: 'qs-lv on', 'data-l': l }, h('i')))), h('span', { text: t('questionsview.scale.high') }))),
      st.mode === 'axis' ? friezes(res) : [GROUP_NAMES.map(g => h('section', { class: 'qs-group', 'aria-label': groupName(g) }, h('h3', { text: groupName(g) }), rowsShown().filter(r => r.group === g).map(r => rowEl(r, ans, res, th)))), likes(res), words()],
      h('div', { class: 'qs-foot' },
        h('span', { class: 'qs-prog' }, h('b', { id: 'q-count', text: t('questionsview.of', { i: String(rated), n: String(rowsShown().length) }) }), h('span', { class: 'bar' }, fill)),
        h('button', { class: 'btn', type: 'button', id: 'q-to-summary', text: t('questionsview.step.summary'), onclick: () => go('summary') }),
        h('button', { class: 'btn primary', type: 'button', id: 'q-to-refine', disabled: !res.any, text: t('questionsview.step.refine'), onclick: () => go('refine') })))];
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
    const detail = st.detail.has(k) || !!(saved && saved.ys), u = v => (def.unit === '€' ? eur(v) : `${fmt1(v)} ${def.unit}`);
    const tick = def.half ? (cur.comfort + cur.bother) / 2 : cur.bother;            // the second anchor as it was asked
    // before any answer the sketch shows the curve in force (not answering changes nothing)
    const pts = saved ? curvePoints(cur.comfort, cur.bother, saved.ys) : (S.draft[k].curve || null);
    const xs = [...def.comfort, ...(def.half ? [] : def.bother), cur.comfort, cur.bother, ...(theirs ? [theirs.comfort, theirs.bother] : [])], x0 = Math.min(...xs), x1 = Math.max(...xs), Wd = 320, Hd = 150, L = 14, Rr = 14, T = 16, B = 30;
    const X = v => L + (v - x0) / (x1 - x0) * (Wd - L - Rr), Y = y => T + (1 - y) * (Hd - T - B);
    const itemRef = ITEMS.find(i => i.crit === k && i.curve), noteAt = v => { const p = pts || curvePoints(cur.comfort, cur.bother); let lo = p[0], hi = p[p.length - 1]; if (v <= lo[0]) return lo[1]; if (v >= hi[0]) return hi[1];
      for (let i = 1; i < p.length; i++) if (v <= p[i][0]) { lo = p[i - 1]; hi = p[i]; break; } return lo[1] + (hi[1] - lo[1]) * (v - lo[0]) / (hi[0] - lo[0]); };
    const path = p => { const q = p || curvePoints(cur.comfort, cur.bother); return [[x0, q[0][1]], ...q, [x1, q[q.length - 1][1]]].map(([a, b], i) => `${i ? 'L' : 'M'}${X(a).toFixed(1)},${Y(b).toFixed(1)}`).join(' '); };
    const mid = (cur.comfort + cur.bother) / 2;
    const g = svg('svg', { viewBox: `0 0 ${Wd} ${Hd}`, class: 'qs-curve', role: 'img', 'aria-label': t('questionsview.curve.aria', { label: CRIT_LABEL[k], full: u(cur.comfort), p: String(Math.round(noteAt(mid) * 100)), mid: u(mid), zero: u(cur.bother) }) },
      svg('line', { x1: L, x2: Wd - Rr, y1: Y(0), y2: Y(0), class: 'ax' }), svg('line', { x1: L, x2: Wd - Rr, y1: Y(1), y2: Y(1), class: 'ax top' }),
      theirs ? svg('path', { d: path(curvePoints(theirs.comfort, theirs.bother, theirs.ys)), class: 'other' }) : null,
      svg('path', { d: path(pts), class: 'line' }));
    const lab = (v, y, text, cls) => { const el = svg('text', { x: Math.min(Wd - 4, Math.max(4, X(v))), y, class: 'lab ' + (cls || ''), 'text-anchor': X(v) < 40 ? 'start' : X(v) > Wd - 40 ? 'end' : 'middle' }); el.textContent = text; return el; };
    g.append(svg('line', { x1: X(cur.comfort), x2: X(cur.comfort), y1: Y(1), y2: Y(0), class: 'guide' }), svg('line', { x1: X(cur.bother), x2: X(cur.bother), y1: Y(1), y2: Y(0), class: 'guide' }),
      lab(cur.comfort, Hd - 14, u(cur.comfort), 'x'), lab(cur.bother, Hd - 14, u(cur.bother), 'x'), lab(cur.comfort, Hd - 2, t('questionsview.pct', { v: '100' }), 'dim'), lab(cur.bother, Hd - 2, t('questionsview.pct', { v: '0' }), 'dim'));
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
        const xv = cur.bother + (cur.comfort - cur.bother) * gg, dot = svg('circle', { cx: X(xv), cy: Y(ys[n]), r: 9, class: 'pt', tabindex: 0, role: 'slider', 'data-pt': n, 'data-f': `pt:${k}:${n}`, 'aria-label': t('questionsview.curve.noteAt', { at: u(xv) }), 'aria-valuemin': 0, 'aria-valuemax': 100, 'aria-valuenow': Math.round(ys[n] * 100) });
        const lim = y => Math.min(n < 2 ? ys[n + 1] : 1, Math.max(n ? ys[n - 1] : 0, y));
        const show = () => { dot.setAttribute('cy', Y(ys[n])); dot.setAttribute('aria-valuenow', Math.round(ys[n] * 100)); line.setAttribute('d', path(curvePoints(cur.comfort, cur.bother, ys))); note.textContent = t('questionsview.curve.noteAtIs', { at: u(xv), p: String(Math.round(ys[n] * 100)) }); };
        let drag = false;
        dot.addEventListener('pointerdown', e => { drag = true; dot.setPointerCapture(e.pointerId); e.preventDefault(); });
        dot.addEventListener('pointermove', e => { if (!drag) return; const r = g.getBoundingClientRect(), y = 1 - ((e.clientY - r.top) / r.height * Hd - T) / (Hd - T - B); ys[n] = lim(Math.round(y * 20) / 20); show(); });
        const end = () => { if (!drag) return; drag = false; store(cur.comfort, tick, ys); };
        dot.addEventListener('pointerup', end); dot.addEventListener('pointercancel', end);
        dot.addEventListener('keydown', e => { const d = { ArrowUp: 1, ArrowRight: 1, ArrowDown: -1, ArrowLeft: -1 }[e.key]; if (!d) return; e.preventDefault(); ys[n] = lim(Math.round((ys[n] + d * 0.05) * 20) / 20); store(cur.comfort, tick, ys); });
        g.append(dot);
      });
    } else { const m = svg('circle', { cx: X(mid), cy: Y(noteAt(mid)), r: 4, class: 'mid' }); g.append(m, (() => { const up = cur.comfort > cur.bother, el = svg('text', { x: X(mid) + (up ? -10 : 10), y: Y(noteAt(mid)) - 8, class: 'lab m', 'text-anchor': up ? 'end' : 'start' }); el.textContent = t('questionsview.curve.mid', { p: String(Math.round(noteAt(mid) * 100)), at: u(mid) }); return el; })()); }
    const note = h('p', { class: 'qs-curve-note dim', 'aria-live': 'polite', text: detail ? t('questionsview.curve.drag') : '' });
    const bad = (name, v, other) => ((name === 'comfort') === (def.comfort[0] > def.bother[0]) ? v <= other : v >= other);
    const give = (name, v) => (name === 'comfort' ? store(v, tick, saved ? saved.ys : null) : store(cur.comfort, v, saved ? saved.ys : null));
    // a short list, or any number typed: either way an anchor of the curve, never the end of a straight ramp
    const pick = (name, q, options, value, other) => { const typed = saved && !options.includes(value);
      const num = h('input', { type: 'number', class: 'qs-num', id: `q-num-${name}`, inputmode: 'numeric', step: def.unit === '€' ? 50 : 1, min: 0, placeholder: t('questionsview.curve.other'), value: typed ? value : null, 'data-f': `num:${name}:${k}`, 'aria-label': t('questionsview.curve.otherLabel', { q, unit: def.unit === '€' ? t('questionsview.curve.euros') : def.unit }) });
      num.addEventListener('change', () => { const v = parseFloat(num.value); if (Number.isFinite(v) && v > 0 && !bad(name, v, other)) give(name, Math.round(v)); else { num.value = ''; note.textContent = t(name === 'comfort' ? 'questionsview.curve.badFirst' : 'questionsview.curve.badSecond'); } });
      return h('div', { class: 'qs-pick' }, h('p', { class: 'qs-q', id: `q-${name}-${k}`, text: q }),
        h('div', { class: 'qs-opts', role: 'radiogroup', 'aria-labelledby': `q-${name}-${k}` }, options.map(v => h('button', { type: 'button', class: 'qs-opt', role: 'radio', 'aria-checked': saved && value === v ? 'true' : 'false', 'data-f': `${name}:${k}:${v}`, [`data-${name}`]: v,
          disabled: bad(name, v, other), text: u(v), onclick: () => give(name, v) })), h('span', { class: 'qs-num-wrap' + (typed ? ' on' : '') }, num, h('span', { text: def.unit }))));
    };
    return h('div', { class: 'qs-card', 'data-q': 'curve', 'data-crit': k, id: 'q-card' },
      h('p', { class: 'qs-kicker', text: itemRef ? rowOf(itemRef.row).label(c) : t('questionsview.curve.cost') }), h('h2', { id: 'q-ask', tabindex: '-1', text: t('questionsview.curve.ask') }),
      def.note ? h('p', { class: 'qs-context', text: def.note }) : null,
      pick('comfort', def.comfortQ(c), def.comfort, cur.comfort, tick), pick('bother', def.botherQ(c), def.bother, tick, cur.comfort),
      h('div', { class: 'qs-curve-wrap' }, g, note,
        h('p', { class: 'dim qs-curve-cap', id: 'q-curve-cap', text: saved ? `${def.half ? t('questionsview.curve.capHalf', { at: u(tick), zero: u(cur.bother) }) : t('questionsview.curve.cap', { zero: u(cur.bother) })}${theirs ? t('questionsview.curve.theirs', { name: profileName(o) }) : ''}` : t('questionsview.curve.before') })),
      h('div', { class: 'qs-btns' },
        h('button', { type: 'button', class: 'qs-link', id: 'q-curve-detail', 'aria-pressed': detail ? 'true' : 'false', 'data-f': `det:${k}`, text: t(detail ? 'questionsview.curve.defaultShape' : 'questionsview.curve.shape'),
          onclick: async () => { if (detail) { st.detail.delete(k); if (saved) await store(cur.comfort, tick, null); else draw(true); } else { st.detail.add(k); if (!saved) await store(cur.comfort, tick, null); else draw(true); } } }),
        saved ? h('button', { type: 'button', class: 'qs-link', id: 'q-curve-reset', 'data-f': `rst:${k}`, text: t('questionsview.curve.forget'), onclick: async () => { st.detail.delete(k); for (const key of ['tc_' + k, 'tg_' + k, `cp_${k}_1`, `cp_${k}_2`, `cp_${k}_3`]) if (has(key)) await put(key, null); draw(true); } }) : null));
  }
  function pairCard(q, next) {
    const c = who(), th = thr(), key = pairKey(q.a, q.b), cur = has(key) ? mine()[key].value : null, A = itemOf(q.a), Bi = itemOf(q.b);
    const side = (letter, it) => h('div', { class: 'qs-side', 'data-side': letter }, h('i', { class: 'qs-letter', text: letter }), h('b', { text: it.label(c) }), h('small', { text: rather(it.vs(c, th[it.crit])) }));
    let busy = false;
    const answer = async (v, btn) => { if (busy) return; busy = true; btn.setAttribute('aria-pressed', 'true'); await put(key, v); touched(A.crit); touched(Bi.crit); setTimeout(next, 170); };
    return h('div', { class: 'qs-card', 'data-q': 'pair', 'data-pair': key, id: 'q-card' },
      h('p', { class: 'qs-kicker', text: A.crit === Bi.crit ? CRIT_LABEL[A.crit] : t('questionsview.pair.kicker') }), h('h2', { id: 'q-ask', tabindex: '-1', text: t('questionsview.pair.ask') }),
      h('div', { class: 'qs-sides' }, side('A', A), side('B', Bi)),
      h('div', { class: 'qs-five', role: 'group', 'aria-labelledby': 'q-ask' }, PAIR_ANSWERS.map((label, i) => { const b = h('button', { type: 'button', class: 'qs-ans', 'data-v': i + 1, 'data-f': `pa:${i + 1}`, 'aria-pressed': cur === i + 1 ? 'true' : 'false' }, label.split(', ').map((s, n) => h(n ? 'small' : 'b', { text: s })));
        b.addEventListener('click', () => answer(i + 1, b)); return b; })),
      cur === 0 ? h('p', { class: 'qs-state skipped', text: t('questionsview.pair.skipped') }) : null);
  }
  function refine() {
    const ans = mine(), res = resolve(ans), batch = st.batch || [], kids = [head()];
    const q = batch[st.qi];
    const answered = x => (x.type === 'curve' ? !!res.curves[x.crit] : Number.isInteger((ans[x.key] || {}).value) && ans[x.key].value > 0);
    if (!q) {
      const more = nextQuestions(ans, { n: BATCH, spread: spreads(), hidden }).length, n = batch.filter(answered).length;
      kids.push(h('div', { class: 'qs-card qs-end', id: 'q-refine-end' },
        h('h2', { text: t(!batch.length ? (res.any ? 'questionsview.refine.nothing' : 'questionsview.refine.first') : 'questionsview.refine.done') }),
        h('p', { text: !batch.length ? t(res.any ? 'questionsview.refine.upToDate' : 'questionsview.refine.firstHelp')
          : t('questionsview.refine.count', { n, of: String(batch.length) }) }),
        manualAsk(),
        h('div', { class: 'qs-btns' },
          more ? h('button', { class: 'btn primary', type: 'button', id: 'q-more', text: t('questionsview.refine.more', { n: String(Math.min(BATCH, more)) }), onclick: () => go('refine') }) : null,
          h('button', { class: more ? 'btn' : 'btn primary', type: 'button', id: 'q-enough', text: t(more ? 'questionsview.refine.enough' : 'questionsview.toSummary'), onclick: () => go('summary') }),
          batch.length ? h('button', { class: 'btn ghost', type: 'button', id: 'q-review', text: t('questionsview.refine.review'), onclick: () => { st.qi = 0; draw(); } }) : h('button', { class: 'btn ghost', type: 'button', text: t('questionsview.refine.back'), onclick: () => go('rate') }))));
      return [h('div', { class: 'qs' }, kids)];
    }
    const move = d => { st.qi = Math.max(0, st.qi + d); draw(); };
    const skip = async () => { if (!answered(q) && !has(q.key)) await put(q.key, q.type === 'pair' ? 0 : 1); move(1); };
    const fill = h('i'); fill.style.transform = `scaleX(${st.qi / batch.length})`;
    kids.push(h('div', { class: 'qs-top' }, h('span', { class: 'qs-count', id: 'q-step', text: `${st.scope === 'cost' ? t('questionsview.refine.scopeCost') : st.scope && st.scope !== 'skipped' ? rowOf(st.scope).label(who()) + ' · ' : st.scope === 'skipped' ? t('questionsview.refine.scopeSkipped') : ''}${t('questionsview.refine.step', { i: String(st.qi + 1), n: String(batch.length) })}` }), h('span', { class: 'bar' }, fill)),
      manualAsk(), q.type === 'curve' ? curveCard(q.crit) : pairCard(q, () => move(1)),
      h('div', { class: 'qs-nav' },
        h('button', { class: 'btn ghost', type: 'button', id: 'q-prev', disabled: st.qi === 0, text: t('questionsview.refine.prev'), onclick: () => move(-1) }),
        answered(q) ? h('button', { class: 'btn primary', type: 'button', id: 'q-next', text: t(st.qi + 1 < batch.length ? 'questionsview.refine.next' : 'questionsview.finish'), onclick: () => move(1) })
          : h('button', { class: 'btn ghost', type: 'button', id: 'q-skip', text: t('questionsview.skip'), onclick: skip }),
        h('button', { class: 'btn', type: 'button', id: 'q-stop', text: t('questionsview.enough'), onclick: () => go('summary') })));
    const wrap = h('div', { class: 'qs', id: 'q-refine' }, kids);
    if (q.type === 'pair') wrap.addEventListener('keydown', e => { if (e.ctrlKey || e.metaKey || e.altKey || !/^[1-5]$/.test(e.key)) return; const b = wrap.querySelector(`.qs-ans[data-v="${e.key}"]`); if (b) { e.preventDefault(); b.click(); } });
    setTimeout(() => { const el = wrap.querySelector('#q-ask'); if (el && root.contains(el) && (!document.activeElement || document.activeElement === document.body)) el.focus({ preventScroll: true }); }, 0);
    return [wrap];
  }

  // ---- 2 bis. either/or price scenarios: their only effect is to suggest a weight for the cost
  function price() {
    const c = who(), th = thr(), ids = st.price || [], id = ids[st.pi], kids = [head()], now = familyShares(S.draft.weights)[COST_FAMILY];
    const sug = costSuggestion(mine(), S.draft);
    if (!id) {
      kids.push(h('div', { class: 'qs-card qs-end', id: 'q-price-end' }, h('h2', { text: sug ? t(sug.atMost ? 'questionsview.price.titleMax' : 'questionsview.price.title', { pct: fmt1(sug.pct) }) : t('questionsview.price.none') }),
        h('p', { text: sug ? [plural(sug.n, 'questionsview.price.says'), t('questionsview.price.now', { now: fmt1(now) }), sug.atMost ? t('questionsview.price.atMost') : '', t('questionsview.price.proposal')].filter(Boolean).join(' ') : t('questionsview.price.first') }),
        h('div', { class: 'qs-btns' },
          sug && Math.abs(sug.pct - now) >= 0.5 ? h('button', { class: 'btn primary', type: 'button', id: 'q-price-apply', text: t('questionsview.price.apply', { pct: fmt1(sug.pct) }), onclick: async () => {
            const before = clone(S.draft), next = clone(S.draft); next.weights = shareFamilies(S.draft.weights, COST_FAMILY, sug.pct);
            try { await applySettings(next); st.undo = { settings: before }; ctx.settingsApplied(); toast(t('questionsview.price.applied')); } catch { S.draft = before; ctx.settingsApplied(); toast(t('questionsview.price.applyFailed'), { error: true }); }
            go('summary'); } }) : null,
          h('button', { class: sug && Math.abs(sug.pct - now) >= 0.5 ? 'btn' : 'btn primary', type: 'button', id: 'q-price-leave', text: t('questionsview.price.leave'), onclick: () => go('summary') }),
          ids.length ? h('button', { class: 'btn ghost', type: 'button', id: 'q-price-review', text: t('questionsview.price.review'), onclick: () => { st.pi = 0; draw(); } }) : null)));
      return [h('div', { class: 'qs' }, kids)];
    }
    const it = itemOf(id), a = mine(), choices = decodeChoices((a['rc_' + id] || {}).value), start = Number.isInteger((a['rs_' + id] || {}).value) ? a['rs_' + id].value : startGap(scenarioEuros(id, S.draft)), sc = scenarioOf(id, S.draft, c);
    const b = bisect(start, choices, st.priceMore === id ? CHOICES_MAX : Math.max(CHOICES, choices.length)), base = basePrice(pool().map(g => costOf(g.l, S.settings).total));
    const move = d => { st.pi = Math.max(0, st.pi + d); draw(); };
    let busy = false;
    const store = async list => { if (!has('rs_' + id)) await put('rs_' + id, start); await put('rc_' + id, list.length ? encodeChoices(list) : null); };
    const choose = async (ch, btn) => { if (busy) return; busy = true; if (btn) btn.classList.add('picked'); await store([...choices, ch]); setTimeout(() => draw(), 160); };
    const opt = (letter, text, vs, amount, extra) => { const btn = h('button', { type: 'button', class: 'qs-flat', id: `q-flat-${letter.toLowerCase()}`, 'data-f': `flat:${letter}` }, h('i', { class: 'qs-letter', text: letter }), h('b', { text }), vs ? h('small', { text: vs }) : null,
      h('span', { class: 'qs-flat-price' }, h('b', { text: euro(amount) }), t('questionsview.price.perMonth')), extra ? h('span', { class: 'qs-tag', text: extra }) : null); btn.addEventListener('click', () => choose(letter, btn)); return btn; };
    const fill = h('i'); fill.style.transform = `scaleX(${st.pi / ids.length})`;
    const pr = scenarioPrices(base, b.gap || 0, S.draft);
    kids.push(h('div', { class: 'qs-top' }, h('span', { class: 'qs-count', id: 'q-step', text: t('questionsview.price.step', { i: String(st.pi + 1), n: String(ids.length) }) }), h('span', { class: 'bar' }, fill)),
      h('div', { class: 'qs-card', 'data-q': 'price', 'data-item': id, id: 'q-card' }, h('p', { class: 'qs-kicker', text: t('questionsview.price.kicker') }),
        b.done
          ? [h('h2', { id: 'q-ask', tabindex: '-1', text: t('questionsview.price.noted') }), h('p', { id: 'q-price-result', text: b.equal ? t('questionsview.price.equalAt', { v: euro(b.lo) }) : b.loSet && b.hiSet ? t('questionsview.price.between', { lo: fmt0(b.lo), hi: euro(b.hi) }) : b.atLeast ? t('questionsview.price.atLeast', { v: euro(b.lo) }) : t('questionsview.price.under', { v: euro(b.hi) }) }),
            h('div', { class: 'qs-btns' }, b.more ? h('button', { class: 'btn', type: 'button', id: 'q-price-more', text: t('questionsview.price.more'), onclick: () => { st.priceMore = id; draw(); } }) : null,
              h('button', { class: 'btn ghost', type: 'button', id: 'q-price-redo', text: t('questionsview.price.redo'), onclick: async () => { st.priceMore = null; await store([]); draw(); } }))]
          : [h('h2', { id: 'q-ask', tabindex: '-1', text: t('questionsview.price.which') }),
            h('div', { class: 'qs-flats', role: 'group', 'aria-labelledby': 'q-ask' }, opt('A', sc.better, null, pr.a, t('questionsview.price.extra', { v: fmt0(b.gap) })), opt('B', sc.worse, null, pr.b, null)),
            (() => { const e = h('button', { type: 'button', class: 'qs-equal', id: 'q-flat-e', 'data-f': 'flat:E', text: t('questionsview.price.equal') }); e.addEventListener('click', () => choose('E', e)); return e; })(),
            h('p', { class: 'dim', id: 'q-price-n', text: t('questionsview.price.n', { i: String(b.n + 1), n: String(Math.max(CHOICES, choices.length + 1)) }) })]),
      h('div', { class: 'qs-nav' }, h('button', { class: 'btn ghost', type: 'button', id: 'q-prev', disabled: st.pi === 0, text: t('questionsview.price.prev'), onclick: () => move(-1) }),
        h('button', { class: b.done ? 'btn primary' : 'btn ghost', type: 'button', id: 'q-next', text: t(st.pi + 1 < ids.length ? (b.done ? 'questionsview.price.next' : 'questionsview.skip') : 'questionsview.finish'), onclick: () => move(1) }),
        h('button', { class: 'btn', type: 'button', id: 'q-stop', text: t('questionsview.price.seeSug'), onclick: () => { st.pi = ids.length; draw(); } })));
    const wrap = h('div', { class: 'qs', id: 'q-price' }, kids);
    wrap.addEventListener('keydown', e => { if (b.done || e.ctrlKey || e.metaKey || e.altKey) return; const ch = { a: 'A', b: 'B', e: 'E' }[e.key.toLowerCase()]; if (ch) { e.preventDefault(); choose(ch, wrap.querySelector(`#q-flat-${ch.toLowerCase()}`)); } });
    setTimeout(() => { const el = wrap.querySelector('#q-ask'); if (el && root.contains(el) && (!document.activeElement || document.activeElement === document.body)) el.focus({ preventScroll: true }); }, 0);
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
    const line = x => { const g = by.get(x.key), cls = x.delta > 0 ? 'up' : x.delta < 0 ? 'down' : '';
      return h('li', {}, h('button', { class: 'qs-rank', type: 'button', 'data-key': x.key, onclick: () => ctx.openDetails(g) }, h('b', { text: x.rank }), h('span', { class: 'qs-rank-txt', text: [costText(g.l), surfaceText(g.l), g.l.city].filter(Boolean).join(', ') }),
        h('span', { class: 'qs-delta ' + cls, text: x.entered ? t('questionsview.top.entered', { was: String(x.was) }) : x.delta > 0 ? `▲ ${x.delta}` : x.delta < 0 ? `▼ ${-x.delta}` : '=' }))); };
    return h('div', { id: 'q-top10-wrap' }, h('h3', { text: title }), h('ol', { class: 'qs-top10', id: 'q-top10' }, rc.top.map(line)),
      rc.out.length ? h('p', { class: 'dim', id: 'q-out', text: t('questionsview.top.out', { n: rc.out.length, list: rc.out.map(x => { const g = by.get(x.key); return t('questionsview.top.outItem', { what: costText(g.l), city: g.l.city || '?', was: String(x.was), rank: String(x.rank) }); }).join(t('questionsview.sep')) }) }) : null);
  }
  function shapeLines(d) {
    const pc = v => t('questionsview.pct', { v: String(Math.round(v * 100)) }), n = d.settings, out = [], c = who();
    for (const k of d.shaped) {
      if (k in CURVES && n[k].curve) { const th = thresholds(k, n), u = CURVES[k].unit === '€' ? '€' : CURVES[k].unit, mid = (th.comfort + th.bother) / 2, cv = n[k].curve, at = cv.find(p => p[0] === mid);
        out.push(t('questionsview.shape.curve', { label: CRIT_LABEL[k], comfort: String(th.comfort), bother: String(th.bother), u, mid: at ? t('questionsview.shape.curveMid', { p: pc(at[1]), at: fmt1(mid), u }) : '' })); }
      if (k === 'outdoor') out.push(t('questionsview.shape.outdoor', { b: pc(n.outdoor.balcony), t: pc(n.outdoor.terrace), g: pc(n.outdoor.garden) }));
      if (k === 'parking') out.push(t('questionsview.shape.parking', { opt: pc(n.parking.optional), near: pc(n.parking.nearby) }));
      if (k === 'safety') out.push(t('questionsview.shape.safety', { v: pc(n.safety.w_violence), t: pc(1 - n.safety.w_violence) }));
      if (k === 'paris' && !n.paris.curve) out.push(t('questionsview.shape.paris', { label: CRIT_LABEL.paris }));
    }
    for (const [k, label] of LIKES) if (d.likes && k in d.likes) out.push(t('questionsview.shape.like', { label: `${label.charAt(0).toUpperCase()}${label.slice(1)}`, sign: d.likes[k] > 0 ? '+' : d.likes[k] < 0 ? '−' : '', n: Math.abs(d.likes[k]) }));
    void c; return out;
  }
  function fitBlock() {
    const box = (...kids) => h('div', { class: 'qs-fit', id: 'q-agree' }, h('h3', { text: t('questionsview.fit.title') }), kids);
    if (!st.notes.loaded) { loadNotes(false).then(() => { const el = root.querySelector('#q-agree'); if (el && st.view === 'summary') el.replaceWith(fitBlock()); }); return box(h('p', { class: 'dim', text: t('questionsview.loading') })); }
    if (st.notes.off) return box(h('p', { class: 'dim', text: t('questionsview.fit.off') }));
    const mineR = reactions(S.profile), keys = new Set(mineR.map(r => r.key)), pts = [];
    for (const r of mineR) { const g = S.byKey.get(r.key); pts.push({ key: r.key, appeal: r.appeal, score: g ? g.result.score : r.score }); }
    let implied = 0;
    for (const g of S.groups) { if (keys.has(g.key) || g.status === 'removed') continue; const sta = stateOf(g), a = implicitAppeal(sta.status, sta.favourite); if (a != null) { pts.push({ key: g.key, appeal: a, score: g.result.score, implied: true }); implied++; } }
    const ag = agreement(pts), open = h('button', { class: 'btn small', type: 'button', id: 'q-agree-react', text: t(mineR.length ? 'questionsview.fit.reactOther' : 'questionsview.fit.react'), onclick: () => go('react') });
    if (ag.pct == null) return box(h('p', { id: 'q-agree-text', text: t('questionsview.fit.need', { sofar: pts.length ? t('questionsview.fit.sofar', { n: String(pts.length) }) : '' }) }), open);
    const line = p => { const g = S.byKey.get(p.key), what = g ? [costText(g.l), surfaceText(g.l), g.l.city].filter(Boolean).join(', ') : t('questionsview.fit.gone');
      return h('li', {}, g ? h('button', { type: 'button', class: 'qs-link', 'data-surprise': p.key, text: what, onclick: () => ctx.openDetails(g) }) : h('span', { text: what }),
        t(p.implied ? 'questionsview.fit.lineImplied' : 'questionsview.fit.line', { appeal: appealText(p.appeal).toLowerCase(), score: String(Math.round(p.score)) })); };
    return box(h('p', { id: 'q-agree-text' }, h('b', { text: t('questionsview.fit.agree', { n: ag.n, pct: String(ag.pct) }) }),
      t('questionsview.fit.share', { implied: implied ? plural(implied, 'questionsview.fit.implied') : '' })),
      ag.surprises.length ? [h('p', { class: 'dim', text: t('questionsview.fit.surprises') }), h('ul', { class: 'qs-dis', id: 'q-surprises' }, ag.surprises.map(line))] : null, open);
  }
  function summary() {
    // everything here is the ACTIVE profile's: its answers, its marks, its formula. The other profile's never enter.
    const c = who(), marks = manualMarks(mine()), own = valuesOf(mine()), d = deriveWeights(own, S.draft, marks);
    const next = d.settings, same = sameFormula(S.draft, next, [...d.shaped, 'likes']), o = peer(), res = own.res, kids = [head()];
    const wsum = LINES().reduce((a, [k]) => a + (S.draft.weights[k] || 0), 0) || 1, cur = Object.fromEntries(LINES().map(([k]) => [k, (S.draft.weights[k] || 0) / wsum * 100]));

    const save = async (settings, undo, done) => {
      const before = clone(S.draft);
      try { await applySettings(settings); st.undo = undo ? { settings: before, ...undo } : null; ctx.settingsApplied(); if (done) toast(done); }
      catch { S.draft = before; ctx.settingsApplied(); toast(t('questionsview.sum.saveFailed'), { error: true }); }
      draw(true);
    };
    const undo = async () => { const u = st.undo; for (const [k, was] of Object.entries(u.marks || {})) await put('mw_' + k, was ? 1 : 'skip'); st.tweaked = null; await save(u.settings, null, t('questionsview.sum.restored')); };

    // 3a. in plain words; each name re-opens its row
    const says = sayings(res, c);
    kids.push(h('h2', { class: 'qs-title', text: t('questionsview.sum.forYou', { name: profileName(S.profile) }) }));
    if (says.length) {
      kids.push(h('ul', { class: 'qs-says', id: 'q-says' }, says.map(s => {
        if (s.feature) return h('li', { class: 'detail', 'data-feature': s.feature }, h('span', { text: s.text + ' ' }), h('button', { type: 'button', class: 'qs-link', 'data-edit': 'f_' + s.feature, text: t('questionsview.sum.edit'), onclick: () => { st.flash = 'f_' + s.feature; st.mode = 'list'; go('rate'); } }));
        if (s.detail) return h('li', { class: 'detail', 'data-row': s.rows[0] }, h('span', { text: s.text + ' ' }), h('button', { type: 'button', class: 'qs-link', 'data-edit': s.rows[0], text: t('questionsview.sum.edit'), onclick: () => toRow(s.rows[0]) }));
        return h('li', { 'data-level': s.level }, h('b', { text: t(s.level ? 'questionsview.sum.levelFor' : 'questionsview.sum.levelPlain', { level: LEVELS[s.level] }) }),
          s.rows.map((id, i) => [i ? ', ' : null, h('button', { type: 'button', class: 'qs-link', 'data-edit': id, title: t('questionsview.sum.editTitle'), 'aria-label': t('questionsview.sum.editLabel', { label: rowOf(id).label(c) }), text: low(rowOf(id).label(c)), onclick: () => toRow(id) })]), '.');
      })), h('p', { class: 'dim', text: t('questionsview.sum.tap') }));
      const bad = own.contradictions || [];
      if (bad.length) kids.push(h('div', { class: 'callout qs-todo', id: 'q-contra' }, h('span', {}, h('b', { text: t('questionsview.sum.contraTitle') }), t('questionsview.sum.contra', { n: bad.length, list: bad.slice(0, 3).map(key => { const [a, b] = key.slice(3).split('__'); return `${low(itemOf(a).label(c))} / ${low(itemOf(b).label(c))}`; }).join(t('questionsview.sep')) })),
        h('button', { class: 'btn small', type: 'button', id: 'q-contra-fix', text: t('questionsview.sum.review'), onclick: () => { st.view = 'refine'; st.scope = null; st.batch = bad.map(key => { const [a, b] = key.slice(3).split('__'); return { type: 'pair', a, b, key }; }); st.qi = 0; draw(); } })));
    } else kids.push(h('p', { id: 'q-says', text: t('questionsview.sum.nothing') }), h('button', { class: 'btn primary', type: 'button', id: 'q-start', text: t('questionsview.sum.start'), onclick: () => go('rate') }));

    // 3a bis. does the formula rank the listings as this person does?
    kids.push(fitBlock());
    // 3b. this profile's own formula, from its answers alone
    kids.push(h('h2', { class: 'qs-title', id: 'q-formula-title', text: t('questionsview.sum.formulaOf', { name: profileName(S.profile) }) }),
      h('p', { id: 'q-basis', text: !own.any ? t('questionsview.sum.basisNone')
        : t('questionsview.sum.basis', { pts: fmt1(d.mass / wsum * 100), other: o ? t('questionsview.sum.basisOther', { name: profileName(o) }) : '' }) }),
      own.any && d.single ? h('p', { class: 'callout', id: 'q-single', text: d.answered.length ? t('questionsview.sum.single', { label: CRIT_LABEL[d.answered[0]] }) : t('questionsview.sum.singleNone') }) : null);
    // while the server still has one formula for everybody, a formula drawn from one profile's answers is not written into it
    const can = own.any && !same && !S.formulaOff;
    const applyBtn = h('button', { class: 'btn primary', type: 'button', id: 'q-apply', disabled: !can, text: t(own.any && same && !d.single ? 'questionsview.sum.alreadyActive' : 'questionsview.sum.apply') });
    applyBtn.addEventListener('click', () => save(next, {}, t('questionsview.sum.applied') + (o ? t('questionsview.sum.appliedOther', { name: profileName(o) }) : '')));
    kids.push(h('div', { class: 'qs-actions' }, applyBtn, st.undo ? h('button', { class: 'btn', type: 'button', id: 'q-undo', text: t('questionsview.sum.undo'), onclick: undo }) : null,
      can ? h('span', { class: 'dim', id: 'q-pending', text: `${plural(LINES().filter(([k]) => Math.abs(S.draft.weights[k] - next.weights[k]) >= 0.01).length, 'questionsview.sum.pending')}${[...d.shaped, 'likes'].some(k => JSON.stringify(S.draft[k]) !== JSON.stringify(next[k])) ? t('questionsview.sum.pendingShape') : ''}.` })
        : own.any && same && !d.single ? h('span', { class: 'dim', id: 'q-active', text: t('questionsview.sum.active') }) : null));

    // 3c. weights by hand: families (the cost first), then each criterion; a change applies at once
    let topEl = top10(null, next, t(can ? 'questionsview.sum.top.formula' : 'questionsview.sum.top')), base0 = null;
    const preview = (weights, liveEl) => {
      base0 ||= ranksOf(S.draft);
      const nx = clone(S.draft); nx.weights = weights;
      const moved = movedBetween(base0, ranksOf(nx));
      liveEl.textContent = moved ? plural(moved, 'questionsview.sum.moved') : t('questionsview.sum.noMove');
      const el = top10(S.draft, nx, t('questionsview.sum.top.setting')); topEl.replaceWith(el); topEl = el;
    };
    const commit = async (weights, id, mark) => {
      const nx = clone(S.draft); nx.weights = weights;
      st.tweaked = { id, moved: movedBetween(ranksOf(S.draft), ranksOf(nx)) };
      const was = mark ? marks.includes(mark) : null;
      if (mark && !was) await put('mw_' + mark, 1);
      await save(nx, mark ? { marks: { [mark]: was } } : {}, null);
    };
    const control = ({ id, label, value, max, make, mark, note }) => {
      const v = Math.round(value * 2) / 2, out = h('output', { class: 'qs-wval', for: `qw-${id}`, text: fmt1(v) });
      const live = h('span', { class: 'qs-wlive', 'aria-live': 'polite', text: st.tweaked && st.tweaked.id === id ? (st.tweaked.moved ? plural(st.tweaked.moved, 'questionsview.sum.movedDone') : t('questionsview.sum.noMoved')) : '' });
      const slider = h('input', { type: 'range', min: 0, max, step: 0.5, value: v, id: `qw-${id}`, 'data-f': `w:${id}`, 'aria-label': t('questionsview.sum.of100', { label }) });
      const fillTo = x => slider.style.setProperty('--fill', `${x / max * 100}%`); fillTo(v);
      slider.addEventListener('input', () => { out.textContent = fmt1(+slider.value); fillTo(+slider.value); preview(make(+slider.value), live); });
      slider.addEventListener('change', () => commit(make(+slider.value), id, mark));
      const stepBy = dir => () => { const to = Math.min(100, Math.max(0, v + dir * 0.5)); if (to !== v) commit(make(to), id, mark); };
      return h('div', { class: 'qs-wrow' + (mark && marks.includes(mark) ? ' manual' : ''), 'data-k': id },
        h('span', { class: 'qs-wname', text: label }),
        h('span', { class: 'qs-wctl' },
          h('button', { type: 'button', class: 'qs-wstep', 'data-f': `w-:${id}`, 'data-step': '-', 'aria-label': t('questionsview.sum.lower', { label }), disabled: v <= 0, text: '−', onclick: stepBy(-1) }), slider,
          h('button', { type: 'button', class: 'qs-wstep', 'data-f': `w+:${id}`, 'data-step': '+', 'aria-label': t('questionsview.sum.raise', { label }), disabled: v >= 100, text: '+', onclick: stepBy(1) }), out),
        h('span', { class: 'qs-wnote' }, note, live));
    };
    const fam = familyShares(S.draft.weights);
    kids.push(h('h3', { text: t('questionsview.sum.priceVsRest') }),
      h('p', { class: 'dim', id: 'q-fam-help', text: t('questionsview.sum.famHelp') }),
      h('div', { class: 'qs-weights fam', id: 'q-families' }, [FAMILIES[2], FAMILIES[0], FAMILIES[1], FAMILIES[3]].map(([f]) => control({ id: 'fam-' + (f === COST_FAMILY ? 'cout' : f.toLowerCase()), label: f === COST_FAMILY ? t('questionsview.sum.costWeight') : groupName(f), value: fam[f], max: 100,
        make: v => shareFamilies(S.draft.weights, f, v), note: f === COST_FAMILY ? null : h('span', { class: 'dim', text: FAMILIES.find(x => x[0] === f)[1].map(k => low(CRIT_LABEL[k])).join(', ') }) }))),
      (() => { const sug = costSuggestion(mine(), S.draft), now = fam[COST_FAMILY];
        return h('div', { class: 'qs-cost-more', id: 'q-cost-more' },
          sug && Math.abs(sug.pct - now) >= 0.5 ? h('div', { class: 'callout qs-todo', id: 'q-cost-sug' }, h('span', { text: t(sug.atMost ? 'questionsview.sum.costSugMax' : 'questionsview.sum.costSug', { n: sug.n, pct: fmt1(sug.pct), now: fmt1(now) }) }),
            h('button', { class: 'btn small', type: 'button', id: 'q-cost-apply', text: t('questionsview.sum.costApply'), onclick: () => commit(shareFamilies(S.draft.weights, COST_FAMILY, sug.pct), 'fam-cout', null) })) : null,
          h('p', { class: 'qs-btns' }, householdKind() === 'buy' ? null : h('button', { type: 'button', class: 'qs-link', id: 'q-price-open', text: t(sug ? 'questionsview.sum.priceOpenAgain' : 'questionsview.sum.priceOpen'), onclick: () => go('price') }),
            h('button', { type: 'button', class: 'qs-link', id: 'q-cost-curve', text: t(own.curves.cost ? 'questionsview.sum.costCurveAgain' : 'questionsview.sum.costCurve'), onclick: () => go('refine', 'cost') }))); })(),
      h('h3', { text: t('questionsview.sum.byCriterion') }),
      h('p', { class: 'dim', id: 'q-weights-help', text: t('questionsview.sum.weightsHelp') }),
      h('div', { class: 'qs-weights', id: 'q-weights' }, LINES().filter(([k]) => k !== 'cost').map(([k, label]) => {
        const manual = marks.includes(k), ref = ROWS.find(r => r.crit === k), eq = ref ? euroEquivalent(ref.ref, S.draft) : null, differs = !manual && Math.abs(S.draft.weights[k] - next.weights[k]) >= 0.01;
        return control({ id: k, label, value: cur[k], max: Math.max(40, Math.ceil(cur[k] / 10) * 10), make: v => setWeight(S.draft.weights, k, v), mark: k, note: [
          manual ? [h('span', { class: 'qs-tag hand', text: t('questionsview.sum.hand') }), h('button', { type: 'button', class: 'qs-link', 'data-release': k, 'data-f': `rel:${k}`, text: t('questionsview.sum.release'),
            onclick: async () => { await put('mw_' + k, 'skip'); st.tweaked = null; const d2 = deriveWeights(own, S.draft, marks.filter(x => x !== k)); if (d2.single || !d2.answered.includes(k)) { st.undo = null; draw(true); } else await save(d2.settings, { marks: { [k]: true } }, t('questionsview.sum.follows', { label })); } })]
            : differs ? h('span', { class: 'qs-wder', text: t('questionsview.sum.derived', { v: fmt1(next.weights[k] / wsum * 100) }) }) : null,
          eq != null && ref ? h('span', { class: 'dim qs-eq', text: t('questionsview.sum.eq', { label: low(itemOf(ref.ref).label(c)), v: euro(Math.round(eq / 5) * 5) }) }) : null] });
      })),
      h('p', { class: 'dim qs-wsum', id: 'q-wsum', text: t('questionsview.sum.total', { sum: fmt1(LINES().reduce((a, [k]) => a + Math.round(cur[k] * 2) / 2, 0)), cost: fmt1(cur.cost) }) }));
    kids.push(topEl);

    // 3d. the other profile: its own formula, never mixed with this one; the side-by-side screen shows both
    if (o && !S.formulaOff) kids.push(h('h3', { text: t('questionsview.sum.andOther', { name: profileName(o) }) }),
      h('p', { class: 'dim', id: 'q-dis', text: t('questionsview.sum.otherNote', { name: profileName(o) }) }),
      h('button', { class: 'btn', type: 'button', id: 'q-to-duo', text: t('questionsview.sum.toDuo'), onclick: () => go('duo') }));

    // 3e. hard filters suggested by "indispensable": shown, never applied alone
    const sug = mustSuggestions(mine(), S.draft);
    if (sug.length) kids.push(h('h3', { text: t('questionsview.sum.mustTitle') }), h('p', { class: 'dim', text: t('questionsview.sum.must', { other: o ? t('questionsview.sum.mustOther', { name: profileName(o) }) : '' }) }),
      h('div', { class: 'qs-sug', id: 'q-sug' }, sug.map(x => h('div', { class: 'callout qs-todo' }, h('span', { text: t('questionsview.sum.mustItem', { text: x.q.must.textFor ? x.q.must.textFor(S.draft) : x.q.must.text }) }),
        x.active ? h('span', { class: 'badge good', text: t('questionsview.sum.mustOn') })
          : h('button', { class: 'btn small', type: 'button', 'data-must': x.q.id, text: t('questionsview.sum.mustActivate'), onclick: () => save(applyMust(x.q, S.draft), {}, t('questionsview.sum.mustDone')) })))));

    // 3f. folded: the notes the answers reshape, and how it is computed
    const shapes = shapeLines(d);
    if (shapes.length || Object.keys(d.likes || {}).length) kids.push(h('details', { class: 'fold', id: 'q-shapes' }, h('summary', { text: t('questionsview.sum.shapesTitle') }),
      h('p', { text: t('questionsview.sum.shapesHelp') }), h('ul', {}, shapes.map(s => h('li', { text: s })))));
    kids.push(h('details', { class: 'fold', id: 'q-how' }, h('summary', { text: t('questionsview.sum.howTitle') }),
      h('p', { text: t('questionsview.sum.how1', { a: low(LEVELS[0]), b: low(LEVELS[6]) }) }),
      h('p', { text: t('questionsview.sum.how2') }),
      h('p', { text: t('questionsview.sum.how3') }),
      h('p', { text: t('questionsview.sum.how4') }),
      h('p', { text: t('questionsview.sum.how5') })));
    return [h('div', { class: 'qs wide', id: 'q-summary' }, kids)];
  }

  // ---- 4. the two formulas side by side, and the flats both rank high. Information only: no button here changes a formula.
  function duo() {
    const o = peer(), B = otherFormula(), kids = [head()], c = who();
    if (!o || !B) return [h('div', { class: 'qs wide', id: 'q-duo' }, kids, h('p', { class: 'callout', id: 'q-duo-off', text: t(S.formulaOff ? 'questionsview.duo.off' : 'questionsview.duo.offTwo') }))];
    const me = S.profile, A = S.settings, nm = profileName(me), no = profileName(o), tag = p => h('span', { class: `qs-duo-who ${memberClass(p)}` }, h('i', { 'aria-hidden': 'true' }), profileName(p));
    kids.push(h('h2', { class: 'qs-title', id: 'q-duo-title', text: t('questionsview.duo.title') }),
      h('p', { id: 'q-duo-intro', text: t('questionsview.duo.intro') }),
      h('p', { class: 'qs-duo-legend', id: 'q-duo-legend' }, tag(me), tag(o)));
    // weights: each formula out of 100 on its own total, the same scale for both bars
    const ws = weightSides(A, B), top = Math.max(1, ...ws.map(w => Math.max(w.a, w.b)));
    const bar = (v, p, name) => { const f = h('i'); f.style.transform = `scaleX(${v / top})`; return h('span', { class: `qs-duo-bar ${memberClass(p)}`, role: 'img', 'aria-label': t('questionsview.duo.bar', { name, v: fmt1(Math.round(v * 2) / 2) }) }, h('span', { class: 'bar' }, f), h('b', { text: fmt1(Math.round(v * 2) / 2) })); };
    kids.push(h('h3', { text: t('questionsview.duo.weights') }),
      h('div', { class: 'qs-duo-w', id: 'q-duo-weights' }, ws.map(w => h('div', { class: 'qs-duo-row', 'data-k': w.key }, h('span', { class: 'qs-duo-name', text: w.label }), h('span', { class: 'qs-duo-bars' }, bar(w.a, me, nm), bar(w.b, o, no))))));
    // what matters to each, both on the same friezes (one per group), in two colours
    const sides = rowSides({ [me]: S.answers[me] || {}, [o]: S.answers[o] || {} });
    kids.push(h('h3', { text: t('questionsview.duo.friezes') }));
    if (sides.length) kids.push(h('div', { id: 'q-duo-friezes' }, GROUP_NAMES.map(gname => { const chips = sides.filter(x => rowOf(x.id).group === gname).flatMap(x => [me, o].filter(p => p in x.pos).map(p => ({ key: `${x.id}:${p}`, label: `${profileName(p).charAt(0)} · ${rowOf(x.id).label(c)}`, pos: x.pos[p], cls: memberClass(p) })));
      return chips.length ? frieze(groupName(gname), 'both-' + gname.toLowerCase(), chips, { readonly: true }) : null; })));
    else kids.push(h('p', { class: 'dim', id: 'q-duo-friezes', text: t('questionsview.duo.noRows') }));
    for (const p of [me, o]) if (!sides.some(x => p in x.pos)) kids.push(h('p', { class: 'dim', text: t('questionsview.duo.noAnswer', { name: profileName(p) }) }));
    // thresholds of the continuous criteria
    const unit = (v, u) => (u === '€' ? eur(v) : `${fmt1(v)} ${u}`), span = (th, u) => t('questionsview.duo.span', { full: unit(th.comfort, u), zero: unit(th.bother, u) });
    kids.push(h('h3', { text: t('questionsview.duo.curves') }), h('ul', { class: 'qs-dis', id: 'q-duo-curves' }, curveSides(A, B).map(x => h('li', { 'data-k': x.key }, h('b', { text: t('questionsview.labelPre', { label: CRIT_LABEL[x.key] }) }),
      x.same ? t('questionsview.duo.same', { span: span(x.a, x.unit) }) : t('questionsview.duo.differ', { a: nm, sa: span(x.a, x.unit), b: no, sb: span(x.b, x.unit) })))));
    // hard cuts: each profile's own; a flat one excludes stays visible for the other
    const cuts = cutSides(A, B), cell = v => h('td', { class: v ? '' : 'none', text: v || t('questionsview.duo.noCut') });
    kids.push(h('h3', { text: t('questionsview.duo.cuts') }), h('p', { class: 'dim', text: t('questionsview.duo.cutsHelp') }),
      h('div', { class: 'qs-duo-scroll' }, h('table', { class: 'qs-duo-cuts', id: 'q-duo-cuts' }, h('thead', {}, h('tr', {}, h('th', { scope: 'col', text: nm }), h('th', { scope: 'col', text: no }))),
        h('tbody', {}, cuts.map(x => h('tr', { 'data-k': x.key, class: x.same ? 'same' : 'diff' }, cell(x.a), cell(x.b)))))));
    const lk = likeSides(A, B), pts = v => (v ? `${v > 0 ? '+' : '−'}${fmt1(Math.abs(v))}` : '0');
    if (lk.length) kids.push(h('h3', { text: t('questionsview.duo.likes') }), h('ul', { class: 'qs-dis', id: 'q-duo-likes' }, lk.map(x => h('li', {}, h('b', { text: t('questionsview.labelPre', { label: `${x.label.charAt(0).toUpperCase()}${x.label.slice(1)}` }) }), t('questionsview.duo.likeLine', { a: nm, pa: pts(x.a), b: no, pb: pts(x.b) })))));

    // the meeting point: the flats that are in both top-N and / or starred by both
    let n = 20; try { const v = parseInt(localStorage.getItem('appart.commonN'), 10); if (v >= 5 && v <= 200) n = v; } catch { /* default */ }
    const rows = S.groups.filter(g => g.other).map(g => { const sta = stateOf(g); return { key: g.key, mine: g.result.score, theirs: g.other.score, cutMine: g.result.cut, cutTheirs: g.other.cut, favMine: sta.favourite, favTheirs: sta.favs.includes(o), off: g.status === 'removed' || sta.status === 'ecarte' }; });
    // withdrawn flats (never in a top; listed when starred by both) are hidden until asked for, then come last, dimmed
    const every = commonTop(rows, n), goneOf = x => isGone(S.byKey.get(x.key)), wGone = goneWords(every.filter(goneOf).length, !!st.commonGone);
    const common = [...every.filter(x => !goneOf(x)), ...(st.commonGone ? every.filter(goneOf) : [])];
    const num = h('input', { type: 'number', class: 'qs-num', id: 'q-common-n', min: 5, max: 200, step: 5, value: n, inputmode: 'numeric', 'data-f': 'common-n', 'aria-label': t('questionsview.duo.nAria') });
    num.addEventListener('change', () => { const v = Math.min(200, Math.max(5, Math.round(parseFloat(num.value) || 20))); try { localStorage.setItem('appart.commonN', String(v)); } catch { /* not kept */ } draw(true); });
    const rk = (r, sc, cut) => (r != null ? t(r === 1 ? 'questionsview.duo.first' : 'questionsview.duo.rank', { r: String(r), s: String(Math.round(sc)) }) : t(cut ? 'questionsview.duo.cut' : 'questionsview.duo.out'));
    kids.push(h('h2', { class: 'qs-title', id: 'q-common-title', text: t('questionsview.duo.common') }),
      h('p', { id: 'q-common-intro' }, t('questionsview.duo.introA'), num, t('questionsview.duo.introB', { a: nm, n: String(n), b: no })),
      common.length ? h('ol', { class: 'qs-common', id: 'q-common' }, common.map(x => { const g = S.byKey.get(x.key), sta = stateOf(g);
        return h('li', { 'data-key': x.key, class: (x.fav ? 'fav' : '') + (isGone(g) ? ' is-removed' : '') }, h('button', { class: 'qs-common-btn', type: 'button', onclick: () => ctx.openDetails(g) },
          h('span', { class: 'qs-common-what', text: [costText(g.l), surfaceText(g.l), g.l.city].filter(Boolean).join(', ') }),
          h('span', { class: 'qs-common-ranks' }, h('span', { class: `qs-duo-who ${memberClass(me)}` }, h('i', { 'aria-hidden': 'true' }), `${nm} : ${rk(x.rankMine, g.result.score, g.result.cut)}`), h('span', { class: `qs-duo-who ${memberClass(o)}` }, h('i', { 'aria-hidden': 'true' }), `${no} : ${rk(x.rankTheirs, g.other.score, g.other.cut)}`),
            x.fav ? h('span', { class: 'qs-tag ok', text: t('questionsview.duo.favBoth') }) : sta.favourite ? h('span', { class: 'qs-tag', text: t('questionsview.duo.favOf', { name: nm }) }) : sta.favs.includes(o) ? h('span', { class: 'qs-tag', text: t('questionsview.duo.favOf', { name: no }) }) : null,
            isGone(g) ? h('span', { class: 'qs-tag gone', text: t('questionsview.duo.removedOn', { date: dayFmt(g.removedAt) }) }) : null))); }))
        : h('p', { class: 'callout', id: 'q-common', text: t('questionsview.duo.noCommon', { n: String(n) }) }),
      common.length ? h('p', { class: 'dim', id: 'q-common-count', text: t('questionsview.duo.count', { n: common.length, top: String(common.filter(x => x.top).length), size: String(n), fav: String(common.filter(x => x.fav).length) }) }) : null,
      wGone ? h('p', { class: 'gone-line', id: 'q-common-gone' }, `${wGone.text} — `, h('button', { type: 'button', id: 'q-common-gone-toggle', 'data-f': 'common-gone', text: wGone.action, onclick: () => { st.commonGone = !st.commonGone; draw(true); } })) : null);
    return [h('div', { class: 'qs wide', id: 'q-duo' }, kids)];
  }

  if (st.profile !== S.profile || !root.children.length) { st.profile = S.profile; st.view = 'rate'; st.scope = null; st.open = new Set(); st.detail = new Set(); st.askManual = null; st.tweaked = null; st.chip = null; st.points = new Set(); st.price = null; st.priceMore = null; st.notes = { loaded: false, off: false, list: [], themes: [] }; st.react = null; st.draft = ''; }
  draw();
}
