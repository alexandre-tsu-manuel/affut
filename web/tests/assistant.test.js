// The conversation with the assistant (static/js/assistantview.js): the safe Markdown, the pure helpers, the Réglages
// section's registration, and a check that no text is ever inserted as HTML. No DOM (a tiny fake document for
// renderMarkdown), no network.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { SECTIONS } from '../static/js/settingsview.js';
import { setLang } from '../static/js/i18n.js';
import { parseMarkdown, parseInline, renderMarkdown, presenceText, pollDelay, mergeMessages, stateText, ago, sendError,
  counterText, isWorking, DELAY, SECTION_INTRO } from '../static/js/assistantview.js';

// ---- a fake document: elements with children, text nodes, attributes; nothing parses HTML
class FakeText { constructor(t) { this.nodeType = 3; this.data = String(t); } get textContent() { return this.data; } }
class FakeEl {
  constructor(tag) { this.nodeType = 1; this.tagName = tag.toUpperCase(); this.childNodes = []; this.attrs = {}; this.className = ''; }
  append(...kids) { for (const k of kids) { assert.ok(k instanceof FakeEl || k instanceof FakeText, 'only nodes are appended'); this.childNodes.push(k); } }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  set textContent(t) { this.childNodes = [new FakeText(t)]; }
  get textContent() { return this.childNodes.map(c => c.textContent).join(''); }
  set innerHTML(_) { throw new Error('innerHTML used'); }
}
const doc = { createElement: t => new FakeEl(t), createTextNode: t => new FakeText(t) };
const tags = n => (n.nodeType === 1 ? [n.tagName.toLowerCase(), ...n.childNodes.flatMap(tags)] : []);
const ALLOWED = new Set(['div', 'p', 'br', 'strong', 'em', 'code', 'pre', 'ul', 'ol', 'li', 'blockquote', 'hr', 'span']);
const render = t => renderMarkdown(t, doc);
const kinds = t => parseMarkdown(t).map(b => b.type);
const plain = nodes => nodes.map(n => n.text ?? (n.children ? plain(n.children) : n.type === 'break' ? '\n' : '')).join('');

// ------------------------------------------------------------------------------------------------ Markdown: blocks
test('paragraphs, single newlines kept as breaks', () => {
  const b = parseMarkdown('Bonjour !\nDeuxième ligne.\n\nAutre paragraphe.');
  assert.deepEqual(b.map(x => x.type), ['paragraph', 'paragraph']);
  assert.deepEqual(b[0].children, [{ type: 'text', text: 'Bonjour !' }, { type: 'break' }, { type: 'text', text: 'Deuxième ligne.' }]);
  assert.deepEqual(parseMarkdown(''), []);
  assert.deepEqual(parseMarkdown(null), []);
  assert.deepEqual(parseMarkdown('\r\n\r\n  \n'), []);
});

test('lists: -, *, +, numbered, interrupting a paragraph, nested by indentation', () => {
  const b = parseMarkdown('Voici :\n- un\n- deux\n\n1. premier\n2) second');
  assert.deepEqual(b.map(x => x.type), ['paragraph', 'list', 'list']);
  assert.equal(b[1].ordered, false);
  assert.deepEqual(b[1].items.map(i => plain(i.children)), ['un', 'deux']);
  assert.equal(b[2].ordered, true);
  assert.equal(b[2].start, 1);
  assert.deepEqual(b[2].items.map(i => plain(i.children)), ['premier', 'second']);
  const n = parseMarkdown('* a\n  * a1\n    1. a1x\n  * a2\n* b\n+ c');
  assert.equal(n.length, 1);
  assert.deepEqual(n[0].items.map(i => plain(i.children)), ['a', 'b', 'c']);
  const sub = n[0].items[0].lists[0];
  assert.deepEqual(sub.items.map(i => plain(i.children)), ['a1', 'a2']);
  assert.equal(sub.items[0].lists[0].ordered, true);
  assert.equal(plain(sub.items[0].lists[0].items[0].children), 'a1x');
  // a list may be interrupted by a blank line and go on
  assert.equal(parseMarkdown('- a\n\n- b').length, 1);
  // a continuation line belongs to its item
  assert.equal(plain(parseMarkdown('- a\n  suite')[0].items[0].children), 'a\nsuite');
  // a number other than 1 at the start of a line inside a paragraph is text (a year, a count)
  assert.deepEqual(kinds('Le bail date de\n2024. Il court encore.'), ['paragraph']);
  assert.equal(parseMarkdown('3. trois\n4. quatre')[0].start, 3);
});

