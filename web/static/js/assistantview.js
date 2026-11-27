// The conversation with the household's assistant (docs/ARCHITECTURE.md §14; server side: dash/assistant_api.py,
// appart/assistant.py). Owner only. The owner writes here; a coding agent running on the server reads the queue and
// answers (attached: `python -m appart assistant wait/say/reply`, or spawned by `assistant serve`).
//
//   mount(root, { household, me, reload })      the full panel (accountview.js openModule('assistant', ctx))
//   mountChat(root, { compact, intro, title, fallback, api, me })  the same chat, embeddable (first-run wizard)
//     -> { destroy(), refresh(), ready, root }                       destroy() stops the polling
//   parseMarkdown(text) / renderMarkdown(text, doc)                   a small SAFE Markdown: data, then text nodes
//   presenceText, pollDelay, mergeMessages, stateText, ago, sendError  pure helpers (web/tests/assistant.test.js)
//
// It also registers the Réglages section « Assistant » (before « État ») at import, like dealview.js: a dynamic
// import('./assistantview.js') from settingsview.js mount() is enough to show it.
// Every text goes through textContent / setAttribute, never as HTML: the answers come from a model and are untrusted.
// Nothing touches the DOM at import time.
import { registerSection, el, add, fill, makeApi, statusMessage } from './settingsview.js';
import { t, date, locale, getLang } from './i18n.js';

const CSS_ID = 'assistant-css';
export const API = 'api/assistant';
export const OPEN = ['pending', 'taken'];
const STATES = ['pending', 'taken', 'cancelled', 'failed'];       // 'answered' has no text: the answer says it
const MODES = ['attached', 'spawned'];
const SOURCES = ['settings', 'config', 'default'];
export const STEPS_SHOWN = 3;            // progress lines shown under a message being worked on
export const DELAY = { working: 1000, waiting: 3000, idle: 5000, offscreen: 2000 };
const errText = status => (status === 403 || status === 404 ? t(`assistantview.err.${status}`) : null);

// ------------------------------------------------------------------------------------------------ pure helpers
// Text of a user message's state ('' when answered: the answer says it).
export function stateText(state) { return STATES.includes(state) ? t(`assistantview.state.${state}`) : ''; }

// "3 min ago" / "il y a 3 min", relative to `now` (ms); '' for a missing or unreadable date.
export function ago(iso, now = Date.now()) {
  const ms = iso ? Date.parse(iso) : NaN;
  if (Number.isNaN(ms)) return '';
  const s = Math.max(0, Math.round((now - ms) / 1000));
  if (s < 60) return t('assistantview.ago.now');
  const m = Math.round(s / 60);
  if (m < 60) return t('assistantview.ago.min', { n: m });
  const h = Math.round(m / 60);
  if (h < 24) return t('assistantview.ago.hour', { n: h });
  const d = Math.round(h / 24);
  if (d < 7) return t('assistantview.ago.day', { n: d });
  return t('assistantview.ago.on', { date: date(new Date(ms), 'long') });
}

// The presence indicator, from the answer of GET api/assistant: { tone: on|away|off, title, detail }.
export function presenceText(state, now = Date.now()) {
  const s = state || {}, p = s.presence || {};
  if (s.enabled === false) return { tone: 'off', title: t('assistantview.presence.off'), detail: '' };
  if (p.connected) {
    return { tone: 'on', title: t('assistantview.presence.on'),
      detail: [MODES.includes(p.mode) ? t(`assistantview.mode.${p.mode}`) : '', p.working_on != null ? t('assistantview.presence.working') : ''].filter(Boolean).join(' · ') };
  }
  const seen = ago(p.last_seen_at, now);
  return { tone: 'away', title: t('assistantview.presence.away'), detail: seen ? t('assistantview.presence.lastSeen', { ago: seen }) : t('assistantview.presence.never') };
}

// Milliseconds before the next poll; null: none (the tab is hidden; visibilitychange resumes). A message of the owner
// open (pending or taken): every second while an assistant is connected, every 3 s while away; else every 5 s.
export function pollDelay({ working = false, hidden = false, connected = false } = {}) {
  if (hidden) return null;
  if (working) return connected ? DELAY.working : DELAY.waiting;
  return DELAY.idle;
}

