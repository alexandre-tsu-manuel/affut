// "Marché" tab: how many listings are online, how many arrive, how long they stay.
import { t } from './i18n.js';
import { h, fmt0, fmt1, parseDate, isNum, sourceName, dateFmt, dayFmt } from './util.js';
import { S, api, filtered, profileName, whenWhole } from './store.js';
import { incomplete, incompleteFlat, approxPosition } from './filters.js';
import { kaplanMeier, survivalAt, readAt, medianOf, removalMoment, clocked, atRisk, axisBound, plausiblePublished, MIN_EVENTS_TOTAL, MIN_EVENTS_GROUP, MIN_RISK, PUBLISHED_MAX_DAYS, AXIS_CAP_DAYS } from './survival.js';
import { chart, tableView } from './charts.js';
import { GRANS, buckets, granularities, defaultGran, latest, stampLabel, tickLabel, spansDays, SCORE_BANDS, scoreBand, categoryStats, defaultSlots, fixedSlots, toggleSlot, repairSlots, scoreDistribution, ageTicks, ageLabel, spanLabel } from './series.js';
import { glossElement } from './gloss.js';
import { menuSelect } from './menu.js';
import { kind as householdKind } from './household.js';

const COLORS = Array.from({ length: 8 }, (_, i) => `var(--series-${i + 1})`);       // categorical, fixed order, validated in both themes
const BANDS = Array.from({ length: 10 }, (_, i) => `var(--band-${i})`);             // ordered ramp, low score -> high score
const C_ONLINE = COLORS[0], C_NEW = COLORS[2], C_REMOVED = COLORS[1], C_OTHERS = 'var(--muted)';
const DAY = 864e5;
const ls = { get: k => { try { return JSON.parse(localStorage.getItem(k)); } catch { return null; } }, set: (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* ignore */ } } };

// One observation per FLAT, the unit of every figure of this page: the publications of a duplicate group count once
// (the twin lots of a programme, kind 'lots', are flats of their own), and the flat is removed only when EVERY
// publication is; one publication gone while another is online, missing or not checked again is no removal.
//   still online: watched up to its LAST CONFIRMED SIGHTING (of any publication), censored there, never "until now";
//   removed: it left between that last sighting and the moment the last removal was found; the removal is placed in
//            the middle of that interval (static/js/survival.js, removalMoment); `gap` is the width of the interval.
// Each carries two clocks, in days (static/js/survival.js, clocked):
//   seen            how long WE have watched it, from our first sighting ("durée observée par Affût");
//   age, ageEntry   the age of the listing, from the publication date its site gives, at the end and at our first
//                   sighting ("âge de l'annonce"): only for a flat of the initial stock (already online when its
//                   source was first collected: `entry` from the server, dash/market.py) that has a believable date.
// A date more than `maxDays` before our first sighting is not believed (`published_implausible` from the server, the
// same rule here for an older server): the flat is initial stock without a date (`undated`, and `implausible`).
// bySite: one observation per flat AND per site instead (the publications the flat has on that site; it leaves the
// site when they are all removed, whatever the other sites show): the lifetime of a publication on that site.
// The same rules as flats(), site_flats() and observations() in dash/market.py.
function units(bySite) {
  const out = [];
  for (const g of S.groups) {
    const parts = new Map();
    for (const m of g.members) {
      const k = `${g.kind === 'lots' && m.dup && m.dup.flat != null ? m.dup.flat : ''}|${bySite ? m.source : ''}`;
      if (!parts.has(k)) parts.set(k, []);
      parts.get(k).push(m);
    }
    for (const members of parts.values()) out.push({ g, members, l: g.kind === 'lots' ? members[0] : g.l, site: bySite ? members[0].source : null });
  }
  return out;
}
function observations(maxDays = PUBLISHED_MAX_DAYS, bySite = false) {
  const out = [];
  for (const u of units(bySite)) {
    const ms = u.members, firsts = ms.map(m => parseDate(m.first_seen)).filter(Boolean);
    if (!firsts.length) continue;
    const a = new Date(Math.min(...firsts));
    const gone = ms.map(m => parseDate(m.removed_at)).filter(Boolean);
    const removed = ms.every(m => m.status === 'removed') && gone.length > 0;
    const seen = ms.map(m => parseDate(m.last_seen)).filter(Boolean), last = seen.length ? new Date(Math.max(...seen)) : null;
    const span = removed ? removalMoment(a, last, Math.max(...gone)) : null;
    const b = removed ? span.mid : (last || S.now);
    const byFirst = ms.slice().sort((x, y) => ((x.first_seen || '') < (y.first_seen || '') ? -1 : 1));
    const lead = ms.find(m => m.entry_basis === 'published_before') || byFirst[0];
    const initial = lead.entry === 'initial';                                   // an older server says nothing: counted as before
    const dates = ms.map(m => ({ m, d: parseDate(m.published_at && String(m.published_at).replace(' ', 'T')) })).filter(x => x.d && x.d.getFullYear() >= 2005 && x.d < a);
    const believed = x => x.m.entry_basis !== 'published_implausible' && plausiblePublished(x.d, parseDate(x.m.first_seen) || a, maxDays);
    const pubs = dates.filter(believed).map(x => x.d);
    const pub = initial && pubs.length ? new Date(Math.min(...pubs)) : null;
    out.push({ seen: Math.max(0, (b - a) / DAY), age: pub ? Math.max(0, (b - pub) / DAY) : null, ageEntry: pub ? (a - pub) / DAY : null, removed, l: u.l, g: u.g, site: u.site, firstSeen: a, lastSeen: last,
      gap: removed ? (span.hi - span.lo) / DAY : 0, initial, dated: !!pub, undated: initial && !pub, implausible: initial && !pub && dates.some(x => !believed(x)) });
  }
  return out;
}
// Breakdowns. Every category is listed in the table; none is dropped silently.
//   names: fixed, ordered categories (all of them can be drawn);  open: as many categories as the data has: the
//   reader picks which ones get a curve (8 at most), the rest is drawn together as `others`.
// Built on each call (not at import) so that the labels follow the language.
const priceBands = () => ['low', 'mid1', 'mid2', 'high', 'unknown'].map(k => t(`market.price.${k}`));
const dims = () => {
  const PRICE = priceBands();
  return {
    all: { label: t('market.dim.all.label'), names: [t('market.dim.all.label')], of: () => t('market.dim.all.label') },
    score: { label: t('market.dim.score.label'), names: SCORE_BANDS, ramp: true, of: o => scoreBand(o.g ? o.g.result.score : null) },
    price: { label: t('market.dim.price.label'), names: PRICE, of: o => { const r = o.l.rent; return !isNum(r) ? PRICE[4] : r < 1200 ? PRICE[0] : r < 1500 ? PRICE[1] : r < 1800 ? PRICE[2] : PRICE[3]; } },
    city: { label: t('market.dim.city.label'), open: true, others: t('market.dim.city.others'), of: o => o.l.city || t('market.dim.city.unknown'), all: t('market.dim.city.all'), search: t('market.dim.city.search') },
    source: { label: t('market.dim.source.label'), open: true, bySite: true, others: t('market.dim.source.others'), of: o => sourceName(o.site || o.l.source), all: t('market.dim.source.all') },
  };
};
// Buy: the rent bands mean nothing for sales (every sale falls in the unknown band): that breakdown is not offered.
const dimsShown = D => Object.entries(D).filter(([k]) => k !== 'price' || householdKind() !== 'buy');
const MAX_CURVES = 8, DEFAULT_CURVES = 6, ROWS = 12;
// A count with its noun, in the plural form of the language: t('market.c.flat', { n })
const cnt = (key, n) => t(`market.c.${key}`, { n });