test('deeply nested lists are capped, never a stack overflow', () => {
  const deep = Array.from({ length: 400 }, (_, i) => ' '.repeat(i * 2) + '- niveau ' + i).join('\n');
  const b = parseMarkdown(deep);
  let depth = 0, l = b[0];
  while (l) { depth++; const last = l.items[l.items.length - 1]; l = last && last.lists[0]; }
  assert.ok(depth <= 5, `depth ${depth}`);
  assert.ok(render(deep).textContent.includes('niveau 399'));
  const quotes = '>'.repeat(500) + ' fond';
  assert.ok(render(quotes).textContent.includes('fond'));
});

test('fenced code, headings shown as bold text, quotes, rules', () => {
  const b = parseMarkdown('# Titre\n\n```toml\n[search]\nrent_max = 1500 # **pas du gras**\n```\n\n> cité\n\n---\nfin');
  assert.deepEqual(b.map(x => x.type), ['heading', 'code', 'quote', 'rule', 'paragraph']);
  assert.equal(b[1].lang, 'toml');
  assert.equal(b[1].text, '[search]\nrent_max = 1500 # **pas du gras**');
  const r = render('## Résumé\n```\n<script>alert(1)</script>\n```');
  assert.deepEqual(tags(r), ['div', 'p', 'strong', 'pre', 'code']);
  assert.equal(r.childNodes[1].textContent, '<script>alert(1)</script>');
  // an unclosed fence runs to the end
  assert.equal(parseMarkdown('```\ncode\nencore')[0].text, 'code\nencore');
  // "#hashtag" is not a heading
  assert.deepEqual(kinds('#hashtag'), ['paragraph']);
});

// ------------------------------------------------------------------------------------------------ Markdown: inline
test('bold, italic, code, escapes', () => {
  assert.deepEqual(parseInline('**Compris.** Voici'), [{ type: 'strong', children: [{ type: 'text', text: 'Compris.' }] }, { type: 'text', text: ' Voici' }]);
  assert.deepEqual(parseInline('un *mot* ici'), [{ type: 'text', text: 'un ' }, { type: 'em', children: [{ type: 'text', text: 'mot' }] }, { type: 'text', text: ' ici' }]);
  assert.deepEqual(parseInline('le fichier `criteria-wishlist.md`'), [{ type: 'text', text: 'le fichier ' }, { type: 'code', text: 'criteria-wishlist.md' }]);
  assert.deepEqual(parseInline('`` a ` b ``'), [{ type: 'code', text: 'a ` b' }]);
  assert.deepEqual(parseInline('\\*pas en italique\\*'), [{ type: 'text', text: '*pas en italique*' }]);
  const nested = parseInline('**gras et *italique***');
  assert.equal(nested[0].type, 'strong');
  assert.ok(JSON.stringify(nested).includes('"em"'));
  assert.deepEqual(parseInline('`**pas du gras**`'), [{ type: 'code', text: '**pas du gras**' }]);
  assert.deepEqual(parseInline('snake_case_name et __x__'), [{ type: 'text', text: 'snake_case_name et __x__' }]);
});

test('unbalanced or lonely markers stay literal', () => {
  for (const s of ['**ouvert sans fin', 'fin sans début**', '2 * 3 = 6', '* pas une liste dans le texte', '***', '`seul', 'a ** b', '** **', '*a', 'x*']) {
    const n = parseInline(s);
    assert.equal(plain(n), s, s);
    assert.ok(!JSON.stringify(n).includes('"strong"') || s === '***', s);
  }
  assert.equal(render('**ouvert sans fin').textContent, '**ouvert sans fin');
});

