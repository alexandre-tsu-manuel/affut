// A deterministic set of listings and stored formulas for the non-regression test of the notes (scoring.test.js,
// "graine"): every field the scoring reads, known and unknown, with formulas that use curves, likes, cuts, other
// periods and older shapes. Seeded PRNG: the same corpus on every run. No import of scoring.js here.

function mulberry32(a) {
  return () => {
    a |= 0; a = (a + 0x6D2B79F5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export const HUBS = ['Châtelet-les-Halles', 'La Défense', 'Charles de Gaulle-Étoile', 'Auber/Saint-Lazare', 'Gare du Nord'];

export function listings(n = 100, seed = 20261125) {
  const r = mulberry32(seed);
  const pick = arr => arr[Math.floor(r() * arr.length)];
  const maybe = (p, f) => (r() < p ? f() : undefined);
  const num = (lo, hi, dec = 0) => { const v = lo + r() * (hi - lo); const k = 10 ** dec; return Math.round(v * k) / k; };
  const range = (lo, hi) => { const mid = num(lo, hi, 1), d = num(0, 6, 1); return { lo: Math.max(1, mid - d), mid, hi: mid + d }; };
  const out = [];
  for (let i = 0; i < n; i++) {
    const l = { id: i + 1 };
    // rent and cost
    const basis = pick(['cc', 'cc', 'hc', null]);
    const rent = num(800, 2600);
    l.rent = rent; l.rent_basis = basis;
    if (basis === 'cc') maybe(0.5, () => { l.rent_cc = rent; });
    if (basis === 'hc') { l.rent_hc = rent; maybe(0.6, () => { l.rent_cc_estimate = rent + num(40, 250); }); }
    maybe(0.6, () => { l.energy_cost_month = num(20, 220); });
    maybe(0.4, () => { l.total_cost_month = rent + num(0, 400); l.total_cost_complete = r() < 0.7; });
    // size
    maybe(0.92, () => { l.surface = num(30, 120, pick([0, 1])); });
    maybe(0.5, () => { l.surface_eff = (l.surface ?? 70) - num(-3, 12, 1); });
    maybe(0.9, () => { l.rooms = pick([1, 2, 3, 3, 4, 5]); });
    maybe(0.6, () => { l.bedrooms = pick([0, 1, 2, 3]); });
    l.furnished = pick([true, false, false, false, null]);
    // journeys
    maybe(0.85, () => { l.drive = { ...range(5, 70), estimate: r() < 0.5 }; });
    maybe(0.8, () => {
      const p = { complete: r() < 0.8 };
      maybe(0.75, () => {
        p.hubs = {};
        for (const h of HUBS) {
          if (r() < 0.15) continue;
          const md = {};
          for (const mode of ['walk', 'bike']) {
            if (r() < 0.2) continue;
            md[mode] = {};
            for (const per of ['offpeak', 'peak']) if (r() < 0.9) md[mode][per] = { min: range(15, 80), line: pick(['RER A', 'Ligne L', 'Métro 1']) };
          }
          p.hubs[h] = md;
        }
      });
      maybe(0.6, () => {
        const one = () => { const min = num(18, 85); const o = { min };
          maybe(0.5, () => { o.plan = min - num(0, 8); });
          maybe(0.4, () => { o.scored = min + num(1, 10); o.bus = pick([1, 2]); });
          maybe(0.4, () => { o.bike = min - num(-5, 15); });
          maybe(0.7, () => { o.via = `${num(2, 15)} min à pied, ${pick(['RER A Ouest', 'bus 12', 'Ligne L Nord'])}`; });
          return o; };
        p.door = { offpeak: r() < 0.9 ? one() : null, peak: r() < 0.8 ? one() : null };
        maybe(0.2, () => { p.door.approx = true; });
      });
      l.paris = p;
    });
    // housing
    l.parking = pick(['yes', 'no', 'optional', 'nearby', undefined, null]);
    const od = r();
    if (od < 0.45) l.outdoor = { kind: pick(['jardin', 'terrasse', 'balcon', 'loggia', null, 'inconnu']), m2: maybe(0.5, () => num(2, 60)) ?? null,
      ground_floor: r() < 0.3, private: r() < 0.5, enclosed: r() < 0.4, cat_safe: r() < 0.4 };
    else if (od < 0.75) { l.terrace = pick([true, false, null]); l.balcony = pick([true, false, null]); }
    maybe(0.7, () => {
      const y = {};
      maybe(0.7, () => { y.bedroom_count = pick([0, 1, 2, 3]); });
      maybe(0.5, () => { y.main_bedroom_m2 = num(6, 18, 1); });
      maybe(0.5, () => { y.bedroom_cupboard = pick([true, false, null]); });
      maybe(0.6, () => { y.living_m2 = num(12, 40); });
      maybe(0.5, () => { y.office_room = pick([true, false, null]); });
      maybe(0.6, () => { y.wc_separate = pick([true, false, null]); });
      maybe(0.3, () => { y.wc_count = pick([1, 2]); });
      l.layout = y;
    });
    maybe(0.7, () => { l.summer = { ac: r() < 0.15, ac_kind: pick(['pac_reversible', 'clim']), top_floor: pick([true, false, null]), through: pick([true, false, null]), shutters: pick([true, false, null]) }; });
    l.dpe = pick(['A', 'B', 'C', 'D', 'E', 'F', 'G', null, 'Z']);
    maybe(0.3, () => { l.capped = { kind: pick(['intermediate', 'mention', 'none', null]) }; });
    maybe(0.4, () => { l.cap = { max_hc: num(900, 2200) }; });
    maybe(0.8, () => {
      const a = {};
      const k = r();
      if (k < 0.3) { a.score = num(0, 1, 3); a.basis = pick([undefined, 'partiel', 'texte', 'regle', 'programme']); if (a.basis === 'programme') a.lots = pick([undefined, 3, 7]); }
      maybe(0.5, () => { a.parquet = pick(['yes', 'no', null]); });
      maybe(0.5, () => { a.renovated_or_recent = pick(['yes', 'no', null]); });
      maybe(0.4, () => { a.floor = pick(['carrelage', 'parquet', 'moquette']); });
      l.aesthetic = a;
    });
    maybe(0.6, () => { l.year_built = Math.round(num(1900, 2024)); });
    maybe(0.85, () => {
      const ar = {};
      maybe(0.7, () => { ar.safety = { violence: maybe(0.8, () => ({ ratio: num(0.2, 2, 2), band: pick([undefined, 'low', 'mid', 'high']) })) ?? null, property: maybe(0.8, () => ({ ratio: num(0.2, 2, 2) })) ?? null }; });
      maybe(0.7, () => { ar.supermarket = { walk_min: num(1, 30, 1), kind: pick(['supermarket', 'superette', 'hyper']) }; });
      maybe(0.4, () => { ar.superette = { walk_min: num(1, 20, 1) }; });
      maybe(0.7, () => { ar.pharmacy = { walk_min: num(1, 30, 1) }; });
      l.area = ar;
    });
    maybe(0.8, () => { l.floor = pick([0, 0, 1, 2, 3, 4, 5, 8]); });
    l.cellar = pick([true, false, null, undefined]);
    maybe(0.15, () => { l.employer_scheme = pick(['reserved', 'probable']); maybe(0.6, () => { l.employer_scheme_reason = pick(['Réservé aux salariés', 'Barème Foncière Logement']); }); });
    out.push(l);
  }
  return out;
}

// Stored formulas (what a member saved), each read through mergeSettings: defaults, curves, likes, cuts, periods.
export function formulas() {
  return [
    {},
    { weights: { drive: 10, paris: 25, cost: 20, surface: 9, layout: 3, parking: 0, summer: 9, outdoor: 5, aesthetic: 6, capped: 4, safety: 3, supermarket: 4, pharmacy: 2 },
      range: 'central', paris: { period: 'peak' } },
    { range: 'optimistic', paris: { period: 'average', wait: 'planned', bus_penalty: false, full: 20, zero: 70 }, drive: { plateau: 15, exponent: 1.5 } },
    { drive: { curve: [[10, 1], [30, 0.6], [50, 0]] }, paris: { curve: [[20, 1], [45, 0.4], [70, 0]] }, surface: { curve: [[50, 0], [70, 0.8], [90, 1]] },
      cost: { curve: [[1000, 1], [1600, 0.5], [2300, 0]] }, supermarket: { curve: [[3, 1], [15, 0.2]] }, pharmacy: { curve: [[2, 1], [25, 0]] },
      likes: { ground_floor: -8, top_floor: 5, high_floor: 3, cellar: 2, tiles: -4 } },
    { cuts: { paris: { on: true, max: 40 }, parking: { on: true }, outdoor: { on: true }, wc: { on: true }, office: { on: true }, supermarket: { on: true, max: 12 },
      ground_floor: { on: true }, top_floor: { on: false }, high_floor: { on: true }, employer: { on: false }, employer_probable: { on: false } } },
    { paris: { hubs: { 'Châtelet-les-Halles': 1, 'La Défense': 2, 'Gare du Nord': 0.5 } }, range: 'optimistic' },
    { version: 3, weights: { drive: 50, paris: 0, cost: 1 } },
    { layout: { bedroom: 0.3, sofa: 0.25, office: 0.25, wc: 0.2 }, outdoor: { cat_safe: 0.9, garden: 0.6 }, summer: { top_floor: -0.4 },
      cuts: { rent: { on: true, max: 1500 }, surface: { on: false, min: 65 }, drive: { on: true, max: 30, margin: 0 }, ppm: { on: false } } },
    { weights: { drive: 0, paris: 0, cost: 30, surface: 10, layout: 10, parking: 10, summer: 10, outdoor: 10, aesthetic: 10, capped: 10, safety: 0, supermarket: 0, pharmacy: 0 } },
  ];
}