// The longest time one of these observations was watched (not the age of the oldest listing).
const watched = obs => Math.max(0, ...obs.map(o => o.days - (o.entry || 0)));
function tile(label, value, hint, cls) { return h('div', { class: 'tile' }, h('div', { class: 'lbl', text: label }), h('div', { class: cls ? `val ${cls}` : 'val', text: value }), h('div', { class: 'hint', text: hint || '' })); }
function insufficient(title, text) { return h('div', { class: 'insufficient' }, h('strong', { text: title }), text); }
const key = color => { const k = h('i', { class: 'linekey' }); k.style.borderTopColor = color; return k; };
// Since when we watch: the first sighting of all (the server's, else the page's own).
function watchWindow(m, raw) {
  const firsts = raw.map(o => +o.firstSeen).filter(Number.isFinite);
  const start = parseDate(m && m.survival && m.survival.window_start) || (firsts.length ? new Date(Math.min(...firsts)) : null);
  return { start, days: start ? Math.max(0, (S.now - start) / DAY) : 0 };
}
const clocks = () => [['observed', t('market.clock.observed')], ['age', t('market.clock.age')]];

// ---- how long a listing stays online, by group
function survivalCard(raw, m, rawSites) {
  const body = h('div');
  const win = watchWindow(m, raw);
  const DIMS = dims(), NA = t('market.notMeasurable');
  let clock = 'observed', withStock = false, wholeAxis = false, obsFlats = clocked(raw, clock, withStock), obsSites = clocked(rawSites, clock, withStock);
  const sel = menuSelect({ id: 'market-dim', label: t('market.split'), name: t('market.split'), groups: [{ label: null, options: dimsShown(DIMS).map(([k, d]) => ({ value: k, label: d.label })) }], value: 'all',
    onChange: () => { showAll = false; query = ''; draw(); } });
  const stored = ls.get('appart.marketShown') || {};
  let showAll = false, query = '';
  const nNew = raw.filter(o => !o.initial).length, nDated = raw.filter(o => o.dated).length, nUndated = raw.filter(o => o.undated).length, nImpl = raw.filter(o => o.implausible).length, nStock = nDated + nUndated;
  const entries = raw.filter(o => o.dated).map(o => o.ageEntry).sort((x, y) => x - y);
  const draw = () => {
    const id = sel.value, dim = DIMS[id];
    // by site, the unit is the presence of a flat on that site (its publications there), not the flat
    const obs = dim.bySite ? obsSites : obsFlats;
    const stats = categoryStats(obs, dim.of, dim.names || null);
    // which categories get a curve: a stored choice, else every fixed category / the 6 best-documented open ones
    let slots = dim.open ? repairSlots(stored[id], stats, MAX_CURVES) || defaultSlots(stats, { min: MIN_EVENTS_GROUP, max: DEFAULT_CURVES, size: MAX_CURVES })
      : fixedSlots(stats, Array.isArray(stored[id]) ? stored[id] : stats.map(s => s.name));
    const shown = new Set(slots.filter(Boolean)), full = dim.open && shown.size >= MAX_CURVES;
    const toggle = name => {
      slots = dim.open ? toggleSlot(slots, name) : fixedSlots(stats, stats.map(s => s.name).filter(n => (n === name ? !shown.has(n) : shown.has(n))));
      stored[id] = dim.open ? slots : slots.filter(Boolean); ls.set('appart.marketShown', stored); draw();
    };
    const by = new Map(stats.map(s => [s.name, { ...s, obs: [] }]));
    const rest = [];
    for (const o of obs) { const n = dim.of(o); if (n == null || !by.has(n)) continue; by.get(n).obs.push(o); if (!shown.has(n)) rest.push(o); }
    for (const g of by.values()) g.km = kaplanMeier(g.obs);
    const groups = slots.map((name, i) => (name ? { ...by.get(name), color: (dim.ramp ? BANDS : COLORS)[i] } : null)).filter(Boolean);
    if (dim.open && rest.length) groups.push({ name: dim.others, color: C_OTHERS, dash: true, obs: rest, km: kaplanMeier(rest), n: rest.length, others: true });
    const events = obs.filter(o => o.removed).length;
    // the time axis covers only the ages the data says something about (at least MIN_RISK flats watched at that age),
    // 90 days at most; "show all" goes to the oldest age reached
    const bound = axisBound(obs), xMax = wholeAxis ? Math.max(bound.full, bound.days) : bound.days;
    const kids = [];
    // a curve is drawn, and read, only up to the age where at least MIN_RISK flats OF ITS GROUP are still watched
    const drawable = groups.filter(g => g.km.events >= MIN_EVENTS_GROUP && g.km.supported > 0);
    // legend = the switches: one chip per fixed category, or per category drawn (the table adds the others)
    if (id !== 'all') {
      const chips = (dim.open ? groups : stats.map((s0, i) => ({ ...s0, color: (dim.ramp ? BANDS : COLORS)[i] }))).map(g => (g.others
        ? h('span', { class: 'key' }, key(g.color), g.name)
        : h('button', { type: 'button', class: 'mk-chip', 'aria-pressed': shown.has(g.name) ? 'true' : 'false', 'data-name': g.name, title: shown.has(g.name) ? t('market.chip.off') : t('market.chip.on'), onclick: () => toggle(g.name) }, key(g.color), g.name)));
      const k = shown.size, N = stats.length;
      const shownTxt = t(`market.dim.${id}.shown`, { n: k });
      kids.push(h('div', { class: 'legend-row mk-legend', id: 'market-legend' }, chips),
        h('p', { class: 'csub', id: 'market-caption', text: dim.open
          ? (!k ? t(`market.dim.${id}.noCurve`, { min: MIN_EVENTS_GROUP, others: dim.others }) : k >= N ? t(`market.dim.${id}.allShown`, { n: N }) : t(`market.dim.${id}.some`, { shown: shownTxt, total: N, others: dim.others, max: MAX_CURVES }))
          : t('market.capFixed', { shown: shownTxt, total: N }) }));
    }
    const who = dim.bySite ? t('market.who.site', { what: cnt('pubCounted', obs.length) }) : clock === 'observed' && !withStock ? t('market.who.arrived', { what: cnt('flatArrived', obs.length) }) : t('market.who.counted', { what: cnt('flatCounted', obs.length) });
    if (dim.bySite) kids.push(h('p', { class: 'csub', id: 'market-unit', text: t('market.unitSite') }));
    if (events < MIN_EVENTS_TOTAL) {
      kids.push(insufficient(t('market.few.title', { what: cnt('removalSeen', events), who }),
        t('market.few.text', { min: MIN_EVENTS_TOTAL, still: cnt('flatStill', obs.length - events), span: spanLabel(bound.window) })));
    } else if (!drawable.length || !(xMax > 0)) {
      kids.push(insufficient(t('market.fewGroup.title'), t('market.fewGroup.text', { minEvents: MIN_EVENTS_GROUP, minRisk: MIN_RISK })));
    } else {
      const series = drawable.map(g => ({ name: g.name, color: g.color, dash: g.dash, points: g.km.steps.filter(st => st.t <= g.km.supported).map(st => ({ x: st.t, y: st.s })), at: x => survivalAt(g.km, x), end: Math.min(g.km.maxT, g.km.supported) }));
      const c = h('div', { id: 'market-survival', 'data-xmax': String(Math.round(xMax * 1000) / 1000), 'data-clock': clock });
      kids.push(c);
      const ticks = ageTicks(xMax, 6), unit = clock === 'age' ? t('market.unit.age') : t('market.unit.long');
      const after = x => (Number.isInteger(x) ? t('market.after.days', { n: x }) : Math.floor(x) ? t('market.after.dh', { d: String(Math.floor(x)), h: fmt1(Math.round((x % 1) * 24 * 10) / 10) }) : t('market.after.h', { h: fmt1(Math.round((x % 1) * 24 * 10) / 10) }));
      const xTip = x => t('market.xTip', { after: after(x), flats: cnt('flatWatched', atRisk(obs, x || 1e-9)), unit });
      requestAnimationFrame(() => chart(c, { type: 'steps', series, xMax, ticks, shadeFrom: wholeAxis ? bound.days : null, yMax: 1, height: 240, xFmt: ageLabel, xTip, yFmt: y => t('market.pct', { v: Math.round(y * 100) }),
        yTip: y => t('market.yTip', { v: fmt1(y * 100) }), label: clock === 'age' ? t('market.chartLabel.age') : t('market.chartLabel.observed') }));
      // under the axis: how many flats are watched at each graduation (the curve says nothing where they are few)
      kids.push(h('div', { class: 'mk-risk', id: 'market-atrisk' }, h('span', { class: 'mk-risk-lbl', text: clock === 'age' ? t('market.risk.age') : t('market.risk.long') }),
        ticks.map(tk => h('span', { class: 'mk-risk-at', 'data-age': String(tk) }, h('i', { text: ageLabel(tk) }), h('b', { text: fmt0(atRisk(obs, tk || 1e-9)) })))));
      // by group: how many of ITS flats are watched at each graduation; a curve stops where they are fewer than MIN_RISK
      if (id !== 'all') {
        const cellOf = (g, tk) => { const n = atRisk(g.obs, tk || 1e-9), thin = tk > g.km.supported; return h('td', { class: thin ? 'num thin' : 'num', 'data-age': String(tk), title: thin ? t('market.thin', { min: MIN_RISK, unit }) : null, text: fmt0(n) }); };
        kids.push(h('div', { class: 'tbl-wrap mk-risk-groups', id: 'market-atrisk-groups' }, h('table', {},
          h('thead', {}, h('tr', {}, h('th', { text: clock === 'age' ? t('market.riskGroups.age') : t('market.riskGroups.long') }), ticks.map(tk => h('th', { class: 'num', text: ageLabel(tk) })), h('th', { class: 'num', text: t('market.readableUpTo') }))),
          h('tbody', {}, drawable.map(g => h('tr', { 'data-name': g.name }, h('td', {}, h('span', { class: 'key' }, key(g.color), g.name)), ticks.map(tk => cellOf(g, tk)), h('td', { class: 'num', text: ageLabel(g.km.supported) })))))));
      }
      const why = bound.supported > 0 ? t('market.why.beyond', { min: MIN_RISK, unit }) : t('market.why.longest');
      const capped = !wholeAxis && bound.supported > AXIS_CAP_DAYS;
      const more = bound.full > bound.days * 1.02 ? h('button', { type: 'button', class: 'btn small', id: 'market-axis-all', 'aria-pressed': wholeAxis ? 'true' : 'false', text: wholeAxis ? t('market.axis.back') : t('market.axis.all', { age: ageLabel(bound.full) }), onclick: () => { wholeAxis = !wholeAxis; draw(); } }) : null;
      const axisText = wholeAxis && more ? t('market.axis.full', { x: ageLabel(xMax), days: ageLabel(bound.days), tail: bound.supported > 0 && bound.supported <= AXIS_CAP_DAYS ? t('market.axis.tailWhy', { why }) : t('market.axis.tailPlain') })
        : capped ? t('market.axis.capped', { x: ageLabel(xMax) }) : t('market.axis.stopped', { x: ageLabel(xMax), why });
      kids.push(h('p', { class: 'csub mk-axis', id: 'market-axis' }, h('span', { text: axisText }), more));
    }
    // what is ticked and not drawn, and why (said whether a chart is drawn or not)
    if (events >= MIN_EVENTS_TOTAL) {
      const skipped = groups.filter(g => g.km.events < MIN_EVENTS_GROUP && g.obs.length), thin = groups.filter(g => g.km.events >= MIN_EVENTS_GROUP && !(g.km.supported > 0));
      if (skipped.length || thin.length) kids.push(h('p', { class: 'csub', id: 'market-skipped', text: [skipped.length ? t('market.skipped.events', { min: MIN_EVENTS_GROUP, names: skipped.map(g => g.name).join(', ') }) : null,
        thin.length ? t('market.skipped.risk', { min: MIN_RISK, names: thin.map(g => g.name).join(', ') }) : null].filter(Boolean).join(' ') }));
    }
    // the table: every category, the drawn ones ticked. A value is given only where the curve OF THE GROUP can be read
    // (at least MIN_RISK of its flats watched that long), with its 95 % interval; "not measurable" elsewhere.
    const horizons = bound.supported >= 14 ? [7, 14, 30] : [2, 4, 7];
    const pc = v => Math.round(v * 100);
    const at = (g, d) => { const v = g.km.events >= MIN_EVENTS_GROUP ? readAt(g.km, d) : null; return v ? t('market.interval', { s: pc(v.s), lo: pc(v.lo), hi: pc(v.hi) }) : NA; };
    const med = g => (g.km.events < MIN_EVENTS_GROUP || !(g.km.supported > 0) ? NA : medianOf(g.km) == null ? t('market.moreThan', { age: ageLabel(g.km.supported) }) : t('market.days', { v: fmt1(medianOf(g.km)) }));
    const q = query.trim().toLowerCase(), all = [...by.values()].filter(g => !q || g.name.toLowerCase().includes(q));
    const rows = showAll || q ? all : all.slice(0, ROWS);
    const cell = (txt, isNum_) => h('td', { class: isNum_ ? (txt === NA ? 'num na' : 'num') : '', text: txt });
    const tbody = h('tbody', {}, rows.map(g => {
      const cb = id === 'all' ? null : h('input', { type: 'checkbox', checked: shown.has(g.name), disabled: full && !shown.has(g.name), 'aria-label': t('market.plot', { name: g.name }), title: full && !shown.has(g.name) ? t('market.maxCurves', { max: MAX_CURVES }) : null });
      if (cb) cb.addEventListener('change', () => toggle(g.name));
      return h('tr', { 'data-name': g.name, class: shown.has(g.name) ? 'on' : '' }, h('td', {}, h('label', { class: 'mk-row' }, cb, h('span', { text: g.name }))), cell(fmt0(g.obs.length), 1), cell(fmt0(g.obs.length - g.km.events), 1), cell(fmt0(g.km.events), 1),
        cell(med(g), 1), horizons.map(d => cell(at(g, d), 1)));
    }), rows.length ? null : h('tr', {}, h('td', { colspan: 8, class: 'dim', text: t('market.noRow') })));
    const search = dim.search && stats.length > ROWS ? h('input', { type: 'search', id: 'market-search', placeholder: dim.search, 'aria-label': dim.search, value: query }) : null;
    if (search) search.addEventListener('input', () => { query = search.value; draw(); const s2 = document.getElementById('market-search'); if (s2) { s2.focus(); s2.setSelectionRange(query.length, query.length); } });
    const more = !q && all.length > ROWS ? h('button', { type: 'button', class: 'btn small', id: 'market-more', text: showAll ? t('market.reduce', { n: ROWS }) : t('market.seeAll', { what: dim.all || t('market.everything'), n: all.length }), onclick: () => { showAll = !showAll; draw(); } }) : null;
    const heads = [dim.bySite ? t('market.th.site') : t('market.th.group'), dim.bySite ? t('market.th.flatsSite') : t('market.th.flats'), dim.bySite ? t('market.th.onlineSite') : t('market.th.online'), dim.bySite ? t('market.th.removalsSite') : t('market.th.removals'),
      clock === 'age' ? t('market.th.medianAge') : t('market.th.medianDuration'), ...horizons.map((d, i) => (i ? t('market.th.after', { d }) : t('market.th.onlineAfter', { d })))];
    const tv = h('details', { class: 'tableview', id: 'market-groups', open: true }, h('summary', { text: t('market.viewFigures') }), search,
      h('div', { class: 'tbl-wrap' }, h('table', {}, h('thead', {}, h('tr', {}, heads.map((txt, i) => h('th', { class: i ? 'num' : '', text: txt })))), tbody)), more);
    kids.push(tv, h('p', { class: 'csub', id: 'market-reading', text: t('market.reading', { na: NA, minEvents: MIN_EVENTS_GROUP, minRisk: MIN_RISK }) }));
    if (dim.bySite) {
      // browser-read sites are not read every hour: say up to when each site's listings were really seen online
      const bySrc = new Map();
      for (const o of rawSites) { if (o.removed || !o.lastSeen) continue; const e = bySrc.get(o.site) || { n: 0, stale: 0, last: 0 }; e.n++; e.last = Math.max(e.last, +o.lastSeen); if (S.now - o.lastSeen > DAY) e.stale++; bySrc.set(o.site, e); }
      const parts = [...bySrc].sort((x, y) => y[1].n - x[1].n).map(([src, e]) => t('market.lastSeen.part', { site: sourceName(src), date: dayFmt(new Date(e.last)) }) + (e.stale ? t('market.lastSeen.stale', { stale: e.stale, n: e.n }) : ''));
      if (parts.length) kids.push(h('p', { class: 'csub', id: 'market-lastseen', text: t('market.lastSeen.text', { parts: parts.join(t('market.sep')) }) }));
    }
    body.replaceChildren(...kids);
  };
  // the observation window, said first and loud: nobody should read a curve at 60 days as measured over 60 days
  const since = h('p', { class: 'mk-window', id: 'market-window' }, h('strong', { text: win.start ? t('market.window.since', { date: dayFmt(win.start), span: spanLabel(win.days) }) : t('market.window.none') }),
    h('span', { text: t('market.window.nothing') }));
  const sub = h('p', { class: 'csub', text: t('market.sub') });
  // how an observation is timed, said in full: the unit, where a flat still online stops counting, where a removal is placed
  const gaps = raw.filter(o => o.removed).map(o => o.gap), wide = gaps.filter(x => x > 1).length;
  const method = h('p', { class: 'csub', id: 'market-method', text: t('market.method')
    + (gaps.length ? t('market.method.tail', { known: cnt('removalKnown', gaps.length - wide), wide: wide ? t('market.method.wide', { n: wide, span: spanLabel(Math.max(...gaps)) }) : '' }) : '.') });
  // the two notions of time, the default being the one our own observation supports
  const seg = h('div', { class: 'seg', id: 'market-clock', role: 'group', 'aria-label': t('market.clock.aria') }, clocks().map(([v, label]) => h('button', { type: 'button', 'data-clock': v, text: label, onclick: () => { clock = v; wholeAxis = false; refresh(); } })));
  const how = h('p', { class: 'csub', id: 'market-how' }), feeds = h('p', { class: 'csub', id: 'market-feeds' });
  const cb = h('input', { type: 'checkbox', id: 'market-stock-in' }), cbText = h('span');
  cb.addEventListener('change', () => { withStock = cb.checked; wholeAxis = false; refresh(); });
  const stockSwitch = h('label', { class: 'f-unk', id: 'market-stock-switch' }, cb, cbText);
  const left = () => { const parts = [nImpl ? t('market.left.implausible', { n: nImpl, max: PUBLISHED_MAX_DAYS }) : null, nUndated - nImpl ? t('market.left.undated', { n: nUndated - nImpl }) : null].filter(Boolean); return parts.join(t('market.left.and')); };
  const refresh = () => {
    obsFlats = clocked(raw, clock, withStock); obsSites = clocked(rawSites, clock, withStock);
    for (const b of seg.children) b.setAttribute('aria-pressed', b.dataset.clock === clock ? 'true' : 'false');
    const extra = clock === 'observed' ? nStock : nUndated;
    stockSwitch.hidden = !extra;
    cbText.textContent = clock === 'observed' ? t('market.stockIn.observed', { n: nStock }) : t('market.stockIn.age', { n: nUndated });
    how.textContent = clock === 'observed'
      ? t('market.how.observed', { arrived: cnt('flatArrived', nNew), stock: cnt('flat', nStock) })
      : t('market.how.age', { n: nDated, span: spanLabel(win.days), min: MIN_RISK, left: nUndated ? t('market.how.leftOut', { what: left() }) : '' });
    const q = p => entries[Math.min(entries.length - 1, Math.floor(p * entries.length))];
    const stockPart = withStock && extra ? t(clock === 'age' ? 'market.feeds.stockUndated' : 'market.feeds.stock', { flats: cnt('flat', extra) }) : '';
    feeds.textContent = clock === 'observed' ? t('market.feeds.observed', { arrived: cnt('flatArrived', nNew), stock: stockPart, span: spanLabel(win.days) })
      : t('market.feeds.age', { arrived: cnt('flatArrived', nNew), dated: entries.length ? t('market.feeds.dated', { flats: cnt('flat', nDated), a: ageLabel(entries[0]), b: ageLabel(entries[entries.length - 1]), med: ageLabel(q(0.5)) }) : '', stock: stockPart, span: spanLabel(win.days) });
    draw();
  };
  refresh();
  glossElement(sub);
  return h('div', { class: 'chart-card', id: 'market-survival-card' }, h('h3', { text: t('market.survival.title') }), since, sub, method,
    h('div', { class: 'market-controls' }, seg), how, stockSwitch, feeds, h('div', { class: 'market-controls' }, sel.el), body);
}

