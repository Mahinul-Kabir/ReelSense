// Passes links from the page to the extension's background worker.
(() => {
  const send = (msg) => {
    try { chrome.runtime.sendMessage(msg).catch(() => {}); } catch { /* extension was reloaded */ }
  };
  send({ hello: true });
  window.addEventListener("message", (e) => {
    if (e.source !== window || !Array.isArray(e.data?.reelsense)) return;
    const links = e.data.reelsense.filter((x) => typeof x?.url === "string").slice(0, 30);
    send({ chat: location.hostname.endsWith("instagram.com") ? "Instagram" : "Messenger", links });
  });
})();
