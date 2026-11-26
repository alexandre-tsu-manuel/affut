// The household's criteria in the page (docs/ARCHITECTURE-H.md §11.1.4, §11.1.5; docs/ARCHITECTURE-K.md §12.2.7): pure,
// no DOM, no network. Without any household criterion every function leaves the formula and the notes as they are
// (scoring snapshot).
//
// A criterion has an origin (`page`: custom_criteria, written in Réglages; `disk`: <criteria_dir>/<slug>/, read-only
// in the page), an answer type and a mode:
//   answer  tri | scale   l.custom[id] = degree of truth 0..1          note = the degree
//           number        l.custom[id] = {n: 23.5}                      note = curveAt(s[id].curve, n), else the
//                                                                       straight line from s[id].zero (0) to .full (1)
//           enum          l.custom[id] = {c: 'parquet'}                 note = s[id].notes[c]
//           then polarity `bad` inverts the note; null = unknown (the neutral note s[id].unknown); key absent = not
//           evaluated (no line at all). A plain number for number / enum is read as a degree (a question's pair).
//   mode    weight        a line of the formula, weighted by weights[id]
//           like          no line: likes[id] points (−30..+30) when the answer is yes, like the likes of scoring.js
//           info          no line, no points, no cut: shown, filtered, sorted and compared only
// Member formula: weights[id] (weight), likes[id] (like), cuts[id] = {on} (tri, enum: cuts at note 0) or {on, min}
// (scale, number: cuts under the note `min`), s[id] = {unknown} plus {zero, full, curve} (number) or {notes} (enum).
//
// Shapes for the page modules that wire them. `hh`: GET api/household (its `criteria` registry); `l`: a listing of
// the list, whose `custom` is {id: served value} (above), and of the detail, whose `custom_detail` is {id: {value,
// score, confidence, evidence, method, version, at, num, cat, origin, answers: [{id, analyzer, known, value,
// evidence}]}}.
//
//   filterDefs(hh)  -> [{key, label, group, answer, mode, kind, options, test(l, value), sortValue(l, s?), valueOf(l),
//                       normalize(raw) -> value | null, word(value) -> text}]
//                      kind 'tri': values 'yes' | 'no' | 'unknown' ('unknown' = unknown or not evaluated);
//                      kind 'range' (scale, in %; number, in its unit): value {min, max} (either may be null), or
//                        'unknown'; also min, max, step, unit, bounds(listings) -> [lo, hi]; a scale still takes the
//                        three values of 'tri' (options);
//                      kind 'multi' (enum): value [choice | 'unknown', …] (or one of them); options the choices.
//                      sortValue: the criterion's note (polarity applied, the member's curve or notes when `s` is
//                      given), null when unknown or not evaluated (sort it last).
//   compareRows(hh) -> [{key, label, group, mode, value(l, s?) -> {text, note, evidence, unknown, missing}}]
//                      evidence: from l.custom_detail when the listing carries it (or its questions'), else ''.
//   cutDefs(hh)     -> [{key, label, group, answer, mode, scale, min, enabled, available, reason, text}] for the
//                      formula panel: every criterion that may cut (not `info`); `scale` = it takes a minimal note.
//   cutText(id, hh) -> "Label : écarter les annonces où …" | null (duo.js: describes a cut x_*).
//   questionDefs(hh)-> [{id, label, phrase, group, polarity, answer, mode, unit, itemLabel, vs, mustText}]
//                      (questions.setCustomCriteria; `like` becomes a line of the likes track; `info` gets nothing).
//   likes(l, s)     -> [{key, label, points}] (scoring.score adds them to the likes).
//   mergePublications(customs, hh) / fillCustom(l, members, hh): the `custom` of one flat published several times,
//                      completed key by key from the other publications ([merge].publications = "fill", the default).
//   suggestMethod(phrase) -> {method, spec, answer, text}: a method without model when the phrase matches a known
//                      pattern (text = "Ce critère peut être calculé sans modèle : …"), else {method: 'model', spec: {}}.
// scoring.js calls applyDefaults, applyEffective, keepKey, subs, cuts, likes and unrated itself; customview.js draws
// chips and detail lines from the r[id] that subs() adds (custom: true; `mode` when it is not `weight`).

// The custom criteria of the household's registry (GET api/household `criteria`, kind 'custom'), in their order.
export function customOf(hh) {
  return hh && Array.isArray(hh.criteria) ? hh.criteria.filter(c => c && c.kind === 'custom') : [];
}

