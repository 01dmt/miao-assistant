// Only create a minimized host when the current profile has no normal window.
// The first tab belongs to this extension. Never close a whole window.
const miaoHostUrl = chrome.runtime.getURL?.("miao-quiet.html");
const miaoHostKey = "miaoQuietHost";
let miaoHost = null;
const miaoReady = chrome.storage?.session?.get(miaoHostKey).then(data => {
  miaoHost = data[miaoHostKey] || null;
}).catch(() => {});
let miaoCreating = null;
let miaoCleanupTimer;

async function miaoNewHost() {
  const host = await chrome.windows.create({ type: "normal", state: "minimized", url: miaoHostUrl });
  if (!host || host.incognito || !Number.isInteger(host.id)) throw new Error("No background window");
  try {
    // macOS finishes the minimize transition asynchronously.
    for (let i = 0; i < 20; i++) {
      await sleep(100);
      const win = await chrome.windows.get(host.id, {populate:true});
      if (win.state === "minimized" && !win.focused && win.tabs.length === 1 &&
          win.tabs[0].url === miaoHostUrl) {
        miaoHost = { windowId: win.id, tabId: win.tabs[0].id };
        await chrome.storage.session.set({[miaoHostKey]: miaoHost});
        return win.id;
      }
    }
    throw new Error("Background window unavailable");
  } finally { miaoScheduleCleanup(); }
}

async function miaoWindowId() {
  if (!chrome.windows) return undefined;
  await miaoReady;
  if (miaoCreating) return miaoCreating;
  const windows = await chrome.windows.getAll({windowTypes:["normal"], populate:true});
  const existing = windows.find(w => !w.incognito && w.state === "minimized")
      || windows.find(w => !w.incognito && !w.tabs.some(t => t.url === miaoHostUrl));
  if (existing) return existing.id;
  if (!miaoCreating) miaoCreating = miaoNewHost().finally(() => { miaoCreating = null; });
  return miaoCreating;
}

function miaoBusy() {
  return miaoCreating || inFlight > 0 || state.connected || Date.now() - state.lastJob < 15000;
}

function miaoForgetHost() {
  miaoHost = null;
  chrome.storage.session.remove(miaoHostKey).catch(() => {});
}

async function miaoCleanup() {
  await miaoReady;
  const saved = miaoHost;
  if (!saved || miaoBusy()) return;
  const win = await chrome.windows.get(saved.windowId, {populate:true});
  if (miaoHost !== saved || miaoBusy() || win.incognito || win.focused ||
      win.state !== "minimized" || win.tabs.length !== 1) return;
  const tab = win.tabs[0];
  if (tab.id !== saved.tabId || tab.url !== miaoHostUrl || tab.pendingUrl || tab.pinned) return;
  await chrome.tabs.remove(tab.id);
  if (miaoHost === saved) miaoForgetHost();
}

function miaoScheduleCleanup() {
  clearTimeout(miaoCleanupTimer);
  miaoCleanupTimer = setTimeout(() => miaoCleanup().catch(() => {}), 15000);
}
chrome.windows?.onFocusChanged?.addListener(async id => {
  await miaoReady;
  if (miaoHost?.windowId === id) miaoForgetHost();
});
chrome.tabs.onRemoved.addListener(async (id, info) => {
  await miaoReady;
  if (!miaoHost) return;
  if (miaoHost.tabId === id) miaoForgetHost();
  else if (info?.windowId === miaoHost.windowId) miaoScheduleCleanup();
});
chrome.alarms.onAlarm.addListener(a => {
  if (a.name === "taobao-cli-poll") miaoCleanup().catch(() => {});
});
