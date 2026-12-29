// Runs inside the chat page and finds the reel links of the conversation that is open.
// Only video links leave this file, with who sent them and when. Message text is never collected.
(() => {
  window.__reelsenseStop?.(); // replace an older copy after an update
  // Video sites people share from. The app cleans the address up and drops what is not a video.
  const REEL = new RegExp("https?://(?:[\\w-]+\\.)*(?:" + [
    "instagram\\.com/(?:[\\w.]+/)?(?:reels?|share)/",
    "facebook\\.com/(?:reel/|share/|watch\\b|video\\.php|story\\.php|permalink\\.php|groups/[^/\\s\"]+/(?:posts|permalink)/|[^/\\s\"?]+/(?:videos|posts)/)",
    "fb\\.watch/", "tiktok\\.com/", "youtube\\.com/(?:shorts/|watch\\?)", "youtu\\.be/", "(?:x|twitter)\\.com/\\w+/status/",
    "pin\\.it/", "pinterest\\.[a-z.]+/pin/", "bsky\\.app/profile/", "streamable\\.com/",
    "threads\\.(?:com|net)/(?:@[\\w.-]+/post|t)/",
  ].join("|") + ")[^\\s\"<>]+", "g");

  function collect(text, out, by = "", at = 0, when = "") { // out: link -> who sent it and when
    if (typeof text !== "string" || text.length > 20000) return;
    if (text.includes("%2F")) { try { text = decodeURIComponent(text); } catch { /* not encoded */ } }
    for (const [link] of text.matchAll(REEL)) { out.delete(link); out.set(link, { by, at, when }); } // newest last
  }

  // Instagram draws shared reels as cards without links, but keeps each card's address (target_url)
  // in the page's own data store. Look up the open conversation there and follow it to its messages.
  let env = null;
  function instagramStore() {
    if (env) return env.getStore().getSource();
    const el = document.querySelector("main, [role=main]");
    const key = el && Object.keys(el).find((k) => k.startsWith("__reactFiber$"));
    for (let f = key && el[key]; f && !env; f = f.return) {
      const p = f.memoizedProps;
      env = [p?.value, p?.environment, p?.value?.environment]
        .find((v) => v && typeof v === "object" && typeof v.getStore === "function") || null;
    }
    return env?.getStore().getSource();
  }

  // The button on a reel (button.js) runs apart from this file, so reels in a chat are marked for it.
  const MARK = "data-reelsense";
  let marked = new Set();
  function mark(found) { // found: element -> address
    for (const e of marked) if (!found.has(e)) e.removeAttribute(MARK);
    for (const [e, url] of found) if (e.getAttribute(MARK) !== url) e.setAttribute(MARK, url);
    marked = new Set(found.keys());
  }
  const large = (e) => { const r = e.getBoundingClientRect(); return r.width >= 100 && r.height >= 100; };
  const reelId = (url) => /[?&]v=([\w-]+)/.exec(url)?.[1] || url.split(/[?#]/)[0].split("/").filter(Boolean).pop();
  const firstLink = (...texts) => {
    const found = new Map();
    for (const text of texts) collect(text, found);
    return [...found.keys()][0];
  };

  // The parts of the page around an element, up to the first one that knows the number of a message (owner).
  function partsAround(e, owner) {
    const key = Object.keys(e).find((k) => k.startsWith("__reactFiber$"));
    for (let f = key && e[key], n = 0; f && n < 60; f = f.return, n++) {
      const p = f.memoizedProps;
      if (!p || typeof p !== "object") continue;
      for (const v of Object.values(p)) {
        const id = v && typeof v === "object" ? v.__id : v;
        if (typeof id === "string" && owner.has(id)) return { message: owner.get(id), far: n, top: f };
      }
    }
    return null;
  }

  function instagram(out) {
    const store = instagramStore();
    if (!store) return false;
    const thread = location.pathname.match(/^\/direct\/t\/(\d+)/)?.[1];
    const card = (m) => store.get(store.get(m.content?.__ref)?.xma?.__ref);
    const owner = new Map(); // number of a record -> its message
    let me = "";
    for (const id of store.getRecordIDs()) {
      const r = store.get(id);
      if (r?.__typename === "XFBIGDirectViewerThread") me ||= String(r.viewer_id || "");
      if (r?.__typename !== "SlideMessage" || !firstLink(card(r)?.target_url, r.text_body)) continue;
      for (const n of [id, r.message_id, r.content?.__ref, store.get(r.content?.__ref)?.xma?.__ref]) if (n) owner.set(n, r);
    }
    const found = new Map(), shown = new Map(), hits = []; // shown: message -> its picture
    if (owner.size) for (const e of document.querySelectorAll("img, a[href]")) {
      if (e.tagName === "A" ? !firstLink(e.href) : !large(e)) continue;
      const hit = partsAround(e, owner);
      if (hit) hits.push({ e, ...hit });
    }
    for (const hit of hits) {
      // A part that also holds other messages is the whole list, so the element is not this message's picture
      const list = hits.some((h) => {
        if (h.message === hit.message) return false;
        for (let f = h.top, n = 0; f && n < 60; f = f.return, n++) if (f === hit.top || f === hit.top.alternate) return true;
        return false;
      });
      if (!list && !(shown.get(hit.message)?.far <= hit.far)) shown.set(hit.message, hit);
    }
    for (const [m, { e }] of shown) found.set(e, firstLink(card(m)?.target_url, m.text_body));
    mark(found);
    // A small chat window on another page: only the messages it shows
    const messages = thread ? threadMessages(store, thread) : [...shown.keys()];
    messages.sort((a, b) => a.timestamp_ms - b.timestamp_ms);
    for (const m of messages) {
      const sender = store.get(m.sender?.__ref), user = store.get(sender?.user_dict?.__ref);
      const mine = sender?.igid && String(sender.igid) === me;
      const by = mine ? "You" : String(sender?.name || user?.full_name || user?.username || "");
      const at = Number(m.timestamp_ms) || 0;
      collect(card(m)?.target_url, out, by, at);
      collect(m.text_body, out, by, at);
    }
    return !!thread || messages.length > 0;
  }

  function threadMessages(store, thread) {
    const queue = store.getRecordIDs()
      .filter((id) => {
        const r = store.get(id);
        return r?.__typename === "XFBIGDirectViewerThread" && String(r.thread_key) === thread;
      })
      .map((id) => [id, 0]);
    const seen = new Set(queue.map(([id]) => id)), messages = [];
    while (queue.length && seen.size < 20000) {
      const [id, depth] = queue.shift(), r = store.get(id);
      if (!r) continue;
      if (r.__typename === "SlideMessage") { messages.push(r); continue; }
      if (depth > 5 || (depth && /ViewerThread$|User|Mailbox|Viewer$/.test(r.__typename || ""))) continue;
      for (const v of Object.values(r)) {
        for (const next of v?.__ref ? [v.__ref] : v?.__refs || []) {
          if (next && !seen.has(next)) { seen.add(next); queue.push([next, depth + 1]); }
        }
      }
    }
    return messages;
  }

  // Messenger uses real links, both on its full page and in pop-up chats. It describes each message as
  // "At Wednesday 3:07am, Alex: the message", of which only the time and the name are used.
  const LABEL = /^At (.{0,40}?\d{1,2}[:.]\d{2}(?:\s*[ap]\.?\s?m\.?)?), (.{1,80}?):(?:\s|$)/i;
  function messenger(out) {
    let areas = [...document.querySelectorAll('[aria-label^="Messages in conversation" i]')];
    const fullPage = location.hostname.endsWith("messenger.com") || location.pathname.startsWith("/messages");
    if (!areas.length && fullPage) areas = [...document.querySelectorAll("[role=main]")]; // other languages
    const found = new Map(), best = new Map();
    for (const area of areas) for (const a of area.querySelectorAll("a[href]")) {
      const message = a.closest('[aria-label^="At "]');
      const m = LABEL.exec(message?.getAttribute("aria-label") || ""), url = firstLink(a.href);
      collect(a.href, out, m?.[2], 0, m?.[1]);
      if (!url) continue;
      const e = large(a) ? a : [...(message || a).querySelectorAll("img")].find(large) || a;
      // One button per message for a link and its preview: on the larger of the two
      const size = e.getBoundingClientRect().width * e.getBoundingClientRect().height, last = message && best.get(message);
      if (last && last.id === reelId(url)) {
        if (last.size >= size) continue;
        found.delete(last.e);
      }
      if (message) best.set(message, { e, size, id: reelId(url) });
      found.set(e, url);
    }
    mark(found);
    return areas.length > 0;
  }

  function scan() {
    if (document.visibilityState !== "visible") return;
    const out = new Map();
    let chat = false;
    try { chat = location.hostname.endsWith("instagram.com") ? instagram(out) : messenger(out); }
    catch { env = null; }
    if (chat) window.postMessage({ reelsense: [...out].slice(-30).map(([url, x]) => ({ url, ...x })) }, location.origin);
  }
  const timer = setInterval(scan, 2000);
  // Messages that scroll into view get their button soon, not at the next round
  let waiting = 0;
  const soon = () => { waiting ||= setTimeout(() => { waiting = 0; scan(); }, 300); };
  addEventListener("scroll", soon, true);
  document.addEventListener("visibilitychange", soon);
  window.__reelsenseStop = () => {
    clearInterval(timer);
    removeEventListener("scroll", soon, true);
    document.removeEventListener("visibilitychange", soon);
    mark(new Map());
  };
  scan();
})();
