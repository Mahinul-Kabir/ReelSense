// Puts a small ReelSense button on the reel you are watching. A click sends that reel's address to the
// ReelSense app on this PC and shows its summary next to the button. Nothing else is read or sent.
(() => {
  const LAYER = "reelsense-buttons";
  document.getElementById(LAYER)?.remove(); // left behind by an older copy
  const host = location.hostname.replace(/^www\./, "");
  // How a reel's address looks on each site: [pattern with the reel's id, address to send]
  const SITE = {
    "instagram.com": [/^(?:https:\/\/www\.instagram\.com)?\/(?:[\w.]+\/)?(?:reels?|p)\/(?!audio\/)([\w-]{5,})/, (id) => `https://www.instagram.com/reel/${id}/`],
    "facebook.com": [/^(?:https:\/\/www\.facebook\.com)?\/reel\/(\d+)/, (id) => `https://www.facebook.com/reel/${id}/`],
    "youtube.com": [/^(?:https:\/\/www\.youtube\.com)?\/shorts\/([\w-]{5,})/, (id) => `https://www.youtube.com/shorts/${id}/`],
    "tiktok.com": [/^(?:https:\/\/www\.tiktok\.com)?\/@[\w.-]*\/video\/(\d+)/, (id) => `https://www.tiktok.com/@i/video/${id}/`],
    "threads.com": [/^(?:https:\/\/www\.threads\.com)?\/@[\w.-]+\/post\/([\w-]{5,})/, (id) => `https://www.threads.com/t/${id}/`],
    "messenger.com": [/(?!)/], // only reels in chats
  }[host];
  if (!SITE) return;
  const address = (path) => { const m = SITE[0].exec(path || ""); return m && SITE[1](m[1]); };

  const ask = async (msg) => {
    try { return await chrome.runtime.sendMessage(msg); } catch { return null; }
  };
  const make = (tag, name, text) => {
    const e = document.createElement(tag);
    e.className = name;
    if (text) e.textContent = text;
    return e;
  };

  const layer = make("div", "");
  layer.id = LAYER;
  layer.style.cssText = "position:fixed;left:0;top:0;width:0;height:0;z-index:2147483000";
  const root = layer.attachShadow({ mode: "open" });
  const css = new CSSStyleSheet();
  css.replaceSync(`
    * { box-sizing: border-box; font-family: "Segoe UI Variable Text", "Segoe UI", sans-serif; }
    .spot { position: fixed; display: flex; align-items: flex-start; gap: 8px; transition: opacity .14s ease-out, visibility .14s; }
    .spot.away { opacity: 0; visibility: hidden; }
    .spot.left { flex-direction: row-reverse; }
    .chat .go { height: 32px; min-width: 32px; padding: 3px; }
    .chat .logo { width: 24px; height: 24px; }
    .chat .logo::after { border-width: 5px 0 5px 8px; }
    .chat .go.busy .logo::after { width: 17px; height: 17px; border-width: 0; }
    .go { height: 40px; min-width: 40px; padding: 5px; border-radius: 20px; border: 1px solid #ffffff33; cursor: pointer;
      background: #1b1e24e6; color: #eef1f5; display: flex; align-items: center; font-size: 13px; font-weight: 600;
      box-shadow: 0 2px 10px #0006; flex: none; }
    .go:hover { background: #262a32; }
    .go:focus-visible { outline: 2px solid #12a37a; outline-offset: 2px; }
    .logo { width: 28px; height: 28px; border-radius: 50%; flex: none; display: grid; place-items: center;
      background: linear-gradient(135deg, #1cc293, #0b7d6e); }
    .logo::after { content: ""; margin-left: 3px; border: solid transparent; border-width: 6px 0 6px 10px; border-left-color: #fff; }
    .words { max-width: 0; overflow: hidden; white-space: nowrap; transition: max-width .18s ease-out, padding .18s ease-out; }
    .go:hover .words, .go:focus-visible .words, .go.busy .words, .go.done .words, .go.error .words { max-width: 190px; padding: 0 9px 0 8px; }
    .go.busy .logo { background: conic-gradient(#12a37a, #12a37a22); animation: turn 1s linear infinite; }
    .go.busy .logo::after { border: 0; margin: 0; width: 20px; height: 20px; border-radius: 50%; background: #1b1e24; }
    @keyframes turn { to { transform: rotate(1turn); } }
    @media (prefers-reduced-motion: reduce) { .go.busy .logo { animation-duration: 6s; } .words { transition: none; } }
    .Watch { color: #6fe0b8; } .Maybe { color: #f2c76a; } .Skip, .error .words { color: #f29a94; }
    .panel { width: 270px; max-height: 320px; overflow: auto; padding: 12px 14px; border-radius: 14px; background: #1b1e24f5;
      color: #eef1f5; border: 1px solid #343a44; box-shadow: 0 6px 24px #0008; font-size: 13px; line-height: 1.45; user-select: text; }
    .panel .top { display: flex; justify-content: space-between; align-items: center; font-weight: 600; margin-bottom: 6px; }
    .panel .why { color: #9aa5b3; font-size: 12px; margin-top: 8px; }
    .panel button { background: none; border: 0; color: #9aa5b3; cursor: pointer; font-size: 18px; line-height: 1; padding: 2px 4px; }
    .panel button:hover { color: #eef1f5; }`);
  root.adoptedStyleSheets = [css];
  // Clicks here must not also pause or like the video
  for (const type of ["click", "dblclick", "mousedown", "mouseup", "pointerdown", "pointerup", "keydown", "keyup", "touchstart", "wheel"]) {
    layer.addEventListener(type, (e) => e.stopPropagation(), { passive: true });
  }

  const BUSY = ["queued", "downloading", "summarizing"];
  const spots = new Map(); // reel address -> its button

  function spotFor(url) { // starts invisible, so that it fades in
    const s = { url, box: make("div", "spot away"), go: make("button", "go"), words: make("span", "words", "Summarize"), asked: 0, open: false, state: {} };
    s.go.type = "button";
    s.go.setAttribute("aria-label", "ReelSense: Summarize");
    s.go.append(make("span", "logo"), s.words);
    s.go.addEventListener("click", () => click(s));
    s.box.append(s.go);
    root.append(s.box);
    ask({ ask: "state", url }).then((r) => r && show(s, r)); // it may have been summarized before
    return s;
  }

  function click(s) {
    if (s.state.status === "done") {
      s.open = !s.open;
      return show(s, s.state);
    }
    if (s.asked) return;
    s.asked = Date.now();
    s.open = true;
    show(s, { status: "queued" });
    ask({ ask: "summarize", url: s.url }).then((r) => {
      if (!r) { s.asked = 0; show(s, { status: "error", error: "Open the ReelSense app first." }); } else follow(s);
    });
  }

  async function follow(s) {
    let misses = 0, started = false;
    while (s.asked && chrome.runtime?.id) {
      await new Promise((r) => setTimeout(r, 900));
      const r = await ask({ ask: "state", url: s.url });
      if (!r && ++misses < 5) continue;
      if (BUSY.includes(r?.status)) started = true;
      const waiting = r && (BUSY.includes(r.status) || (r.status === "new" && !started && Date.now() - s.asked < 8000));
      if (!waiting) s.asked = 0;
      show(s, r ? (waiting && r.status === "new" ? { status: "queued" } : r) : { status: "error", error: "ReelSense was closed." });
    }
  }

  function show(s, r) {
    s.state = r;
    const busy = BUSY.includes(r.status);
    s.go.className = "go" + (busy ? " busy" : r.status === "done" ? " done" : r.status === "error" ? " error" : "");
    s.words.className = "words" + (r.status === "done" ? " " + r.verdict : "");
    s.words.textContent = busy ? r.text || "Waiting its turn" : r.status === "done" ? `${r.verdict} ${r.score}/10`
      : r.status === "error" ? "Try again" : "Summarize";
    s.go.setAttribute("aria-label", "ReelSense: " + s.words.textContent);
    s.panel?.remove();
    s.panel = null;
    if (s.open && (r.status === "done" || r.status === "error")) {
      s.panel = make("div", "panel");
      const top = make("div", "top"), close = make("button", "", "\u00d7");
      top.append(make("span", r.verdict || "Skip", r.status === "done" ? `${r.verdict} ${r.score}/10` : "Could not summarize it"), close);
      close.setAttribute("aria-label", "Close");
      close.addEventListener("click", () => { s.open = false; show(s, s.state); });
      s.panel.append(top, make("div", "", r.summary || r.error));
      if (r.reason) s.panel.append(make("div", "why", r.reason));
      s.box.append(s.panel);
    }
    place();
  }

  // ----- finding the reels on screen -----
  const seenPart = (r) => Math.max(0, Math.min(r.right, innerWidth) - Math.max(r.left, 0)) * Math.max(0, Math.min(r.bottom, innerHeight) - Math.max(r.top, 0));

  function addressNear(video) {
    const inside = /^xgwrapper-\d+-(\d{8,})/; // TikTok names its player after the video
    for (let e = video.parentElement, n = 0; e && n < 28; e = e.parentElement, n++) {
      if (host === "tiktok.com" && inside.test(e.id)) return SITE[1](inside.exec(e.id)[1]);
      if (e.querySelectorAll("video").length > 1) return null; // links from here on may belong to another reel
      for (const a of e.querySelectorAll("a[href]")) {
        const url = address(a.getAttribute("href"));
        if (url) return url;
      }
    }
    return null;
  }

  // Whether something that is not part of the reel, such as a side panel, lies where the button would go.
  function covered(v, r, x, y) {
    const message = r.small === undefined ? v : v.closest('[aria-label^="At "], [role=row], [role=gridcell]') || v;
    for (const [dx, dy] of [[4, 20], [36, 20], [20, 4], [20, 36]]) {
      for (const top of document.elementsFromPoint(x + dx, y + dy)) { // from the front to the back
        if (top === layer) continue;
        if (top.contains(v)) break; // what follows lies behind the video
        if (message.contains(top)) continue; // part of the same chat message
        for (let e = top; e && !e.contains(v); e = e.parentElement) {
          const b = e.getBoundingClientRect(), look = getComputedStyle(e);
          const inside = b.left > r.left - 8 && b.top > r.top - 8 && b.right < r.right + 8 && b.bottom < r.bottom + 8;
          const see = /^rgba|\//.test(look.backgroundColor) ? parseFloat(/([\d.]+)%?\)$/.exec(look.backgroundColor)?.[1]) : 1;
          if (!inside && (see > 0.3 || (look.backdropFilter || "none") !== "none")) return true;
        }
      }
    }
    return false;
  }

  // The frame around a line of text in a chat: the largest one that is not as wide as the chat.
  function bubble(e) {
    let r = e.getBoundingClientRect(), frame = e;
    const message = r.height < 100 && e.closest('[aria-label^="At "], [role=row]');
    if (!message) return e;
    const wide = message.getBoundingClientRect().width * 0.9;
    for (let p = e.parentElement; p && p !== message; p = p.parentElement) {
      const b = p.getBoundingClientRect();
      if (b.width > wide) break;
      if (b.width >= r.width && b.height >= r.height) { r = b; frame = p; }
    }
    return frame;
  }

  // Reels in an open chat, which page.js marks. A chat scrolls inside its own frame, so cut off what sticks out.
  function chatReels() {
    const out = new Map(), count = {};
    for (const e of document.querySelectorAll("[data-reelsense]")) {
      const frame = bubble(e), whole = frame.getBoundingClientRect();
      let { left, top, right, bottom } = whole;
      if (!whole.width || !whole.height || bottom < 0 || top > innerHeight) continue;
      let chat = { left: 0, right: innerWidth };
      for (let p = frame.parentElement; p && p !== document.body; p = p.parentElement) {
        if (getComputedStyle(p).overflowY === "visible") continue;
        const b = p.getBoundingClientRect();
        if (!chat.found && p.scrollHeight > p.clientHeight + 1 && b.height > 150) chat = { left: b.left, right: b.left + p.clientWidth, found: true };
        left = Math.max(left, b.left); top = Math.max(top, b.top);
        right = Math.min(right, b.right); bottom = Math.min(bottom, b.bottom);
      }
      const small = whole.height < 100;
      if (right - left < 20 || bottom - Math.max(top, 0) < (small ? whole.height * 0.7 : 60)) continue;
      const url = e.dataset.reelsense, n = count[url] = (count[url] || 0) + 1; // the same reel can be there twice
      const own = chat.right - whole.right < whole.left - chat.left;
      const room = own ? whole.left - chat.left >= 44 : chat.right - whole.right >= 44;
      out.set(n > 1 ? `${url} ${n}` : url, { url, own, room, left, top, right, bottom, width: right - left, height: bottom - top, video: frame, small });
    }
    return out;
  }

  function reels() {
    const videos = [];
    for (const v of document.querySelectorAll("video")) {
      // YouTube parks the video off screen until it starts playing, so measure its frame there
      const r = (v.closest("#shorts-player")?.parentElement || v).getBoundingClientRect(), seen = seenPart(r);
      if (r.width >= 180 && r.height >= (host === "threads.com" ? 140 : 240) && seen >= r.width * r.height * 0.5) videos.push([seen, v, r]);
    }
    videos.sort((a, b) => b[0] - a[0]);
    const here = address(location.pathname), out = chatReels();
    videos.slice(0, 4).forEach(([, v, r], n) => {
      // On Threads the largest video may belong to a reply, so there the address next to it counts first
      const url = host === "threads.com" ? addressNear(v) || (n === 0 && here) : (n === 0 && here) || addressNear(v);
      if (!url || out.has(url)) return;
      const cover = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2)?.closest("[role=dialog]");
      if (!cover || cover.contains(v)) out.set(url, Object.assign(r, { video: v })); // not while a window covers the video
    });
    return out;
  }

  let on = false, frame = 0;
  function place() {
    frame = 0;
    const now = on && !document.fullscreenElement ? reels() : new Map();
    let fresh = false;
    for (const [key, r] of now) {
      let s = spots.get(key);
      if (!s) { spots.set(key, s = spotFor(r.url || key)); fresh = true; }
      if (r.own !== undefined) { beside(s, r); continue; }
      const wide = s.panel ? 330 : 60;
      const x = Math.max(8, Math.min(r.small ? r.right + 8 : r.left + 10, innerWidth - wide));
      const down = r.small ? r.height / 2 - 20 : Math.min(r.height * 0.22, 130);
      const y = Math.max(8, Math.min(Math.max(r.top, 0) + down, innerHeight - (s.panel ? 330 : 50)));
      s.box.style.left = x + "px";
      s.box.style.top = y + "px";
      s.hidden = covered(r.video, r, x, y);
    }
    for (const [url, s] of spots) {
      s.box.classList.toggle("away", !now.has(url) || !!s.hidden || !s.placed);
      if (now.has(url)) s.placed = true;
      if (!now.has(url) && !s.asked && spots.size > 20) { s.box.remove(); spots.delete(url); }
    }
    if (now.size && !layer.isConnected) document.documentElement.append(layer);
    if (fresh) soon();
  }

  // In a chat the button sits just outside the message, level with its top, on the side that is empty.
  function beside(s, r) {
    s.box.classList.add("chat");
    s.box.classList.toggle("left", r.own);
    const size = 32, y0 = Math.max(r.top, 0), last = r.bottom - size;
    let y = r.small ? r.top + (r.height - size) / 2 : Math.min(y0 + 2, last);
    s.hidden = covered(r.video, r, r.own ? r.left + 4 : r.right - 40, Math.min(y, last));
    if (s.panel) y = Math.max(8, Math.min(y, innerHeight - 330));
    s.box.style.top = y + "px";
    if (r.own) {
      s.box.style.left = "auto";
      s.box.style.right = document.documentElement.clientWidth - (r.room ? r.left - 8 : r.left + 6 + size) + "px";
    } else {
      s.box.style.right = "auto";
      s.box.style.left = (r.room ? r.right + 8 : r.right - size - 6) + "px";
    }
  }
  const soon = () => { frame ||= requestAnimationFrame(place); };

  // The button only exists while the app is running and its setting is on.
  let checked = 0;
  async function check() {
    checked = Date.now();
    const r = await ask({ ask: "settings" });
    on = !!r?.button;
  }
  const timer = setInterval(() => {
    if (!chrome.runtime?.id) { // the extension was updated: a new copy takes over
      clearInterval(timer);
      removeEventListener("scroll", soon, true);
      removeEventListener("resize", soon);
      layer.remove();
      return;
    }
    if (document.visibilityState !== "visible") return;
    if (Date.now() - checked > (on ? 10000 : 4000) && document.querySelector("video, [data-reelsense]")) check();
    soon();
  }, 400);
  addEventListener("scroll", soon, true);
  addEventListener("resize", soon);
})();
