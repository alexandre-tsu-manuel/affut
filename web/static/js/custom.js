// Custom criteria in the page (docs/ARCHITECTURE-H.md §11.1.4, §11.1.5): pure, no DOM, no network.
// Without any custom criterion every function leaves the formula and the notes as they are (scoring snapshot).
//
// Shapes for the page modules that wire them (lot B). `hh`: GET api/household (its `criteria` registry); `l`: a
// listing of the list, whose `custom` is {id: degree 0..1 | null} (key absent = not evaluated yet), and of the
// detail, whose `custom_detail` is {id: {value, score, confidence, evidence, method, version, at}}.
//
//   filterDefs(hh)  -> [{key, label, group, options: [[value, text]], test(l, value) -> bool, sortValue(l) -> number|null}]
//                      values 'yes' | 'no' | 'unknown' ('unknown' = unknown or not evaluated); sortValue is the
//                      criterion's note (polarity applied), null when unknown or not evaluated (sort it last).
//   compareRows(hh) -> [{key, label, group, value(l) -> {text, note, evidence, unknown, missing}}]
//                      evidence: from l.custom_detail when the listing carries it, else ''.
//   cutDefs(hh)     -> [{key, label, group, scale, min, enabled, available, reason, text}] for the formula panel:
//                      every custom criterion; one unavailable is listed greyed with `reason`.
//   cutText(id, hh) -> "Label : écarter les annonces où …" | null (duo.js: describes a cut x_*).
//   questionDefs(hh)-> [{id, label, phrase, group, polarity, itemLabel, vs}] (questions.setCustomCriteria).
//   suggestMethod(phrase) -> {method, spec, answer, text}: a method without model when the phrase matches a known
//                      pattern (text = "Ce critère peut être calculé sans modèle : …"), else {method: 'model', spec: {}}.
// scoring.js calls applyDefaults, applyEffective, keepKey, subs, cuts and unrated itself; customview.js draws chips
// and detail lines from the r[id] that subs() adds (custom: true).

// The custom criteria of the household's registry (GET api/household `criteria`, kind 'custom'), in their order.
export function customOf(hh) {
  return hh && Array.isArray(hh.criteria) ? hh.criteria.filter(c => c && c.kind === 'custom') : [];
}

const isNum = v => typeof v === 'number' && Number.isFinite(v);
const clamp = x => Math.min(1, Math.max(0, x));
const SCALE_MIN = 0.25;
const UNKNOWN_NOTE = 0.5;
export const UNKNOWN_TEXT = "l'annonce ne le dit pas";
export const NOT_EVALUATED_TEXT = 'non évalué';
export const UNAVAILABLE_TEXT = {
  enrich_disabled: "Non évalué : l'enrichissement par modèle est désactivé sur cette installation ([enrich] enabled). Ce critère ne compte pas dans les notes.",
};

// One registry entry, flat: the fields of `custom` (phrase, answer, polarity, method, cut…) read at either level.
export function info(c) {
  const x = (c && c.custom && typeof c.custom === 'object') ? c.custom : {};
  const pick = k => (x[k] !== undefined ? x[k] : c[k]);
  return {
    id: c.id, label: String(c.label || c.id), group: c.group || 'Logement',
    phrase: String(pick('phrase') || ''), answer: pick('answer') === 'scale' ? 'scale' : 'tri',
    polarity: pick('polarity') === 'bad' ? 'bad' : 'good', method: pick('method') || 'model', cut: pick('cut') === true,
    enabled: c.enabled !== false, available: c.available !== false,
    reason: x.unavailable_reason || c.unavailable_reason || null, coverage: x.coverage || null,
    weight: isNum(c.weight) ? c.weight : isNum(c.default_weight) ? c.default_weight : 4,
  };
}

// The criteria last seen by applyDefaults / applyEffective: subs() falls back on them for a formula without `_custom`
// (questions.situation computes notes with a plain formula). Never read by cuts() nor unrated().
const KNOWN = new Map();
const remember = defs => { for (const d of defs) KNOWN.set(d.id, { id: d.id, label: d.label, group: d.group, answer: d.answer, polarity: d.polarity }); };

