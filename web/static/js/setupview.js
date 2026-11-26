// First-run wizard (lot G): it opens on the conversation with the household's assistant (assistantview.js,
// docs/ARCHITECTURE.md §14); five short form steps that write the same settings as the Réglages page, then setup.done,
// stay one link away (« Je préfère remplir les réglages moi-même ») and work without any agent.
// Lot B opens it when api/household says setup.done is false and the member can change the settings:
//   const m = await import('./setupview.js');
//   if (m.shouldOpen(household, me)) m.mount(root, { household, me, reload, close });
// `close()` (optional) is called when the wizard ends or is put off (« Je réglerai plus tard »): access to the rest of
// the application is never blocked. Put off, it does not open again in this tab (sessionStorage).
// Every text goes through textContent / setAttribute (never as HTML). Nothing touches the DOM at import time.
import { el, add, fill, field, input, makeCtx, loadStyle, showErrors, budgetEditor, zoneEditor, criteriaEditor, destinationForm,
  statusMessage, MODE_TEXT, ZONE_TEXT, ACCOUNT_HREF, MAX_DESTINATIONS, fmtNum } from './settingsview.js';

export const LATER_KEY = 'appart.setup.later';
export const STEPS = [
  { id: 'foyer', title: 'Le foyer' },
  { id: 'zone', title: 'Zone et budget' },
  { id: 'destinations', title: 'Destinations' },
  { id: 'criteres', title: 'Critères' },
  { id: 'recap', title: 'Récapitulatif' },
];

function storage() { try { return window.sessionStorage; } catch { return null; } }
export function putOff(store = storage()) { try { store && store.setItem(LATER_KEY, '1'); } catch { /* private mode */ } }
export function isPutOff(store = storage()) { try { return !!(store && store.getItem(LATER_KEY)); } catch { return false; } }
// Whether lot B should open the wizard: setup not done, a member who may change the settings, not put off in this tab.
export function shouldOpen(household, me, store = storage()) {
  const done = !!(household && household.setup && household.setup.done);
  const can = !!(me && me.capabilities && me.capabilities.settings);
  return !!household && !done && can && !isPutOff(store);
}

// One line per subject for the last step.
export function summary(settings, destinations) {
  const s = settings, z = s.search.zone, b = s.budget, buy = s.search.kind === 'buy';
  let zone = ZONE_TEXT[''];
  if (z && z.kind === 'isochrone') zone = `${z.minutes} min autour de « ${(destinations.find(d => d.id === z.destination) || {}).label || z.destination} »`;
  else if (z && z.kind === 'departments') zone = `départements ${z.codes.join(', ')}`;
  else if (z && z.kind === 'communes') zone = `${z.insee.length} commune${z.insee.length > 1 ? 's' : ''}`;
  else if (z && z.kind === 'radius') zone = `${fmtNum(z.km)} km autour de ${fmtNum(z.lat)} ; ${fmtNum(z.lon)}`;
  const budget = [buy ? (b.price_max != null ? `prix de ${fmtNum(b.price_max)} € au plus` : null) : b.rent_max != null ? `${b.rent_max} € / mois au plus` : null, b.surface_min != null ? `${fmtNum(b.surface_min)} m² au moins` : null,
    b.rooms_min != null ? `${b.rooms_min} pièce${b.rooms_min > 1 ? 's' : ''} au moins` : null].filter(Boolean).join(', ') || 'aucun plafond';
  return [
    ['Foyer', s.name],
    ['Zone', zone],
    ['Budget', budget + (!buy && s.search.furnished ? ' · meublés acceptés' : '') + (!buy && s.search.shared ? ' · colocation acceptée' : '')],
    ['Destinations', destinations.length ? destinations.map(d => `${d.label} (${(MODE_TEXT[d.mode] || d.mode).toLowerCase()})`).join(', ') : 'aucune'],
    ['Critères ajoutés', s.criteria.enabled.length ? String(s.criteria.enabled.length) : 'aucun'],
  ];
}