// ---- flats online, arrivals and removals over time, at the scale chosen: per collection run, per hour or per day.
// The exact figure of every point is read on the chart (crosshair and tooltip) and in the table under it.
function timeCard(m) {
  // an older server gives days only: one point per day, at noon
  // (an older server also counted the stock of its first day as "new": it is moved to `initial` here)
  const events = Array.isArray(m.events) ? m.events : m.days.map(d => ({ t: d.day + 'T12:00:00', new: d.initial ? 0 : d.new, initial: d.stock ?? (d.initial ? d.new : 0), removed: d.removed }));
  const now = +S.now, allowed = Array.isArray(m.events) ? granularities(events, now) : (m.days.length >= 3 ? ['day'] : []);
  if (!allowed.length) {
    return h('div', { class: 'chart-card' }, h('h3', { text: t('market.time.title') }),
      insufficient(t('market.time.few.title'), t('market.time.few.text')));
  }
  const saved = ls.get('appart.marketGran');
  let gran = allowed.includes(saved) ? saved : (Array.isArray(m.events) && allowed.includes(defaultGran(events, now)) ? defaultGran(events, now) : allowed[allowed.length - 1]);
  const body = h('div');
  const seg = h('div', { class: 'seg', id: 'market-gran', role: 'group', 'aria-label': t('market.time.scale') }, GRANS.filter(g => allowed.includes(g[0])).map(([g, label]) =>
    h('button', { type: 'button', 'data-gran': g, text: label, onclick: () => { gran = g; ls.set('appart.marketGran', g); draw(); } })));
  const draw = () => {
    for (const b of seg.children) { b.setAttribute('aria-pressed', b.dataset.gran === gran ? 'true' : 'false'); b.setAttribute('aria-selected', b.dataset.gran === gran ? 'true' : 'false'); }
    const every = buckets(events, gran, now), pts = latest(every, gran), multi = spansDays(pts), byX = new Map(pts.map(b => [b.x, b]));
    const xFmt = x => tickLabel(x, gran, multi), xTip = x => stampLabel(byX.get(x), gran);
    // arrivals = flats that appeared while their source was watched. The stock found when a source is first collected
    // (or its search made wider) is online but is no arrival: shown apart, in grey, never as a spike of "new".
    const tipRows = x => { const b = byX.get(x); return [{ color: C_ONLINE, value: cnt('flat', b.online), label: gran === 'run' ? t('market.tip.onlineRun') : t('market.tip.onlineEnd') },
      { color: C_NEW, value: fmt0(b.new), label: t('market.tip.new', { n: b.new }) },
      b.stock ? { color: C_OTHERS, value: fmt0(b.stock), label: t('market.tip.stock') } : null,
      { color: C_REMOVED, value: fmt0(b.removed), label: t('market.tip.removed', { n: b.removed }) }].filter(Boolean); };
    const mk = (id, title, sub, cfg, ...more) => { const c = h('div', { id }); requestAnimationFrame(() => chart(c, { xFmt, xTip, tipRows, yFmt: fmt0, intY: true, ...cfg })); return h('div', { class: 'chart-card' }, h('h3', { text: title }), h('p', { class: 'csub', text: sub }), c, more); };
    const scale = t(`market.scale.${gran}`);
    const capped = every.length > pts.length ? t(gran === 'hour' ? 'market.capped.hours' : 'market.capped.runs', { n: pts.length }) : '';
    const dm = iso => dayFmt(parseDate(iso));
    const stocks = (m.onboarding || []).filter(o => o.initial > 0);
    const when = o => (dm(o.from) === dm(o.to) ? t('market.when.on', { d: dm(o.from) }) : t('market.when.range', { a: dm(o.from), b: dm(o.to) })), same = new Set(stocks.map(when)).size === 1;
    const note = stocks.length ? h('p', { class: 'csub stock-note', id: 'market-stock' }, h('i', { class: 'stock-mark', 'aria-hidden': 'true' }),
      t('market.note', { found: same ? t('market.note.found', { when: when(stocks[0]) }) : '', items: stocks.map(o => `${sourceName(o.source)} ${same ? fmt0(o.initial) : `${cnt('flat', o.initial)} ${when(o)}`}`).join(same ? ', ' : ' · '), unit: same ? t('market.note.unit') : '' })) : null;
    const table = tableView([t('market.th.moment'), t('market.th.onlineNow'), t('market.th.new'), t('market.th.stock'), t('market.th.removed')], pts.slice().reverse().map(b => [stampLabel(b, gran), fmt0(b.online), fmt0(b.new), fmt0(b.stock), fmt0(b.removed)]), t('market.viewFigures'));
    table.id = 'market-table'; table.classList.add('scroll');
    body.replaceChildren(h('div', { class: 'chart-grid' },
      mk('market-online', t('market.chart.online'), t('market.chart.online.sub', { scale, capped }), { type: 'line', series: [{ name: t('market.series.online'), color: C_ONLINE, points: pts.map(b => ({ x: b.x, y: b.online })) }], label: t('market.chart.online.label') }),
      mk('market-new', t('market.chart.new'), t('market.chart.new.sub'),
        { type: 'columns', series: [{ name: t('market.series.new'), color: C_NEW, points: pts.map(b => ({ x: b.x, y: b.new })) }], marks: pts.filter(b => b.stock).map(b => b.x), label: t('market.chart.new') }, note),
      mk('market-removed', t('market.chart.removed'), t('market.chart.removed.sub'), { type: 'columns', series: [{ name: t('market.chart.removed'), color: C_REMOVED, points: pts.map(b => ({ x: b.x, y: b.removed })) }], label: t('market.chart.removed') })),
    table);
  };
  draw();
  return h('div', { class: 'market-time', id: 'market-time' }, h('div', { class: 'market-controls' }, h('h3', { text: t('market.time.title') }), allowed.length > 1 ? seg : null,
    h('span', { class: 'dim', text: t('market.time.hint') })), body);
}

