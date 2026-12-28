// 发射台标签页的「自有」判定：插件只允许关闭自己 tabs.create 出来的页面。
// 全部离线：chrome.* 是本地替身，不联网、不开任何真实浏览器。
"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const { webcrypto } = require("node:crypto");

const BACKGROUND = path.join(__dirname, "..", "extension", "unpacked", "background.js");
const SOURCE = fs.readFileSync(BACKGROUND, "utf8");

const ALIMAMA = "https://one.alimama.com/index.html";
const SYCM = "https://sycm.taobao.com/robots.txt";
const ALIMAMA_JOB = { launch: ALIMAMA, url: "https://one.alimama.com/report/query.json", method: "POST" };
const SYCM_JOB = { launch: SYCM, url: "https://sycm.taobao.com/cc/daily.json", method: "GET" };
const USER_TAB_ID = 42;
const USER_TAB_URL = "https://one.alimama.com/index.html?spm=a2.x";

function createWorld({ tabs = new Map(), session = {}, nextId = 500 } = {}) {
  const calls = { create: [], remove: [], get: [], query: [] };
  const listeners = { activated: [], removed: [], replaced: [], updated: [] };
  const world = { tabs, calls, listeners, session, nextId, onCreate: null };

  world.fire = async (name, arg) => { for (const fn of listeners[name]) await fn(arg); };

  world.chrome = {
    runtime: {
      id: "test-extension-id",
      getManifest: () => ({ version: "0.10.2" }),
      onMessage: { addListener() {} }, onStartup: { addListener() {} }, onInstalled: { addListener() {} },
      reload() {},
    },
    alarms: { create() {}, onAlarm: { addListener() {} } },
    storage: {
      local: { get: async () => ({}), set: async () => {} },
      session: {
        get: async (key) => ({ [key]: world.session[key] === undefined ? undefined : JSON.parse(JSON.stringify(world.session[key])) }),
        set: async (obj) => { for (const [k, v] of Object.entries(obj)) world.session[k] = JSON.parse(JSON.stringify(v)); },
      },
    },
    tabs: {
      create: async ({ url, active }) => {
        const tab = { id: world.nextId++, url, status: "complete", active: !!active, discarded: false, windowId: 1 };
        tabs.set(tab.id, tab);
        calls.create.push(tab.id);
        if (world.onCreate) world.onCreate(tab);
        if (tab.active) await world.fire("activated", { tabId: tab.id, windowId: 1 });
        return { ...tab };
      },
      get: async (id) => {
        calls.get.push(id);
        const tab = tabs.get(id);
        if (!tab) throw new Error("No tab with id: " + id);
        return { ...tab };
      },
      query: async ({ url }) => {
        calls.query.push(url);
        const prefix = url.endsWith("*") ? url.slice(0, -1) : url;
        return [...tabs.values()].filter((t) => t.url.startsWith(prefix)).map((t) => ({ ...t }));
      },
      remove: async (id) => {
        calls.remove.push(id);
        if (!tabs.has(id)) throw new Error("No tab with id: " + id);
        tabs.delete(id);
        await world.fire("removed", id);
      },
      onActivated: { addListener: (fn) => listeners.activated.push(fn) },
      onRemoved: { addListener: (fn) => listeners.removed.push(fn) },
      onReplaced: { addListener: (fn) => listeners.replaced.push(fn) },
      onUpdated: { addListener: (fn) => listeners.updated.push(fn) },
    },
    cookies: { get: async () => null },
    scripting: { executeScript: async () => [{ result: { status: 200, text: "{}" } }] },
  };
  return world;
}

// 把 background.js 原样装进沙箱：时间可控（每次 setTimeout 推进虚拟时钟），
// 60000ms 的「空闲 60 秒后关闭」定时器留给测试手动触发。
function loadExtension(world) {
  const longTimers = [];
  let now = 1_700_000_000_000;
  const sandbox = {
    console: { log() {}, error() {} },
    URL, AbortSignal, TextDecoder, TextEncoder, btoa, atob,
    crypto: webcrypto,
    navigator: { userAgent: "Mozilla/5.0 Chrome/131.0.0.0 Safari/537.36" },
    fetch: async () => { throw new Error("离线测试：不联网"); },
    importScripts: () => {},
    chrome: world.chrome,
    Date: { now: () => now },
    setTimeout: (fn, ms = 0, ...args) => {
      const timer = { fn: () => fn(...args), ms, cleared: false };
      if (ms >= 60000) { longTimers.push(timer); return timer; }
      now += ms;
      queueMicrotask(() => { if (!timer.cleared) timer.fn(); });
      return timer;
    },
    clearTimeout: (timer) => { if (timer) timer.cleared = true; },
  };
  vm.createContext(sandbox);
  vm.runInContext(
    SOURCE + "\n;this.__test = { launchTab, scheduleClose, runInPage, owned, helpers, ownedReady };",
    sandbox, { filename: "background.js" });
  const api = sandbox.__test;
  api.runIdleTimer = async () => {
    const due = longTimers.splice(0);
    for (const timer of due) if (!timer.cleared) await timer.fn();
  };
  api.longTimers = longTimers;
  return api;
}

function worldWithUserTab(options = {}) {
  const tabs = new Map([[USER_TAB_ID, { id: USER_TAB_ID, url: USER_TAB_URL, status: "complete", active: false,
                                         discarded: false, windowId: 1 }]]);
  return createWorld({ tabs, ...options });
}