// defaultsFor(hh): the weight (when the registry loop has not set it), cut and settings entry of each custom criterion.
export function applyDefaults(d, hh) {
  const defs = customOf(hh).map(info);
  if (!defs.length || !d || typeof d !== 'object') return d;
  remember(defs);
  d.weights = d.weights || {};
  d.cuts = d.cuts || {};
  for (const c of defs) {
    if (!isNum(d.weights[c.id])) d.weights[c.id] = c.weight;
    d.cuts[c.id] = c.answer === 'scale' ? { on: c.cut, min: SCALE_MIN } : { on: c.cut };
    d[c.id] = { unknown: UNKNOWN_NOTE };
  }
  return d;
}

// mergeSettings: the keys of a custom criterion the base does not know (archived) are kept as they are, like `d_`.
export const keepKey = k => k.startsWith('x_');

// effective(saved, hh): s._custom = the active, available custom criteria [{id, label, group, answer, polarity}], and
// one line each in s._lines. `off` (built by effective) holds those not enabled or unavailable: no line, no cut.
// Without any custom criterion s._custom stays unset.
export function applyEffective(s, hh, off) {
  const all = customOf(hh).map(info);
  if (!all.length || !s || typeof s !== 'object') return s;
  remember(all);
  const out = Array.isArray(off) ? off : [];
  const on = all.filter(c => c.enabled && c.available && !out.includes(c.id));
  s._custom = on.map(c => ({ id: c.id, label: c.label, group: c.group, answer: c.answer, polarity: c.polarity }));
  if (Array.isArray(s._lines)) for (const c of on) if (!s._lines.some(x => x[0] === c.id)) s._lines.push([c.id, c.label]);
  return s;
}

const defsOf = s => (s && Array.isArray(s._custom) ? s._custom : null);
const has = (l, id) => !!(l && l.custom && typeof l.custom === 'object' && Object.prototype.hasOwnProperty.call(l.custom, id));
const answerWord = (t, scale) => (scale ? `${Math.round(t * 100)} %` : t >= 0.5 ? 'oui' : 'non');
// The criterion's note for a degree of truth t: t when it is a plus, 1 - t when it is a minus.
export const noteOf = (def, t) => (def.polarity === 'bad' ? 1 - clamp(t) : clamp(t));

// subScores(l, s): r[id] = {sub, raw, unknown?, custom: true, label, value} for each criterion of s._custom whose key
// l.custom carries (absent: no line; null: the neutral note s[id].unknown; t: t or 1 - t).
export function subs(l, s, r) {
  if (!l || !l.custom || typeof l.custom !== 'object') return r;
  // a formula without `_custom` (no household, or questions.situation): the keys l.custom carries, as last seen
  const defs = defsOf(s) || Object.keys(l.custom).filter(keepKey)
    .map(id => KNOWN.get(id) || { id, label: id, group: 'Logement', answer: 'tri', polarity: 'good' });
  for (const d of defs) {
    if (!has(l, d.id)) continue;
    const v = l.custom[d.id];
    if (!isNum(v)) {
      const u = s && s[d.id] && isNum(s[d.id].unknown) ? s[d.id].unknown : UNKNOWN_NOTE;
      r[d.id] = { sub: clamp(u), raw: UNKNOWN_TEXT, unknown: true, custom: true, label: d.label, value: null };
    } else {
      r[d.id] = { sub: noteOf(d, v), raw: answerWord(clamp(v), d.answer === 'scale'), custom: true, label: d.label, value: clamp(v) };
    }
  }
  return r;
}

// hardCuts(l, s): the reason when cuts[id].on and the known answer is unfavourable (note 0 for tri, under `min` for
// scale). An absent or null value never cuts.
export function cuts(l, s, cutsOut, flags) {
  const defs = defsOf(s);
  if (!defs || !l || !l.custom) return;
  for (const d of defs) {
    const c = s.cuts && s.cuts[d.id];
    if (!c || !c.on || !has(l, d.id) || !isNum(l.custom[d.id])) continue;
    const t = clamp(l.custom[d.id]), note = noteOf(d, t);
    if (d.answer === 'scale') {
      const min = isNum(c.min) ? c.min : SCALE_MIN;
      if (note < min) cutsOut.push(`${d.label} : ${Math.round(note * 100)} % < ${Math.round(min * 100)} %`);
    } else if (note <= 0) cutsOut.push(`${d.label} : ${answerWord(t, false)}`);
  }
}