test('links and images are text with their address visible, never <a> or <img>', () => {
  assert.deepEqual(parseInline('[le site](https://example.org/x)'), [{ type: 'link', text: 'le site', url: 'https://example.org/x' }]);
  const r = render('Voir [ici](javascript:alert) et [là](javascript:alert(1)) et ![photo](https://example.org/p.png) et [x](https://example.org/a "titre")');
  assert.ok(tags(r).every(t => ALLOWED.has(t)), tags(r).join(','));
  assert.ok(!tags(r).includes('a') && !tags(r).includes('img'));
  const t = r.textContent;
  assert.match(t, /ici \(javascript:alert\)/);
  assert.match(t, /\[là\]\(javascript:alert\(1\)\)/);           // parentheses in the address: left as typed
  assert.match(t, /\[image : photo\] \(https:\/\/example\.org\/p\.png\)/);
  assert.match(t, /x \(https:\/\/example\.org\/a\)/);
  assert.equal(render('[https://example.org](https://example.org)').textContent, 'https://example.org');
  // no attribute anywhere except an ordered list's numeric start
  const walk = n => (n.nodeType === 1 ? [n.attrs, ...n.childNodes.flatMap(walk)] : []);
  for (const a of walk(render('3. a\n4. b\n\n[t](javascript:x)'))) for (const [k, v] of Object.entries(a)) assert.ok(k === 'start' && /^\d+$/.test(v), `${k}=${v}`);
});

test('hostile HTML is shown as text', () => {
  const hostile = '<script>alert(1)</script>\n<img src=x onerror=alert(1)>\n<b>ceci reste du texte</b>\n<a href="javascript:alert(1)">clic</a>\n<iframe srcdoc="<script>x</script>">';
  const r = render(hostile);
  assert.ok(tags(r).every(t => ALLOWED.has(t)), tags(r).join(','));
  assert.ok(!tags(r).some(t => ['script', 'img', 'b', 'a', 'iframe'].includes(t)));
  assert.equal(r.textContent, hostile.replace(/\n/g, ''));
  assert.ok(r.textContent.includes('<b>ceci reste du texte</b>'));
  // the fake agent's answer (app/tests/fake_agent.py), as the page shows it
  const answer = 'Bonjour ! Vous avez écrit : « test ».\n\n**Compris.** Voici ce que je propose :\n\n- regarder la zone et le budget ;\n- écrire vos critères dans `criteria-wishlist.md`.\n\n<b>ceci reste du texte</b>';
  const a = render(answer);
  assert.deepEqual(tags(a), ['div', 'p', 'p', 'strong', 'ul', 'li', 'li', 'code', 'p']);
  assert.equal(a.childNodes[3].textContent, '<b>ceci reste du texte</b>');
  // control characters are dropped
  assert.equal(render('a\u0000b\u001bc').textContent, 'abc');
});

test('very long input stays fast (no quadratic search)', () => {
  const cases = ['**a '.repeat(30000), 'x *a'.repeat(40000), '`a'.repeat(60000), 'a **b *c '.repeat(20000), '*'.repeat(100000), '`'.repeat(50000) + 'x', '[x]('.repeat(20000), 'a'.repeat(200000), '* x\n'.repeat(20000), '- '.repeat(50000)];
  for (const s of cases) {
    const t0 = Date.now();
    const r = render(s);
    assert.ok(r.childNodes.length > 0);                // stars or dashes alone are a rule, backticks a fence
    assert.ok(Date.now() - t0 < 1500, `${s.slice(0, 8)}…: ${Date.now() - t0} ms`);
  }
});

// ------------------------------------------------------------------------------------------------ helpers
test('state words', () => {
  assert.equal(stateText('pending'), 'en attente');
  assert.equal(stateText('taken'), "l'assistant travaille…");
  assert.equal(stateText('cancelled'), 'arrêté');
  assert.equal(stateText('failed'), 'échec');
  assert.equal(stateText('answered'), '');
  assert.equal(stateText(undefined), '');
});