// Messages known so far + the ones of a poll (or of a POST) + the current states ({"<id>": state}): the merged list
// (ordered by id, no duplicate), the messages added and the ids of the user messages whose state changed.
export function mergeMessages(list, incoming, states) {
  const by = new Map((list || []).map(m => [m.id, m]));
  const added = [], changed = new Set();
  for (const m of incoming || []) {
    if (!m || !Number.isInteger(m.id)) continue;
    const old = by.get(m.id);
    if (!old) { const c = { ...m }; by.set(m.id, c); added.push(c); }
    else if (old.state !== m.state) { by.set(m.id, { ...old, ...m }); changed.add(m.id); }
  }
  for (const [k, st] of Object.entries(states || {})) {
    const id = Number(k), m = by.get(id);
    if (m && m.role === 'user' && m.state !== st) { by.set(id, { ...m, state: st }); if (!added.some(a => a.id === id)) changed.add(id); }
  }
  const merged = [...by.values()].sort((a, b) => a.id - b.id);
  const fresh = new Map(merged.map(m => [m.id, m]));
  return { list: merged, added: added.map(a => fresh.get(a.id)).sort((a, b) => a.id - b.id), changed: [...changed].sort((a, b) => a - b) };
}

export const isOpen = m => !!m && m.role === 'user' && OPEN.includes(m.state);
export const isWorking = list => (list || []).some(isOpen);

// The message of a refused send, in the page's language: from the server's error code (and its limit, when it gives
// one), else the server's own `message` (French), else a text of the status.
export function sendError(status, data) {
  const d = data || {};
  const n = Number.isFinite(d.max) ? String(d.max) : null;
  if (d.detail === 'too_long' && (n || !d.message)) return t('assistantview.send.tooLong', { max: n || '4000' });
  if (d.detail === 'assistant_off') return t('assistantview.send.off');
  if (d.detail === 'busy' && n) return t('assistantview.send.busy', { n });
  if (d.detail === 'rate_limited' && n) return t('assistantview.send.rate', { n });
  if (d.detail === 'empty') return t('assistantview.send.empty');
  if (d.detail === 'closed' && status === 409) return t('assistantview.send.closed');
  if (d.detail === 'unknown' && status === 404) return t('assistantview.send.unknown');
  if (typeof d.message === 'string' && d.message) return d.message;
  return errText(status) || statusMessage(status, null);
}

// The counter under the text box: shown from 80 % of the limit ('' before).
export function counterText(length, max) {
  if (!max || length < max * 0.8) return '';
  const f = n => String(n).replace(/\B(?=(\d{3})+(?!\d))/g, getLang() === 'fr' ? '\u202f' : ',');
  return `${f(length)} / ${f(max)}`;
}

// ------------------------------------------------------------------------------------------------ safe Markdown
// A small subset, parsed into plain data, rendered with createElement / textContent only:
//   blocks: paragraph (single newlines kept as breaks), heading (# … shown as bold text), list (-, *, +, 1. 1) nested
//   by indentation), fenced code (``` or ~~~), quote (>), rule (---)
//   inline: **bold**, *italic*, `code`, \-escapes, [text](url) and ![alt](url) kept as TEXT with the address visible
//   (never a link, never an image: nothing is loaded and nothing can be clicked through to a script)
// Anything else (raw HTML, tables, underscores) stays literal text. Unclosed markers stay literal.
const MAX_BLOCK_NEST = 4;
const MAX_INLINE_NEST = 4;
const MAX_LIST_NEST = 5;
const FENCE_RE = /^ {0,3}(`{3,}|~{3,})[ \t]*([^\s`]*)[^`]*$/;
const HEAD_RE = /^ {0,3}(#{1,6})(?:[ \t]+(.*?))?[ \t]*#*[ \t]*$/;
const RULE_RE = /^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$/;
const QUOTE_RE = /^ {0,3}> ?(.*)$/;
const LIST_RE = /^( *)([-*+]|\d{1,9}[.)])(?:[ \t]+(.*))?$/;
const LINK_RE = /!?\[([^[\]\n]{1,300})\]\([ \t]*<?([^\s()<>]{1,2000})>?(?:[ \t]+"[^"\n]{0,300}")?[ \t]*\)/y;
const ESCAPABLE = '\\`*_{}[]()#+-.!>~|';
const indentOf = line => line.length - line.trimStart().length;

export function parseMarkdown(text) {
  const src = String(text ?? '').replace(/\r\n?/g, '\n').replace(/\t/g, '    ')
    .replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g, '');
  return parseBlocks(src.split('\n'), 0);
}

function startsBlock(line) {
  return FENCE_RE.test(line) || HEAD_RE.test(line) || RULE_RE.test(line) || QUOTE_RE.test(line);
}