test("用户自己开着的万相台页面：被复用后空闲 60 秒也不会被关", async () => {
  const world = worldWithUserTab();
  const api = loadExtension(world);
  await api.runInPage(ALIMAMA_JOB);
  assert.deepEqual(world.calls.create, [], "用户页面已存在，应该复用而不是新建");
  assert.deepEqual(world.calls.remove, []);
  await api.runIdleTimer();
  assert.deepEqual(world.calls.remove, [], "空闲清理一次都不许关用户的万相台页面");
  assert.ok(world.tabs.has(USER_TAB_ID), "用户的万相台标签页必须还在");
  assert.deepEqual({ ...api.owned }, {}, "复用的用户页面绝不能进自有集合");
});

test("用户开着万相台、插件只跑生意参谋：空闲时只关插件自己新建的发射台", async () => {
  const world = worldWithUserTab();
  const api = loadExtension(world);
  await api.runInPage(SYCM_JOB);
  const created = world.calls.create;
  assert.equal(created.length, 1, "生意参谋应该自己新建一个 robots.txt 发射台");
  await api.runIdleTimer();
  assert.deepEqual(world.calls.remove, created, "只许关插件自己新建的那一个");
  assert.ok(world.tabs.has(USER_TAB_ID), "用户的万相台页面必须完好");
  assert.equal(world.tabs.has(created[0]), false);
});

test("插件自己新建的万相台发射台：没人动就按空闲规则正常关掉", async () => {
  const world = createWorld();
  const api = loadExtension(world);
  await api.runInPage(ALIMAMA_JOB);
  assert.equal(world.calls.create.length, 1);
  await api.runIdleTimer();
  assert.deepEqual(world.calls.remove, world.calls.create);
  assert.equal(world.tabs.size, 0);
});

test("用户主动切到插件新建的标签页：接管后永不再自动关", async () => {
  const world = createWorld();
  const api = loadExtension(world);
  await api.runInPage(ALIMAMA_JOB);
  const own = world.calls.create[0];
  await world.fire("activated", { tabId: own, windowId: 1 });
  assert.deepEqual({ ...api.owned }, {}, "用户一激活就该退出自有集合");
  await api.runIdleTimer();
  assert.deepEqual(world.calls.remove, []);
  assert.ok(world.tabs.has(own), "用户接管后的页面不许再关");
});

test("关闭前复核 active：正被用户看着的页面跳过不关", async () => {
  const world = createWorld();
  const api = loadExtension(world);
  await api.runInPage(SYCM_JOB);
  const own = world.calls.create[0];
  world.tabs.get(own).active = true;          // 没有 onActivated 事件，但 tabs.get 说它现在在前台
  await api.runIdleTimer();
  assert.deepEqual(world.calls.remove, []);
  assert.ok(world.tabs.has(own));
  assert.deepEqual({ ...api.owned }, {}, "跳过关闭后就不再算自有页");
});

test("Service Worker 重启后从 storage.session 恢复：仍只关自己的页", async () => {
  const world = worldWithUserTab();
  const first = loadExtension(world);
  await first.runInPage(SYCM_JOB);
  const own = world.calls.create[0];
  assert.deepEqual(world.session.ownedTabs, { [SYCM]: own }, "自有页要写进 storage.session");

  // 模拟 MV3 Service Worker 被回收后重启：全新的沙箱、同一个浏览器与同一份会话存储
  const restarted = loadExtension(world);
  await restarted.ownedReady;
  assert.deepEqual({ ...restarted.owned }, { [SYCM]: own }, "重启后应能从 storage.session 认回自己建的页");
  restarted.scheduleClose();
  await restarted.runIdleTimer();
  assert.deepEqual(world.calls.remove, [own], "重启后也只许关自己建的那个页");
  assert.ok(world.tabs.has(USER_TAB_ID), "用户的万相台页面必须完好");
});

test("没有 chrome.storage.session 的环境：照样只关自己的页", async () => {
  const world = worldWithUserTab();
  delete world.chrome.storage.session;
  const api = loadExtension(world);
  await api.runInPage(ALIMAMA_JOB);            // 复用用户页
  await api.runIdleTimer();
  assert.deepEqual(world.calls.remove, []);
  await api.runInPage(SYCM_JOB);               // 新建自己的发射台
  const own = world.calls.create[0];
  await api.runIdleTimer();
  assert.deepEqual(world.calls.remove, [own]);
  assert.ok(world.tabs.has(USER_TAB_ID));
});

test("打开失败（被带去登录页）时只关本次刚新建的那个页", async () => {
  const world = worldWithUserTab();
  world.onCreate = (tab) => { tab.url = "https://login.taobao.com/member/login.jhtml"; };
  const api = loadExtension(world);
  const out = await api.runInPage(SYCM_JOB);
  assert.equal(out.notLanded, true);
  assert.equal(world.calls.create.length, 1);
  assert.deepEqual(world.calls.remove, world.calls.create, "只许关本次刚建的页");
  assert.ok(world.tabs.has(USER_TAB_ID), "用户的页面不受影响");
  assert.deepEqual({ ...api.owned }, {}, "没打开成功的页不算自有页");
});

test("静态守卫：scheduleClose 里不许再按地址批量查/删标签页", () => {
  const from = SOURCE.indexOf("function scheduleClose()");
  const to = SOURCE.indexOf("async function runInPage", from);
  assert.ok(from > 0 && to > from, "找不到 scheduleClose 函数体");
  const body = SOURCE.slice(from, to);
  assert.equal(/tabs\.query/.test(body), false, "scheduleClose 不许再按地址批量查标签页");
  assert.equal(/Object\.keys\(SITES\)/.test(body), false, "scheduleClose 不许再遍历全部平台批量清理");
  assert.ok(/Object\.keys\(owned\)/.test(body), "scheduleClose 只能按 owned 里的自有 ID 关闭");
  assert.ok(/tab\.active === true/.test(body), "关闭前必须复核标签页没有被用户激活查看");
});