const isNum = v => typeof v === 'number' && Number.isFinite(v);
const clamp = x => Math.min(1, Math.max(0, x));
const isObj = v => !!v && typeof v === 'object' && !Array.isArray(v);
const SCALE_MIN = 0.25;
const UNKNOWN_NOTE = 0.5;
export const LIKE_MAX = 30;
export const ANSWERS = ['tri', 'scale', 'number', 'enum'];
export const MODES = ['weight', 'like', 'info'];
export const UNKNOWN_TEXT = "l'annonce ne le dit pas";
export const NOT_EVALUATED_TEXT = 'non évalué';
export const UNKNOWN_FILTER_TEXT = 'inconnu ou non évalué';
export const UNAVAILABLE_TEXT = {
  enrich_disabled: "Non évalué : l'enrichissement par modèle est désactivé sur cette installation ([enrich] enabled). Ce critère ne compte pas dans les notes.",
};
const TRI_OPTIONS = [['yes', 'oui'], ['no', 'non'], ['unknown', UNKNOWN_FILTER_TEXT]];
const TRI_VALUES = TRI_OPTIONS.map(o => o[0]);
// answers that take a minimal note in their cut ({on, min})
const withMin = answer => answer === 'scale' || answer === 'number';

// Numbers in French: one decimal at most, a comma. "23,5 m²", "50 %".
export const fmtNum = n => String(Math.round(n * 10) / 10).replace('.', ',').replace('-', '−');
const withUnit = (n, unit) => (unit ? `${fmtNum(n)} ${unit}` : fmtNum(n));
// The words of an enum value: "carrelage_ancien" -> "carrelage ancien".
export const choiceText = c => String(c).replace(/_/g, ' ');

function cleanCurve(cv) {
  const c = isObj(cv) ? cv : {};
  const zero = isNum(c.zero) ? c.zero : 0;
  const full = isNum(c.full) && c.full !== zero ? c.full : zero + 1;
  return { zero, full, unknown: isNum(c.unknown) ? clamp(c.unknown) : UNKNOWN_NOTE };
}
function cleanNotes(v) {
  const out = {};
  if (isObj(v)) for (const [k, x] of Object.entries(v)) if (isNum(x)) out[k] = clamp(x);
  return out;
}

// One registry entry, flat: the fields of `custom` (phrase, answer, polarity, method, cut, mode…) read at either level.
export function info(c) {
  const x = (c && c.custom && typeof c.custom === 'object') ? c.custom : {};
  const pick = k => (x[k] !== undefined ? x[k] : c[k]);
  const answer = ANSWERS.includes(pick('answer')) ? pick('answer') : 'tri';
  const mode = MODES.includes(pick('mode')) ? pick('mode') : 'weight';
  const merge = pick('merge');
  return {
    id: c.id, label: String(c.label || c.id), group: c.group || 'Logement',
    phrase: String(pick('phrase') || ''), answer,
    polarity: pick('polarity') === 'bad' ? 'bad' : 'good', method: pick('method') || 'model', cut: pick('cut') === true,
    enabled: c.enabled !== false, available: c.available !== false,
    reason: x.unavailable_reason || c.unavailable_reason || null, coverage: x.coverage || null,
    weight: isNum(c.weight) ? c.weight : isNum(c.default_weight) ? c.default_weight : 4,
    mode, origin: pick('origin') === 'disk' ? 'disk' : 'page',
    unit: answer === 'number' && typeof pick('unit') === 'string' ? pick('unit') : '',
    curve: answer === 'number' ? cleanCurve(pick('curve')) : null,
    values: answer === 'enum' ? cleanNotes(pick('values')) : null,
    asks: Array.isArray(pick('asks')) ? pick('asks').filter(isObj) : [],
    error: typeof pick('error') === 'string' && pick('error') ? pick('error') : null,
    path: typeof pick('path') === 'string' && pick('path') ? pick('path') : null,
    merge: merge === 'none' || (isObj(merge) && merge.publications === 'none') ? 'none' : 'fill',
  };
}

// What the formula carries of a criterion (s._custom, and the criteria last seen): the lot H shape, plus `mode` when
// it is not `weight`, `unit` and `curve` for number, `values` for enum.
function brief(d) {
  const b = { id: d.id, label: d.label, group: d.group, answer: d.answer, polarity: d.polarity };
  if (d.mode && d.mode !== 'weight') b.mode = d.mode;
  if (d.answer === 'number') { b.unit = d.unit || ''; b.curve = { ...(d.curve || cleanCurve(null)) }; }
  if (d.answer === 'enum') b.values = { ...(d.values || {}) };
  return b;
}

// The criteria last seen by applyDefaults / applyEffective: subs() falls back on them for a formula without `_custom`
// (questions.situation computes notes with a plain formula). Never read by cuts(), likes() nor unrated().
const KNOWN = new Map();
const remember = defs => { for (const d of defs) KNOWN.set(d.id, brief(d)); };

