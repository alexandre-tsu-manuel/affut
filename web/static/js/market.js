// "Marché" tab: how many listings are online, how many arrive, how long they stay.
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
const plural = (n, one, many) => `${fmt0(n)} ${n > 1 ? many : one}`;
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
const PRICE = ['moins de 1 200 €', '1 200 à 1 499 €', '1 500 à 1 799 €', '1 800 € et plus', 'loyer inconnu'];
const DIMS = {
  all: { label: 'Toutes les annonces', names: ['Toutes les annonces'], of: () => 'Toutes les annonces', noun: ['groupe', 'groupes'] },
  score: { label: 'Tranche de score (10 points)', names: SCORE_BANDS, ramp: true, of: o => scoreBand(o.g ? o.g.result.score : null), noun: ['tranche', 'tranches'] },
  price: { label: 'Tranche de loyer', names: PRICE, of: o => { const r = o.l.rent; return !isNum(r) ? PRICE[4] : r < 1200 ? PRICE[0] : r < 1500 ? PRICE[1] : r < 1800 ? PRICE[2] : PRICE[3]; }, noun: ['tranche', 'tranches'] },
  city: { label: 'Ville', open: true, others: 'Autres villes', of: o => o.l.city || 'Ville inconnue', noun: ['ville', 'villes'], all: 'toutes les villes', search: 'Chercher une ville' },
  source: { label: 'Site (publications de chaque site)', open: true, bySite: true, others: 'Autres sites', of: o => sourceName(o.site || o.l.source), noun: ['site', 'sites'], all: 'tous les sites' },
};
// Lot H, buy: the rent bands mean nothing for sales (every sale falls in the unknown band): that breakdown is not offered.
const dimsShown = () => Object.entries(DIMS).filter(([k]) => k !== 'price' || householdKind() !== 'buy');
const MAX_CURVES = 8, DEFAULT_CURVES = 6, ROWS = 12;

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
const CLOCKS = [['observed', 'Durée observée par Affût'], ['age', "Âge de l'annonce"]];