export async function mount(root, { household = null, me = null, reload = null, close = null } = {}) {
  loadStyle();
  fill(root, el('div', { class: 'setup' }, el('p', { class: 'dim', text: 'Chargement…' })));
  const ctx = await makeCtx({ household, me, reload });
  const [ok] = await Promise.all([ctx.loadSettings(), ctx.loadHousehold(), ctx.loadStatus()]);
  if (!ok) { fill(root, el('div', { class: 'setup' }, el('p', { class: 'set-status bad', text: ctx.error }))); return ctx; }
  let step = 0;
  const finish = async (later) => {
    if (later) putOff();
    fill(root);
    try { if (typeof reload === 'function') await reload(); } catch { /* the page is still usable */ }
    if (typeof close === 'function') close(later ? 'later' : 'done');
  };
  const draw = () => {
    const sid = STEPS[step].id;
    const status = el('p', { class: 'set-status', hidden: true, 'aria-live': 'polite' });
    const card = el('div', { class: 'setup-card', 'data-step': sid });
    let apply = null;                                                    // the step's settings change (null: none)
    add(card, el('h2', { text: `${step + 1}. ${STEPS[step].title}` }));
    if (sid === 'foyer') {
      const name = input({ value: ctx.settings.name, maxlength: 80, name: 'name' });
      const members = ctx.members();
      add(card, el('p', { text: 'Quelques réglages pour commencer ; tout se modifie ensuite dans la page Réglages.' }),
        field('Nom du foyer', name, { path: 'name' }),
        el('div', { class: 'set-members' }, el('span', { class: 'set-label', text: 'Membres du foyer' }),
          el('ul', {}, members.map(m => el('li', {}, el('span', { class: `set-dot m${(m.color ?? 0) % 8}` }), el('span', { text: m.name })))),
          el('p', { class: 'set-hint' }, 'Les autres membres attendus (conjoint, colocataire…) se rejoignent par une invitation, depuis ', el('a', { href: ACCOUNT_HREF, text: 'Mon compte' }), '.')));
      apply = t => { t.name = name.value.trim(); return t.name ? [] : [{ path: 'name', message: 'Donnez un nom au foyer.' }]; };
    } else if (sid === 'zone') {
      // a household that buys: no rent fields (lot H); its price and financing are set in Réglages, « Louer ou acheter »
      const buy = !!(ctx.settings.search && ctx.settings.search.kind === 'buy');
      const zone = zoneEditor(ctx, ctx.settings), budget = budgetEditor(ctx, ctx.settings, { withPpm: false, rent: !buy });
      add(card, el('p', { class: 'set-hint', text: 'La zone limite la collecte. Pour un temps de trajet autour d’une destination, ajoutez-la à l’étape suivante puis revenez ici, ou choisissez-la plus tard dans les Réglages.' }),
        zone.el, el('h3', { text: 'Budget' }), buy ? el('p', { class: 'set-hint', text: 'Le prix maximal et le financement se règlent dans les Réglages, section « Louer ou acheter ».' }) : null, budget.el);
      apply = t => [...zone.apply(t), ...budget.apply(t)];
    } else if (sid === 'destinations') {
      const dests = ctx.destinations();
      add(card, el('p', { text: 'Les lieux où vous vous rendez souvent (travail, école) : leurs temps de trajet comptent dans la note des annonces.' }),
        dests.length ? el('ul', { class: 'set-list' }, dests.map(d => el('li', {}, el('span', { text: d.label }), el('span', { class: 'dim', text: MODE_TEXT[d.mode] || d.mode })))) : el('p', { class: 'dim', text: 'Aucune destination pour l’instant.' }));
      if (dests.length < MAX_DESTINATIONS) {
        add(card, el('h3', { text: dests.length ? 'Ajouter une autre destination' : 'Ajouter une destination' }),
          destinationForm(ctx, null, { compact: true, onDone: async () => { await ctx.changed('destinations'); draw(); } }));
      }
    } else if (sid === 'criteres') {
      const ed = criteriaEditor(ctx, ctx.settings);
      // the optional core criteria of the registry (api/household); a household's own tastes are its custom criteria
      add(card, el('p', { text: 'Des critères facultatifs à ajouter aux critères de base (coût, surface, trajets, calme…).' }), ed.el,
        el('p', { class: 'set-hint', id: 'setup-own-criteria', text: 'Ce qui compte en plus pour votre foyer s’ajoute ensuite dans les Réglages, bloc « Vos critères » : vous le décrivez avec vos mots.' }));
      apply = ed.apply;
    } else {
      add(card, el('p', { text: 'Voici ce qui est réglé. « Terminer » ouvre l’application ; tout reste modifiable dans les Réglages.' }),
        el('ul', { class: 'setup-sum' }, summary(ctx.settings, ctx.destinations()).map(([k, v]) => el('li', {}, el('span', { text: k }), el('span', { text: v })))));
      apply = t => { t.setup.done = true; return []; };
    }
    const back = step > 0 ? el('button', { type: 'button', class: 'btn ghost', text: 'Retour', onclick: () => { step -= 1; draw(); } }) : null;
    const next = el('button', { type: 'submit', class: 'btn primary', text: sid === 'recap' ? 'Terminer' : 'Suivant' });
    // the step's own form holds only its buttons (a destination form of the step is a form of its own, never nested)
    const actions = el('form', { class: 'set-form', novalidate: true }, status, el('div', { class: 'set-actions' }, back, el('span', { class: 'set-spacer' }), next));
    add(card, actions);
    card.addEventListener('keydown', e => { if (e.key === 'Enter' && e.target.matches('input[type=text]') && !e.target.closest('.set-dest, .set-search')) { e.preventDefault(); actions.requestSubmit(); } });
    actions.addEventListener('submit', async e => {
      e.preventDefault();
      if (apply) {
        next.disabled = true;
        const r = await ctx.saveSettings(apply);
        next.disabled = false;
        if (!r.ok) {
          if (r.errors) { showErrors(card, r.errors, status); if (!status.textContent) { status.textContent = 'Corrigez les champs signalés.'; status.hidden = false; } }
          else { status.textContent = r.message || statusMessage(0); status.hidden = false; status.className = 'set-status bad'; }
          return;
        }
      }
      if (sid === 'recap') { await finish(false); return; }
      step += 1;
      draw();
    });
    const later = el('button', { type: 'button', class: 'setup-later', text: 'Je réglerai plus tard', onclick: () => finish(true) });
    fill(root, el('div', { class: 'setup', role: 'region', 'aria-label': 'Première installation' },
      el('div', { class: 'setup-head' }, el('h1', { text: 'Bienvenue dans Affût' }), later),
      el('ol', { class: 'setup-steps', 'aria-label': `Étape ${step + 1} sur ${STEPS.length}` }, STEPS.map((s, i) => el('li', { class: i < step ? 'done' : i === step ? 'now' : '', title: s.title }))),
      card));
    const first = card.querySelector('input, select, textarea');
    if (first && step > 0) first.focus({ preventScroll: true });
  };
  // the conversation first; the form steps on request, or when the chat module is missing
  let chat = null;
  const showForm = () => { if (chat) { chat.destroy(); chat = null; } draw(); };
  const talk = async () => {
    let mod = null;
    try { mod = await import('./assistantview.js'); } catch { mod = null; }
    if (!mod || typeof mod.mountChat !== 'function') { draw(); return; }
    const box = el('div', { class: 'setup-chat' });
    const done = el('button', { type: 'button', class: 'btn ghost', id: 'setup-chat-done', text: 'J’ai fini avec l’assistant',
      onclick: async () => {
        done.disabled = true;
        const r = await ctx.saveSettings(t => { t.setup.done = true; return []; });
        done.disabled = false;
        if (r.ok) await finish(false);
      } });
    const later = el('button', { type: 'button', class: 'setup-later', text: 'Je réglerai plus tard', onclick: () => { if (chat) chat.destroy(); finish(true); } });
    fill(root, el('div', { class: 'setup', role: 'region', 'aria-label': 'Première installation' },
      el('div', { class: 'setup-head' }, el('h1', { text: 'Bienvenue dans Affût' }), later),
      box, el('div', { class: 'set-actions' }, el('span', { class: 'set-spacer' }), done)));
    chat = mod.mountChat(box, { me, intro: true, fallback: { text: 'Je préfère remplir les réglages moi-même', onClick: showForm } });
  };
  await talk();
  return ctx;
}