// A member's settings of one criterion (s[id]) over the criterion's defaults: {unknown, zero, full, curve, notes}.
export function memberOf(d, s) {
  const m = s && isObj(s[d.id]) ? s[d.id] : {};
  const cv = d.answer === 'number' ? (d.curve || cleanCurve(null)) : null;
  const out = { unknown: isNum(m.unknown) ? clamp(m.unknown) : cv ? cv.unknown : UNKNOWN_NOTE };
  if (cv) {
    out.zero = isNum(m.zero) ? m.zero : cv.zero;
    out.full = isNum(m.full) && m.full !== out.zero ? m.full : out.zero === cv.full ? cv.zero : cv.full;
    if (out.full === out.zero) out.full = out.zero + 1;
    out.curve = Array.isArray(m.curve) ? m.curve : null;
  }
  if (d.answer === 'enum') out.notes = { ...(d.values || {}), ...cleanNotes(m.notes) };
  return out;
}

// The member's entry of a new formula: the neutral note, and the default curve (number) or notes (enum).
function memberDefaults(d) {
  if (d.answer === 'number') return { unknown: d.curve.unknown, zero: d.curve.zero, full: d.curve.full, curve: null };
  if (d.answer === 'enum') return { unknown: UNKNOWN_NOTE, notes: { ...d.values } };
  return { unknown: UNKNOWN_NOTE };
}

// defaultsFor(hh): the weight (mode weight, when the registry loop has not set it) or the points (mode like, 0), the
// cut (not for info) and the settings entry of each custom criterion.
export function applyDefaults(d, hh) {
  const defs = customOf(hh).map(info);
  if (!defs.length || !d || typeof d !== 'object') return d;
  remember(defs);
  d.weights = d.weights || {};
  d.cuts = d.cuts || {};
  for (const c of defs) {
    if (c.mode === 'weight') {
      if (!isNum(d.weights[c.id])) d.weights[c.id] = c.weight;
    } else {
      delete d.weights[c.id];                                  // no weight: never a line of the total
      if (c.mode === 'like') { d.likes = d.likes || {}; if (!isNum(d.likes[c.id])) d.likes[c.id] = 0; }
    }
    if (c.mode !== 'info') d.cuts[c.id] = withMin(c.answer) ? { on: c.cut, min: SCALE_MIN } : { on: c.cut };
    d[c.id] = memberDefaults(c);
  }
  return d;
}

// mergeSettings: the keys of a custom criterion the base does not know (archived) are kept as they are, like `d_`.
export const keepKey = k => k.startsWith('x_');

// effective(saved, hh): s._custom = the active, available custom criteria (brief), and one line each in s._lines for
// those of mode weight. `off` (built by effective) holds those not enabled or unavailable: no line, no cut, no points.
// Without any custom criterion s._custom stays unset.
export function applyEffective(s, hh, off) {
  const all = customOf(hh).map(info);
  if (!all.length || !s || typeof s !== 'object') return s;
  remember(all);
  const out = Array.isArray(off) ? off : [];
  const on = all.filter(c => c.enabled && c.available && !out.includes(c.id));
  s._custom = on.map(brief);
  if (Array.isArray(s._lines)) for (const c of on) if (c.mode === 'weight' && !s._lines.some(x => x[0] === c.id)) s._lines.push([c.id, c.label]);
  return s;
}

const defsOf = s => (s && Array.isArray(s._custom) ? s._custom : null);
const has = (l, id) => !!(l && l.custom && typeof l.custom === 'object' && Object.prototype.hasOwnProperty.call(l.custom, id));
const answerWord = (t, scale) => (scale ? `${Math.round(t * 100)} %` : t >= 0.5 ? 'oui' : 'non');
// The criterion's note for a degree of truth t: t when it is a plus, 1 - t when it is a minus.
export const noteOf = (def, t) => (def.polarity === 'bad' ? 1 - clamp(t) : clamp(t));

// A note on a list of points [[x, note]…] (x increasing, notes 0..1), as scoring.curveAt; null for a bad curve.
export function curveAt(curve, x) {
  if (!isNum(x) || !Array.isArray(curve) || curve.length < 2) return null;
  for (let i = 0; i < curve.length; i++) {
    const p = curve[i];
    if (!Array.isArray(p) || !isNum(p[0]) || !isNum(p[1]) || p[1] < 0 || p[1] > 1 || (i && p[0] <= curve[i - 1][0])) return null;
  }
  if (x <= curve[0][0]) return curve[0][1];
  for (let i = 1; i < curve.length; i++) {
    const [x0, y0] = curve[i - 1], [x1, y1] = curve[i];
    if (x <= x1) return y0 + (y1 - y0) * (x - x0) / (x1 - x0);
  }
  return curve[curve.length - 1][1];
}
// 0 at `zero`, 1 at `full`, a straight line between (rising when zero < full, falling otherwise).
const linear = (x, zero, full) => clamp((x - zero) / (full - zero));