// score(): the custom criteria not evaluated yet for this listing, [{key, label}].
export function unrated(l, s) {
  const defs = defsOf(s);
  if (!defs || !defs.length) return [];
  return defs.filter(d => !has(l, d.id)).map(d => ({ key: d.id, label: d.label }));
}

const live = hh => customOf(hh).map(info).filter(c => c.enabled && c.available);

// One listing's state for a criterion: {state: 'yes'|'no'|'unknown'|'missing', t, note}.
export function stateOf(l, def) {
  if (!has(l, def.id)) return { state: 'missing', t: null, note: null };
  const v = l.custom[def.id];
  if (!isNum(v)) return { state: 'unknown', t: null, note: null };
  const t = clamp(v);
  return { state: t >= 0.5 ? 'yes' : 'no', t, note: noteOf(def, t) };
}

// Filters (filters.js): a three-state filter per active criterion; sort by the criterion's note.
export function filterDefs(hh) {
  return live(hh).map(d => ({
    key: d.id, label: d.label, group: d.group,
    options: [['yes', 'oui'], ['no', 'non'], ['unknown', 'inconnu ou non évalué']],
    test: (l, value) => {
      if (value == null || value === '' || value === 'all') return true;
      const st = stateOf(l, d).state;
      return value === 'unknown' ? st === 'unknown' || st === 'missing' : st === value;
    },
    sortValue: l => stateOf(l, d).note,
  }));
}

// Comparison (compare.js): one row per active criterion in its group; the evidence as the cell's note.
export function compareRows(hh) {
  return live(hh).map(d => ({
    key: d.id, label: d.label, group: d.group,
    value: l => {
      const st = stateOf(l, d);
      const det = l && l.custom_detail && l.custom_detail[d.id];
      const evidence = det && typeof det.evidence === 'string' ? det.evidence : '';
      if (st.state === 'missing') return { text: NOT_EVALUATED_TEXT, note: null, evidence: '', unknown: false, missing: true };
      if (st.state === 'unknown') return { text: UNKNOWN_TEXT, note: null, evidence, unknown: true, missing: false };
      return { text: answerWord(st.t, d.answer === 'scale'), note: st.note, evidence, unknown: false, missing: false };
    },
  }));
}

// Formula panel (panel.js): every custom criterion with its cut; one unavailable is listed greyed with the reason.
export function cutDefs(hh) {
  return customOf(hh).map(info).map(d => ({
    key: d.id, label: d.label, group: d.group, scale: d.answer === 'scale', min: d.answer === 'scale' ? SCALE_MIN : null,
    enabled: d.enabled, available: d.available,
    reason: d.available ? null : (UNAVAILABLE_TEXT[d.reason] || 'Non disponible sur cette installation.'),
    text: cutText(d.id, hh),
  }));
}

// The text of the cut of a custom criterion, for duo.js and the panel; null for an id the household does not have.
export function cutText(id, hh) {
  const c = customOf(hh).find(x => x.id === id);
  if (!c) return null;
  const d = info(c);
  if (d.answer === 'scale') return `${d.label} : écarter les annonces trop mal notées sur ce point`;
  return `${d.label} : écarter les annonces où ${d.polarity === 'bad' ? "c'est le cas" : "ce n'est pas le cas"}`;
}

// Points of the household criteria of mode "like" (docs/ARCHITECTURE-K.md §12.2.7): [{key, label, points}] for the
// criteria whose value is yes on this listing and that the member gave points (s.likes[x_id]). Lot K hook; KP fills it.
export function likes(l, s) { // eslint-disable-line no-unused-vars
  return [];
}

// The criteria that get weight questions (questions.js setCustomCriteria builds one row and one item each).
export function questionDefs(hh) {
  const defs = customOf(hh).map(info);
  remember(defs);
  return defs.map(d => ({
    id: d.id, label: d.label, phrase: d.phrase, group: d.group, polarity: d.polarity,
    itemLabel: d.label, vs: d.polarity === 'bad' ? 'le cas' : 'pas le cas', answer: d.answer,
    mustText: d.answer === 'scale' ? 'Écarter les annonces trop mal notées sur ce point'
      : `Écarter les annonces où ${d.polarity === 'bad' ? "c'est le cas" : "ce n'est pas le cas"}`,
  }));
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
