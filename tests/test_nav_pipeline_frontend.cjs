const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
const competitorsSource = fs.readFileSync(path.join(__dirname, "../web/competitors.js"), "utf8");
const taskStoreSource = fs.readFileSync(path.join(__dirname, "../web/task_store.js"), "utf8");

function decodeHtml(str) {
  return String(str ?? "")
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&amp;/g, "&");
}

function matchMockSelector(el, sel) {
  const s = String(sel || "").trim();
  if (s.startsWith("#")) return el.id === s.slice(1);
  if (s.startsWith(".")) return String(el.attrs?.class || "").split(/\s+/).includes(s.slice(1));
  const m = s.match(/^([a-zA-Z0-9-]+)?\[([a-zA-Z0-9-]+)(?:="([^"]*)")?\](:checked)?$/);
  if (!m) return false;
  const [, tag, attr, val, checkedOnly] = m;
  if (tag && el.tagName.toLowerCase() !== tag.toLowerCase()) return false;
  if (!Object.hasOwn(el.attrs, attr)) return false;
  if (val !== undefined && el.attrs[attr] !== val) return false;
  if (checkedOnly && !el.checked) return false;
  return true;
}

function parseTagsFromHtml(html) {
  const tags = [];
  const stack = [];
  const voidTags = new Set(["img", "input", "br", "hr", "meta", "link", "area", "base", "col", "embed", "param", "source", "track", "wbr"]);
  const tagRe = /<(\/?)([a-zA-Z0-9-]+)((?:\s+[^<>]*?)?)\s*(\/?)>/g;
  let m;
  while ((m = tagRe.exec(String(html || "")))) {
    const isClosing = m[1] === "/";
    const tagName = m[2].toLowerCase();
    const selfClosing = m[4] === "/" || voidTags.has(tagName);
    if (isClosing) {
      for (let i = stack.length - 1; i >= 0; i -= 1) {
        if (stack[i].tagName.toLowerCase() === tagName) {
          stack.length = i;
          break;
        }
      }
      continue;
    }
    const attrStr = m[3] || "";
    const attrs = {};
    const attrRe = /([a-zA-Z0-9:-]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'))?/g;
    let a;
    while ((a = attrRe.exec(attrStr))) {
      const name = a[1].toLowerCase();
      attrs[name] = a[2] !== undefined ? decodeHtml(a[2]) : (a[3] !== undefined ? decodeHtml(a[3]) : "");
    }
    const el = makeMockElement(attrs.id || "");
    el.tagName = tagName.toUpperCase();
    el.attrs = attrs;
    el.value = attrs.value ?? "";
    el.checked = Object.hasOwn(attrs, "checked");
    el.disabled = Object.hasOwn(attrs, "disabled");
    el._descendants = [];
    el._hasDynamicHtml = false;
    el.querySelectorAll = (sel) => {
      if (el._hasDynamicHtml) {
        el._descendants = parseTagsFromHtml(el.innerHTML);
        el._hasDynamicHtml = false;
      }
      return el._descendants.filter((child) => matchMockSelector(child, sel));
    };
    el.querySelector = (sel) => el.querySelectorAll(sel)[0] || null;
    for (const [k, v] of Object.entries(attrs)) {
      if (k.startsWith("data-")) {
        const camel = k.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
        el.dataset[camel] = v;
      }
    }
    for (const ancestor of stack) ancestor._descendants.push(el);
    tags.push(el);
    if (!selfClosing) stack.push(el);
  }
  return tags;
}

function makeMockElement(id = "", { interactiveDom = false } = {}) {
  const listeners = new Map();
  const classes = new Set();
  let _innerHTML = "";
  let _parsed = null;
  let _firstChild = null;
  const getParsed = () => {
    if (!interactiveDom) return [];
    if (!_parsed) _parsed = parseTagsFromHtml(_innerHTML);
    return _parsed;
  };
  const queryParsed = (sel) => {
    if (!interactiveDom) return [];
    return getParsed().filter((el) => matchMockSelector(el, sel));
  };
  const el = {
    id,
    isConnected: true,
    get innerHTML() { return _innerHTML; },
    set innerHTML(val) {
      _innerHTML = String(val ?? "");
      el.writeCount = (el.writeCount || 0) + 1;
      _parsed = null;
      _firstChild = null;
      el._hasDynamicHtml = true;
    },
    get firstElementChild() {
      if (!interactiveDom || !_innerHTML.trim()) return null;
      if (!_firstChild) {
        const child = makeMockElement("", { interactiveDom: true });
        child.querySelectorAll = (sel) => queryParsed(sel);
        child.querySelector = (sel) => queryParsed(sel)[0] || null;
        child.remove = () => {
          child.isConnected = false;
          el.innerHTML = "";
        };
        _firstChild = child;
      }
      return _firstChild;
    },
    textContent: "",
    value: "",
    checked: false,
    disabled: false,
    open: false,
    style: {},
    dataset: {},
    handlers: {},
    children: [],
    classList: {
      add(...cls) { cls.forEach((c) => classes.add(c)); },
      remove(...cls) { cls.forEach((c) => classes.delete(c)); },
      toggle(c, force) {
        if (force === undefined) {
          if (classes.has(c)) classes.delete(c);
          else classes.add(c);
        } else if (force) classes.add(c);
        else classes.delete(c);
      },
      contains: (c) => classes.has(c),
    },
    setAttribute() {},
    closest() { return null; },
    getClientRects() { return [{}]; },
    querySelector(sel) {
      return this.querySelectorAll(sel)[0] || null;
    },
    querySelectorAll(sel) {
      return queryParsed(sel);
    },
    addEventListener(event, handler) {
      this.handlers[event] = handler;
      if (!listeners.has(event)) listeners.set(event, []);
      listeners.get(event).push(handler);
    },
    dispatch(event, payload = {}) {
      for (const fn of (listeners.get(event) || [])) fn(payload);
    },
    append(child) {
      this.children.push(child);
      if (child && typeof child === "object") child.parentNode = this;
    },
    remove() { this.isConnected = false; },
    focus() {},
    select() {},
    showModal() { this.open = true; },
    close() {
      const wasOpen = this.open;
      this.open = false;
      if (wasOpen) this.dispatch("close", {});
    },
  };
  return el;
}

function createApp({
  fixtures = {},
  fetchOverride = null,
  interactiveDom = true,
  appWindow = null,
} = {}) {
  const nodes = new Map();
  const node = (id) => {
    if (!nodes.has(id)) nodes.set(id, makeMockElement(id, { interactiveDom }));
    return nodes.get(id);
  };
  const requests = [];
  const toasts = [];
  const pendingTimers = [];
  let nextTimerId = 1;
  const noOp = () => {};
  const body = makeMockElement("body", { interactiveDom });
  class MockURL extends URL {}
  MockURL.createObjectURL = () => "blob:test";
  MockURL.revokeObjectURL = noOp;
  const win = {
    location: { hostname: "localhost" },
    addEventListener: noOp,
    removeEventListener: noOp,
    ...(appWindow || {}),
  };
  const document = {
    execCommand: () => false,
    getElementById(id) {
      if (id === "miaoToastContainer" && !nodes.has(id)) return null;
      return node(id);
    },
    createElement(tag) {
      const el = makeMockElement("", { interactiveDom });
      el.tagName = String(tag || "").toUpperCase();
      el.click = noOp;
      return el;
    },
    body: {
      append(el) {
        body.append(el);
        if (el?.id) nodes.set(el.id, el);
      },
    },
    addEventListener: noOp,
    removeEventListener: noOp,
    activeElement: null,
    hidden: false,
    querySelectorAll: () => [],
    querySelector: () => null,
  };
  const context = vm.createContext({
    Blob,
    URLSearchParams,
    URL: MockURL,
    AbortController,
    DOMException: globalThis.DOMException || class DOMException extends Error {
      constructor(message, name) { super(message); this.name = name; }
    },
    window: win,
    navigator: {},
    confirm: () => true,
    alert: () => {},
    clearTimeout(id) {
      const idx = pendingTimers.findIndex((t) => t.id === id);
      if (idx >= 0) pendingTimers.splice(idx, 1);
    },
    clearInterval: noOp,
    setInterval: () => 1,
    setTimeout(fn, ms = 0) {
      const id = nextTimerId++;
      if (typeof fn === "function" && ms === 0) {
        fn();
      } else if (typeof fn === "function") {
        pendingTimers.push({ id, ms, fn });
      }
      return id;
    },
    document,
    async fetch(url, opts = {}) {
      const endpoint = String(url).split("?")[0];
      const parsedBody = opts.body ? JSON.parse(opts.body) : undefined;
      const request = {
        url: String(url), endpoint, method: opts.method || "GET",
        body: parsedBody, headers: opts.headers || {}, signal: opts.signal || null,
      };
      requests.push(request);
      if (fetchOverride) {
        const custom = await fetchOverride({ ...request, opts });
        if (custom) return custom;
      }
      if (!Object.hasOwn(fixtures, endpoint)) {
        throw new Error(`Unexpected fetch: ${url}`);
      }
      const value = fixtures[endpoint];
      const data = typeof value === "function" ? value(request) : value;
      return { ok: true, status: 200, json: async () => data };
    },
  });
  const entry = "  init();\n})();";
  assert.ok(source.includes(entry));
  const exportsList = [
    "state", "renderActiveTab", "switchToTab", "renderWatched", "renderWatchedDaily",
    "renderWatchedAds", "renderAuth", "refreshAuthConnections", "postJson", "loadMeta",
    "invalidateApiCache", "renderWatchedReviews", "renderSyncCenter", "renderReviewAssets",
    "renderWatchedTitle", "renderWatchedSku", "renderWatchedSupplements",
    "competitorBuyerState", "shopBrowserState",
  ].join(", ");
  vm.runInContext(source.replace(entry, `  globalThis.qa = { ${exportsList} };\n})();`), context);
  const drain = async () => {
    for (let i = 0; i < 30; i += 1) await Promise.resolve();
  };
  async function flushNextTimer(ms) {
    const idx = pendingTimers.findIndex((t) => t.ms === ms);
    assert.ok(idx >= 0, `expected pending timer ${ms}ms, got ${pendingTimers.map((t) => t.ms).join(",")}`);
    const [timer] = pendingTimers.splice(idx, 1);
    await timer.fn();
    await drain();
  }
  return {
    ...context.qa,
    node,
    nodes,
    requests,
    toasts,
    pendingTimers,
    document,
    window: win,
    drain,
    flushNextTimer,
    html: () => node("viewRoot").innerHTML,
    writes: () => node("viewRoot").writeCount || 0,
  };
}

function jsonResponse(data, status = 200) {
  return { ok: status >= 200 && status < 300, status, json: async () => data };
}

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

function baseFixtures(overrides = {}) {
  return {
    "/api/watched": { shop: "测试店铺", items: [{ item_id: "1001", title: "关注商品A" }], candidates: [] },
    "/api/auth/sources": { platform: "macos", shops: [] },
    "/api/hourly": {
      shop: "测试店铺",
      report_date: "2026-11-27",
      link_hourly_board: [{ item_id: "1001", title: "HOUR-1", rows: [] }],
      alerts: [], thresholds: {}, flow_hourly: [], available_dates: ["2026-11-27"],
      summary: {}, item_count: 1,
    },
    "/api/watched_daily": {
      shop: "测试店铺",
      link_daily_board: [{ item_id: "1001", title: "DAILY-1", rows: [] }],
      missing_daily_dates: [],
      date_range: { max_date: "2026-11-26" },
    },
    "/api/reviews": { shop: "测试店铺", items: [], next_cursor: null, counts: {}, sync: { enabled: false } },
    "/api/reviews/config": { shop: "测试店铺", enabled: false },
    "/api/meta": {
      active_shop: "测试店铺", latest_observed_at: "2026-11-27T10:00:00+08:00",
      history_range: { min_date: "2026-11-01", max_date: "2026-11-27" },
      datasets: [],
    },
    "/api/system/status": { platform: "macos", autostart: {}, desktop_shortcut: {} },
    "/api/update/status": { available: false },
    ...overrides,
  };
}

test("rapid tab switch aborts the previous request and ignores its late response", async () => {
  const hourlyDeferred = deferred();
  let hourlyCalls = 0;
  const ui = createApp({
    fixtures: baseFixtures(),
    fetchOverride: ({ endpoint }) => {
      if (endpoint === "/api/hourly") {
        hourlyCalls += 1;
        if (hourlyCalls === 1) return hourlyDeferred.promise;
      }
      return null;
    },
  });
  ui.state.shop = "测试店铺";
  ui.state.tab = "watched";
  const firstRender = ui.renderActiveTab();
  await ui.drain();
  const hourlyReq = ui.requests.find((r) => r.endpoint === "/api/hourly");
  assert.ok(hourlyReq, "hourly requested");
  assert.equal(hourlyReq.signal?.aborted, false);

  ui.state.tab = "watched_daily";
  const secondRender = ui.renderActiveTab();
  assert.equal(hourlyReq.signal?.aborted, true, "previous tab request aborted");
  assert.doesNotMatch(ui.html(), /加载失败/);
  await secondRender;
  assert.match(ui.html(), /DAILY-1/);
  assert.doesNotMatch(ui.html(), /加载失败/);

  const writesBeforeLate = ui.writes();
  hourlyDeferred.resolve(jsonResponse({
    ...baseFixtures()["/api/hourly"],
    link_hourly_board: [{ item_id: "1001", title: "HOUR-LATE", rows: [] }],
  }));
  await firstRender;
  await ui.drain();
  assert.match(ui.html(), /DAILY-1/);
  assert.doesNotMatch(ui.html(), /HOUR-LATE/);
  assert.doesNotMatch(ui.html(), /加载失败/);
  assert.equal(ui.writes(), writesBeforeLate, "late response must not repaint the active tab");
});

test("cached tab switch paints immediately and silently revalidates in the background", async () => {
  let hourlyCalls = 0;
  let revalDeferred = null;
  let failRevalidation = false;
  const hour2 = {
    ...baseFixtures()["/api/hourly"],
    link_hourly_board: [{ item_id: "1001", title: "HOUR-2", rows: [] }],
  };
  let hourlyPayload = baseFixtures()["/api/hourly"];
  const ui = createApp({
    fixtures: baseFixtures(),
    fetchOverride: ({ endpoint }) => {
      if (endpoint === "/api/hourly") {
        hourlyCalls += 1;
        if (revalDeferred && hourlyCalls === 2) return revalDeferred.promise;
        if (failRevalidation && hourlyCalls >= 2) return Promise.reject(new Error("network down"));
        if (hourlyCalls >= 2) return jsonResponse(hourlyPayload);
      }
      return null;
    },
  });
  ui.state.shop = "测试店铺";
  ui.state.tab = "watched";
  await ui.renderActiveTab();
  assert.match(ui.html(), /HOUR-1/);
  assert.equal(hourlyCalls, 1);

  ui.state.tab = "watched_daily";
  await ui.renderActiveTab();
  assert.match(ui.html(), /DAILY-1/);

  // Return to watched: cached hourly payload should paint without a loading placeholder.
  revalDeferred = deferred();
  ui.state.tab = "watched";
  const back = ui.renderActiveTab();
  assert.doesNotMatch(ui.html(), /加载中/);
  await back;
  assert.match(ui.html(), /HOUR-1/);
  assert.doesNotMatch(ui.html(), /加载中/);
  assert.equal(hourlyCalls, 2, "background revalidation started once");

  // Changed revalidation payload repaints safely.
  hourlyPayload = hour2;
  revalDeferred.resolve(jsonResponse(hourlyPayload));
  await ui.drain();
  assert.match(ui.html(), /HOUR-2/);
  revalDeferred = null;

  // Unchanged revalidation does not repaint again.
  ui.state.tab = "watched_daily";
  await ui.renderActiveTab();
  ui.state.tab = "watched";
  await ui.renderActiveTab();
  const writesAfterPaint = ui.writes();
  await ui.drain();
  assert.equal(ui.writes(), writesAfterPaint, "unchanged payload must not repaint");

  // Failed revalidation keeps the cached view.
  ui.state.tab = "watched_daily";
  await ui.renderActiveTab();
  failRevalidation = true;
  ui.state.tab = "watched";
  await ui.renderActiveTab();
  assert.match(ui.html(), /HOUR-2/);
  await ui.drain();
  assert.match(ui.html(), /HOUR-2/);
  assert.doesNotMatch(ui.html(), /加载失败/);
});

test("cache invalidates on POST, force refresh, terminal tasks and shop change", async () => {
  const hourlyCount = (ui) => ui.requests.filter((r) => r.endpoint === "/api/hourly").length;
  const sourcesCount = (ui) => ui.requests.filter((r) => r.endpoint === "/api/auth/sources").length;

  // POST invalidates the whole read cache.
  const postUi = createApp({
    fixtures: baseFixtures(),
    fetchOverride: ({ endpoint, method }) => {
      if (endpoint === "/api/title/roots" && method === "POST") return jsonResponse({ ok: true });
      return null;
    },
  });
  postUi.state.shop = "测试店铺";
  postUi.state.tab = "watched";
  await postUi.renderActiveTab();
  assert.equal(hourlyCount(postUi), 1);
  await postUi.postJson("/api/title/roots", { shop: "测试店铺", item_id: "1001", roots: ["a"] });
  await postUi.renderActiveTab();
  assert.equal(hourlyCount(postUi), 2);

  // Force refresh bypasses a warm cache without background revalidation.
  const forceUi = createApp({ fixtures: baseFixtures() });
  forceUi.state.shop = "测试店铺";
  forceUi.state.tab = "watched";
  await forceUi.renderActiveTab();
  assert.equal(hourlyCount(forceUi), 1);
  await forceUi.renderActiveTab({ force: true });
  assert.equal(hourlyCount(forceUi), 2);
  await forceUi.drain();
  assert.equal(hourlyCount(forceUi), 2);

  // Task terminal event invalidates cached reads.
  const listeners = new Map();
  const terminalUi = createApp({
    fixtures: baseFixtures(),
    appWindow: {
      addEventListener: (type, fn) => { listeners.set(type, fn); },
      MiaoTasks: { refresh() {}, clearError() {} },
    },
  });
  terminalUi.state.shop = "测试店铺";
  terminalUi.state.tab = "watched";
  await terminalUi.renderActiveTab();
  assert.equal(hourlyCount(terminalUi), 1);
  const terminal = listeners.get("miao:tasks-terminal");
  assert.equal(typeof terminal, "function");
  terminal({ detail: { last: null, delta: 0 } });
  assert.ok(terminalUi.pendingTimers.some((t) => t.ms === 400));
  await terminalUi.flushNextTimer(400);
  await terminalUi.renderActiveTab();
  assert.equal(hourlyCount(terminalUi), 2);

  // Switching shop clears cached data from the previous shop.
  const shopUi = createApp({ fixtures: baseFixtures() });
  shopUi.state.shop = "测试店铺";
  shopUi.state.tab = "watched";
  await shopUi.renderActiveTab();
  assert.equal(sourcesCount(shopUi), 1);
  shopUi.state.shop = "另一店铺";
  await shopUi.renderActiveTab();
  assert.equal(sourcesCount(shopUi), 2, "shop-scope cache invalidation refetches shared data");
  assert.ok(shopUi.requests.filter((r) => r.endpoint === "/api/hourly").at(-1).url.includes("shop=%E5%8F%A6%E4%B8%80%E5%BA%97%E9%93%BA"));
});

test("refreshAuthConnections dedupes in-flight status checks and skips hidden tabs", async () => {
  const first = deferred();
  let statusCalls = 0;
  const ui = createApp({
    fixtures: baseFixtures(),
    fetchOverride: ({ endpoint }) => {
      if (endpoint === "/api/auth/status") {
        statusCalls += 1;
        if (statusCalls === 1) return first.promise;
        return jsonResponse({ connections: { alimama: { ok: false, summary: "登录失效", checked_at: "2026-11-27T10:00:00+08:00" } } });
      }
      return null;
    },
  });
  ui.state.tab = "watched";
  const p1 = ui.refreshAuthConnections();
  const p2 = ui.refreshAuthConnections();
  await ui.drain();
  assert.equal(statusCalls, 1, "concurrent callers share one request");
  first.resolve(jsonResponse({ connections: {} }));
  await Promise.all([p1, p2]);
  assert.equal(statusCalls, 1);

  const p3 = ui.refreshAuthConnections();
  await ui.drain();
  assert.equal(statusCalls, 2);
  await p3;
  assert.equal(ui.requests.filter((r) => r.endpoint === "/api/auth/config").length, 0, "non-auth tab is not repainted");

  ui.document.hidden = true;
  await ui.refreshAuthConnections();
  assert.equal(statusCalls, 2, "hidden tabs skip status refresh");
  ui.document.hidden = false;
});

test("renderWatchedAds day/history default initialization does not throw", async () => {
  const campaigns = {
    shop: "测试店铺",
    items: [],
    warnings: [],
    available_daily_dates: ["2026-11-27"],
    hourly_date: "2026-11-27",
    available_hourly_dates: ["2026-11-27"],
  };
  for (const mode of ["day", "history"]) {
    const ui = createApp({ fixtures: baseFixtures({ "/api/watched_campaigns": campaigns }) });
    ui.state.shop = "测试店铺";
    ui.state.tab = "watched_ads";
    ui.state.watchedAdsMode = mode;
    ui.state.watchedAdsDay = "";
    ui.state.watchedAdsStart = "";
    ui.state.watchedAdsEnd = "";
    ui.state.watchedAdsRangePreset = "7";
    await ui.renderActiveTab();
    assert.doesNotMatch(ui.html(), /加载失败/, `${mode} mode renders`);
    assert.match(ui.html(), /选择关注商品|尚未配置关注商品/);
  }
});

test("task_store request timeout aborts visible pulls but not hidden tabs", async () => {
  const listeners = new Map();
  const requests = [];
  const timers = new Map();
  let nextId = 1;
  let now = 0;
  let hidden = false;
  const document = {
    hidden: false,
    addEventListener(type, fn) { listeners.set(`doc:${type}`, fn); },
    querySelector: () => null,
  };
  const window = {
    addEventListener(type, fn) { listeners.set(`win:${type}`, fn); },
  };
  const context = vm.createContext({
    document,
    window,
    AbortController,
    performance: { now: () => now },
    CustomEvent: class { constructor(type, detail) { Object.assign(this, { type, detail }); } },
    setTimeout(fn, ms) { const id = nextId++; timers.set(id, { fn, time: now + ms }); return id; },
    clearTimeout(id) { timers.delete(id); },
    fetch(url, opts = {}) {
      return new Promise((resolve, reject) => {
        const request = {
          url, endpoint: String(url).split("/").at(-1), signal: opts.signal,
          resolve, reject,
        };
        requests.push(request);
        const abort = () => {
          const err = new Error("aborted");
          err.name = "AbortError";
          reject(err);
        };
        if (opts.signal?.aborted) abort();
        else opts.signal?.addEventListener("abort", abort, { once: true });
      });
    },
  });
  vm.runInContext(taskStoreSource, context);
  const store = context.window.MiaoTasks;
  assert.ok(store, "task store loaded");
  const drain = async () => { for (let i = 0; i < 20; i += 1) await Promise.resolve(); };
  async function tick(ms) {
    const end = now + ms;
    for (;;) {
      const entry = [...timers.entries()].sort((a, b) => a[1].time - b[1].time)[0];
      if (!entry || entry[1].time > end) break;
      timers.delete(entry[0]);
      now = entry[1].time;
      entry[1].fn();
      await drain();
    }
    now = end;
  }

  store.start();
  await drain();
  assert.equal(requests.length, 1);
  assert.equal(requests[0].signal.aborted, false);
  await tick(9999);
  assert.equal(requests[0].signal.aborted, false);
  assert.equal(requests.length, 1);
  await tick(1);
  assert.equal(requests[0].signal.aborted, true, "visible pull aborts after 10s");
  await drain();
  assert.equal(requests.length, 1, "retry is scheduled with backoff");
  await tick(2000);
  assert.equal(requests.length, 2, "failed pull retries after backoff");

  // Hidden tabs skip the timeout so slow polling behavior is unchanged.
  const hiddenRequests = [];
  const hiddenTimers = new Map();
  let hiddenId = 1;
  let hiddenNow = 0;
  const hiddenContext = vm.createContext({
    document: { hidden: true, addEventListener() {}, querySelector: () => null },
    window: { addEventListener() {} },
    AbortController,
    performance: { now: () => hiddenNow },
    CustomEvent: class { constructor(type, detail) { Object.assign(this, { type, detail }); } },
    setTimeout(fn, ms) { const id = hiddenId++; hiddenTimers.set(id, { fn, time: hiddenNow + ms }); return id; },
    clearTimeout(id) { hiddenTimers.delete(id); },
    fetch(url, opts = {}) {
      return new Promise((resolve, reject) => {
        hiddenRequests.push({ url, signal: opts.signal });
        opts.signal?.addEventListener("abort", () => {
          const err = new Error("aborted");
          err.name = "AbortError";
          reject(err);
        }, { once: true });
      });
    },
  });
  vm.runInContext(taskStoreSource, hiddenContext);
  const hiddenStore = hiddenContext.window.MiaoTasks;
  hiddenStore.start();
  await drain();
  assert.equal(hiddenRequests.length, 1);
  for (;;) {
    const entry = [...hiddenTimers.entries()].sort((a, b) => a[1].time - b[1].time)[0];
    if (!entry || entry[1].time > 100000) break;
    hiddenTimers.delete(entry[0]);
    hiddenNow = entry[1].time;
    entry[1].fn();
    await drain();
  }
  assert.equal(hiddenRequests[0].signal.aborted, false, "hidden tab does not time out its pull");
});

test("nav pipeline sources keep abort, cache and timeout wiring", () => {
  assert.match(source, /API_CACHE_TTL_20S/);
  assert.match(source, /API_CACHE_TTL_30S/);
  assert.match(source, /scheduleTabRevalidation/);
  assert.match(source, /invalidateApiCache\("\/api\/auth\/config"\)/);
  assert.match(source, /document\.addEventListener\("visibilitychange"/);
  assert.match(source, /renderWatchedReviewsDom\(guard\)/);
  assert.match(competitorsSource, /hasFreshCache/);
  assert.match(competitorsSource, /listLoadedAt/);
  assert.match(competitorsSource, /detailLoadedAt/);
  assert.match(competitorsSource, /requestJson\(method, path, body, options = \{\}\)/);
  assert.match(competitorsSource, /请求超时，请稍后重试/);
  assert.match(taskStoreSource, /timerId = setTimeout\(\(\) => \{/);
});

function pendingBrowserFixture(role) {
  return {
    role,
    pending: true,
    supported: null,
    config: { enabled: false, idle_release: true, idle_minutes: 10, bind_instance: "" },
    extension_installed: false,
    extension_enabled: false,
    extension_auto_loaded: false,
    cft: null,
    detected_instance_id: "",
    effective_binding: "",
    running: false,
    visible: false,
    last_error: "",
  };
}

function settledBuyerBrowserFixture() {
  return {
    ...pendingBrowserFixture("buyer"),
    pending: false,
    supported: true,
    extension_installed: true,
    extension_enabled: true,
  };
}

function settledShopBrowserFixture() {
  return {
    ...pendingBrowserFixture("shop"),
    pending: false,
    supported: true,
    config: { enabled: true, idle_release: true, idle_minutes: 10, bind_instance: "" },
    extension_installed: true,
    extension_enabled: true,
    extension_auto_loaded: true,
    cft: {
      installed: true, version: "131.0.6778.85", installing: false,
      stage: "done", percent: 100, downloaded_mb: 152, total_mb: 152, error: "",
    },
  };
}

function pendingBrowserAuthFixtures() {
  return {
    "/api/auth/config": {
      current_platform: "macos",
      profiles: { macos: { mode: "extension" }, windows: { mode: "extension" } },
      platforms_meta: { macos: { name: "macOS" }, windows: { name: "Windows" } },
      connections: {},
      last_check: {},
      managed_browser: {},
      builtin_browser: {},
    },
    "/api/auth/competitor-buyer": {
      binding: { instance_id: "", label: "", status: "unconfigured", verified_at: null, last_error: null },
      coverage: null,
    },
  };
}

test("pending browser probe renders unknown state and retries until settled", async () => {
  const statusCalls = { buyer: 0, shop: 0 };
  const ui = createApp({
    fixtures: baseFixtures(pendingBrowserAuthFixtures()),
    fetchOverride: ({ endpoint, url }) => {
      if (endpoint !== "/api/browser/status") return null;
      const role = new URL(url, "http://localhost").searchParams.get("role");
      statusCalls[role] += 1;
      if (statusCalls[role] >= 3) {
        return jsonResponse(role === "buyer" ? settledBuyerBrowserFixture() : settledShopBrowserFixture());
      }
      return jsonResponse(pendingBrowserFixture(role));
    },
  });
  ui.state.tab = "auth";
  ui.state.shop = "测试店铺";
  await ui.renderAuth();

  assert.equal(statusCalls.buyer, 1);
  assert.equal(statusCalls.shop, 1);
  assert.equal(ui.competitorBuyerState.buyerBrowser.pending, true);
  assert.equal(ui.competitorBuyerState.buyerBrowser.supported, null);
  assert.equal(ui.shopBrowserState.pending, true);
  assert.equal(ui.shopBrowserState.supported, null);
  let html = ui.html();
  assert.match(html, /data-cb-browser-pending/);
  assert.match(html, /data-shop-browser-pending/);
  assert.match(html, /正在检测浏览器状态\.\.\./);
  assert.doesNotMatch(html, /未启用无感后台|data-shop-cft-ready/);
  assert.ok(ui.node("viewRoot").querySelector("#competitorBuyerCard"));
  assert.equal(ui.pendingTimers.filter((timer) => timer.ms === 500).length, 1, "pending probe schedules a short retry");

  await ui.flushNextTimer(500);
  assert.equal(statusCalls.buyer, 2);
  assert.equal(statusCalls.shop, 2);
  assert.equal(ui.competitorBuyerState.buyerBrowser.pending, true);
  assert.match(ui.html(), /data-cb-browser-pending/);
  assert.equal(ui.pendingTimers.filter((timer) => timer.ms === 500).length, 1, "still pending schedules another retry");

  await ui.flushNextTimer(500);
  assert.equal(statusCalls.buyer, 3);
  assert.equal(statusCalls.shop, 3);
  assert.equal(ui.competitorBuyerState.buyerBrowser.pending, false);
  assert.equal(ui.competitorBuyerState.buyerBrowser.supported, true);
  assert.equal(ui.shopBrowserState.pending, false);
  assert.equal(ui.shopBrowserState.supported, true);
  const cardHtml = ui.node("viewRoot").querySelector("#competitorBuyerCard")?.innerHTML || "";
  assert.doesNotMatch(cardHtml, /data-cb-browser-pending|正在检测浏览器状态/);
  assert.match(cardHtml, /data-cb-browser-status>未启用无感后台（需手动保持独立 Chrome 开启）</);
  assert.match(cardHtml, /data-buyer-browser-action="login"[^>]*>打开买家登录\/配置窗/);
  const shopHtml = ui.node("viewRoot").querySelector("#shopBrowserMount")?.innerHTML || "";
  assert.doesNotMatch(shopHtml, /data-shop-browser-pending|正在检测浏览器状态/);
  assert.match(shopHtml, /data-shop-cft-ready>已内置自动加载取数桥</);
  assert.match(shopHtml, /data-shop-browser-action="login"[^>]*>打开店铺登录窗/);
  assert.equal(ui.pendingTimers.filter((timer) => timer.ms === 500).length, 0, "settled probe stops retrying");
});

test("pending browser probe polling is bounded and clears on leaving auth", async () => {
  const statusCalls = [];
  const ui = createApp({
    fixtures: baseFixtures(pendingBrowserAuthFixtures()),
    fetchOverride: ({ endpoint, url }) => {
      if (endpoint !== "/api/browser/status") return null;
      statusCalls.push(url);
      const role = new URL(url, "http://localhost").searchParams.get("role");
      return jsonResponse(pendingBrowserFixture(role));
    },
  });
  ui.state.tab = "auth";
  ui.state.shop = "测试店铺";
  await ui.renderAuth();
  assert.equal(statusCalls.length, 2);
  assert.equal(ui.pendingTimers.filter((timer) => timer.ms === 500).length, 1);

  for (let i = 0; i < 6; i += 1) {
    assert.equal(ui.pendingTimers.filter((timer) => timer.ms === 500).length, 1, `retry ${i + 1} scheduled`);
    await ui.flushNextTimer(500);
  }
  assert.equal(statusCalls.length, 2 + 6 * 2);
  assert.equal(ui.pendingTimers.filter((timer) => timer.ms === 500).length, 0, "retries stop after the bound");
  assert.match(ui.html(), /data-cb-browser-pending/);
  assert.match(ui.html(), /data-shop-browser-pending/);
  assert.equal(ui.competitorBuyerState.buyerBrowser.pending, true);
  assert.equal(ui.shopBrowserState.pending, true);

  // Re-render auth to arm the poll again, then leave the tab: the timer is cleared immediately.
  await ui.renderAuth();
  assert.equal(ui.pendingTimers.filter((timer) => timer.ms === 500).length, 1);
  ui.state.tab = "watched";
  const leaving = ui.renderActiveTab();
  assert.equal(ui.pendingTimers.filter((timer) => timer.ms === 500).length, 0, "leaving auth clears pending polling");
  await leaving;
  assert.doesNotMatch(ui.html(), /data-cb-browser-pending|data-shop-browser-pending/);
});

test("refreshAuthConnections finishes a slow pending shop probe after the fast retry window", async () => {
  const statusCalls = { buyer: 0, shop: 0 };
  const shopUrls = [];
  const ui = createApp({
    fixtures: baseFixtures(pendingBrowserAuthFixtures()),
    fetchOverride: ({ endpoint, url }) => {
      if (endpoint === "/api/auth/status") return jsonResponse({ connections: {} });
      if (endpoint !== "/api/browser/status") return null;
      const role = new URL(url, "http://localhost").searchParams.get("role");
      statusCalls[role] += 1;
      if (role === "shop") shopUrls.push(url);
      if (role === "buyer") return jsonResponse(settledBuyerBrowserFixture());
      if (statusCalls.shop >= 8) return jsonResponse(settledShopBrowserFixture());
      return jsonResponse(pendingBrowserFixture("shop"));
    },
  });
  ui.state.tab = "auth";
  ui.state.shop = "测试店铺";
  await ui.renderAuth();
  assert.equal(statusCalls.buyer, 1);
  assert.equal(statusCalls.shop, 1);
  assert.equal(ui.shopBrowserState.pending, true);
  assert.match(ui.html(), /data-shop-browser-pending/);

  // The initial fast burst (6 x 500ms) does not see the slow Windows probe settle.
  for (let i = 0; i < 6; i += 1) {
    assert.equal(ui.pendingTimers.filter((timer) => timer.ms === 500).length, 1, `fast retry ${i + 1} scheduled`);
    await ui.flushNextTimer(500);
  }
  assert.equal(statusCalls.shop, 7);
  assert.equal(statusCalls.buyer, 1, "settled buyer browser is not re-fetched");
  assert.equal(ui.pendingTimers.filter((timer) => timer.ms === 500).length, 0, "fast burst exhausted");
  assert.equal(ui.shopBrowserState.pending, true);

  // The auth heartbeat explicitly checks the still-pending shop probe and repaints once settled.
  await ui.refreshAuthConnections();
  assert.equal(statusCalls.shop, 8, "heartbeat probes pending shop browser again");
  assert.equal(statusCalls.buyer, 1);
  assert.match(shopUrls.at(-1), /^\/api\/browser\/status\?role=shop$/);
  assert.equal(ui.shopBrowserState.pending, false);
  assert.equal(ui.shopBrowserState.supported, true);
  const shopHtml = ui.node("viewRoot").querySelector("#shopBrowserMount")?.innerHTML || "";
  assert.doesNotMatch(shopHtml, /data-shop-browser-pending|正在检测浏览器状态/);
  assert.match(shopHtml, /data-shop-cft-ready>已内置自动加载取数桥</);
  assert.match(shopHtml, /data-shop-browser-action="login"[^>]*>打开店铺登录窗/);
  assert.equal(ui.pendingTimers.filter((timer) => timer.ms === 500).length, 0);
});