// The served value read by the answer type: {known, t?, n?, c?}.
export function read(d, v) {
  if (isNum(v)) return { known: true, t: clamp(v) };
  if (isObj(v)) {
    if (d.answer === 'number' && isNum(v.n)) return { known: true, n: v.n };
    if (d.answer === 'enum' && typeof v.c === 'string' && v.c) return { known: true, c: v.c };
  }
  return { known: false };
}
// The note of a known value (polarity applied), under the member's settings; null when it has none (an enum value
// without a note).
export function noteFor(d, x, s) {
  let raw = null;
  if (isNum(x.t)) raw = x.t;
  else if (isNum(x.n)) { const m = memberOf(d, s); raw = curveAt(m.curve, x.n) ?? linear(x.n, m.zero, m.full); }
  else if (x.c != null) { const m = memberOf(d, s); raw = isNum(m.notes[x.c]) ? m.notes[x.c] : null; }
  return raw == null ? null : noteOf(d, raw);
}
// The words of a known value: "oui", "75 %", "23,5 m²", "parquet".
export function textOf(d, x) {
  if (isNum(x.t)) return answerWord(x.t, d.answer !== 'tri');
  if (isNum(x.n)) return withUnit(x.n, d.unit);
  if (x.c != null) return choiceText(x.c);
  return UNKNOWN_TEXT;
}

// subScores(l, s): r[id] = {sub, raw, unknown?, custom: true, label, value, mode?} for each criterion of s._custom
// whose key l.custom carries (absent: no line; null: the neutral note s[id].unknown; else the note above). Criteria of
// mode like and info get their r[id] too (the detail, the chips), never a line: s._lines has only mode weight.
export function subs(l, s, r) {
  if (!l || !l.custom || typeof l.custom !== 'object') return r;
  // a formula without `_custom` (no household, or questions.situation): the keys l.custom carries, as last seen
  const defs = defsOf(s) || Object.keys(l.custom).filter(keepKey)
    .map(id => KNOWN.get(id) || { id, label: id, group: 'Logement', answer: 'tri', polarity: 'good' });
  for (const d of defs) {
    if (!has(l, d.id)) continue;
    const x = read(d, l.custom[d.id]);
    const note = x.known ? noteFor(d, x, s) : null;
    let e;
    if (!x.known) e = { sub: memberOf(d, s).unknown, raw: UNKNOWN_TEXT, unknown: true, custom: true, label: d.label, value: null };
    else if (note == null) e = { sub: memberOf(d, s).unknown, raw: textOf(d, x), unknown: true, custom: true, label: d.label, value: x.c ?? null };
    else e = { sub: note, raw: textOf(d, x), custom: true, label: d.label, value: x.t ?? x.n ?? x.c };
    if (d.mode && d.mode !== 'weight') e.mode = d.mode;
    r[d.id] = e;
  }
  return r;
}

// hardCuts(l, s): the reason when cuts[id].on and the known answer is unfavourable (note 0 for tri and enum, under
// `min` for scale and number). An absent or null value, or an enum value without a note, never cuts; info never cuts.
export function cuts(l, s, cutsOut, flags) { // eslint-disable-line no-unused-vars
  const defs = defsOf(s);
  if (!defs || !l || !l.custom) return;
  for (const d of defs) {
    if (d.mode === 'info') continue;
    const c = s.cuts && s.cuts[d.id];
    if (!c || !c.on || !has(l, d.id)) continue;
    const x = read(d, l.custom[d.id]);
    if (!x.known) continue;
    const note = noteFor(d, x, s);
    if (note == null) continue;
    if (withMin(d.answer)) {
      const min = isNum(c.min) ? c.min : SCALE_MIN;
      if (note >= min) continue;
      cutsOut.push(d.answer === 'scale' || isNum(x.t) ? `${d.label} : ${Math.round(note * 100)} % < ${Math.round(min * 100)} %`
        : `${d.label} : ${textOf(d, x)} (note ${Math.round(note * 100)} % < ${Math.round(min * 100)} %)`);
    } else if (note <= 0) cutsOut.push(`${d.label} : ${textOf(d, x)}`);
  }
}

// score(): the custom criteria not evaluated yet for this listing, [{key, label}].
export function unrated(l, s) {
  const defs = defsOf(s);
  if (!defs || !defs.length) return [];
  return defs.filter(d => !has(l, d.id)).map(d => ({ key: d.id, label: d.label }));
}

