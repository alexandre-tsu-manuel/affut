// Affût extension: content script (top frame of the sites of the configuration the owner approved: leboncoin.fr and
// seloger.com from the manifest, the others registered by the service worker after his click). When the user is on an ad page or
// a search-results page, it copies what the page shows and hands it to the service worker. It reads no cookie, no
// localStorage, no form value, and does nothing on any other page (account, messages...). No network call here.
// After the first capture it keeps watching: when lazy-loaded content appears (more results, longer text, more photos)
// an updated capture of the same page is sent. In the autopilot's own tab it first scrolls the page to its bottom
// (plain window.scrollTo, no simulated input) so that this content loads, then captures once.
(function () {
  'use strict';
  const C = globalThis.AffutCore;
  if (!C || window.top !== window || globalThis.__affutContent) return;
  globalThis.__affutContent = true;

  const QUIET_MS = 1200, MIN_WAIT_MS = 800, MAX_WAIT_MS = 8000, POLL_MS = 700;
  const UPDATE_GAP_MS = 4000, MAX_UPDATES = 5, SCROLL_STEP_MS = 350, SCROLL_MAX_MS = 12000;
  const LOAD_KEY = C.dedupKey(location.href);                  // the address the document was loaded for: its embedded JSON is about it
  let lastKey = null, timers = [], observer = null, run = 0, warnedConfig = false, alive = true, views = 0, autopilot = null;
  let view = null;                         // the page being shown: {seq, lastId, summary, sentAt, updates, cards, scroll}
  const SITE = C.siteOf(location.href);
  const rules = () => C.siteRules(C.siteOf(location.href) || SITE) || C.siteRules(SITE);     // the site's rules in the configuration in force
  const confirmMs = () => C.stopRules(location.href).thr.confirmMs;
  const q = (root, selector, all) => {     // a selector of the configuration: a wrong one matches nothing
    try { return selector ? (all ? [...root.querySelectorAll(selector)] : root.querySelector(selector)) : (all ? [] : null); } catch (e) { return all ? [] : null; }
  };

  // ---- toast (closed shadow root, outside <body> so it is never part of a capture) ------------------------------
  let toastHost = null, toastTimer = null;
  function toast(text, isError, ms) {
    try {
      if (!toastHost) {
        toastHost = document.createElement('affut-toast');
        toastHost.setAttribute('aria-live', 'polite');
        const sh = toastHost.attachShadow({ mode: 'closed' });
        const style = document.createElement('style');
        style.textContent = ':host{all:initial;position:fixed;right:16px;bottom:16px;z-index:2147483647;pointer-events:none}' +
          '.t{display:flex;align-items:center;gap:8px;max-width:320px;padding:8px 12px;border-radius:999px;background:#2A2473;color:#F3F1FF;' +
          'font:500 13px/1.3 system-ui,-apple-system,"Segoe UI",sans-serif;box-shadow:0 4px 16px rgba(15,15,40,.28);opacity:0;transform:translateY(6px);' +
          'transition:opacity .2s,transform .2s}.t.on{opacity:1;transform:none}.d{flex:none;width:8px;height:8px;border-radius:50%;background:#FFB000}' +
          '.t.err{background:#FFF1CC;color:#2A1E00;border:1px solid #FFB000}.t.err .d{background:#855600}' +
          '@media (prefers-reduced-motion:reduce){.t{transition:none}}';
        const box = document.createElement('div');
        box.className = 't';
        box.setAttribute('role', 'status');
        const dot = document.createElement('span');
        dot.className = 'd';
        const label = document.createElement('span');
        box.append(dot, label);
        sh.append(style, box);
        toastHost._box = box; toastHost._label = label;
      }
      if (!toastHost.isConnected) document.documentElement.appendChild(toastHost);
      toastHost._label.textContent = text;
      toastHost._box.className = 't on' + (isError ? ' err' : '');
      clearTimeout(toastTimer);
      toastTimer = setTimeout(() => { toastHost._box.className = 't' + (isError ? ' err' : ''); }, ms || (isError ? 6000 : 2500));
    } catch (e) { /* the page refused the element: the badge still tells */ }
  }

  // ---- collection ---------------------------------------------------------------------------------------------
  function inlineScripts() {
    const out = [], named = new Map();
    for (const loc of (rules() || {}).adData || []) {            // scripts a locator of the site's rules names by a selector
      for (const el of q(document, loc.selector, true)) if (!named.has(el)) named.set(el, loc.kind);
    }
    for (const s of document.querySelectorAll('script:not([src])')) {
      const text = s.textContent || '';
      if (text.length < 2) continue;
      const item = { id: s.id || '', type: s.getAttribute('type') || '', text };   // pickBlobs keeps or flags the big ones
      if (named.has(s)) item.kind = named.get(s);
      out.push(item);
    }
    return out;
  }

  function mainRoot() {
    const cands = [...document.querySelectorAll('main, [role="main"]')].filter(e => (e.textContent || '').trim().length > 200);
    if (cands.length) {
      cands.sort((a, b) => b.textContent.length - a.textContent.length);
      return { el: cands[0], name: cands[0].tagName === 'MAIN' ? 'main' : 'role-main' };
    }
    return { el: document.body, name: 'body' };
  }

  function mainHtml(root) {
    const clone = root.el.cloneNode(true);
    // navigation, site banner and footer, dialogs (cookie wall, login): where menus and account widgets live
    let drop = 'nav, [role="navigation"], [role="banner"], [role="contentinfo"], [role="dialog"], [role="alertdialog"], [aria-modal="true"], affut-toast';
    if (root.name === 'body') drop += ', header:not(article header):not(main header):not(section header), footer:not(article footer):not(main footer):not(section footer)';
    try { clone.querySelectorAll(drop).forEach(e => e.remove()); } catch (e) { /* selector unsupported: the sanitiser still runs */ }
    return clone.outerHTML;
  }

  function metas() {
    const out = {};
    let n = 0;
    for (const m of document.querySelectorAll('meta[property^="og:"], meta[name^="twitter:"], meta[name="description"], meta[property^="product:"], meta[property^="article:"]')) {
      const k = m.getAttribute('property') || m.getAttribute('name'), v = m.getAttribute('content');
      if (k && v && !(k in out) && n++ < 40) out[k] = v.slice(0, 2000);
    }
    return out;
  }

  // ---- which ad an element belongs to ---------------------------------------------------------------------------
  const adIds = new WeakMap();
  function adIdOf(a) {
    if (!adIds.has(a)) {
      let id = null;
      try { id = C.externalId(a.href); } catch (e) { /* not a URL */ }
      adIds.set(a, id);
    }
    return adIds.get(a);
  }

  // Ids of the ads an element links to (itself included); stops counting at two.
  function linkedAds(el) {
    const ids = new Set();
    if (el.matches && el.matches('a[href]') && adIdOf(el)) ids.add(adIdOf(el));
    for (const a of el.querySelectorAll('a[href]')) {
      const id = adIdOf(a);
      if (id) { ids.add(id); if (ids.size > 1) break; }
    }
    return ids;
  }

  // The ad of the result card around an element: the nearest ancestor that links to exactly one ad. null elsewhere.
  function adAround(el) {
    for (let n = el, depth = 0; n && n !== document.body && n !== document.documentElement && depth < 14; n = n.parentElement, depth++) {
      const ids = linkedAds(n);
      if (ids.size > 1) return null;
      if (ids.size === 1) return [...ids][0];
    }
    return null;
  }

  // Ad page only: the parts of the page that list OTHER ads ("similar ads" carousel, recommendations). For each link
  // to another ad, the largest element around it that does not hold the page's own title (h1).
  function otherAdZones(ownId) {
    const zones = new Set(), h1 = document.querySelector('main h1, [role="main"] h1, h1');
    if (!h1) return zones;
    for (const a of document.querySelectorAll('a[href]')) {
      const id = adIdOf(a);
      if (!id || id === ownId) continue;
      let n = a;
      while (n.parentElement && n.parentElement !== document.body && n.parentElement !== document.documentElement && !n.parentElement.contains(h1)) n = n.parentElement;
      if (!n.contains(h1)) zones.add(n);
      if (zones.size >= 200) break;
    }
    return zones;
  }

  // Ad page only: why an image cannot be a picture of the page's own ad, or null. 'reco': inside a list of other
  // ads; 'link': inside a link that leads elsewhere (another ad, an agency's page, a banner); 'aside': in a side
  // block, a footer or a menu; 'logo': named as a logo / banner / advertisement by the page itself.
  function zoneOf(img, ownId, zones, dom) {
    for (const sel of (dom && dom.exclude) || []) { try { if (img.closest(sel)) return 'excluded'; } catch (e) { /* wrong selector: ignored */ } }
    if (dom && dom.galleryImgs && dom.galleryImgs.size && !dom.galleryImgs.has(img)) return 'outside-gallery';
    if (/logo|banner|banni[èe]re|avatar|publicit|rectangle/i.test((img.alt || '') + ' ' + (img.getAttribute('data-testid') || ''))) return 'logo';
    for (let n = img.parentElement; n && n !== document.body && n !== document.documentElement; n = n.parentElement) {
      if (zones.has(n)) return 'reco';
      const tag = n.tagName;
      if (tag === 'ASIDE' || tag === 'FOOTER' || tag === 'NAV') return 'aside';
      if (tag === 'A' && n.getAttribute('href')) {
        let same = false;
        try { same = adIdOf(n) === ownId || new URL(n.href).pathname === location.pathname; } catch (e) { /* not a URL */ }
        if (!same) return 'link';
      }
    }
    return null;
  }

  // Images that are loaded right now: [{url (the variant the browser chose), w, h, ad, zone}], in document order.
  // `ad`: the ad of the card around the image; `zone` (ad pages): see zoneOf.
  function renderedImages() {
    const out = [], ownId = C.externalId(location.href), zones = ownId ? otherAdZones(ownId) : null, R = rules() || {};
    // the site's own DOM hints (sites[].dom): containers that never hold the ad's pictures, and where its gallery is
    const dom = ownId && R.dom ? { exclude: R.dom.exclude, galleryImgs: new Set(q(document, R.dom.gallery, true).filter(e => e.tagName === 'IMG' && e.complete && e.naturalWidth)) } : null;
    for (const img of document.images) {
      if (out.length >= 400) break;
      if (!img.complete || !img.naturalWidth) continue;
      const url = img.currentSrc || img.src || '';
      if (!/^https:\/\//.test(url)) continue;
      const item = { url, w: img.naturalWidth, h: img.naturalHeight, ad: adAround(img) };
      if (ownId) { try { item.zone = zoneOf(img, ownId, zones, dom); } catch (e) { item.zone = 'error'; } }
      out.push(item);
    }
    return out;
  }

  // Result cards of a search page: for each ad linked from the main content, the largest element that links to that
  // ad only -> {id, href, text, images}. Small and independent of the HTML copy, which may be cut.
  // The site's card rules (sites[].cards) are hints: `link` narrows which links are looked at, `selector` names the
  // card element; a selector that matches nothing, or a card that links to several ads, falls back on the above.
  function resultCards(rootEl) {
    const out = [], seen = new Set(), K = (rules() || {}).cards || { link: 'a[href]', max: 200, textMax: 1500, imagesMax: 16 };
    let links = q(rootEl, K.link, true).filter(a => a.matches && a.matches('a[href]'));
    if (!links.some(a => adIdOf(a))) links = [...rootEl.querySelectorAll('a[href]')];
    for (const a of links) {
      const id = adIdOf(a);
      if (!id || seen.has(id)) continue;
      seen.add(id);
      if (out.length >= K.max) break;
      let card = null;
      if (K.selector) {
        try { card = a.closest(K.selector); } catch (e) { card = null; }
        if (card && linkedAds(card).size !== 1) card = null;
      }
      if (!card) {
        card = a;
        for (let depth = 0; depth < 14 && card.parentElement && card.parentElement !== rootEl && card.parentElement !== document.body; depth++) {
          if (linkedAds(card.parentElement).size !== 1) break;
          card = card.parentElement;
        }
      }
      const d = C.distill(card.outerHTML, { baseUrl: location.href, maxHtml: 0, maxText: K.textMax, maxImages: K.imagesMax });
      const item = { id, href: String(a.href).slice(0, 1500), text: d.text, images: d.images };
      if (K.batch) { try { const b = card.closest(K.batch.selector); if (b && b.hasAttribute(K.batch.attr)) item.batch = String(b.getAttribute(K.batch.attr)).slice(0, 600); } catch (e) { /* wrong selector */ } }
      out.push(item);
    }
    return out;
  }

  function adIdsIn(rootEl) {
    const ids = new Set();
    for (const a of rootEl.querySelectorAll('a[href]')) { const id = adIdOf(a); if (id) ids.add(id); }
    return ids;
  }

  // Cheap measure of what the page shows now, to decide whether an updated capture is worth sending.
  function summarize() {
    const root = mainRoot();
    let images = 0;
    for (const img of document.images) if (img.complete && img.naturalWidth >= 120 && img.naturalHeight >= 120) images++;
    const ids = adIdsIn(root.el);
    for (const c of (view && view.cards) || []) ids.add(c.id);           // scroll mode: the cards already seen count, even gone from the page
    return { cards: ids.size, text: (root.el.textContent || '').length, images };
  }

  function navStatus() {
    try {
      const e = performance.getEntriesByType('navigation')[0];
      return e && typeof e.responseStatus === 'number' ? e.responseStatus : 0;
    } catch (e) { return 0; }
  }

  // Is the element rendered where the user could see it? Not display:none / visibility:hidden / opacity 0 (itself or
  // an ancestor), not a null box, not outside the document's visible area.
  function shown(el, box) {
    try {
      if (typeof el.checkVisibility === 'function' && !el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true })) return false;
      for (let n = el; n && n.nodeType === 1; n = n.parentElement) {
        const cs = getComputedStyle(n);
        if (cs.display === 'none' || cs.visibility === 'hidden' || cs.visibility === 'collapse' || parseFloat(cs.opacity) === 0) return false;
      }
    } catch (e) { return false; }
    if (box.width < 1 || box.height < 1) return false;
    const doc = document.documentElement, pageW = Math.max(doc.scrollWidth, window.innerWidth), pageH = Math.max(doc.scrollHeight, window.innerHeight);
    const left = box.left + window.scrollX, top = box.top + window.scrollY;
    return left + box.width > 0 && top + box.height > 0 && left < pageW && top < pageH;
  }

  // What the page looks like, for the challenge check: title, visible text, frames with their box, ads recognised.
  function stopInfo() {
    const vw = window.innerWidth || 1, vh = window.innerHeight || 1;
    const frames = [...document.querySelectorAll('iframe[src]')].slice(0, 40).map(f => {
      const box = f.getBoundingClientRect();
      const w = Math.max(0, Math.min(box.right, vw) - Math.max(box.left, 0)), h = Math.max(0, Math.min(box.bottom, vh) - Math.max(box.top, 0));
      const visible = shown(f, box);
      return { src: f.getAttribute('src') || '', w: Math.round(box.width), h: Math.round(box.height), visible, cover: visible ? (w * h) / (vw * vh) : 0 };
    });
    const text = ((document.body && document.body.innerText) || '').trim();
    let cards = 0;
    try { cards = document.body ? adIdsIn(document.body).size : 0; } catch (e) { /* not counted */ }
    return { title: document.title, text: text.slice(0, 3000), textLength: text.length, cards, frames, status: navStatus(), url: location.href };
  }

  // {reason: 'challenge' | 'http-error' | 'login', rule} | null: a page the site answers instead of the one asked.
  // A challenge or error page is never captured.
  function stopSign() {
    return C.stopDetail(stopInfo());
  }

  // Two-step confirmation of a challenge: looked at again after 3 s, and it only stops if it is still one. A page
  // that was merely not rendered yet is captured as usual. -> {detail, info} still positive | null
  function confirmed(myRun, first) {
    return new Promise(resolve => {
      timers.push(setTimeout(() => {
        if (!alive || myRun !== run) { resolve(undefined); return; }
        let info = null, second = null;
        try { info = stopInfo(); second = C.confirmStop(first, C.stopDetail(info)); } catch (e) { /* unreadable: not a stop */ }
        resolve(second ? { detail: second, info } : null);
      }, confirmMs()));
    });
  }

  // The address of the page view. On a search whose list grows on scroll the site may rewrite the address as the
  // owner goes down (pap.fr: /annonce/<slug> -> /annonce/<slug>-2 … -> /proximite/<slug>-7): the capture keeps the
  // address the view started with (so that its updates replace one another) and says the one shown now (`shown_url`).
  const viewUrl = () => (view && view.url) || location.href;

  // Result cards of a scroll-mode search, cumulative over the page view. Each card keeps where it was FIRST seen:
  // `seen_at` (the path shown then) and, when the site's rules name one, `batch` (an attribute of the block of
  // results the card sits in) — what tells the results of the search itself from those the site adds afterwards.
  function scrollCards(rootEl, P) {
    const now = resultCards(rootEl);
    for (const c of now) {
      const first = view.seen[c.id];
      if (first) { c.seen_at = first.seen_at; if (first.batch != null) c.batch = first.batch; else delete c.batch; }
      else { c.seen_at = location.pathname.slice(0, 300); view.seen[c.id] = { seen_at: c.seen_at, batch: c.batch == null ? null : c.batch }; }
    }
    view.cards = C.mergeCards(view.cards, now, P.maxCards);
    return view.cards;
  }

  function collect() {
    const url = viewUrl();
    const scripts = inlineScripts();
    const next = scripts.find(s => s.id === '__NEXT_DATA__');
    const fresh = C.dedupKey(url) === LOAD_KEY;
    const hints = {
      nextPage: next ? C.nextPage(next.text) : null,
      ldTypes: C.ldTypes(scripts.filter(s => s.type.toLowerCase() === 'application/ld+json').map(s => s.text)),
    };
    const kind = C.detectPageType(url, hints);
    // no rule and no hint recognised the page: only its shape is told (and only for a site whose rules are hypotheses)
    if (kind.type === 'other') return kind.basis === 'none' ? { other: { title: (document.title || '').slice(0, 120), ld_types: hints.ldTypes.slice(0, 10), next_page: hints.nextPage } } : null;
    const root = mainRoot();
    const d = C.distill(mainHtml(root), { baseUrl: url, maxHtml: kind.type === 'search' ? C.LIMITS.htmlSearch : C.LIMITS.html });
    const meta = metas();
    const images = d.images.slice();
    if (meta['og:image'] && !images.includes(meta['og:image']) && /^https?:\/\//.test(meta['og:image'])) images.unshift(meta['og:image']);
    const canonical = document.querySelector('link[rel="canonical"]');
    const payload = {
      v: 1,
      url,
      canonical: canonical ? canonical.href || null : null,
      title: document.title || '',
      lang: document.documentElement.lang || null,
      captured_at: new Date().toISOString(),
      site: C.siteOf(url),
      page_type: kind.type,
      external_id: C.externalId(url),
      nav: views <= 1 ? 'load' : 'spa',         // spa: reached by a navigation inside the page, without a new document
      blob_fresh: fresh,                         // false: the embedded JSON below is the one of the address first loaded
      next_page: hints.nextPage,
      ld_types: hints.ldTypes,
      meta,
      json: C.pickBlobs(scripts),
      root: root.name,
      text: d.text, text_truncated: d.text_truncated,
      images,
      html: d.html, html_truncated: d.html_truncated,
      content_hash: C.hashText(d.text),
    };
    let nav = null;
    if (kind.type === 'search') {
      const P = (rules() || {}).pagination || { mode: 'param' };
      payload.cards = resultCards(root.el);
      if (P.mode === 'scroll') {                 // one page view whose list grows: the cards are cumulative, one per ad
        payload.cards = scrollCards(root.el, P);
        payload.pagination = 'scroll';
        if (C.dedupKey(location.href) !== C.dedupKey(url)) payload.shown_url = location.href.slice(0, 2000);
        if (view.scroll) payload.scroll = view.scroll;
      }
      const link = P.mode === 'param' ? q(document, P.nextLink, false) : null;
      let links = null;
      if (P.pathPages) {                         // the page's own links to the other pages of this search
        const sig = C.searchSignature(url), set = new Set();
        for (const a of document.querySelectorAll('a[href]')) {
          if (set.size >= 60) break;
          let href = '';
          try { href = a.href; } catch (e) { continue; }
          if (href && !set.has(href) && C.pathKey(href) && C.searchSignature(href) === sig) set.add(href);
        }
        links = [...set];
      }
      const said = fresh ? C.searchNav(payload.site, payload.json) : { max_pages: null, total: null };
      nav = { next: link && link.href ? link.href : null, ads: payload.cards.map(c => c.id), max_pages: said.max_pages, total: said.total, scroll: view.scroll || null, links };
    }
    return { payload, nav, rendered: renderedImages() };
  }

  // What the service worker answered about a removed ad (404 / 410, "no longer online" page, redirected address).
  function goneToast(r) {
    if (!r || !r.gone) return;
    if (r.ok) toast(r.redirected ? 'Annonce supprimée (adresse redirigée) — signalée à Affût ✓' : 'Annonce supprimée — signalée à Affût ✓', false, 4000);
    else toast('Affût : annonce supprimée, signalement impossible (' + (r.error || 'erreur') + ')', true);
  }

  // checked: the challenge confirmation was already made (autopilot tab, before scrolling).
  async function capture(myRun, update, checked) {
    if (!alive || myRun !== run) return;
    let got = null, sign = null, diag = null, shape = null;
    try {
      let info = stopInfo();
      sign = C.stopDetail(info);
      if (sign && sign.reason === 'challenge' && !update && !checked) {
        const again = await confirmed(myRun, sign);
        if (again === undefined) return;                     // the page changed meanwhile: its own run decides
        sign = again ? again.detail : null;
        if (again) info = again.info;
        if (sign) diag = Object.assign(C.stopEvidence(info, sign), { confirmed: true, confirmMs: confirmMs() });
      } else if (sign) diag = Object.assign(C.stopEvidence(info, sign), sign.reason === 'challenge' && checked ? { confirmed: true, confirmMs: confirmMs() } : {});
      // An ad address answering 404 / 410, or showing the site's "no longer online" page: a small event, no capture.
      // A challenge page is never read that way (C.goneDetail applies the rules above first). When the wording is
      // only found further down the page the verdict is 'unknown': reported, and the page is captured as usual.
      let gone = null;
      if (!update) {
        try { info.main = (mainRoot().el.innerText || '').trim().slice(0, 1000); } catch (e) { /* the whole text decides */ }
        gone = C.goneDetail(info);
      }
      if (gone) {
        let told = null;
        try { told = await chrome.runtime.sendMessage({ type: 'gone', url: location.href, gone: C.goneEvidence(info, gone) }); }
        catch (e) { alive = false; stop(); return; }           // extension reloaded or removed
        if (gone.state === 'gone') { goneToast(told); return; }
      }
      if (!sign || sign.reason === 'login') got = collect();
      if (got && got.other) { shape = got.other; got = null; }
    } catch (e) { toast('Affût : capture impossible (' + (e && e.message || e) + ')', true); return; }
    const reason = sign ? sign.reason : null;
    try {
      if (!got) {
        if (!update) goneToast(await chrome.runtime.sendMessage({ type: reason === 'challenge' || reason === 'http-error' ? 'blocked' : 'page', reason, status: navStatus(), url: location.href, diag, shape: reason ? null : shape }));
        return;
      }
      const v = view;
      if (update) Object.assign(got.payload, { seq: v.seq + 1, supersedes: v.lastId || null });
      else got.payload.seq = 0;
      const r = await chrome.runtime.sendMessage({ type: 'capture', payload: got.payload, nav: got.nav, rendered: got.rendered });
      if (!r || myRun !== run) return;
      if (r.gone) { goneToast(r); return; }                 // the ad asked for was redirected here: told as removed, this page is not captured
      if (r.ok) {
        v.sentAt = Date.now(); v.summary = summarize();
        if (!r.skipped) { v.seq = got.payload.seq; if (r.id) v.lastId = r.id; }
        if (update) v.updates++;
        v.moved = false;
      }
      if (update) return;                                   // updates stay silent
      if (r.ok && !r.skipped) toast('Envoyé à Affût ✓', false);
      else if (r.config) { if (!warnedConfig) toast('Affût : ' + r.error, true); warnedConfig = true; }
      else if (!r.ok && r.error) toast('Affût : ' + r.error, true);
      if (r.ok && !autopilot) watch(myRun);
    } catch (e) {
      alive = false;                       // extension reloaded or removed: this script is orphaned, stop quietly
      stop();
    }
  }

  // ---- after the first capture: an updated one when the page has grown ---------------------------------------------
  // On a search read by scrolling (pagination mode `scroll`) the list has no other page: updates go on while NEW
  // cards keep appearing, up to the site's `max_updates` and `max_cards`, each carrying the cumulative cards.
  function watch(myRun) {
    let pending = null;
    const P = (rules() || {}).pagination || {}, scrolling = P.mode === 'scroll' && C.detectPageType(location.href).type === 'search';
    const maxUpdates = scrolling ? P.maxUpdates : MAX_UPDATES;
    const grew = () => {
      const now = summarize();
      if (!scrolling) return C.grewEnough(view.summary, now);
      if (view.summary && now.cards <= view.summary.cards) return false;
      const before = (view.cards || []).length;
      return C.mergeCards(view.cards, resultCards(mainRoot().el), P.maxCards).length > before || !!view.moved;     // new ids, or a new address to tell
    };
    const look = () => {
      pending = null;
      if (!alive || myRun !== run || !view || view.updates >= maxUpdates) { stop(); return; }
      const wait = UPDATE_GAP_MS - (Date.now() - view.sentAt);
      if (wait > 0) { pending = setTimeout(look, wait); timers.push(pending); return; }
      if (grew()) capture(myRun, true);
    };
    const arm = () => {
      if (myRun !== run || pending || !view || view.updates >= maxUpdates) return;
      pending = setTimeout(look, Math.max(QUIET_MS, UPDATE_GAP_MS - (Date.now() - view.sentAt)));
      timers.push(pending);
    };
    try {
      observer = new MutationObserver(arm);
      observer.observe(document.documentElement, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['src', 'srcset'] });
    } catch (e) { /* no observer: no update */ }
    document.addEventListener('load', arm, true);           // images finishing to load do not change the DOM
    if (view) view.nudge = arm;                             // the address changed within the same view (check)
  }

  // ---- autopilot tab: scroll to the bottom, step by step, so that lazy content loads ---------------------------------
  function scrollDown() {
    return new Promise(resolve => {
      const started = Date.now();
      const step = () => {
        const el = document.scrollingElement || document.documentElement;
        const bottom = el.scrollHeight - window.innerHeight;
        if (!alive || window.scrollY >= bottom - 4 || Date.now() - started > SCROLL_MAX_MS) { resolve(); return; }
        window.scrollTo(0, Math.min(bottom, window.scrollY + Math.max(200, Math.round(window.innerHeight * 0.8))));
        setTimeout(step, SCROLL_STEP_MS);
      };
      step();
    });
  }

  // ---- autopilot tab, search read by scrolling (pagination mode `scroll`) ---------------------------------------------
  // The page is loaded once and scrolled step by step with plain window.scrollTo — no click, no key, no simulated
  // input — waiting after each step for new cards, until nothing new appeared for the configured number of steps at
  // the bottom, the page's own "end of results" sign shows, or a cap is reached (C.scrollStep decides). A "see more"
  // control is never clicked: the scroll then ends as 'more-button' and the walk is not complete. A page that turns
  // into a verification on the way ends the scroll: the usual capture path then reports it and nothing is captured.
  // -> {end, steps, cards} | null when the page was replaced meanwhile
  async function scrollWalk(myRun) {
    const P = rules().pagination, site = C.siteOf(location.href);
    const sleep = ms => new Promise(r => { timers.push(setTimeout(r, ms)); });
    const visible = el => { try { return !!el && shown(el, el.getBoundingClientRect()); } catch (e) { return false; } };
    let st = {}, end = null;
    scrollCards(mainRoot().el, P);
    while (alive && myRun === run && !end) {
      if (stopSign()) { end = 'interrupted'; break; }
      const el = document.scrollingElement || document.documentElement;
      window.scrollTo(0, Math.min(el.scrollHeight - window.innerHeight, window.scrollY + Math.max(200, Math.round(window.innerHeight * 0.8))));
      await sleep(P.stepMs);
      if (!alive || myRun !== run) return null;
      scrollCards(mainRoot().el, P);
      const atBottom = window.scrollY >= el.scrollHeight - window.innerHeight - 4;
      let marker = visible(q(document, P.endSelector, false));
      if (!marker && P.endText) { try { marker = P.endText.test(((mainRoot().el.innerText || '').slice(-2000))); } catch (e) { marker = false; } }
      const r = C.scrollStep(site, st, { cards: view.cards.length, atBottom, marker, more: q(document, P.moreSelector, true).some(visible) });
      st = r.st; end = r.end;
    }
    if (!alive || myRun !== run) return null;
    return { end: end || 'interrupted', steps: st.steps || 0, cards: (view.cards || []).length };
  }

  // ---- scheduling: once per URL, when the page has stopped changing (or after MAX_WAIT_MS) ------------------------
  function stop() {
    timers.forEach(clearTimeout); timers = [];
    if (observer) { observer.disconnect(); observer = null; }
  }

  function quiet(myRun, then) {
    stop();
    const started = Date.now();
    let done = false, timer = null;
    const fire = () => {
      if (done) return;
      done = true; stop();
      if (myRun === run) then();
    };
    const arm = () => {
      clearTimeout(timer);
      timer = setTimeout(fire, Math.max(QUIET_MS, MIN_WAIT_MS - (Date.now() - started)));
      timers.push(timer);
    };
    timers.push(setTimeout(fire, MAX_WAIT_MS));
    try {
      observer = new MutationObserver(arm);
      observer.observe(document.documentElement, { childList: true, subtree: true, characterData: true });
    } catch (e) { /* no observer: the timers decide */ }
    arm();
  }

  async function schedule() {
    stop();
    const myRun = ++run;
    views++;
    view = { seq: 0, lastId: null, summary: null, sentAt: 0, updates: 0, cards: [], scroll: null, url: location.href, seen: {}, moved: false, nudge: null };
    if (autopilot === null) {
      try { autopilot = !!((await chrome.runtime.sendMessage({ type: 'hello' })) || {}).autopilot; } catch (e) { autopilot = false; }
      if (myRun !== run) return;
    }
    // The challenge check is made on the settled page only (DOM quiet), never on the first skeleton render. In the
    // autopilot's tab a page that looks like a stop is not scrolled; if the confirmation clears it, it is, then captured.
    const onSearch = () => C.detectPageType(location.href).type === 'search';
    const byScroll = () => C.walkMode(C.siteOf(location.href)) === 'scroll' && onSearch();      // (the site may only be known since the configuration loaded)
    // a search whose pages are numbered in the path is walked page by page through its links: scrolling it would
    // make the site append the following pages to this one
    const byLinks = () => { const R = rules(); return !!R && !!R.pagination.pathPages && onSearch(); };
    const scrolled = () => (byLinks() ? Promise.resolve().then(() => { if (myRun === run) capture(myRun, false); }) : byScroll()
      ? scrollWalk(myRun).then(res => { if (res && myRun === run) { view.scroll = res; capture(myRun, false); } })
      : scrollDown().then(() => { if (myRun === run) quiet(myRun, () => capture(myRun, false)); }));
    quiet(myRun, async () => {
      if (!autopilot) { capture(myRun, false); return; }
      const first = stopSign();
      if (!first) { scrolled(); return; }
      if (first.reason === 'challenge' && (await confirmed(myRun, first)) === null) { scrolled(); return; }
      if (myRun === run) capture(myRun, false, true);
    });
  }

  // A new address without a new document. On a scroll-mode search, an address of the SAME search (same signature:
  // the site rewrote it while the list grew) is the same page view: its cards keep accumulating and its captures
  // keep replacing one another. Anything else is a new page.
  function sameView(href) {
    const R = rules();
    if (!view || !R || R.pagination.mode !== 'scroll') return false;
    try {
      const a = C.searchSignature(view.url), b = C.searchSignature(href);
      return !!a && a === b;
    } catch (e) { return false; }
  }

  function check() {
    if (!alive) return;
    const key = C.dedupKey(location.href);
    if (key === lastKey) return;
    lastKey = key;
    if (sameView(location.href)) { view.moved = true; if (view.nudge) view.nudge(); return; }
    schedule();
  }

  // ---- messages of the service worker: photo count, autopilot notices and its clock ---------------------------------
  let tick = null;
  chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
    if (sender.id !== chrome.runtime.id || !msg) return false;
    if (msg.type === 'where') { sendResponse({ url: location.href }); return false; }
    if (sender.tab) return false;                             // the rest only from the service worker
    if (msg.type === 'ap-wait') sendResponse({ ok: true });
    if (msg.type === 'photos' && msg.count > 0) toast('Affût : ' + msg.count + ' photo' + (msg.count > 1 ? 's' : '') + ' ✓', false);
    if (msg.type === 'ap-toast') toast(String(msg.text || ''), !!msg.error, msg.error ? 60000 : 4000);
    if (msg.type === 'ap-wait') {
      // The service worker may be suspended between two pages: this tab is the clock that wakes it (an alarm is the backup).
      if (msg.ms >= 1000) toast(String(msg.text || ''), false, Math.min(msg.ms, 8000));
      clearTimeout(tick);
      const send = left => chrome.runtime.sendMessage({ type: 'ap-tick' }).catch(() => { if (left > 0) tick = setTimeout(() => send(left - 1), 1500); });
      tick = setTimeout(() => send(3), Math.max(0, msg.ms || 0));        // wakes the worker if it was suspended; retried while it restarts
    }
    return false;
  });

  // The configuration in force: the last valid document the service worker stored (the built-in one otherwise).
  function loadConfig(doc) {
    C.resetConfig();
    if (doc) { try { C.useConfig(doc, { extVersion: chrome.runtime.getManifest().version }); } catch (e) { /* built-in */ } }
  }
  try {
    chrome.storage.onChanged.addListener((changes, area) => { if (area === 'local' && changes.remoteConfig) loadConfig((changes.remoteConfig.newValue || {}).doc); });
  } catch (e) { /* no storage events: the next page load reads it */ }

  let started = false;
  const start = () => { if (!started) { started = true; check(); setInterval(check, POLL_MS); } };
  chrome.storage.local.get('remoteConfig').then(s => loadConfig((s.remoteConfig || {}).doc), () => {}).then(start, start);
  // Both sites route on the client: watch the address (history calls made by the page are not visible from here).
  window.addEventListener('popstate', () => setTimeout(() => started && check(), 0));
  try { if (window.navigation) window.navigation.addEventListener('navigatesuccess', () => started && check()); } catch (e) { /* older Chrome */ }
})();
