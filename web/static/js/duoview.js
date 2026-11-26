// One formula per scoring member: the small pieces of page that show the score of the member compared with (the peer:
// information only, never mixed into mine) and the one-time notice shown when my formula stopped depending on the
// answers of the others.
// The arithmetic lives in duo.js (pure, unit-tested); every text here is a text node or a plain attribute.
import { h } from './util.js';
import { S, peer, peers, profileName, stateOf, formulaNotice, settleFormula } from './store.js';
import { score } from './scoring.js';
import { rankChanges } from './questions.js';
import { otherMark } from './duo.js';
import { deName } from './filters.js';
import { bandOf } from './ui.js';

export const otherName = () => { const o = peer(); return o && S.profile ? profileName(o) : null; };
export const myName = () => (S.profile ? profileName(S.profile) : null);

// "Chloé : 71" beside the lens member's ring (card, favourite card, detail). Hidden when there is no other score.
export function markBox() {
  const dot = h('i', { class: 'omark-dot', 'aria-hidden': 'true' }), txt = h('span');
  const el = h('span', { class: 'omark', hidden: true }, dot, txt);
  const set = g => {
    const m = otherMark(g.other, otherName());
    el.hidden = !m; if (!m) return;
    txt.textContent = m.text; el.title = m.title; el.classList.toggle('cut', m.cut);
    el.dataset.other = m.cut ? 'cut' : String(m.score);
    dot.style.background = m.cut ? '' : `var(--sc${bandOf(m.score)})`;
  };
  return { el, set };
}

// One-time notice of the active profile: "ta formule ne dépend plus des réponses de l'autre", the ten first flats with
// the formula recomputed from ITS answers alone against their rank with the copy of the shared one, an undo to that copy.
// describe(g): a short text for a flat; openDetails(g); done(): called after either button (the page redraws).
// Returns null when there is nothing to say.
export function noticeEl({ describe, openDetails, done, toast }) {
  const n = formulaNotice(); if (!n) return null;
  const other = peers().length === 1 ? otherName() : 'des autres membres';
  const pool = S.groups.filter(g => g.status !== 'removed' && stateOf(g).status !== 'ecarte' && !g.result.cut), by = new Map(pool.map(g => [g.key, g]));
  const rc = rankChanges(pool.map(g => ({ key: g.key, before: score(g.l, n.before).score, after: g.result.score })));
  const line = t => { const g = by.get(t.key), cls = t.delta > 0 ? 'up' : t.delta < 0 ? 'down' : '';
    return h('li', {}, h('button', { class: 'qs-rank', type: 'button', 'data-key': t.key, onclick: () => openDetails(g) }, h('b', { text: t.rank }), h('span', { class: 'qs-rank-txt', text: describe(g) }),
      h('span', { class: 'qs-delta ' + cls, text: t.entered ? `entre, était ${t.was}e` : t.delta > 0 ? `▲ ${t.delta}` : t.delta < 0 ? `▼ ${-t.delta}` : '=' }))); };
  let busy = false;
  const close = undo => async () => {
    if (busy) return; busy = true;
    try { await settleFormula(undo); toast(undo ? 'Formule d\'avant rétablie, pour toi seul. Celle de tes réponses reste proposée dans Questions, Bilan.' : 'C\'est noté : ta formule est la tienne.'); }
    catch { toast("L'enregistrement a échoué. Vérifie la connexion puis réessaie.", { error: true }); busy = false; return; }
    done();
  };
  return h('section', { class: 'fnotice', id: 'formula-notice', role: 'region', 'aria-labelledby': 'fnotice-title' },
    h('h2', { id: 'fnotice-title', text: `${myName()}, ta formule ne dépend plus des réponses ${other.startsWith('des ') ? other : deName(other)}` }),
    h('p', { text: `Chacun a maintenant son propre score : poids, courbes, goûts et seuils éliminatoires. La tienne a été recalculée à partir de tes réponses seules ; ${peers().length === 1 ? `celle ${deName(other)}, à partir des siennes` : 'celles des autres, à partir des leurs'}. Plus aucune moyenne entre vous : vous vous mettez d'accord entre vous, hors de la page.` }),
    h('div', { class: 'fnotice-btns' }, h('button', { class: 'btn primary', type: 'button', id: 'fnotice-ok', text: 'Compris, garder ma formule', onclick: close(false) }),
      h('button', { class: 'btn', type: 'button', id: 'fnotice-undo', text: "Revenir à la formule d'avant", title: 'La copie de la formule que vous partagiez ; elle reste à toi seul', onclick: close(true) })),
    rc.top.length ? h('details', { class: 'fold', id: 'fnotice-top', open: true }, h('summary', { text: rc.moved ? `Tes 10 premières annonces : ${rc.moved} ${rc.moved > 1 ? 'changent' : 'change'} de rang` : 'Tes 10 premières annonces : aucune ne change de rang' }),
      h('ol', { class: 'qs-top10', id: 'fnotice-top10' }, rc.top.map(line)),
      rc.out.length ? h('p', { class: 'dim', id: 'fnotice-out', text: `Sort${rc.out.length > 1 ? 'ent' : ''} des 10 premières : ${rc.out.map(x => `${describe(by.get(x.key))} (${x.was}e, devient ${x.rank}e)`).join(' ; ')}.` }) : null) : null);
}