// Points of the household criteria of mode "like" (docs/ARCHITECTURE-K.md §12.2.7): [{key, label, points}] for the
// criteria whose value is yes on this listing and that the member gave points (s.likes[x_id], within −30..+30). The
// weights and the lines are untouched; an unknown or absent value gives nothing.
export function likes(l, s) {
  const defs = defsOf(s);
  if (!defs || !l || !l.custom) return [];
  const out = [];
  for (const d of defs) {
    if (d.mode !== 'like' || !has(l, d.id)) continue;
    const x = read(d, l.custom[d.id]);
    if (!x.known || !isNum(x.t) || x.t < 0.5) continue;
    const p = s.likes ? +s.likes[d.id] : 0;
    const points = isNum(p) ? Math.max(-LIKE_MAX, Math.min(LIKE_MAX, p)) : 0;
    if (points) out.push({ key: d.id, label: d.label, points });
  }
  return out;
}

const live = hh => customOf(hh).map(info).filter(c => c.enabled && c.available);

// One listing's state for a criterion: {state: 'yes'|'no'|'known'|'unknown'|'missing', t, n, c, note}. tri and scale:
// yes or no (degree at 0.5 or more); number and enum: known. `note` under the member's settings `s` when given.
export function stateOf(l, def, s) {
  if (!has(l, def.id)) return { state: 'missing', t: null, note: null };
  const x = read(def, l.custom[def.id]);
  if (!x.known) return { state: 'unknown', t: null, note: null };
  const note = noteFor(def, x, s);
  if (isNum(x.t)) return { state: x.t >= 0.5 ? 'yes' : 'no', t: x.t, note };
  return { state: 'known', t: null, n: x.n ?? null, c: x.c ?? null, note, text: textOf(def, x) };
}

// ---- filters (filters.js) ---------------------------------------------------------------------------------------------
const niceStep = span => {
  const raw = Math.abs(span) / 20;
  if (!(raw > 0)) return 1;
  const p = 10 ** Math.floor(Math.log10(raw));
  return [1, 2, 5, 10].map(k => k * p).find(x => x >= raw);
};
// A range value {min, max} (numbers or null, at least one number, min <= max), else null.
function cleanRange(v) {
  if (!isObj(v)) return null;
  const min = isNum(v.min) ? v.min : null, max = isNum(v.max) ? v.max : null;
  if (min == null && max == null) return null;
  return min != null && max != null && min > max ? { min: max, max: min } : { min, max };
}
const inRange = (v, r) => (r.min == null || v >= r.min) && (r.max == null || v <= r.max);
const rangeWord = (r, unit) => {
  const u = n => (unit === '%' ? `${fmtNum(n)} %` : withUnit(n, unit));
  if (r.min != null && r.max != null) return `de ${u(r.min)} à ${u(r.max)}`;
  return r.min != null ? `au moins ${u(r.min)}` : `au plus ${u(r.max)}`;
};
const isAll = v => v == null || v === '' || v === 'all' || (Array.isArray(v) && !v.length);