// ---- distribution of the global score per site: one strip of ten bars (the 10-point bands) per site, on one axis
// from 0 to 100, with the figures beside it. Scores are the ones of the list (current shared formula).
const dist = { pubs: true, mine: false, share: false };
function scoresCard() {
  const body = h('div'), NS = 'http://www.w3.org/2000/svg';
  const sv = (tag, attrs, text) => { const e = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(attrs || {})) e.setAttribute(k, v); if (text != null) e.textContent = text; return e; };
  const seg = (id, key, opts, name) => { const box = h('div', { class: 'seg', id, role: 'group', 'aria-label': name }, opts.map(([v, label]) =>
    h('button', { type: 'button', 'data-on': String(v), text: label, onclick: () => { dist[key] = v; draw(); } }))); return box; };
  const segs = [seg('dist-unit', 'pubs', [[true, t('market.dist.allPubs')], [false, t('market.dist.onePerFlat')]], t('market.dist.counted')), seg('dist-scope', 'mine', [[false, t('market.dist.everyone')], [true, t('market.dist.myFilters')]], t('market.dist.which')),
    seg('dist-scale', 'share', [[false, t('market.dist.number')], [true, t('market.dist.share')]], t('market.dist.scale'))];
  const pctOf = (a, b) => (b ? t('market.pct', { v: Math.round(100 * a / b) }) : '–'), one = v => (v == null ? '–' : fmt0(v));
  const draw = () => {
    for (const [box, key] of [[segs[0], 'pubs'], [segs[1], 'mine'], [segs[2], 'share']]) for (const b of box.children) b.setAttribute('aria-pressed', String(dist[key]) === b.dataset.on ? 'true' : 'false');
    // what is counted: every publication still online (a flat on two sites counts for both, with the flat's score),
    // or each flat once, for the site of the publication its card shows
    const groups = (dist.mine ? filtered() : S.groups).filter(g => g.status !== 'removed');
    const items = [];
    for (const g of groups) {
      const base = { score: g.result.score, cut: g.result.cut };
      if (!dist.pubs) { items.push({ ...base, source: g.members[0].source, incomplete: incompleteFlat(g), approx: approxPosition(g.l) }); continue; }
      const seen = new Set();
      for (const mb of g.members) { if (mb.status === 'removed' || seen.has(mb.source)) continue; seen.add(mb.source); items.push({ ...base, source: mb.source, incomplete: incomplete(mb), approx: approxPosition(mb) }); }
    }
    const rows = scoreDistribution(items), noun = dist.pubs ? 'pub' : 'flat';
    const top = Math.max(1, ...rows.flatMap(r => r.bands.map(c => (dist.share ? c / Math.max(1, r.scored) : c))));
    const strips = rows.map(r => {
      const W = 320, H = 74, m = { l: 4, r: 4, t: 6, b: 16 }, bw = (W - m.l - m.r) / 10, tip = h('div', { class: 'chart-tip', role: 'status', hidden: true });
      const svg = sv('svg', { viewBox: `0 0 ${W} ${H}`, role: 'img', tabindex: 0, preserveAspectRatio: 'none', 'aria-label': t('market.dist.svgLabel', { site: sourceName(r.source) }) });
      svg.append(sv('line', { class: 'axis', x1: m.l, x2: W - m.r, y1: H - m.b, y2: H - m.b }));
      const bars = r.bands.map((c, i) => { const v = dist.share ? c / Math.max(1, r.scored) : c, hh = v / top * (H - m.t - m.b), x = m.l + i * bw + 1.5;
        const rect = sv('rect', { x, y: H - m.b - Math.max(hh, c ? 2 : 0), width: bw - 3, height: Math.max(hh, c ? 2 : 0), rx: 2, 'data-band': i, 'data-count': c }); rect.style.fill = `var(--band-${i})`; svg.append(rect); return rect; });
      for (const [v, anchor] of [[0, 'start'], [50, 'middle'], [100, 'end']]) svg.append(sv('text', { x: m.l + (W - m.l - m.r) * v / 100, y: H - 3, 'text-anchor': anchor }, String(v)));
      if (r.median != null) svg.append(sv('line', { class: 'dist-median', x1: m.l + (W - m.l - m.r) * r.median / 100, x2: m.l + (W - m.l - m.r) * r.median / 100, y1: m.t - 2, y2: H - m.b }));
      const wrap = h('div', { class: 'chart dist-strip', 'data-source': r.source }, svg, tip);
      let at = -1;
      const show = i => { at = Math.max(0, Math.min(9, i)); const c = r.bands[at];
        bars.forEach((b, k) => b.setAttribute('opacity', k === at ? 1 : 0.45));
        tip.replaceChildren(h('div', { class: 'tt-x', text: t('market.dist.tipHead', { site: sourceName(r.source), band: SCORE_BANDS[at] }) }), h('div', { class: 'tt-row' }, h('b', { text: cnt(noun, c) }), h('span', { text: t('market.dist.tipShare', { pct: pctOf(c, r.scored), n: r.scored }) })));
        tip.hidden = false; wrap.dataset.at = String(at);
        const w = tip.offsetWidth, cw = wrap.clientWidth, px = (m.l + (at + 0.5) * bw) / W * cw;
        tip.style.left = `${Math.max(0, Math.min(cw - w, px - w / 2))}px`; tip.style.top = `${-tip.offsetHeight - 4}px`; };
      const hide = () => { tip.hidden = true; delete wrap.dataset.at; bars.forEach(b => b.setAttribute('opacity', 1)); };
      const bandAt = e => { const b = svg.getBoundingClientRect(); return Math.floor(((e.clientX - b.left) / b.width * W - m.l) / bw); };
      svg.addEventListener('pointermove', e => { if (e.pointerType === 'mouse') show(bandAt(e)); });
      svg.addEventListener('pointerdown', e => { wrap.classList.add('by-pointer'); show(bandAt(e)); });
      svg.addEventListener('pointerleave', e => { if (e.pointerType === 'mouse') hide(); });
      svg.addEventListener('blur', hide);
      svg.addEventListener('keydown', e => { const to = { ArrowRight: at + 1, ArrowLeft: at < 0 ? 9 : at - 1, Home: 0, End: 9 }[e.key]; if (to === undefined) { if (e.key === 'Escape') hide(); return; } wrap.classList.remove('by-pointer'); show(to); e.preventDefault(); });
      return h('div', { class: 'dist-row', 'data-source': r.source },
        h('div', { class: 'dist-who' }, h('b', { text: sourceName(r.source) }), h('span', { text: cnt(noun, r.n) })),
        wrap,
        h('dl', { class: 'dist-figs' }, [[t('market.dist.median'), one(r.median), 'dist-med'], [t('market.dist.quartiles'), r.median == null ? '–' : t('market.range', { a: one(r.q1), b: one(r.q3) })], [t('market.dist.over70'), pctOf(r.over70, r.scored)],
          [t('market.dist.cut'), pctOf(r.cut, r.n)], [t('market.dist.approx'), pctOf(r.approx, r.n)], [t('market.dist.incomplete'), pctOf(r.incomplete, r.n)]].map(([label, v, c]) => h('div', {}, h('dt', { text: label }), h('dd', { class: c || null, text: v })))));
    });
    const table = tableView([t('market.th.site'), dist.pubs ? t('market.dist.pubs') : t('market.th.flats'), t('market.dist.scored'), t('market.dist.cut'), t('market.dist.approx'), t('market.dist.incomplete'), t('market.dist.median'), t('market.dist.q1'), t('market.dist.q3'), t('market.dist.over70'), ...SCORE_BANDS],
      rows.map(r => [sourceName(r.source), fmt0(r.n), fmt0(r.scored), fmt0(r.cut), fmt0(r.approx), fmt0(r.incomplete), one(r.median), one(r.q1), one(r.q3), fmt0(r.over70), ...r.bands.map(fmt0)]), t('market.viewFigures'));
    table.id = 'dist-table';
    const total = items.length;
    body.replaceChildren(h('p', { class: 'csub', id: 'dist-what', text: t('market.dist.what', { head: dist.pubs ? t('market.dist.what.pubs', { what: cnt('pubOnline', total) }) : t('market.dist.what.flats', { what: cnt('flatOnline', total) }), mine: dist.mine ? t('market.dist.what.mine') : '', bars: dist.share ? t('market.dist.bars.share') : t('market.dist.bars.count') }) }),
      rows.length ? h('div', { class: 'dist-rows', id: 'dist-rows' }, strips) : insufficient(t('market.dist.nothing.title'), t('market.dist.nothing.text')), table);
  };
  draw();
  const own = S.profile && !S.formulaOff;
  return h('div', { class: 'chart-card', id: 'market-dist' }, h('h3', { text: t('market.dist.title') }),
    h('p', { class: 'csub', text: t('market.dist.intro', { formula: own ? t('market.dist.formulaOf', { name: profileName(S.profile) }) : t('market.dist.formulaNow'), limits: own ? t('market.dist.limitsOf', { name: profileName(S.profile) }) : t('market.dist.limitsNow') }) }),
    h('p', { class: 'csub', id: 'dist-caveat', text: t('market.dist.caveat') }),
    h('div', { class: 'market-controls dist-controls' }, segs), body);
}

