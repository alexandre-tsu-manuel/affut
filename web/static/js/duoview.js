// One formula per scoring member: the small pieces of page that show the score of the member compared with (the peer:
// information only, never mixed into mine) and the one-time notice shown when my formula stopped depending on the
// answers of the others.
// The arithmetic lives in duo.js (pure, unit-tested); every text here is a text node or a plain attribute.
import { h } from './util.js';
import { S, peer, peers, profileName, stateOf, formulaNotice, settleFormula } from './store.js';
import { score } from './scoring.js';
import { rankChanges } from './questions.js';
import { otherMark } from './duo.js';
import { t } from './i18n.js';
import { bandOf } from './ui.js';

export const otherName = () => { const o = peer(); return o && S.profile ? profileName(o) : null; };
export const myName = () => (S.profile ? profileName(S.profile) : null);
// "d'Alice" / "de Bruno" in French, "Alice's" in English (the French elision reads the name's first letter)
const ofName = n => (n ? t(/^[aeiouyhéèêàâîôûœ]/i.test(n) ? 'duoview.of.vowel' : 'duoview.of.other', { name: n }) : t('duoview.of.none'));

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
  const one = peers().length === 1, of = one ? ofName(otherName()) : t('duoview.of.others');
  const pool = S.groups.filter(g => g.status !== 'removed' && stateOf(g).status !== 'ecarte' && !g.result.cut), by = new Map(pool.map(g => [g.key, g]));
  const rc = rankChanges(pool.map(g => ({ key: g.key, before: score(g.l, n.before).score, after: g.result.score })));
  const line = x => { const g = by.get(x.key), cls = x.delta > 0 ? 'up' : x.delta < 0 ? 'down' : '';
    return h('li', {}, h('button', { class: 'qs-rank', type: 'button', 'data-key': x.key, onclick: () => openDetails(g) }, h('b', { text: x.rank }), h('span', { class: 'qs-rank-txt', text: describe(g) }),
      h('span', { class: 'qs-delta ' + cls, text: x.entered ? t('duoview.entered', { was: String(x.was) }) : x.delta > 0 ? `▲ ${x.delta}` : x.delta < 0 ? `▼ ${-x.delta}` : '=' }))); };
  let busy = false;
  const close = undo => async () => {
    if (busy) return; busy = true;
    try { await settleFormula(undo); toast(undo ? t('duoview.toast.undone') : t('duoview.toast.kept')); }
    catch { toast(t('duoview.toast.failed'), { error: true }); busy = false; return; }
    done();
  };
  return h('section', { class: 'fnotice', id: 'formula-notice', role: 'region', 'aria-labelledby': 'fnotice-title' },
    h('h2', { id: 'fnotice-title', text: t('duoview.title', { me: myName(), of }) }),
    h('p', { text: t(one ? 'duoview.body.one' : 'duoview.body.many', { of }) }),
    h('div', { class: 'fnotice-btns' }, h('button', { class: 'btn primary', type: 'button', id: 'fnotice-ok', text: t('duoview.ok'), onclick: close(false) }),
      h('button', { class: 'btn', type: 'button', id: 'fnotice-undo', text: t('duoview.undo'), title: t('duoview.undoTitle'), onclick: close(true) })),
    rc.top.length ? h('details', { class: 'fold', id: 'fnotice-top', open: true }, h('summary', { text: rc.moved ? t('duoview.top.moved', { n: rc.moved }) : t('duoview.top.none') }),
      h('ol', { class: 'qs-top10', id: 'fnotice-top10' }, rc.top.map(line)),
      rc.out.length ? h('p', { class: 'dim', id: 'fnotice-out', text: t('duoview.out', { n: rc.out.length, items: rc.out.map(x => t('duoview.outItem', { what: describe(by.get(x.key)), was: String(x.was), rank: String(x.rank) })).join(t('duoview.sep')) }) }) : null) : null);
}