// Filters (filters.js): three states for tri, a slider for scale (in %) and number (in its unit), multiple choice for
// enum; sort by the criterion's note. Every active criterion, whatever its mode.
export function filterDefs(hh) {
  return live(hh).map(d => {
    const base = {
      key: d.id, label: d.label, group: d.group, answer: d.answer, mode: d.mode,
      sortValue: (l, s) => stateOf(l, d, s).note,
    };
    const st = l => stateOf(l, d).state;
    const unknownish = l => { const x = st(l); return x === 'unknown' || x === 'missing'; };
    const triTest = (l, value) => (value === 'unknown' ? unknownish(l) : st(l) === value);
    if (d.answer === 'tri') {
      return { ...base, kind: 'tri', options: TRI_OPTIONS.map(o => [...o]),
        valueOf: l => { const x = st(l); return x === 'yes' || x === 'no' ? x : null; },
        normalize: v => (TRI_VALUES.includes(v) ? v : null),
        word: v => (TRI_OPTIONS.find(o => o[0] === v) || [v, String(v)])[1],
        test: (l, value) => (isAll(value) ? true : triTest(l, value)) };
    }
    if (d.answer === 'scale' || d.answer === 'number') {
      const scale = d.answer === 'scale', unit = scale ? '%' : d.unit;
      const lo = scale ? 0 : Math.min(d.curve.zero, d.curve.full), hi = scale ? 100 : Math.max(d.curve.zero, d.curve.full);
      const valueOf = l => { const x = stateOf(l, d); return scale ? (isNum(x.t) ? Math.round(x.t * 1000) / 10 : null) : isNum(x.n) ? x.n : null; };
      return { ...base, kind: 'range', unit, min: lo, max: hi, step: scale ? 5 : niceStep(hi - lo),
        options: scale ? TRI_OPTIONS.map(o => [...o]) : [['unknown', UNKNOWN_FILTER_TEXT]],
        valueOf,
        bounds: (ls = []) => {
          const xs = (Array.isArray(ls) ? ls : []).map(l => valueOf(l && l.l ? l.l : l)).filter(isNum);
          return [Math.min(lo, ...xs), Math.max(hi, ...xs)];
        },
        normalize: v => (v === 'unknown' || (scale && TRI_VALUES.includes(v)) ? v : cleanRange(v)),
        word: v => (v === 'unknown' ? UNKNOWN_FILTER_TEXT : TRI_VALUES.includes(v) ? TRI_OPTIONS.find(o => o[0] === v)[1]
          : cleanRange(v) ? rangeWord(cleanRange(v), unit) : String(v)),
        test: (l, value) => {
          if (isAll(value)) return true;
          if (typeof value === 'string') return value === 'unknown' ? unknownish(l) : scale && TRI_VALUES.includes(value) ? triTest(l, value) : true;
          const r = cleanRange(value), v = valueOf(l);
          return !r ? true : isNum(v) && inRange(v, r);
        } };
    }
    // enum
    const choices = Object.keys(d.values || {});
    const pickOf = v => (Array.isArray(v) ? v : [v]).filter(x => typeof x === 'string' && (x === 'unknown' || choices.includes(x)));
    return { ...base, kind: 'multi', options: [...choices.map(c => [c, choiceText(c)]), ['unknown', UNKNOWN_FILTER_TEXT]],
      valueOf: l => { const x = stateOf(l, d); return x.c ?? null; },
      normalize: v => { const p = [...new Set(pickOf(v))]; return p.length ? p : null; },
      word: v => pickOf(v).map(c => (c === 'unknown' ? UNKNOWN_FILTER_TEXT : choiceText(c))).join(' ou '),
      test: (l, value) => {
        if (isAll(value)) return true;
        const p = pickOf(value);
        if (!p.length) return true;
        const x = stateOf(l, d);
        if (x.state === 'unknown' || x.state === 'missing') return p.includes('unknown');
        return x.c != null && p.includes(x.c);
      } };
  });
}

// The evidence of one criterion on a listing of the detail: its own, else its questions' (joined), else ''.
export function evidenceOf(l, id) {
  const det = l && l.custom_detail && l.custom_detail[id];
  if (!det) return '';
  if (typeof det.evidence === 'string' && det.evidence) return det.evidence;
  const ans = Array.isArray(det.answers) ? det.answers : [];
  return ans.map(a => (a && typeof a.evidence === 'string' ? a.evidence.trim() : '')).filter(Boolean).join(' ; ');
}

// Comparison (compare.js): one row per active criterion in its group (every mode); the evidence as the cell's note.
export function compareRows(hh) {
  return live(hh).map(d => ({
    key: d.id, label: d.label, group: d.group, mode: d.mode,
    value: (l, s) => {
      const st = stateOf(l, d, s);
      const evidence = evidenceOf(l, d.id);
      if (st.state === 'missing') return { text: NOT_EVALUATED_TEXT, note: null, evidence: '', unknown: false, missing: true };
      if (st.state === 'unknown') return { text: UNKNOWN_TEXT, note: null, evidence, unknown: true, missing: false };
      const text = st.state === 'known' ? st.text : answerWord(st.t, d.answer !== 'tri');
      return { text, note: st.note, evidence, unknown: st.note == null, missing: false };
    },
  }));
}

// Formula panel (panel.js): every custom criterion that may cut (not info), with its cut; one unavailable is listed
// greyed with the reason.
export function cutDefs(hh) {
  return customOf(hh).map(info).filter(d => d.mode !== 'info').map(d => ({
    key: d.id, label: d.label, group: d.group, answer: d.answer, mode: d.mode,
    scale: withMin(d.answer), min: withMin(d.answer) ? SCALE_MIN : null,
    enabled: d.enabled, available: d.available,
    reason: d.available ? null : (UNAVAILABLE_TEXT[d.reason] || 'Non disponible sur cette installation.'),
    text: cutText(d.id, hh),
  }));
}

const MUST = {
  min: 'écarter les annonces trop mal notées sur ce point',
  enum: 'écarter les annonces dont la valeur a la note 0',
};
// The text of the cut of a custom criterion, for duo.js and the panel; null for an id the household does not have, or
// a criterion of mode info (it never cuts).
export function cutText(id, hh) {
  const c = customOf(hh).find(x => x.id === id);
  if (!c) return null;
  const d = info(c);
  if (d.mode === 'info') return null;
  if (withMin(d.answer)) return `${d.label} : ${MUST.min}`;
  if (d.answer === 'enum') return `${d.label} : ${MUST.enum}`;
  return `${d.label} : écarter les annonces où ${d.polarity === 'bad' ? "c'est le cas" : "ce n'est pas le cas"}`;
}