function parseBlocks(lines, depth) {
  const out = [];
  let para = null;
  const endPara = () => {
    if (para) out.push({ type: 'paragraph', children: parseInline(para.map(l => l.trim()).join('\n')) });
    para = null;
  };
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    let m;
    if (!line.trim()) { endPara(); i++; continue; }
    if ((m = FENCE_RE.exec(line))) {
      endPara();
      const fence = m[1], body = [];
      i++;
      while (i < lines.length && !closesFence(lines[i], fence)) body.push(lines[i++]);
      i++;                                                   // the closing fence (or past the end: unclosed)
      out.push({ type: 'code', lang: m[2].slice(0, 24), text: body.join('\n') });
      continue;
    }
    if ((m = HEAD_RE.exec(line))) {
      endPara();
      out.push({ type: 'heading', level: m[1].length, children: parseInline(m[2] || '') });
      i++; continue;
    }
    if (RULE_RE.test(line)) { endPara(); out.push({ type: 'rule' }); i++; continue; }
    if ((m = QUOTE_RE.exec(line)) && depth < MAX_BLOCK_NEST) {
      endPara();
      const inner = [];
      while (i < lines.length && (m = QUOTE_RE.exec(lines[i]))) { inner.push(m[1]); i++; }
      out.push({ type: 'quote', children: parseBlocks(inner, depth + 1) });
      continue;
    }
    if ((m = LIST_RE.exec(line))) {
      const ordered = /\d/.test(m[2]);
      // a list may interrupt a paragraph (chat answers rarely leave a blank line), except a number other than 1,
      // which is more likely a year or a count at the start of a line
      if (!para || !ordered || parseInt(m[2], 10) === 1) {
        endPara();
        const r = parseList(lines, i);
        out.push(r.list);
        i = r.next;
        continue;
      }
    }
    (para ||= []).push(line);
    i++;
  }
  endPara();
  return out;
}

function closesFence(line, fence) {
  const t = line.trim();
  return t.length >= fence.length && t[0] === fence[0] && /^(`+|~+)$/.test(t);
}

function newList(ordered, marker) {
  return { type: 'list', ordered, start: ordered ? Math.min(parseInt(marker, 10), 999999999) : 1, items: [] };
}

// The list starting at lines[i] (and its nested lists, by indentation): { list, next }.
function parseList(lines, i) {
  const first = LIST_RE.exec(lines[i]);
  const root = newList(/\d/.test(first[2]), first[2]);
  const stack = [{ indent: first[1].length, list: root, parent: null }];
  const lastItem = () => { const l = stack[stack.length - 1].list; return l.items[l.items.length - 1]; };
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {                                     // a blank line: the list goes on if an item follows
      let j = i + 1;
      while (j < lines.length && !lines[j].trim()) j++;
      const nx = j < lines.length ? LIST_RE.exec(lines[j]) : null;
      if (nx && !RULE_RE.test(lines[j]) && (nx[1].length > 0 || /\d/.test(nx[2]) === root.ordered)) { i = j; continue; }
      break;
    }
    const m = RULE_RE.test(line) ? null : LIST_RE.exec(line);
    if (m) {
      const ind = m[1].length, ordered = /\d/.test(m[2]);
      while (stack.length > 1 && ind < stack[stack.length - 1].indent) stack.pop();
      let top = stack[stack.length - 1];
      if (ind >= top.indent + 2 && top.list.items.length && stack.length < MAX_LIST_NEST) {
        const parent = top.list.items[top.list.items.length - 1], nl = newList(ordered, m[2]);
        parent.lists.push(nl);
        stack.push({ indent: ind, list: nl, parent });
        top = stack[stack.length - 1];
      } else if (top.list.ordered !== ordered) {
        if (!top.parent) break;                             // another kind of list at the top: a new list
        const nl = newList(ordered, m[2]);
        top.parent.lists.push(nl);
        top.list = nl;
      }
      top.list.items.push({ type: 'item', text: [m[3] || ''], lists: [] });
      i++; continue;
    }
    if (indentOf(line) >= 2 || !startsBlock(line)) { lastItem().text.push(line.trim()); i++; continue; }
    break;
  }
  const finish = list => {
    for (const it of list.items) { it.children = parseInline(it.text.join('\n').trim()); delete it.text; it.lists.forEach(finish); }
    return list;
  };
  return { list: finish(root), next: i };
}

export function parseInline(src, depth = 0) {
  src = String(src ?? '');
  const out = [];
  let buf = '';
  const flush = () => { if (buf) out.push({ type: 'text', text: buf }); buf = ''; };
  const none = Object.create(null);                       // delimiter -> position from which it has no closer
  const closer = (delim, from, ok) => {
    if (none[delim] !== undefined && from >= none[delim]) return -1;
    let j = from;
    for (;;) {
      j = src.indexOf(delim, j);
      if (j < 0) { none[delim] = Math.min(none[delim] ?? Infinity, from); return -1; }
      if (ok(j)) return j;
      j += 1;
    }
  };
  const nested = depth < MAX_INLINE_NEST;
  let i = 0;
  while (i < src.length) {
    const c = src[i];
    if (c === '\\' && i + 1 < src.length && ESCAPABLE.includes(src[i + 1])) { buf += src[i + 1]; i += 2; continue; }
    if (c === '\n') { buf = buf.replace(/ +$/, ''); flush(); out.push({ type: 'break' }); i++; continue; }
    if (c === '`') {
      let n = 1;
      while (src[i + n] === '`') n++;
      const fence = '`'.repeat(n);
      const end = closer(fence, i + n, j => src[j - 1] !== '`' && src[j + n] !== '`');
      if (end >= 0) {
        flush();
        const t = src.slice(i + n, end).replace(/\n/g, ' ');
        out.push({ type: 'code', text: /^ .*\S.* $/.test(t) ? t.slice(1, -1) : t });
        i = end + n; continue;
      }
      buf += fence; i += n; continue;
    }
    if (c === '*' && nested) {
      if (src[i + 1] === '*' && src[i + 2] && !/\s/.test(src[i + 2])) {
        let end = closer('**', i + 2, j => j > i + 2 && !/\s/.test(src[j - 1]));
        while (end >= 0 && src[end + 2] === '*') end++;      // "***" closing: an italic inside, then the bold
        if (end >= 0) { flush(); out.push({ type: 'strong', children: parseInline(src.slice(i + 2, end), depth + 1) }); i = end + 2; continue; }
      } else if (src[i + 1] && src[i + 1] !== '*' && !/\s/.test(src[i + 1])) {
        const end = closer('*', i + 1, j => j > i + 1 && !/\s/.test(src[j - 1]) && src[j - 1] !== '*' && src[j + 1] !== '*');
        if (end >= 0) { flush(); out.push({ type: 'em', children: parseInline(src.slice(i + 1, end), depth + 1) }); i = end + 1; continue; }
      }
      let n = 1;                                            // an unclosed run of stars stays as it is
      while (src[i + n] === '*') n++;
      buf += src.slice(i, i + n); i += n; continue;
    }
    if (c === '[' || (c === '!' && src[i + 1] === '[')) {
      LINK_RE.lastIndex = i;
      const m = LINK_RE.exec(src);
      if (m && (c === '!') === m[0].startsWith('!')) {
        flush();
        out.push({ type: c === '!' ? 'image' : 'link', text: m[1], url: m[2] });
        i += m[0].length; continue;
      }
    }
    buf += c; i++;
  }
  flush();
  return out;
}