test('presence in plain words', () => {
  const now = Date.parse('2026-11-26T12:00:00Z');
  assert.deepEqual(presenceText({ enabled: true, presence: { connected: true, mode: 'attached' } }, now), { tone: 'on', title: 'Assistant connecté', detail: 'session ouverte sur le serveur' });
  assert.equal(presenceText({ enabled: true, presence: { connected: true, mode: 'spawned', working_on: 4 } }, now).detail, 'lancé à chaque message · il travaille sur un message');
  const away = presenceText({ enabled: true, presence: { connected: false, last_seen_at: '2026-11-26T11:55:00Z' } }, now);
  assert.equal(away.title, 'Aucun assistant connecté');
  assert.equal(away.detail, 'dernier passage il y a 5 min');
  assert.match(presenceText({ enabled: true, presence: { connected: false, last_seen_at: null } }, now).detail, /aucun passage/);
  assert.equal(presenceText({ enabled: false, presence: { connected: true } }, now).tone, 'off');
  assert.equal(presenceText(null, now).tone, 'away');
  assert.equal(ago('2026-11-26T11:59:30Z', now), "à l'instant");
  assert.equal(ago('2026-11-26T09:00:00Z', now), 'il y a 3 h');
  assert.equal(ago('2026-11-24T12:00:00Z', now), 'il y a 2 jours');
  assert.match(ago('2026-10-01T12:00:00Z', now), /^le 1/);
  assert.equal(ago('pas une date', now), '');
  assert.equal(ago(null, now), '');
});

test('polling: 1 s while working with an assistant, slower otherwise, never while hidden', () => {
  assert.equal(pollDelay({ working: true, connected: true }), DELAY.working);
  assert.equal(DELAY.working, 1000);
  assert.equal(pollDelay({ working: true, connected: false }), DELAY.waiting);
  assert.equal(pollDelay({ working: false, connected: true }), 5000);
  assert.equal(pollDelay({}), 5000);
  assert.equal(pollDelay({ working: true, connected: true, hidden: true }), null);
  assert.equal(pollDelay({ hidden: true }), null);
});

test('merging messages: no duplicate, ordered, states updated', () => {
  const u1 = { id: 1, role: 'user', text: 'a', state: 'pending' };
  let r = mergeMessages([], [u1, { id: 3, role: 'progress', reply_to: 1, text: 'p' }, { id: 2, role: 'user', text: 'b', state: 'pending' }], { 1: 'taken' });
  assert.deepEqual(r.list.map(m => m.id), [1, 2, 3]);
  assert.deepEqual(r.added.map(m => m.id), [1, 2, 3]);
  assert.equal(r.list[0].state, 'taken');
  assert.equal(r.added[0].state, 'taken');
  assert.deepEqual(r.changed, []);
  assert.equal(u1.state, 'pending', 'the input is not changed');
  assert.ok(isWorking(r.list));
  // the same message again (POST then poll): nothing added
  r = mergeMessages(r.list, [{ id: 2, role: 'user', text: 'b', state: 'pending' }], { 1: 'answered', 2: 'cancelled', 99: 'pending' });
  assert.deepEqual(r.added, []);
  assert.deepEqual(r.changed, [1, 2]);
  assert.deepEqual(r.list.map(m => m.state ?? null), ['answered', 'cancelled', null]);
  assert.ok(!isWorking(r.list));
  // a non-user id in states is ignored; junk entries are skipped
  r = mergeMessages(r.list, [null, { id: 'x' }, { id: 4, role: 'assistant', text: 'ok', reply_to: 1 }], { 3: 'pending' });
  assert.deepEqual(r.added.map(m => m.id), [4]);
  assert.deepEqual(r.changed, []);
  assert.deepEqual(mergeMessages(null, null, null), { list: [], added: [], changed: [] });
});