// The criteria that get questions (questions.js setCustomCriteria): one row and one item each for mode weight, a line
// of the likes track for mode like (q.mode), nothing for mode info.
export function questionDefs(hh) {
  const defs = customOf(hh).map(info);
  remember(defs);
  const cap = t => t.charAt(0).toUpperCase() + t.slice(1);
  return defs.filter(d => d.mode !== 'info').map(d => ({
    id: d.id, label: d.label, phrase: d.phrase, group: d.group, polarity: d.polarity, mode: d.mode, unit: d.unit,
    itemLabel: d.label, vs: d.polarity === 'bad' ? 'le cas' : 'pas le cas', answer: d.answer,
    mustText: withMin(d.answer) ? cap(MUST.min) : d.answer === 'enum' ? cap(MUST.enum)
      : `Écarter les annonces où ${d.polarity === 'bad' ? "c'est le cas" : "ce n'est pas le cas"}`,
  }));
}

// ---- publications of one flat (store.mergeMembers) ---------------------------------------------------------------------
// The `custom` of the primary publication (customs[0]) completed key by key from the others: a key absent takes the
// first other publication's value (even null: evaluated, unknown), a null one the first known value. A criterion of
// [merge].publications = "none" keeps the primary's alone. Without any `custom` object: customs[0] as it is.
export function mergePublications(customs, hh) {
  const arr = Array.isArray(customs) ? customs : [];
  const first = arr[0];
  if (!arr.some(isObj)) return first;
  const none = new Set(customOf(hh).map(info).filter(d => d.merge === 'none').map(d => d.id));
  const out = isObj(first) ? { ...first } : {};
  for (const o of arr.slice(1)) {
    if (!isObj(o)) continue;
    for (const [k, v] of Object.entries(o)) {
      if (none.has(k) || v === undefined) continue;
      if (!Object.prototype.hasOwnProperty.call(out, k) || (out[k] == null && v != null)) out[k] = v;
    }
  }
  return out;
}
// store.mergeMembers: l.custom of the merged listing, from its members (members[0] the primary). Leaves l alone when no
// member carries `custom`.
export function fillCustom(l, members, hh) {
  if (!l || !Array.isArray(members) || !members.some(m => m && isObj(m.custom))) return l;
  l.custom = mergePublications(members.map(m => (m ? m.custom : undefined)), hh);
  return l;
}