// Nodes for `text`, built with doc.createElement / createTextNode / textContent only: a <div class="as-md">.
export function renderMarkdown(text, doc = document) {
  const root = doc.createElement('div');
  root.className = 'as-md';
  for (const b of parseMarkdown(text)) root.append(mdBlock(b, doc));
  return root;
}

function mk(doc, tag, cls, text) {
  const e = doc.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

function mdInline(nodes, parent, doc) {
  for (const n of nodes) {
    if (n.type === 'text') parent.append(doc.createTextNode(n.text));
    else if (n.type === 'break') parent.append(doc.createElement('br'));
    else if (n.type === 'strong' || n.type === 'em') { const e = doc.createElement(n.type); mdInline(n.children, e, doc); parent.append(e); }
    else if (n.type === 'code') parent.append(mk(doc, 'code', null, n.text));
    else if (n.type === 'link' || n.type === 'image') {
      // the address stays visible text: the reader sees where it goes and copies it if they trust it
      const label = n.type === 'image' ? t('assistantview.md.image', { text: n.text }) : n.text;
      parent.append(doc.createTextNode(label));
      if (n.url !== n.text) { parent.append(doc.createTextNode(' (')); parent.append(mk(doc, 'span', 'as-url', n.url)); parent.append(doc.createTextNode(')')); }
    }
  }
  return parent;
}

function mdBlock(b, doc) {
  if (b.type === 'paragraph') return mdInline(b.children, doc.createElement('p'), doc);
  if (b.type === 'heading') { const p = mk(doc, 'p', 'as-h'); p.append(mdInline(b.children, doc.createElement('strong'), doc)); return p; }
  if (b.type === 'code') { const pre = mk(doc, 'pre', 'as-pre'); pre.append(mk(doc, 'code', null, b.text)); return pre; }
  if (b.type === 'rule') return doc.createElement('hr');
  if (b.type === 'quote') { const q = doc.createElement('blockquote'); for (const c of b.children) q.append(mdBlock(c, doc)); return q; }
  if (b.type === 'list') {
    const l = doc.createElement(b.ordered ? 'ol' : 'ul');
    if (b.ordered && b.start !== 1) l.setAttribute('start', String(b.start));
    for (const it of b.items) {
      const li = mdInline(it.children, doc.createElement('li'), doc);
      for (const sub of it.lists) li.append(mdBlock(sub, doc));
      l.append(li);
    }
    return l;
  }
  return mk(doc, 'p', null, '');
}

// ------------------------------------------------------------------------------------------------ DOM helpers
// The stylesheet, once; resolves when it applies (the log is a scrolling box only then: scrolled to the bottom after).
let styleReady = null;
export function loadAssistantStyle(doc = document) {
  const old = doc.getElementById(CSS_ID);
  if (old && styleReady) return styleReady;
  if (old) return (styleReady = Promise.resolve());
  const link = el('link', { id: CSS_ID, rel: 'stylesheet', href: new URL('../css/assistant.css', import.meta.url).href });
  styleReady = new Promise(ok => { link.addEventListener('load', ok); link.addEventListener('error', ok); setTimeout(ok, 3000); });
  add(doc.head, link);
  return styleReady;
}

function clock(iso) {
  const when = iso ? new Date(iso) : null;
  if (!when || Number.isNaN(when.getTime())) return '';
  const today = new Date().toDateString() === when.toDateString();
  return today ? when.toLocaleTimeString(locale(), { hour: '2-digit', minute: '2-digit' })
    : when.toLocaleString(locale(), { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
}

const dots = () => el('span', { class: 'as-dots', 'aria-hidden': 'true' }, el('i'), el('i'), el('i'));

// Copy `text`; when the clipboard is refused, select the shown text so the person copies it by hand.
async function copyText(text, shown, note) {
  try {
    await navigator.clipboard.writeText(text);
    note.textContent = t('assistantview.copy.done');
  } catch {
    try { const sel = getSelection(); sel.removeAllRanges(); const r = document.createRange(); r.selectNodeContents(shown); sel.addRange(r); } catch { /* nothing to select */ }
    note.textContent = t('assistantview.copy.failed');
  }
}

function copyRow(text, label, note) {
  const code = el('code', { class: 'as-cmd', text });
  return el('div', { class: 'as-copy' }, code,
    el('button', { type: 'button', class: 'btn small', text: t('assistantview.copy.button'), 'aria-label': label, onclick: () => copyText(text, code, note) }));
}

// The box shown while no assistant is connected: how to start one on the server.
function awayBox(data) {
  const launch = data.launch || {};
  const note = el('p', { class: 'as-copied', 'aria-live': 'polite' });
  return el('div', { class: 'as-box as-away', 'data-box': 'away' },
    el('p', { class: 'as-box-title', text: t('assistantview.away.title') }),
    el('p', {}, t('assistantview.away.before'), el('code', { text: launch.folder || '…' }),
      t('assistantview.away.after')),
    copyRow(launch.say || 'Follow prompts/assistant.md', t('assistantview.away.copySay'), note),
    launch.example ? el('p', { class: 'as-small', text: t('assistantview.away.or') }) : null,
    launch.example ? copyRow(launch.example, t('assistantview.away.copyCmd'), note) : null,
    note,
    el('p', { class: 'as-small', text: t('assistantview.away.tested') }),
    el('p', { class: 'as-small', text: t('assistantview.away.waiting') }));
}

function offBox(onEnable) {
  const status = el('p', { class: 'as-err', role: 'alert', hidden: true });
  const btn = el('button', { type: 'button', class: 'btn primary', text: t('assistantview.off.enable') });
  btn.addEventListener('click', async () => {
    btn.disabled = true; status.hidden = true;
    const msg = await onEnable();
    btn.disabled = false;
    if (msg) { status.textContent = msg; status.hidden = false; }
  });
  return el('div', { class: 'as-box as-off', 'data-box': 'off' },
    el('p', { class: 'as-box-title', text: t('assistantview.off.title') }),
    el('p', { text: t('assistantview.off.body') }),
    el('div', { class: 'as-actions' }, btn), status);
}

function refusedNote(spawned) {
  if (!spawned || !spawned.configured || !spawned.refused) return null;
  return el('p', { class: 'as-note' }, t('assistantview.refused'),
    el('span', { class: 'as-refused', text: String(spawned.refused) }));
}

// ------------------------------------------------------------------------------------------------ the chat
export function mountChat(root, opts = {}) {
  const { compact = false, intro = false, title = true, fallback = null } = opts;
  const api = opts.api || makeApi();
  const styled = loadAssistantStyle();
  const st = { data: null, list: [], lastId: 0, rows: new Map(), stopped: false, timer: null, inflight: null, again: false,
    sending: false, loaded: false, boxKey: null, halted: false };

  const pres = { dot: el('span', { class: 'as-dot', 'aria-hidden': 'true' }), title: el('strong'), detail: el('span', { class: 'as-detail' }) };
  const presence = el('p', { class: 'as-presence', role: 'status' }, pres.dot, pres.title, pres.detail);
  const boxes = el('div', { class: 'as-boxes' });
  const empty = el('p', { class: 'as-empty', text: t('assistantview.chat.empty') });
  const log = el('div', { class: 'as-log', role: 'log', 'aria-live': 'polite', 'aria-relevant': 'additions text', tabindex: '0',
    'aria-label': t('assistantview.chat.label') }, el('p', { class: 'as-empty', text: t('assistantview.chat.loading') }));
  const loadErr = el('p', { class: 'as-err', role: 'alert', hidden: true });
  const taId = 'as-text-' + Math.random().toString(36).slice(2, 8);
  const ta = el('textarea', { id: taId, class: 'as-input', rows: compact ? 2 : 3, maxlength: 4000, disabled: true,
    placeholder: t('assistantview.chat.placeholder'), 'aria-describedby': taId + '-hint' });
  const counter = el('span', { class: 'as-counter', 'aria-live': 'polite' });
  const sendBtn = el('button', { type: 'submit', class: 'btn primary', text: t('assistantview.chat.send'), disabled: true });
  const sendErr = el('p', { class: 'as-err', role: 'alert', hidden: true });
  const form = el('form', { class: 'as-composer', novalidate: true },
    el('label', { for: taId, class: 'as-sr', text: t('assistantview.chat.messageLabel') }), ta,
    el('div', { class: 'as-bar' }, el('span', { id: taId + '-hint', class: 'as-hint', text: t('assistantview.chat.hint') }),
      counter, sendBtn),
    sendErr);
  const wrap = el('section', { class: 'as-chat' + (compact ? ' compact' : ''), 'aria-label': t('assistantview.chat.label') },
    title || intro ? el('header', { class: 'as-head' },
      title ? el(compact ? 'h3' : 'h2', { class: 'as-title', text: t('assistantview.chat.title') }) : null,
      presence) : presence,
    intro ? el('p', { class: 'as-intro', text: t('assistantview.chat.intro') }) : null,
    boxes, loadErr, log, form,
    fallback && fallback.onClick ? el('p', { class: 'as-fallback' },
      el('button', { type: 'button', class: 'as-link', text: fallback.text || t('assistantview.chat.formInstead'), onclick: () => fallback.onClick() })) : null);
  fill(root, wrap);

  const enabled = () => !!(st.data && st.data.enabled);
  const maxLen = () => (st.data && st.data.limits && st.data.limits.text) || 4000;
  const nearBottom = () => log.scrollHeight - log.scrollTop - log.clientHeight < 48;
  const toBottom = () => { log.scrollTop = log.scrollHeight; };

  // ---- one row per message
  function userRow(m) {
    const stateEl = el('div', { class: 'as-state' });
    const steps = el('div', { class: 'as-steps' });
    const node = el('div', { class: 'as-msg as-user', 'data-id': m.id, 'data-role': 'user' },
      el('div', { class: 'as-bubble', text: m.text }),
      el('div', { class: 'as-meta', text: clock(m.created_at) }), stateEl, steps);
    const row = { node, stateEl, steps, msg: m, progress: [] };
    st.rows.set(m.id, row);
    drawState(row);
    return node;
  }
  function drawState(row) {
    const m = row.msg, open = OPEN.includes(m.state);
    row.node.setAttribute('data-state', m.state || '');
    const text = stateText(m.state);
    fill(row.stateEl, text ? el('span', { class: 'as-badge ' + (m.state || ''), text }, m.state === 'taken' ? dots() : null) : null,
      open ? el('button', { type: 'button', class: 'btn ghost small as-stop', text: t('assistantview.chat.stop'), 'aria-label': t('assistantview.chat.stopLabel'),
        onclick: e => cancel(m.id, e.currentTarget) }) : null);
    row.stateEl.hidden = !text && !open;
    drawSteps(row);
  }
  function drawSteps(row) {
    const lines = row.progress;
    if (!lines.length) { fill(row.steps); row.steps.hidden = true; return; }
    row.steps.hidden = false;
    const item = p => el('li', { text: p.text });
    if (OPEN.includes(row.msg.state)) fill(row.steps, el('ul', { class: 'as-step-list' }, lines.slice(-STEPS_SHOWN).map(item)));
    else fill(row.steps, el('details', { class: 'as-steps-done' },
      el('summary', { text: t('assistantview.chat.steps', { n: lines.length }) }), el('ul', { class: 'as-step-list' }, lines.map(item))));
  }
  function botRow(m) {
    return el('div', { class: 'as-msg as-bot', 'data-id': m.id, 'data-role': 'assistant' },
      el('div', { class: 'as-who', text: t('assistantview.chat.who') }),
      add(el('div', { class: 'as-bubble' }), renderMarkdown(m.text)),
      el('div', { class: 'as-meta', text: clock(m.created_at) }));
  }
  function drawMessage(m) {
    if (m.role === 'user') return log.append(userRow(m));
    if (m.role === 'progress') {
      const row = st.rows.get(m.reply_to);
      if (row) { row.progress.push(m); drawSteps(row); return; }
      return log.append(el('p', { class: 'as-line as-progress', 'data-id': m.id, text: m.text }));
    }
    if (m.role === 'notice') return log.append(el('p', { class: 'as-line as-notice', 'data-id': m.id, 'data-role': 'notice', text: m.text }));
    return log.append(botRow(m));
  }

  function applyMessages(incoming, states) {
    const r = mergeMessages(st.list, incoming, states);
    st.list = r.list;
    if (r.added.length) empty.remove();
    for (const m of r.added) drawMessage(m);
    for (const id of r.changed) {
      const row = st.rows.get(id), m = st.list.find(x => x.id === id);
      if (row && m) { row.msg = m; drawState(row); }
    }
    return r;
  }

  // ---- presence, boxes, composer
  function drawChrome() {
    const d = st.data;
    if (!d) return;
    const p = presenceText(d);
    // only what changed: the indicator is a status region, an identical text must not be announced again
    const set = (node, t) => { if (node.textContent !== t) node.textContent = t; };
    if (pres.dot.className !== 'as-dot ' + p.tone) pres.dot.className = 'as-dot ' + p.tone;
    set(pres.title, p.title);
    set(pres.detail, p.detail ? ' · ' + p.detail : '');
    const key = JSON.stringify([d.enabled, !!(d.presence && d.presence.connected), d.spawned && d.spawned.refused, d.launch && d.launch.folder]);
    if (key !== st.boxKey) {
      st.boxKey = key;
      fill(boxes, !d.enabled ? offBox(enable) : (d.presence && d.presence.connected) ? null : awayBox(d), d.enabled ? refusedNote(d.spawned) : null);
    }
    syncComposer();
  }
  function syncComposer() {
    const on = enabled();
    ta.disabled = !on;
    ta.maxLength = maxLen();
    ta.placeholder = on ? t('assistantview.chat.placeholder') : t('assistantview.chat.placeholderOff');
    sendBtn.disabled = !on || st.sending;
    counter.textContent = counterText(ta.value.length, maxLen());
  }

  // ---- server
  async function load() {
    const r = await api('GET', `${API}?after=${st.lastId}`);
    if (st.stopped) return;
    if (!r.ok || !r.data) {
      loadErr.textContent = errText(r.status) || statusMessage(r.status, r.data);
      loadErr.hidden = false;
      if (r.status === 403 || r.status === 404) st.halted = true;     // no point in asking again
      if (!st.loaded) fill(log);
      return;
    }
    loadErr.hidden = true;
    const d = r.data, first = !st.loaded;
    const stay = first || nearBottom();
    if (first) { fill(log, empty); st.loaded = true; }
    st.data = { ...d, messages: undefined };
    for (const m of d.messages || []) if (Number.isInteger(m.id) && m.id > st.lastId) st.lastId = m.id;
    const r2 = applyMessages(d.messages, d.states);
    drawChrome();
    if (stay || r2.added.some(m => m.role === 'user')) toBottom();
  }
  // One request at a time: a call while one runs asks for one more pass after it.
  function refresh() {
    if (st.inflight) { st.again = true; return st.inflight; }
    st.inflight = (async () => {
      try { do { st.again = false; await load(); } while (st.again && !st.stopped); }
      finally { st.inflight = null; }
    })();
    return st.inflight;
  }
  function schedule() {
    clearTimeout(st.timer); st.timer = null;
    if (st.stopped || st.halted) return;
    const d = pollDelay({ working: isWorking(st.list), hidden: document.hidden, connected: !!(st.data && st.data.presence && st.data.presence.connected) });
    if (d != null) st.timer = setTimeout(tick, d);
  }
  async function tick() {
    st.timer = null;
    if (st.stopped) return;
    if (!root.isConnected || !root.contains(wrap)) { destroy(); return; }
    if (document.hidden) return;                                     // visibilitychange starts again
    if (!wrap.getClientRects().length) { st.timer = setTimeout(tick, DELAY.offscreen); return; }   // in a closed sheet
    await refresh();
    schedule();
  }
  const onVisible = () => {
    if (st.stopped) return;
    if (document.hidden) { clearTimeout(st.timer); st.timer = null; return; }
    refresh().then(schedule);
  };

  async function send() {
    const text = ta.value;
    if (!text.trim() || st.sending || !enabled()) return;
    st.sending = true; sendErr.hidden = true; syncComposer();
    const r = await api('POST', `${API}/messages`, { body: { text } });
    st.sending = false;
    if (r.ok && r.data && r.data.message) {
      ta.value = '';
      applyMessages([r.data.message], null);
      toBottom();
      await refresh();
      schedule();
    } else {
      sendErr.textContent = sendError(r.status, r.data);
      sendErr.hidden = false;
      if (r.status === 409) await refresh();                        // turned off elsewhere: the box says it
    }
    syncComposer();
    if (!ta.disabled) ta.focus();
  }
  async function cancel(id, btn) {
    if (btn) btn.disabled = true;
    const r = await api('POST', `${API}/messages/${encodeURIComponent(id)}/cancel`);
    if (r.ok && r.data && r.data.message) applyMessages([r.data.message], null);
    else if (r.status !== 409) { sendErr.textContent = sendError(r.status, r.data); sendErr.hidden = false; if (btn) btn.disabled = false; }
    await refresh();
    schedule();
  }
  async function enable() {
    const r = await api('PUT', `${API}/enabled`, { body: { enabled: true } });
    if (!r.ok) return sendError(r.status, r.data);
    await refresh();
    schedule();
    if (!ta.disabled) ta.focus();
    return null;
  }

  form.addEventListener('submit', e => { e.preventDefault(); send(); });
  ta.addEventListener('keydown', e => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && !e.altKey && !e.ctrlKey && !e.metaKey) { e.preventDefault(); send(); }
  });
  ta.addEventListener('input', () => { counter.textContent = counterText(ta.value.length, maxLen()); });
  document.addEventListener('visibilitychange', onVisible);

  function destroy() {
    st.stopped = true;
    clearTimeout(st.timer); st.timer = null;
    document.removeEventListener('visibilitychange', onVisible);
  }
  const ready = Promise.all([refresh(), styled]).then(() => { toBottom(); schedule(); });
  return { destroy, refresh, ready, root: wrap, get state() { return st; } };
}

// The full panel (accountview.js: openModule('assistant', { household, me, reload })).
export function mount(root, ctx = {}) {
  return mountChat(root, { me: (ctx && ctx.me) || null });
}

// ------------------------------------------------------------------------------------------------ Réglages section
export const SECTION_INTRO = t('assistantview.section.intro');
// GET api/assistant without the messages: an `after` above any id
const STATE_ONLY = `${API}?after=2147483647`;

async function drawSection(ctx, box) {
  const r = await ctx.api('GET', STATE_ONLY);
  if (!r.ok || !r.data) { fill(box, el('p', { class: 'set-status bad', text: errText(r.status) || statusMessage(r.status, r.data) })); return; }
  const d = r.data, on = !!d.enabled, p = presenceText({ ...d, enabled: true });
  const status = el('p', { class: 'set-status', hidden: true, 'aria-live': 'polite' });
  const sw = el('button', { type: 'button', class: 'as-switch', role: 'switch', 'aria-checked': on ? 'true' : 'false',
    'aria-label': t('assistantview.chat.label') }, el('span', { class: 'as-switch-knob', 'aria-hidden': 'true' }));
  sw.addEventListener('click', async () => {
    sw.disabled = true;
    const w = await ctx.api('PUT', `${API}/enabled`, { body: { enabled: !on } });
    if (!w.ok) { sw.disabled = false; status.textContent = sendError(w.status, w.data); status.className = 'set-status bad'; status.hidden = false; return; }
    try { await ctx.loadSettings(); } catch { /* the revision is read again at the next save anyway */ }
    await drawSection(ctx, box);
    const s = box.querySelector('.as-switch');
    if (s) s.focus();
  });
  fill(box,
    el('div', { class: 'as-set-row' }, sw,
      el('span', { class: 'as-set-state', text: on ? t('assistantview.section.on') : t('assistantview.presence.off') }),
      el('span', { class: 'set-badge', 'data-source': d.source, text: SOURCES.includes(d.source) ? t(`assistantview.source.${d.source}`) : d.source })),
    on ? el('p', { class: 'as-presence' }, el('span', { class: 'as-dot ' + p.tone, 'aria-hidden': 'true' }), el('strong', { text: p.title }),
      el('span', { class: 'as-detail', text: p.detail ? ' · ' + p.detail : '' })) : null,
    on && !(d.presence && d.presence.connected) ? el('p', { class: 'set-hint' }, t('assistantview.section.hintBefore'),
      el('code', { text: (d.launch && d.launch.say) || 'Follow prompts/assistant.md' }), t('assistantview.section.hintAfter')) : null,
    refusedNote(d.spawned),
    status);
}

registerSection({
  id: 'assistant', title: t('assistantview.section.title'),
  intro: SECTION_INTRO,
  render(ctx, body) {
    loadAssistantStyle();
    const box = el('div', { class: 'as-set' }, el('p', { class: 'dim', text: t('assistantview.section.loading') }));
    add(body, box);
    drawSection(ctx, box);
  },
}, { before: 'etat' });