test('send errors in French, the server message first', () => {
  assert.equal(sendError(429, { detail: 'busy', message: '5 messages attendent déjà une réponse.' }), '5 messages attendent déjà une réponse.');
  assert.equal(sendError(413, { detail: 'too_long', max: 4000 }), 'Message trop long : 4000 caractères au plus.');
  assert.match(sendError(409, { detail: 'assistant_off' }), /désactivée/);
  assert.match(sendError(403, null), /propriétaire/);
  assert.match(sendError(0, null), /injoignable/);
  assert.equal(counterText(10, 4000), '');
  assert.equal(counterText(3500, 4000), '3 500 / 4 000');
});

test('the Réglages section « Assistant » is registered before « État »', () => {
  const ids = SECTIONS.map(s => s.id);
  assert.deepEqual(ids.slice(-2), ['assistant', 'etat']);
  const sec = SECTIONS.find(s => s.id === 'assistant');
  assert.equal(sec.title, 'Assistant');
  assert.equal(sec.save, undefined, 'the switch saves by itself');
  assert.match(SECTION_INTRO, /votre propre serveur/);
  assert.match(SECTION_INTRO, /droits de l’utilisateur du serveur/);
  assert.match(SECTION_INTRO, /critères/);
  assert.match(SECTION_INTRO, /n’envoie vos messages nulle part/);
});

test('the panel texts follow the language, the server code gives the send error', async () => {
  const now = Date.parse('2026-11-26T12:00:00Z');
  await setLang('en');
  try {
    assert.equal(stateText('taken'), 'the assistant is working…');
    assert.equal(stateText('answered'), '');
    assert.equal(ago('2026-11-26T09:00:00Z', now), '3 h ago');
    assert.equal(ago('2026-11-24T12:00:00Z', now), '2 days ago');
    assert.equal(ago('2026-10-01T12:00:00Z', now), 'on 1 October 2026');
    assert.deepEqual(presenceText({ enabled: true, presence: { connected: true, mode: 'attached', working_on: 4 } }, now),
      { tone: 'on', title: 'Assistant connected', detail: 'session open on the server · working on a message' });
    assert.equal(presenceText({ enabled: true, presence: { connected: false, last_seen_at: '2026-11-26T11:55:00Z' } }, now).detail, 'last seen 5 min ago');
    assert.equal(sendError(429, { detail: 'busy', max: 5, message: '5 messages attendent déjà une réponse.' }), '5 messages are already waiting for an answer: please wait or stop one.');
    assert.equal(sendError(413, { detail: 'too_long', max: 4000 }), 'Message too long: 4000 characters at most.');
    assert.match(sendError(403, null), /Only an owner/);
    assert.equal(counterText(3500, 4000), '3,500 / 4,000');
    assert.match(renderMarkdown('![a](http://x.test/i.png)', doc).textContent, /^\[image: a\]/);
  } finally { await setLang('fr'); }
  assert.equal(stateText('taken'), "l'assistant travaille…");
  assert.equal(sendError(429, { detail: 'busy', max: 5 }), '5 messages attendent déjà une réponse : patientez ou arrêtez-en un.');
});

test('no text is ever inserted as HTML, no code built from strings', () => {
  const src = readFileSync(new URL('../static/js/assistantview.js', import.meta.url), 'utf8')
    .replace(/^\s*\/\/.*$/gm, '');                                // comments may name what is forbidden
  for (const bad of ['innerHTML', 'outerHTML', 'insertAdjacentHTML', 'document.write', 'eval(', 'new Function', 'createContextualFragment', 'DOMParser', "el('a'", "createElement('a'"]) {
    assert.ok(!src.includes(bad), `assistantview.js uses ${bad}`);
  }
  assert.ok(!/setTimeout\(\s*['"`]/.test(src), 'setTimeout with a string');
  const css = readFileSync(new URL('../static/css/assistant.css', import.meta.url), 'utf8');
  assert.match(css, /prefers-reduced-motion/);
  assert.ok(!/https?:\/\//.test(css), 'no outside resource in the stylesheet');
});