// ---- method suggestion (§11.1.7 step 3) ------------------------------------------------------------------------------
const fold = t => String(t || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
const NEG = /\b(pas|jamais|hors|eviter|evite|sans|aucun|aucune|ni)\b/;
const minutesIn = t => { const m = t.match(/\b(\d{1,3}) ?(min|mn|minute|minutes)\b/); return m ? Math.min(120, Math.max(1, +m[1])) : null; };
const POI = [
  [/\b(ecole|ecoles|college|lycee|creche|maternelle)\b/, 'school'],
  [/\bboulangeri/, 'bakery'], [/\bpharmaci/, 'pharmacy'], [/\b(supermarche|hypermarche|grande surface)/, 'supermarket'],
  [/\b(superette|epicerie|commerce de proximite)/, 'superette'], [/\b(magasin bio|biocoop|bio)\b/, 'organic'],
  [/\bmarche\b/, 'market'], [/\b(parc|parcs|jardin public|square|espace vert|espaces verts)\b/, 'park'],
  [/\b(gare|rer|transilien|train)\b/, 'station'], [/\bpiscine/, 'pool'],
  [/\b(cinema|theatre|musee|bibliotheque|mediatheque)/, 'culture'], [/\b(restaurant|restaurants|cafe|cafes|bar|bars)\b/, 'restaurant'],
  [/\b(salle de sport|gymnase|equipement sportif)\b/, 'sport'],
];
const POI_TEXT = { bakery: 'une boulangerie', pharmacy: 'une pharmacie', supermarket: 'un supermarché', superette: 'une supérette',
  organic: 'un magasin bio', market: 'un marché', park: 'un parc ou jardin', station: 'une gare', pool: 'une piscine',
  culture: 'un lieu culturel', restaurant: 'un restaurant, café ou bar', sport: 'un équipement sportif' };
const fieldEq = (path, value) => ({ method: 'field', spec: { path, op: '==', value } });
const atLeast = (path, value) => ({ method: 'field', spec: { path, op: '>=', value } });
export const SCHOOL_TEXT = "La distance à une école n'est pas disponible dans cette version : le modèle lira ce que l'annonce en dit, d'après le texte de l'annonce, pas d'après une carte.";

export function suggestMethod(phrase) {
  const t = fold(phrase);
  const out = (s, text) => ({ answer: 'tri', ...s, text: `Ce critère peut être calculé sans modèle : ${text}.` });
  const model = { method: 'model', spec: {}, answer: 'tri', text: null };
  if (!t) return model;
  const neg = NEG.test(t);
  for (const [re, cat] of POI) {                          // places first: "à 10 min d'une boulangerie"
    if (!re.test(t)) continue;
    if (cat === 'school') return { ...model, text: SCHOOL_TEXT };
    const max = minutesIn(t) || 10;
    return out({ method: 'poi', spec: { category: cat, max_walk_min: max } }, `${POI_TEXT[cat]} à ${max} min à pied au plus (estimation à vol d'oiseau)`);
  }
  if (/\b(rez de chaussee|rdc)\b/.test(t)) {
    return neg ? out(atLeast('floor', 1), "l'étage de l'annonce, 1 ou plus") : out(fieldEq('floor', 0), "l'étage de l'annonce, 0 (rez-de-chaussée)");
  }
  if (/\bdernier etage\b/.test(t)) return out(fieldEq('sheet.top_floor', neg ? 'no' : 'yes'), 'le dernier étage relevé dans la fiche');
  const floorN = t.match(/\b(\d{1,2}) ?(e|er|eme|ieme)? etage/);
  if (floorN) return out(atLeast('floor', +floorN[1]), `l'étage de l'annonce, ${floorN[1]} ou plus`);
  if (/\b(en etage|etage eleve)\b/.test(t)) return out(atLeast('floor', 1), "l'étage de l'annonce, 1 ou plus");
  const lt = t.match(/\b(dpe|ges)\b(?: [a-z]+){0,3}? ([a-g])\b/);
  if (lt) {
    const path = lt[1], L = lt[2].toUpperCase();
    return out({ method: 'field', spec: { path, op: '<=', value: L } }, `la lettre ${path.toUpperCase()} de l'annonce, ${L} ou mieux`);
  }
  if (/\b(dpe|ges)\b/.test(t)) {
    const path = /\bges\b/.test(t) ? 'ges' : 'dpe';
    return out({ method: 'field', answer: 'scale', spec: { path, zero: 'G', full: 'A' } }, `la lettre ${path.toUpperCase()} de l'annonce, de G (0) à A (1)`);
  }
  const yr = t.match(/\b(18|19|20)\d\d\b/);
  if (yr && /\b(construit|construite|construction|annee|immeuble|batiment|apres|avant|depuis|recent|recente)\b/.test(t)) {
    const y = +yr[0], before = /\bavant\b/.test(t);
    return out({ method: 'field', spec: { path: 'year_built', op: before ? '<' : '>=', value: y } }, `l'année de construction, ${before ? 'avant' : 'à partir de'} ${y}`);
  }
  if (/\bcuisine (fermee|separee|independante)\b/.test(t)) return out(fieldEq('sheet.kitchen_layout', 'closed'), 'la cuisine fermée relevée dans la fiche');
  if (/\bcuisine (ouverte|americaine)\b/.test(t)) return out({ method: 'field', spec: { path: 'sheet.kitchen_layout', op: 'in', value: ['open', 'semi_open'] } }, 'la cuisine ouverte relevée dans la fiche');
  if (/\bcuisine (equipee|amenagee)\b/.test(t)) return out(fieldEq('sheet.kitchen_equipped', 'yes'), 'la cuisine équipée relevée dans la fiche');
  const flags = [[/\bascenseur\b/, 'elevator', "l'ascenseur indiqué par l'annonce"], [/\bcave\b/, 'cellar', "la cave indiquée par l'annonce"],
    [/\bbalcon/, 'balcony', "le balcon indiqué par l'annonce"], [/\bterrasse/, 'terrace', "la terrasse indiquée par l'annonce"],
    [/\b(climatisation|climatise|climatisee|clim)\b/, 'air_conditioning', "la climatisation indiquée par l'annonce"]];
  for (const [re, path, text] of flags) if (re.test(t)) return out(fieldEq(path, !neg), text);
  if (/\b(parking|garage|place de stationnement|box)\b/.test(t)) return out(fieldEq('parking', neg ? 'no' : 'yes'), "le parking indiqué par l'annonce");
  if (/\btraversant\b/.test(t)) return out(fieldEq('sheet.through', neg ? 'no' : 'yes'), 'le logement traversant relevé dans la fiche');
  if (/\b(wc|toilettes?) separe/.test(t)) return out(fieldEq('home.wc_separate', !neg), 'les WC séparés relevés dans la fiche');
  return model;
}
