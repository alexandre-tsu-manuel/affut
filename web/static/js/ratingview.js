// The contact rating of a flat, out of 5: ONE rating common to the household (store.js, contact.js). A compact row of
// five steps, used on the cards, the favourite cards and the detail. One click sets, a click on the current value clears; the arrow keys move inside the control.
// Setting a rating updates the card where it is (store.js emits 'state' with the flat): nothing is rebuilt or moved.
// Every text is a text node or a plain attribute.
import { h } from './util.js';
import { S, on, ratingOfGroup, setRating, profileName, initial, canWrite, memberClass, scorers } from './store.js';
import { MAX_RATING, nextRating, stepRating, ratedWords } from './contact.js';
import { toast } from './ui.js';

const live = new Set();
function syncAll(match) {
  const now = Date.now();
  for (const c of live) {
    if (!c.el.isConnected && now - c.born > 8000) { live.delete(c); continue; }       // a card rebuilt since: its control is gone
    if (!match || match(c)) c.sync();
  }
}
on('state', g => syncAll(g && g.key ? c => c.g.key === g.key : null));
on('profile', () => syncAll());

// Change the rating as a person does it from a control. A change of an existing rating (whoever gave it: it is
// shared) offers to undo it; the rating then comes back with its date (signed by the member who undoes: the server
// takes the author from the session).
// "pour vous deux", "pour tout le foyer", or nothing alone in the household.
const forAll = () => { const n = scorers().length; return n > 2 ? ', pour tout le foyer' : n === 2 ? ', pour vous deux' : ''; };
const commonTo = () => { const n = scorers().length; return n > 2 ? ', commune au foyer' : n === 2 ? ', commune à vous deux' : ''; };
export async function rate(g, value) {
  g = g.base || g;
  const before = ratingOfGroup(g), was = before ? before.rating : 0;
  if (value === was) return;
  if (!(await setRating(g, value))) return;
  if (was) {
    const by = before.profile && before.profile !== S.me ? ` (${profileName(before.profile)} avait mis ${was})` : '';
    toast(value ? `Note passée de ${was} à ${value} sur ${MAX_RATING}${forAll()}${by}.` : `Note effacée${forAll()}${by}.`,
      { action: 'Annuler', onAction: () => setRating(g, was, { at: before.at }) });
  }
}

// full: the line "noté 4/5 par Chloé, hier" beside the steps (detail, queue); otherwise the initial of who rated last,
// in a slot of fixed width (a card: no layout jump).
export function ratingControl(g, { full = false, fk = null } = {}) {
  g = g.base || g;
  const steps = [];
  for (let n = 1; n <= MAX_RATING; n++) {
    const b = h('button', { class: 'rate-b', type: 'button', role: 'radio', 'data-n': n, 'data-fk': fk ? `${fk}:${n}` : null, 'aria-label': `${n} sur ${MAX_RATING}` }, h('span', { 'aria-hidden': 'true', text: '★' }));
    b.addEventListener('click', e => { e.stopPropagation(); rate(g, nextRating(cur(), n)); });
    steps.push(b);
  }
  const ro = !canWrite();
  if (ro) for (const b of steps) { b.disabled = true; b.tabIndex = -1; }
  const box = h('span', { class: 'rate-steps' + (ro ? ' ro' : ''), role: ro ? 'img' : 'radiogroup', 'aria-label': `Note de contact sur ${MAX_RATING}${commonTo()}` }, steps);
  const who = full ? h('span', { class: 'rate-who' }) : h('i', { class: 'ini rate-ini', 'aria-hidden': 'true' });
  const el = h('span', { class: 'rate' + (full ? ' full' : '') }, box, who);
  const cur = () => { const r = ratingOfGroup(g); return r ? r.rating : 0; };
  const focusAt = v => { const b = steps[Math.max(1, v) - 1]; if (b) b.focus({ preventScroll: true }); };
  box.addEventListener('keydown', e => {
    const v = cur();
    let next = null;
    if (e.key === 'ArrowRight' || e.key === 'ArrowUp') next = stepRating(v, 1);
    else if (e.key === 'ArrowLeft' || e.key === 'ArrowDown') next = stepRating(v, -1);
    else if (e.key === 'Home' || e.key === 'Delete' || e.key === 'Backspace' || e.key === '0') next = 0;
    else if (e.key === 'End') next = MAX_RATING;
    else if (/^[1-5]$/.test(e.key)) next = +e.key;
    if (next === null || ro) return;
    e.preventDefault(); e.stopPropagation();
    if (next !== v) rate(g, next);
    focusAt(next);
  });
  const sync = () => {
    el.hidden = S.contactOff;
    if (S.contactOff) return;
    const r = ratingOfGroup(g), v = r ? r.rating : 0, name = r && r.profile ? profileName(r.profile) : null;
    const words = ratedWords(r, name, new Date());
    el.dataset.rating = String(v); el.classList.toggle('set', v > 0);
    steps.forEach((b, i) => {
      const n = i + 1;
      b.classList.toggle('on', n <= v);
      b.setAttribute('aria-checked', n === v ? 'true' : 'false');
      b.tabIndex = ro ? -1 : (v ? n === v : n === 1) ? 0 : -1;
      b.title = ro ? '' : n === v ? `${n} sur ${MAX_RATING} : cliquer pour effacer la note` : `Noter ${n} sur ${MAX_RATING}${commonTo() ? ` (note${commonTo().slice(1)})` : ''}`;
    });
    box.title = v ? `Note de contact : ${words}` : '';
    if (full) { who.textContent = v ? words : 'pas encore notée'; who.className = `rate-who${v && r.profile ? ` by-member ${memberClass(r.profile)}` : ''}`; }
    else {
      who.textContent = v && r.profile ? initial(r.profile) : '';
      who.className = `ini rate-ini${v && r.profile ? ` ${memberClass(r.profile)}` : ''}`;
      who.classList.toggle('me', !!v && r.profile === S.profile);
      who.classList.toggle('none', !(v && r.profile));
      who.title = v ? `Note de contact : ${words}` : '';
    }
  };
  const c = { el, g, sync, born: Date.now() };
  live.add(c); sync();
  return el;
}