export async function renderMarket(root) {
  if (S.loadError || !S.db.present || !S.listings.length) {
    root.replaceChildren(h('div', { class: 'empty' }, h('strong', { text: t('market.empty.title') }), t('market.empty.text')));
    return;
  }
  // the statistics read every flat, the withdrawn ones first of all: they wait for the second part of the list
  if (S.pending === 'loading') { root.replaceChildren(h('p', { class: 'dim', id: 'market-wait', role: 'status', text: t('market.loadingRest') })); await whenWhole(); }
  let m;
  try { m = await api('api/market'); } catch (e) { root.replaceChildren(h('div', { class: 'empty' }, h('strong', { text: t('market.error.title') }), t('market.error.text', { msg: e.message }))); return; }
  const raw = observations(m.survival && m.survival.published_max_days || undefined), days = m.days;
  // the median is the one our own observation supports: the flats that appeared while we watched, timed from their
  // first sighting. Never a figure that comes from the ages the stock already had when we arrived.
  const own = clocked(raw, 'observed'), all = kaplanMeier(own), win = watchWindow(m, raw);
  const fresh = d => (d.initial ? 0 : d.new), last7 = days.slice(-7), nStock = m.n_initial ?? days.filter(d => d.initial).reduce((a, d) => a + d.new, 0);
  const online = days.length ? days[days.length - 1].online : 0;
  const measurable = all.events >= MIN_EVENTS_TOTAL;
  // read only where at least MIN_RISK flats are still watched (the end of the curve rests on the few flats of the first days)
  const mid = medianOf(all);
  const median = !measurable ? t('market.median.not') : mid == null ? t('market.moreThan', { age: ageLabel(all.supported || watched(own)) }) : t('market.days', { v: fmt1(mid) });
  const arrived = cnt('flatArrived', own.length);
  const medianHint = !measurable ? t('market.medianHint.few', { removals: cnt('removalSeen', all.events), arrived, min: MIN_EVENTS_TOTAL, span: spanLabel(win.days) })
    : mid == null ? t('market.medianHint.over', { arrived, age: ageLabel(all.supported || watched(own)), min: MIN_RISK, removals: cnt('removal', all.events) })
      : t('market.medianHint.ok', { arrived, removals: cnt('removal', all.events) });
  const tiles = h('div', { class: 'tiles' },
    tile(t('market.tile.online'), fmt0(online), t('market.tile.online.hint', { n: fmt0(m.n_missing) })),
    tile(t('market.tile.new'), fmt0(last7.reduce((a, d) => a + fresh(d), 0)), t('market.tile.new.hint', { days: cnt('dayWatched', last7.length), n: nStock })),
    tile(t('market.tile.removed'), fmt0(m.n_removed), t('market.tile.removed.hint', { flats: cnt('flatWatched', m.n_listings) })),
    tile(t('market.tile.median'), median, medianHint, measurable ? null : 'na'),
    tile(t('market.tile.span'), win.start ? spanLabel(win.days) : cnt('day', m.history_days), m.first_day ? t('market.tile.span.hint', { date: dateFmt(new Date(m.first_day + 'T12:00:00')) }) : ''));
  const kids = [tiles, timeCard(m)];
  kids.push(survivalCard(raw, m, observations(m.survival && m.survival.published_max_days || undefined, true)), scoresCard());
  root.replaceChildren(...kids);
}
