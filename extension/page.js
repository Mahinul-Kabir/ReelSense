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

  function instagram(out) {
    const thread = location.pathname.match(/^\/direct\/t\/(\d+)/)?.[1];
    const store = thread && instagramStore();
    if (!store) return false;
    const queue = store.getRecordIDs()
      .filter((id) => {
        const r = store.get(id);
        return r?.__typename === "XFBIGDirectViewerThread" && String(r.thread_key) === thread;
      })
      .map((id) => [id, 0]);
    const me = String(store.get(queue[0]?.[0])?.viewer_id || "");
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
    messages.sort((a, b) => a.timestamp_ms - b.timestamp_ms);
    for (const m of messages) {
      const content = store.get(m.content?.__ref), card = store.get(content?.xma?.__ref);
      const sender = store.get(m.sender?.__ref);
      const mine = sender?.igid && String(sender.igid) === me;
      const by = mine ? "You" : String(sender?.name || ""), at = Number(m.timestamp_ms) || 0;
      collect(card?.target_url, out, by, at);
      collect(m.text_body, out, by, at);
    }
    return true;
  }

  // Messenger uses real links, both on its full page and in pop-up chats. It describes each message as
  // "At Wednesday 3:07am, Alex: the message", of which only the time and the name are used.
  const LABEL = /^At (.{0,40}?\d{1,2}[:.]\d{2}(?:\s*[ap]\.?\s?m\.?)?), (.{1,80}?):(?:\s|$)/i;
  function messenger(out) {
    let areas = [...document.querySelectorAll('[aria-label^="Messages in conversation" i]')];
    const fullPage = location.hostname.endsWith("messenger.com") || location.pathname.startsWith("/messages");
    if (!areas.length && fullPage) areas = [...document.querySelectorAll("[role=main]")]; // other languages
    for (const area of areas) for (const a of area.querySelectorAll("a[href]")) {
      const m = LABEL.exec(a.closest('[aria-label^="At "]')?.getAttribute("aria-label") || "");
      collect(a.href, out, m?.[2], 0, m?.[1]);
    }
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
  window.__reelsenseStop = () => clearInterval(timer);
  scan();
})();