// ---- how long a listing stays online, by group
function survivalCard(raw, m, rawSites) {
  const body = h('div');
  const win = watchWindow(m, raw);
  let clock = 'observed', withStock = false, wholeAxis = false, obsFlats = clocked(raw, clock, withStock), obsSites = clocked(rawSites, clock, withStock);
  const sel = menuSelect({ id: 'market-dim', label: 'Découper par', name: 'Découper par', groups: [{ label: null, options: dimsShown().map(([k, d]) => ({ value: k, label: d.label })) }], value: 'all',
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
    // 90 days at most; "tout afficher" goes to the oldest age reached
    const bound = axisBound(obs), xMax = wholeAxis ? Math.max(bound.full, bound.days) : bound.days;
    const kids = [];
    // a curve is drawn, and read, only up to the age where at least MIN_RISK flats OF ITS GROUP are still watched
    const drawable = groups.filter(g => g.km.events >= MIN_EVENTS_GROUP && g.km.supported > 0);
    // legend = the switches: one chip per fixed category, or per category drawn (the table adds the others)
    if (id !== 'all') {
      const chips = (dim.open ? groups : stats.map((s0, i) => ({ ...s0, color: (dim.ramp ? BANDS : COLORS)[i] }))).map(g => (g.others
        ? h('span', { class: 'key' }, key(g.color), g.name)
        : h('button', { type: 'button', class: 'mk-chip', 'aria-pressed': shown.has(g.name) ? 'true' : 'false', 'data-name': g.name, title: shown.has(g.name) ? 'Retirer cette courbe' : 'Tracer cette courbe', onclick: () => toggle(g.name) }, key(g.color), g.name)));
      const k = shown.size, N = stats.length;
      kids.push(h('div', { class: 'legend-row mk-legend', id: 'market-legend' }, chips),
        h('p', { class: 'csub', id: 'market-caption', text: dim.open
          ? (!k ? `Aucune ${dim.noun[0]} n'atteint encore ${MIN_EVENTS_GROUP} retraits observés : ${dim.all} sont regroupé${dim.noun[0] === 'ville' ? 'e' : ''}s sous « ${dim.others} ». Cochez une ligne du tableau pour tracer quand même sa courbe.` : k >= N ? `Les ${plural(N, dim.noun[0], dim.noun[1])} ${N > 1 ? 'sont affichées' : 'est affichée'}.` : `${plural(k, dim.noun[0] + ' affichée', dim.noun[1] + ' affichées')} sur ${fmt0(N)} ; les autres sont regroupées sous « ${dim.others} ». Cochez une ligne du tableau pour tracer sa courbe (${MAX_CURVES} au plus).`)
          : `${plural(k, dim.noun[0] + ' affichée', dim.noun[1] + ' affichées')} sur ${fmt0(N)}. Touchez une tranche pour la masquer ou la remettre.` }));
    }
    const who = dim.bySite ? `parmi les ${plural(obs.length, 'publication comptée', 'publications comptées')} (un appartement par site)` : clock === 'observed' && !withStock ? `parmi les ${plural(obs.length, 'appartement arrivé', 'appartements arrivés')} pendant le suivi` : `parmi les ${plural(obs.length, 'appartement compté', 'appartements comptés')}`;
    if (dim.bySite) kids.push(h('p', { class: 'csub', id: 'market-unit', text: "Par site, la courbe décrit la durée de vie d'une publication sur ce site : un appartement publié sur plusieurs sites compte pour chacun, et il quitte un site quand toutes les publications qu'il y avait sont retirées, même s'il reste en ligne ailleurs. Partout ailleurs sur cette page (chiffres de tête, autres découpages), on compte l'appartement, retiré seulement quand il a disparu de tous les sites." }));
    if (events < MIN_EVENTS_TOTAL) {
      kids.push(insufficient(`Pas encore assez de recul : ${plural(events, 'retrait observé', 'retraits observés')} ${who}.`,
        `Il en faut au moins ${MIN_EVENTS_TOTAL} pour tracer une courbe qui ne trompe pas. ${plural(obs.length - events, 'appartement est encore en ligne', 'appartements sont encore en ligne')} : on sait seulement qu'ils tiennent depuis leur détection, ${spanLabel(bound.window)} au plus.`));
    } else if (!drawable.length || !(xMax > 0)) {
      kids.push(insufficient('Pas encore assez de recul pour ce découpage.', `Aucun groupe affiché n'a à la fois ${MIN_EVENTS_GROUP} retraits observés et ${MIN_RISK} appartements suivis en même temps. Le tableau ci-dessous donne les effectifs.`));
    } else {
      const series = drawable.map(g => ({ name: g.name, color: g.color, dash: g.dash, points: g.km.steps.filter(st => st.t <= g.km.supported).map(st => ({ x: st.t, y: st.s })), at: x => survivalAt(g.km, x), end: Math.min(g.km.maxT, g.km.supported) }));
      const c = h('div', { id: 'market-survival', 'data-xmax': String(Math.round(xMax * 1000) / 1000), 'data-clock': clock });
      kids.push(c);
      const ticks = ageTicks(xMax, 6), unit = clock === 'age' ? 'à cet âge' : 'aussi longtemps';
      const after = x => (Number.isInteger(x) ? `Après ${fmt0(x)} jour${x > 1 ? 's' : ''}` : `Après ${Math.floor(x) ? `${Math.floor(x)} j ` : ''}${Math.round((x % 1) * 24 * 10) / 10} h`.replace('.', ','));
      const xTip = x => `${after(x)} · ${plural(atRisk(obs, x || 1e-9), 'appartement suivi', 'appartements suivis')} ${unit}`;
      requestAnimationFrame(() => chart(c, { type: 'steps', series, xMax, ticks, shadeFrom: wholeAxis ? bound.days : null, yMax: 1, height: 240, xFmt: ageLabel, xTip, yFmt: y => `${Math.round(y * 100)} %`,
        yTip: y => `${fmt1(y * 100)} % encore en ligne`, label: clock === 'age' ? "Part des appartements encore en ligne selon l'âge de l'annonce, depuis la date de publication donnée par le site" : 'Part des appartements encore en ligne selon le temps écoulé depuis notre premier relevé' }));
      // under the axis: how many flats are watched at each graduation (the curve says nothing where they are few)
      kids.push(h('div', { class: 'mk-risk', id: 'market-atrisk' }, h('span', { class: 'mk-risk-lbl', text: clock === 'age' ? 'Appartements suivis à chaque âge' : 'Appartements suivis aussi longtemps' }),
        ticks.map(t => h('span', { class: 'mk-risk-at', 'data-age': String(t) }, h('i', { text: ageLabel(t) }), h('b', { text: fmt0(atRisk(obs, t || 1e-9)) })))));
      // by group: how many of ITS flats are watched at each graduation; a curve stops where they are fewer than MIN_RISK
      if (id !== 'all') {
        const cellOf = (g, t) => { const n = atRisk(g.obs, t || 1e-9), thin = t > g.km.supported; return h('td', { class: thin ? 'num thin' : 'num', 'data-age': String(t), title: thin ? `Moins de ${MIN_RISK} suivis ${unit} : la courbe s'arrête avant` : null, text: fmt0(n) }); };
        kids.push(h('div', { class: 'tbl-wrap mk-risk-groups', id: 'market-atrisk-groups' }, h('table', {},
          h('thead', {}, h('tr', {}, h('th', { text: clock === 'age' ? 'Suivis à chaque âge, par groupe' : 'Suivis aussi longtemps, par groupe' }), ticks.map(t => h('th', { class: 'num', text: ageLabel(t) })), h('th', { class: 'num', text: 'Courbe lisible jusqu\'à' }))),
          h('tbody', {}, drawable.map(g => h('tr', { 'data-name': g.name }, h('td', {}, h('span', { class: 'key' }, key(g.color), g.name)), ticks.map(t => cellOf(g, t)), h('td', { class: 'num', text: ageLabel(g.km.supported) })))))));
      }
      const why = bound.supported > 0 ? `au-delà, moins de ${MIN_RISK} appartements sont suivis ${unit}` : 'la plus longue durée suivie';
      const capped = !wholeAxis && bound.supported > AXIS_CAP_DAYS;
      const more = bound.full > bound.days * 1.02 ? h('button', { type: 'button', class: 'btn small', id: 'market-axis-all', 'aria-pressed': wholeAxis ? 'true' : 'false', text: wholeAxis ? 'Revenir à la plage mesurée' : `Tout afficher (jusqu'à ${ageLabel(bound.full)})`, onclick: () => { wholeAxis = !wholeAxis; draw(); } }) : null;
      const axisText = wholeAxis && more ? `Axe complet, jusqu'à ${ageLabel(xMax)}. La plage mesurée s'arrête à ${ageLabel(bound.days)}${bound.supported > 0 && bound.supported <= AXIS_CAP_DAYS ? ` : ${why} (zone grisée)` : ' (zone grisée au-delà)'}.`
        : capped ? `Axe arrêté à ${ageLabel(xMax)} par défaut.` : `Axe arrêté à ${ageLabel(xMax)} : ${why}.`;
      kids.push(h('p', { class: 'csub mk-axis', id: 'market-axis' }, h('span', { text: axisText }), more));
    }
    // what is ticked and not drawn, and why (said whether a chart is drawn or not)
    if (events >= MIN_EVENTS_TOTAL) {
      const skipped = groups.filter(g => g.km.events < MIN_EVENTS_GROUP && g.obs.length), thin = groups.filter(g => g.km.events >= MIN_EVENTS_GROUP && !(g.km.supported > 0));
      if (skipped.length || thin.length) kids.push(h('p', { class: 'csub', id: 'market-skipped', text: [skipped.length ? `Non tracé, moins de ${MIN_EVENTS_GROUP} retraits : ${skipped.map(g => g.name).join(', ')}.` : null,
        thin.length ? `Non tracé, jamais ${MIN_RISK} appartements suivis en même temps : ${thin.map(g => g.name).join(', ')}.` : null].filter(Boolean).join(' ') }));
    }
    // the table: every category, the drawn ones ticked. A value is given only where the curve OF THE GROUP can be read
    // (at least MIN_RISK of its flats watched that long), with its 95 % interval; "pas mesurable" elsewhere.
    const horizons = bound.supported >= 14 ? [7, 14, 30] : [2, 4, 7];
    const pc = v => Math.round(v * 100);
    const at = (g, d) => { const v = g.km.events >= MIN_EVENTS_GROUP ? readAt(g.km, d) : null; return v ? `${pc(v.s)} % (${pc(v.lo)} à ${pc(v.hi)})` : 'pas mesurable'; };
    const med = g => (g.km.events < MIN_EVENTS_GROUP || !(g.km.supported > 0) ? 'pas mesurable' : medianOf(g.km) == null ? `plus de ${ageLabel(g.km.supported)}` : `${fmt1(medianOf(g.km))} j`);
    const q = query.trim().toLowerCase(), all = [...by.values()].filter(g => !q || g.name.toLowerCase().includes(q));
    const rows = showAll || q ? all : all.slice(0, ROWS);
    const cell = (t, num) => h('td', { class: num ? (t === 'pas mesurable' ? 'num na' : 'num') : '', text: t });
    const tbody = h('tbody', {}, rows.map(g => {
      const cb = id === 'all' ? null : h('input', { type: 'checkbox', checked: shown.has(g.name), disabled: full && !shown.has(g.name), 'aria-label': `Tracer la courbe : ${g.name}`, title: full && !shown.has(g.name) ? `${MAX_CURVES} courbes au plus : retirez-en une d'abord` : null });
      if (cb) cb.addEventListener('change', () => toggle(g.name));
      return h('tr', { 'data-name': g.name, class: shown.has(g.name) ? 'on' : '' }, h('td', {}, h('label', { class: 'mk-row' }, cb, h('span', { text: g.name }))), cell(fmt0(g.obs.length), 1), cell(fmt0(g.obs.length - g.km.events), 1), cell(fmt0(g.km.events), 1),
        cell(med(g), 1), horizons.map(d => cell(at(g, d), 1)));
    }), rows.length ? null : h('tr', {}, h('td', { colspan: 8, class: 'dim', text: 'Aucune ligne à ce nom.' })));
    const search = dim.search && stats.length > ROWS ? h('input', { type: 'search', id: 'market-search', placeholder: dim.search, 'aria-label': dim.search, value: query }) : null;
    if (search) search.addEventListener('input', () => { query = search.value; draw(); const s2 = document.getElementById('market-search'); if (s2) { s2.focus(); s2.setSelectionRange(query.length, query.length); } });
    const more = !q && all.length > ROWS ? h('button', { type: 'button', class: 'btn small', id: 'market-more', text: showAll ? `Réduire aux ${ROWS} premières` : `Voir ${dim.all || 'tout'} (${fmt0(all.length)})`, onclick: () => { showAll = !showAll; draw(); } }) : null;
    const tv = h('details', { class: 'tableview', id: 'market-groups', open: true }, h('summary', { text: 'Voir les chiffres' }), search,
      h('div', { class: 'tbl-wrap' }, h('table', {}, h('thead', {}, h('tr', {}, [dim.bySite ? 'Site' : 'Groupe', dim.bySite ? 'Appartements publiés sur le site' : 'Appartements', dim.bySite ? 'Encore en ligne sur le site' : 'Encore en ligne', dim.bySite ? 'Retraits du site' : 'Retraits observés', clock === 'age' ? 'Âge médian au retrait' : 'Durée médiane', ...horizons.map((d, i) => (i ? `Après ${d} j` : `En ligne après ${d} j`))].map((t, i) => h('th', { class: i ? 'num' : '', text: t })))), tbody)), more);
    kids.push(tv, h('p', { class: 'csub', id: 'market-reading', text: `Entre parenthèses : l'intervalle de confiance à 95 % (Greenwood). « pas mesurable » : moins de ${MIN_EVENTS_GROUP} retraits dans le groupe, ou moins de ${MIN_RISK} de ses appartements suivis aussi longtemps ; la courbe du groupe s'arrête au même endroit.` }));
    if (dim.bySite) {
      // browser-read sites are not read every hour: say up to when each site's listings were really seen online
      const bySrc = new Map();
      for (const o of rawSites) { if (o.removed || !o.lastSeen) continue; const e = bySrc.get(o.site) || { n: 0, stale: 0, last: 0 }; e.n++; e.last = Math.max(e.last, +o.lastSeen); if (S.now - o.lastSeen > DAY) e.stale++; bySrc.set(o.site, e); }
      const parts = [...bySrc].sort((x, y) => y[1].n - x[1].n).map(([src, e]) => `${sourceName(src)} le ${dayFmt(new Date(e.last))}${e.stale ? ` (${fmt0(e.stale)} sur ${fmt0(e.n)} pas revues depuis plus de 24 h)` : ''}`);
      if (parts.length) kids.push(h('p', { class: 'csub', id: 'market-lastseen', text: `Annonces encore en ligne, vues en ligne pour la dernière fois : ${parts.join(' ; ')}. Une annonce pas revue depuis ne compte que jusqu'à sa dernière vue en ligne.` }));
    }
    body.replaceChildren(...kids);
  };
  // the observation window, said first and loud: nobody should read a curve at 60 days as measured over 60 days
  const since = h('p', { class: 'mk-window', id: 'market-window' }, h('strong', { text: win.start ? `Suivi depuis le ${dayFmt(win.start)} : ${spanLabel(win.days)} d'observation.` : 'Suivi pas encore commencé.' }),
    h('span', { text: " Aucun appartement n'a été suivi plus longtemps : rien n'est mesuré directement au-delà." }));
  const sub = h('p', { class: 'csub', text: "Part des appartements encore en ligne au fil du temps, estimée par Kaplan-Meier. Ceux qui sont toujours en ligne sont censurés, pas comptés comme retirés." });
  // how an observation is timed, said in full: the unit, where a flat still online stops counting, where a removal is placed
  const gaps = raw.filter(o => o.removed).map(o => o.gap), wide = gaps.filter(x => x > 1).length;
  const method = h('p', { class: 'csub', id: 'market-method', text: "Un appartement compte une fois, quel que soit le nombre de sites qui le publient, et n'est retiré que lorsque toutes ses publications le sont. Tant qu'il est en ligne, il ne compte que jusqu'à la dernière fois où il a été vu en ligne, pas jusqu'à aujourd'hui : Leboncoin, SeLoger et PAP ne sont relus que lors des passages du navigateur. Un retrait n'est connu qu'entre deux relevés : il est placé au milieu de l'intervalle entre la dernière fois où l'appartement a été vu en ligne et le moment où sa disparition a été constatée"
    + (gaps.length ? ` (${plural(gaps.length - wide, 'retrait connu', 'retraits connus')} à moins d'un jour près${wide ? `, ${fmt0(wide)} à plus d'un jour près, jusqu'à ${spanLabel(Math.max(...gaps))}` : ''}).` : '.') });
  // the two notions of time, the default being the one our own observation supports
  const seg = h('div', { class: 'seg', id: 'market-clock', role: 'group', 'aria-label': 'Temps mesuré' }, CLOCKS.map(([v, t]) => h('button', { type: 'button', 'data-clock': v, text: t, onclick: () => { clock = v; wholeAxis = false; refresh(); } })));
  const how = h('p', { class: 'csub', id: 'market-how' }), feeds = h('p', { class: 'csub', id: 'market-feeds' });
  const cb = h('input', { type: 'checkbox', id: 'market-stock-in' }), cbText = h('span');
  cb.addEventListener('change', () => { withStock = cb.checked; wholeAxis = false; refresh(); });
  const stockSwitch = h('label', { class: 'f-unk', id: 'market-stock-switch' }, cb, cbText);
  const left = () => { const parts = [nImpl ? `${fmt0(nImpl)} dont la date de publication remonte à plus de ${PUBLISHED_MAX_DAYS} jours (date de la fiche, pas de la mise en location : non retenue)` : null, nUndated - nImpl ? `${fmt0(nUndated - nImpl)} sans date` : null].filter(Boolean); return parts.join(' et '); };
  const refresh = () => {
    obsFlats = clocked(raw, clock, withStock); obsSites = clocked(rawSites, clock, withStock);
    for (const b of seg.children) b.setAttribute('aria-pressed', b.dataset.clock === clock ? 'true' : 'false');
    const extra = clock === 'observed' ? nStock : nUndated;
    stockSwitch.hidden = !extra;
    cbText.textContent = clock === 'observed' ? `Inclure le stock initial (${fmt0(nStock)}), compté depuis notre premier relevé : durées sous-estimées`
      : `Inclure le stock initial sans date fiable (${fmt0(nUndated)}), compté depuis notre premier relevé : durées sous-estimées`;
    how.textContent = clock === 'observed'
      ? `Durée observée par Affût : le temps écoulé depuis notre premier relevé de l'annonce. Seuls comptent les ${plural(nNew, 'appartement arrivé', 'appartements arrivés')} pendant le suivi, pour lesquels premier relevé et mise en ligne coïncident. Le stock initial (${plural(nStock, 'appartement', 'appartements')} déjà en ligne à la mise en place des sites) est laissé de côté : on ne l'a pas vu arriver.`
      : `Âge de l'annonce : le temps écoulé depuis la date de publication donnée par le site, connue pour ${fmt0(nDated)} du stock initial. Chaque appartement n'entre dans le calcul qu'à l'âge qu'il avait à notre premier relevé et n'a été suivi que ${spanLabel(win.days)} au plus : la courbe à 30 jours assemble des annonces qui avaient déjà 30 jours, elle n'a pas été mesurée pendant 30 jours. Un âge où moins de ${MIN_RISK} appartements sont suivis ne fait pas bouger la courbe.${nUndated ? ` Laissés de côté : ${left()}.` : ''}`;
    const q = p => entries[Math.min(entries.length - 1, Math.floor(p * entries.length))];
    const stockPart = withStock && extra ? ` et ${plural(extra, 'appartement', 'appartements')} du stock initial${clock === 'age' ? ' sans date fiable' : ''}, comptés depuis notre premier relevé` : '';
    feeds.textContent = clock === 'observed' ? `Ce qui alimente la courbe : ${plural(nNew, 'appartement arrivé', 'appartements arrivés')} pendant le suivi${stockPart}. Aucun n'a été suivi plus de ${spanLabel(win.days)}.`
      : `Ce qui alimente la courbe : ${plural(nNew, 'appartement arrivé', 'appartements arrivés')} pendant le suivi (âge 0 au premier relevé)${entries.length ? `, ${plural(nDated, 'appartement', 'appartements')} du stock initial datés par leur site (âge au premier relevé : de ${ageLabel(entries[0])} à ${ageLabel(entries[entries.length - 1])}, médiane ${ageLabel(q(0.5))})` : ''}${stockPart}. Chacun n'a été suivi que ${spanLabel(win.days)} au plus.`;
    draw();
  };
  refresh();
  glossElement(sub);
  return h('div', { class: 'chart-card', id: 'market-survival-card' }, h('h3', { text: 'Combien de temps une annonce reste en ligne' }), since, sub, method,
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
    return h('div', { class: 'chart-card' }, h('h3', { text: 'Évolution dans le temps' }),
      insufficient('Pas encore assez de recul : moins de 3 relevés.', 'Les courbes du nombre d\'appartements en ligne, des nouveautés et des retraits apparaîtront à partir de 3 points.'));
  }
  const saved = ls.get('appart.marketGran');
  let gran = allowed.includes(saved) ? saved : (Array.isArray(m.events) && allowed.includes(defaultGran(events, now)) ? defaultGran(events, now) : allowed[allowed.length - 1]);
  const body = h('div');
  const seg = h('div', { class: 'seg', id: 'market-gran', role: 'group', 'aria-label': 'Échelle de temps' }, GRANS.filter(g => allowed.includes(g[0])).map(([g, t]) =>
    h('button', { type: 'button', 'data-gran': g, text: t, onclick: () => { gran = g; ls.set('appart.marketGran', g); draw(); } })));
  const draw = () => {
    for (const b of seg.children) { b.setAttribute('aria-pressed', b.dataset.gran === gran ? 'true' : 'false'); b.setAttribute('aria-selected', b.dataset.gran === gran ? 'true' : 'false'); }
    const every = buckets(events, gran, now), pts = latest(every, gran), multi = spansDays(pts), byX = new Map(pts.map(b => [b.x, b]));
    const xFmt = x => tickLabel(x, gran, multi), xTip = x => stampLabel(byX.get(x), gran);
    // arrivals = flats that appeared while their source was watched. The stock found when a source is first collected
    // (or its search made wider) is online but is no arrival: shown apart, in grey, never as a spike of "new".
    const tipRows = x => { const b = byX.get(x); return [{ color: C_ONLINE, value: plural(b.online, 'appartement', 'appartements'), label: gran === 'run' ? 'en ligne après cette collecte' : 'en ligne à la fin' },
      { color: C_NEW, value: fmt0(b.new), label: b.new > 1 ? 'nouveaux' : 'nouveau' },
      b.stock ? { color: C_OTHERS, value: fmt0(b.stock), label: 'du stock initial découvert (déjà en ligne avant)' } : null,
      { color: C_REMOVED, value: fmt0(b.removed), label: b.removed > 1 ? 'retraits' : 'retrait' }].filter(Boolean); };
    const mk = (id, title, sub, cfg, ...more) => { const c = h('div', { id }); requestAnimationFrame(() => chart(c, { xFmt, xTip, tipRows, yFmt: fmt0, intY: true, ...cfg })); return h('div', { class: 'chart-card' }, h('h3', { text: title }), h('p', { class: 'csub', text: sub }), c, more); };
    const scale = { run: 'un point par collecte', hour: 'un point par heure', day: 'un point par jour' }[gran];
    const capped = every.length > pts.length ? ` Les ${fmt0(pts.length)} ${gran === 'hour' ? 'dernières heures' : 'dernières collectes'}.` : '';
    const dm = iso => { const d = parseDate(iso); return d ? `${String(d.getDate()).padStart(2, '0')}/${String(d.getMonth() + 1).padStart(2, '0')}` : '?'; };
    const stocks = (m.onboarding || []).filter(o => o.initial > 0);
    const when = o => (dm(o.from) === dm(o.to) ? `le ${dm(o.from)}` : `du ${dm(o.from)} au ${dm(o.to)}`), same = new Set(stocks.map(when)).size === 1;
    const note = stocks.length ? h('p', { class: 'csub stock-note', id: 'market-stock' }, h('i', { class: 'stock-mark', 'aria-hidden': 'true' }),
      `Stock initial, compté à part${same ? `, découvert ${when(stocks[0])}` : ''} : ${stocks.map(o => `${sourceName(o.source)} ${same ? fmt0(o.initial) : `${plural(o.initial, 'appartement', 'appartements')} ${when(o)}`}`).join(same ? ', ' : ' · ')}${same ? ' appartements' : ''}.`) : null;
    const table = tableView(['Moment', 'En ligne', 'Nouveaux', 'Stock initial', 'Retraits'], pts.slice().reverse().map(b => [stampLabel(b, gran), fmt0(b.online), fmt0(b.new), fmt0(b.stock), fmt0(b.removed)]), 'Voir les chiffres');
    table.id = 'market-table'; table.classList.add('scroll');
    body.replaceChildren(h('div', { class: 'chart-grid' },
      mk('market-online', 'Appartements en ligne', `Tous sites confondus, ${scale}.${capped}`, { type: 'line', series: [{ name: 'En ligne', color: C_ONLINE, points: pts.map(b => ({ x: b.x, y: b.online })) }], label: 'Nombre d\'appartements en ligne' }),
      mk('market-new', 'Nouveaux appartements', 'Apparus pendant que leur site était suivi. Le stock déjà en ligne à la mise en place d\'un site n\'est pas une arrivée.',
        { type: 'columns', series: [{ name: 'Nouveaux', color: C_NEW, points: pts.map(b => ({ x: b.x, y: b.new })) }], marks: pts.filter(b => b.stock).map(b => b.x), label: 'Nouveaux appartements' }, note),
      mk('market-removed', 'Retraits', 'Appartements dont le retrait a été confirmé.', { type: 'columns', series: [{ name: 'Retraits', color: C_REMOVED, points: pts.map(b => ({ x: b.x, y: b.removed })) }], label: 'Retraits' })),
    table);
  };
  draw();
  return h('div', { class: 'market-time', id: 'market-time' }, h('div', { class: 'market-controls' }, h('h3', { text: 'Évolution dans le temps' }), allowed.length > 1 ? seg : null,
    h('span', { class: 'dim', text: 'Survolez, touchez ou parcourez un graphique aux flèches pour lire les chiffres exacts.' })), body);
}

// ---- distribution of the global score per site: one strip of ten bars (the 10-point bands) per site, on one axis
// from 0 to 100, with the figures beside it. Scores are the ones of the list (current shared formula).
const dist = { pubs: true, mine: false, share: false };
function scoresCard() {
  const body = h('div'), NS = 'http://www.w3.org/2000/svg';
  const sv = (tag, attrs, text) => { const e = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(attrs || {})) e.setAttribute(k, v); if (text != null) e.textContent = text; return e; };
  const seg = (id, key, opts, name) => { const box = h('div', { class: 'seg', id, role: 'group', 'aria-label': name }, opts.map(([v, t]) =>
    h('button', { type: 'button', 'data-on': String(v), text: t, onclick: () => { dist[key] = v; draw(); } }))); return box; };
  const segs = [seg('dist-unit', 'pubs', [[true, 'Toutes les publications'], [false, 'Une par appartement']], 'Ce qui est compté'), seg('dist-scope', 'mine', [[false, 'Tous'], [true, 'Dans mes filtres']], 'Quels appartements'),
    seg('dist-scale', 'share', [[false, 'En nombre'], [true, 'En part']], 'Échelle des barres')];
  const pctOf = (a, b) => (b ? `${Math.round(100 * a / b)} %` : '–'), one = v => (v == null ? '–' : fmt0(v));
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
    const rows = scoreDistribution(items), noun = dist.pubs ? ['publication', 'publications'] : ['appartement', 'appartements'];
    const top = Math.max(1, ...rows.flatMap(r => r.bands.map(c => (dist.share ? c / Math.max(1, r.scored) : c))));
    const strips = rows.map(r => {
      const W = 320, H = 74, m = { l: 4, r: 4, t: 6, b: 16 }, bw = (W - m.l - m.r) / 10, tip = h('div', { class: 'chart-tip', role: 'status', hidden: true });
      const svg = sv('svg', { viewBox: `0 0 ${W} ${H}`, role: 'img', tabindex: 0, preserveAspectRatio: 'none', 'aria-label': `${sourceName(r.source)} : répartition des scores par tranche de 10 points. Flèches gauche et droite pour lire chaque tranche.` });
      svg.append(sv('line', { class: 'axis', x1: m.l, x2: W - m.r, y1: H - m.b, y2: H - m.b }));
      const bars = r.bands.map((c, i) => { const v = dist.share ? c / Math.max(1, r.scored) : c, hh = v / top * (H - m.t - m.b), x = m.l + i * bw + 1.5;
        const rect = sv('rect', { x, y: H - m.b - Math.max(hh, c ? 2 : 0), width: bw - 3, height: Math.max(hh, c ? 2 : 0), rx: 2, 'data-band': i, 'data-count': c }); rect.style.fill = `var(--band-${i})`; svg.append(rect); return rect; });
      for (const [v, anchor] of [[0, 'start'], [50, 'middle'], [100, 'end']]) svg.append(sv('text', { x: m.l + (W - m.l - m.r) * v / 100, y: H - 3, 'text-anchor': anchor }, String(v)));
      if (r.median != null) svg.append(sv('line', { class: 'dist-median', x1: m.l + (W - m.l - m.r) * r.median / 100, x2: m.l + (W - m.l - m.r) * r.median / 100, y1: m.t - 2, y2: H - m.b }));
      const wrap = h('div', { class: 'chart dist-strip', 'data-source': r.source }, svg, tip);
      let at = -1;
      const show = i => { at = Math.max(0, Math.min(9, i)); const c = r.bands[at];
        bars.forEach((b, k) => b.setAttribute('opacity', k === at ? 1 : 0.45));
        tip.replaceChildren(h('div', { class: 'tt-x', text: `${sourceName(r.source)}, score ${SCORE_BANDS[at]}` }), h('div', { class: 'tt-row' }, h('b', { text: plural(c, noun[0], noun[1]) }), h('span', { text: `soit ${pctOf(c, r.scored)} des ${fmt0(r.scored)} notées` })));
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
        h('div', { class: 'dist-who' }, h('b', { text: sourceName(r.source) }), h('span', { text: plural(r.n, noun[0], noun[1]) })),
        wrap,
        h('dl', { class: 'dist-figs' }, [['Médiane', one(r.median), 'dist-med'], ['Quartiles', r.median == null ? '–' : `${one(r.q1)} à ${one(r.q3)}`], ['70 et plus', pctOf(r.over70, r.scored)],
          ['Exclues par les seuils', pctOf(r.cut, r.n)], ['Position approximative', pctOf(r.approx, r.n)], ['Fiches incomplètes', pctOf(r.incomplete, r.n)]].map(([t, v, c]) => h('div', {}, h('dt', { text: t }), h('dd', { class: c || null, text: v })))));
    });
    const table = tableView(['Site', dist.pubs ? 'Publications' : 'Appartements', 'Notées', 'Exclues par les seuils', 'Position approximative', 'Fiches incomplètes', 'Médiane', '1er quartile', '3e quartile', '70 et plus', ...SCORE_BANDS],
      rows.map(r => [sourceName(r.source), fmt0(r.n), fmt0(r.scored), fmt0(r.cut), fmt0(r.approx), fmt0(r.incomplete), one(r.median), one(r.q1), one(r.q3), fmt0(r.over70), ...r.bands.map(fmt0)]), 'Voir les chiffres');
    table.id = 'dist-table';
    const total = items.length;
    body.replaceChildren(h('p', { class: 'csub', id: 'dist-what', text: `${dist.pubs ? `${plural(total, 'publication en ligne', 'publications en ligne')} : un appartement publié sur deux sites compte pour chacun, avec le score de l'appartement` : `${plural(total, 'appartement en ligne', 'appartements en ligne')}, chacun compté une fois, pour le site de la publication que sa carte montre`}${dist.mine ? ', dans vos filtres seulement' : ''}. Sites rangés par médiane ; trait vertical : la médiane. Barres ${dist.share ? 'en part des annonces notées de chaque site' : 'en nombre, même échelle pour tous les sites'}.` }),
      rows.length ? h('div', { class: 'dist-rows', id: 'dist-rows' }, strips) : insufficient('Rien à montrer', 'Aucune annonce en ligne dans ce périmètre.'), table);
  };
  draw();
  return h('div', { class: 'chart-card', id: 'market-dist' }, h('h3', { text: 'Répartition des scores par site' }),
    h('p', { class: 'csub', text: `Le score global de chaque annonce en ligne, avec ${S.profile && !S.formulaOff ? `la formule de ${profileName(S.profile)}` : 'la formule actuelle'} (les mêmes valeurs que dans la liste), par tranche de 10 points. Les annonces exclues par ${S.profile && !S.formulaOff ? `les seuils de ${profileName(S.profile)}` : 'les seuils'} n'ont pas de score qui ait un sens : elles sont comptées à part.` }),
    h('p', { class: 'csub', id: 'dist-caveat', text: "Deux réserves, données pour chaque site. Position approximative : l'annonce ne donne que sa commune (c'est le cas de la plupart des annonces Leboncoin et de toutes celles de SeLoger), elle est placée en son centre et ses temps de trajet, donc son score, sont incertains. Fiche incomplète : la page de l'annonce Leboncoin ou SeLoger n'a pas encore été relevée, il lui manque plusieurs critères." }),
    h('div', { class: 'market-controls dist-controls' }, segs), body);
}

export async function renderMarket(root) {
  if (S.loadError || !S.db.present || !S.listings.length) {
    root.replaceChildren(h('div', { class: 'empty' }, h('strong', { text: 'Pas encore de marché à décrire' }), 'Les statistiques apparaîtront dès que la collecte aura enregistré des annonces.'));
    return;
  }
  // the statistics read every flat, the withdrawn ones first of all: they wait for the second part of the list
  if (S.pending === 'loading') { root.replaceChildren(h('p', { class: 'dim', id: 'market-wait', role: 'status', text: 'Chargement du reste des annonces…' })); await whenWhole(); }
  let m;
  try { m = await api('api/market'); } catch (e) { root.replaceChildren(h('div', { class: 'empty' }, h('strong', { text: 'Statistiques indisponibles' }), `${e.message}. Rechargez la page.`)); return; }
  const raw = observations(m.survival && m.survival.published_max_days || undefined), days = m.days;
  // the median is the one our own observation supports: the flats that appeared while we watched, timed from their
  // first sighting. Never a figure that comes from the ages the stock already had when we arrived.
  const own = clocked(raw, 'observed'), all = kaplanMeier(own), win = watchWindow(m, raw);
  const fresh = d => (d.initial ? 0 : d.new), last7 = days.slice(-7), nStock = m.n_initial ?? days.filter(d => d.initial).reduce((a, d) => a + d.new, 0);
  const online = days.length ? days[days.length - 1].online : 0;
  const measurable = all.events >= MIN_EVENTS_TOTAL;
  // read only where at least MIN_RISK flats are still watched (the end of the curve rests on the few flats of the first days)
  const mid = medianOf(all);
  const median = !measurable ? 'Pas encore mesurable' : mid == null ? `plus de ${ageLabel(all.supported || watched(own))}` : `${fmt1(mid)} j`;
  const arrived = plural(own.length, 'appartement arrivé', 'appartements arrivés');
  const medianHint = !measurable ? `${plural(all.events, 'retrait observé', 'retraits observés')} parmi les ${arrived} pendant le suivi, il en faut ${MIN_EVENTS_TOTAL} ; suivi depuis ${spanLabel(win.days)} seulement`
    : mid == null ? `plus de la moitié des ${arrived} pendant le suivi est encore en ligne après ${ageLabel(all.supported || watched(own))}, la plus longue durée suivie par au moins ${MIN_RISK} appartements (${plural(all.events, 'retrait', 'retraits')})`
      : `durée observée par Affût, sur les ${arrived} pendant le suivi (${plural(all.events, 'retrait', 'retraits')}), stock initial exclu`;
  const tiles = h('div', { class: 'tiles' },
    tile('Appartements en ligne', fmt0(online), `${fmt0(m.n_missing)} introuvables au dernier passage, à confirmer`),
    tile('Nouveaux sur 7 jours', fmt0(last7.reduce((a, d) => a + fresh(d), 0)), `sur ${plural(last7.length, 'jour suivi', 'jours suivis')}, hors stock initial (${fmt0(nStock)} déjà en ligne à la mise en place des sites)`),
    tile('Retraits observés', fmt0(m.n_removed), `sur ${plural(m.n_listings, 'appartement suivi', 'appartements suivis')} ; retiré = disparu de tous les sites qui le publiaient`),
    tile('Durée médiane en ligne', median, medianHint, measurable ? null : 'na'),
    tile('Recul', win.start ? spanLabel(win.days) : plural(m.history_days, 'jour', 'jours'), m.first_day ? `collecte depuis le ${dateFmt(new Date(m.first_day + 'T12:00:00'))}` : ''));
  const kids = [tiles, timeCard(m)];
  kids.push(survivalCard(raw, m, observations(m.survival && m.survival.published_max_days || undefined, true)), scoresCard());
  root.replaceChildren(...kids);
}
