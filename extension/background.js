// Hands links to the ReelSense app on this PC. Nothing is sent to the internet.
const tell = (msg) => fetch("http://127.0.0.1:47653/links", {
  method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(msg),
});

chrome.runtime.onMessage.addListener((msg, _, reply) => {
  if (msg.ask) { // from the button on a reel, which waits for the answer
    tell(msg).then((r) => (r.ok ? r.json() : null)).then(reply, () => reply(null));
    return true;
  }
  report(msg);
});

async function report(msg) {
  try {
    const r = await tell(msg);
    // The app says which version it comes with. Reload once to pick it up; never twice for the
    // same version, in case this browser loaded the extension from a different folder.
    const latest = r.ok && (await r.text());
    if (latest && latest !== chrome.runtime.getManifest().version) {
      const { tried } = await chrome.storage.local.get("tried");
      if (tried !== latest) {
        await chrome.storage.local.set({ tried: latest });
        chrome.runtime.reload();
      }
    }
  } catch { /* the app is not running */ }
}

// Chrome only adds extensions to pages opened afterwards, so also start in tabs already open.
chrome.runtime.onInstalled.addListener(async () => {
  for (const script of chrome.runtime.getManifest().content_scripts) {
    for (const tab of await chrome.tabs.query({ url: script.matches })) {
      chrome.scripting.executeScript({
        target: { tabId: tab.id }, files: script.js, world: script.world || "ISOLATED",
      }).catch(() => { /* tab is sleeping or closed */ });
    }
  }
});
