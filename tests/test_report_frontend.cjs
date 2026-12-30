const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
require("./test_task_frontend.cjs");

const source = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
const normal = {
  pay_amt: 1000, ztc_spend: 100, ztc_gmv: 400, crowd_spend: 100, crowd_gmv: 100,
};
const link = (item_id, rows) => ({ item_id, title: item_id, rows });

test("task submissions use the queue header, and terminal notifications leave the active view intact", async () => {
  const events = new Map();
  const taskErrors = [];
  let refreshes = 0;
  let rejectSubmission = false;
  const fixture = app({
    interactiveDom: true,
    appWindow: {
      addEventListener: (type, fn) => events.set(type, fn),
      MiaoTasks: { refresh: () => refreshes++, clearError() {}, reportError: (...args) => taskErrors.push(args) },
    },
    reviews: { items: [], counts: { total: 0 } },
    fetchOverride: ({ endpoint, method }) => {
      if (method !== "POST") return null;
      assert.ok(["/api/sync/trigger", "/api/sync/backfill_daily", "/api/reviews/fetch",
        "/api/reviews/reclassify"].includes(endpoint));
      return { ok: true, status: 200, json: async () => rejectSubmission
        ? { accepted: false, message: "任务未受理" }
        : { accepted: true, task_id: endpoint, queued: true } };
    },
  });
  fixture.state.shop = "测试店";
  fixture.state.tab = "watched_reviews";
  await Promise.all([fixture.triggerSync("watched_hourly"), fixture.triggerSync("watched_hourly")]);
  assert.equal(fixture.requests.length, 1);
  await fixture.triggerDailyBackfillDates(["2026-12-14"]);
  await fixture.triggerReviewsFetch();
  await fixture.triggerReviewsReclassify();
  assert.equal(refreshes, 4);
  assert.ok(fixture.requests.every((request) => request.headers["X-Miao-Queue"] === "1"));
  assert.equal(fixture.state.reviewsFetching, false);
  assert.equal(fixture.state.reviewsReclassifying, false);
  assert.equal(fixture.pendingTimers.filter((timer) => timer.ms === 2000).length, 0);
  rejectSubmission = true;
  await fixture.triggerSync("watched_hourly");
  assert.equal(refreshes, 5);
  assert.deepEqual(taskErrors, [["任务未受理", "触发采集失败"]]);

  const root = fixture.node("viewRoot");
  root.innerHTML = '<input value="编辑中">';
  const before = fixture.html();
  const requestsBefore = fixture.requests.length;
  events.get("miao:tasks-terminal")();
  events.get("miao:tasks-terminal")();
  assert.equal(fixture.pendingTimers.filter((timer) => timer.ms === 400).length, 1);
  await fixture.flushNextTimer(400);
  assert.equal(fixture.html(), before);
  assert.deepEqual(fixture.requests.slice(requestsBefore).map((request) => request.endpoint), ["/api/reviews"]);
  assert.match(fixture.toasts.at(-1).html, /有新任务结果，可点刷新查看/);
});

test("review submission releases the current shop's controls after the shop changes", async () => {
  let respond;
  const fixture = app({
    interactiveDom: true,
    appWindow: { addEventListener() {}, MiaoTasks: { refresh() {}, clearError() {} } },
    reviews: { items: [], counts: { total: 0 } },
    fetchOverride: ({ endpoint, method }) => {
      if (endpoint !== "/api/reviews/fetch" || method !== "POST") return null;
      return new Promise((resolve) => { respond = resolve; });
    },
  });
  fixture.state.shop = "A";
  fixture.state.tab = "watched_reviews";
  const request = fixture.triggerReviewsFetch();
  assert.match(fixture.html(), /id="reviewsRefreshBtn" disabled/);
  fixture.state.shop = "B";
  respond({ ok: true, status: 202, json: async () => ({ accepted: true, task_id: "from-a", queued: true }) });
  await request;
  assert.equal(fixture.state.reviewsFetching, false);
  assert.match(fixture.html(), /id="reviewsRefreshBtn"\s*>/);
});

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

function app({
  daily = [],
  hourly = [],
  sources = {},
  jobs = [],
  watched = [],
  candidates = [],
  reviews = null,
  reviewsConfig = null,
  notifyConfig = null,
  aiConfig = null,
  fetchOverride = null,
  interactiveDom = false,
  clipboard = null,
  execCommand = null,
  appWindow,
} = {}) {
  const nodes = new Map();
  const node = (id) => {
    if (!nodes.has(id)) nodes.set(id, makeMockElement(id, { interactiveDom }));
    return nodes.get(id);
  };
  let download;
  let pendingBlob;
  const requests = [];
  const toasts = [];
  const pendingTimers = [];
  let nextTimerId = 1;
  const noOp = () => {};
  const fixtures = {
    "/api/watched_daily": { link_daily_board: daily, date_range: { max_date: "2026-11-26" } },
    "/api/hourly": { ...sources, link_hourly_board: hourly, report_date: "2026-11-27" },
    "/api/watched": { shop: "测试店铺", items: watched, candidates },
    "/api/jobs": { jobs, capabilities: [], scheduler: { hourly_builtin_enabled: true } },
    "/api/sync/status": { runs: [] },
    ...(reviews ? { "/api/reviews": reviews } : {}),
    ...(reviewsConfig ? { "/api/reviews/config": reviewsConfig } : {}),
    ...(notifyConfig ? { "/api/notify/config": notifyConfig } : {}),
    ...(aiConfig ? { "/api/ai/config": aiConfig } : {}),
  };
  const body = makeMockElement("body");
  class MockURL extends URL {}
  MockURL.createObjectURL = (blob) => { pendingBlob = blob; return "blob:report"; };
  MockURL.revokeObjectURL = noOp;
  const context = vm.createContext({
    Blob,
    AbortController,
    URLSearchParams,
    URL: MockURL,
    window: { location: { hostname: "localhost" }, ...(appWindow || {}) },
    navigator: clipboard ? { clipboard } : {},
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
    document: {
      execCommand: execCommand || (() => false),
      getElementById(id) {
        if (id === "miaoToastContainer" && !nodes.has(id)) return null;
        return node(id);
      },
      createElement(tag) {
        const el = makeMockElement("", { interactiveDom });
        el.tagName = String(tag || "").toUpperCase();
        el.click = () => { download = { name: el.download, blob: pendingBlob }; };
        const origAppend = el.append.bind(el);
        el.append = (child) => {
          origAppend(child);
          if (el.id === "miaoToastContainer" && child?.innerHTML) {
            toasts.push({ className: child.className, html: child.innerHTML });
          }
        };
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
      querySelectorAll: () => [],
      querySelector: () => null,
    },
    async fetch(url, opts = {}) {
      const endpoint = url.split("?")[0];
      const parsedBody = opts.body ? JSON.parse(opts.body) : undefined;
      requests.push({ url, endpoint, method: opts.method || "GET", body: parsedBody, headers: opts.headers });
      if (fetchOverride) {
        const custom = await fetchOverride({ url, endpoint, method: opts.method || "GET", body: parsedBody });
        if (custom) return custom;
      }
      assert.ok(Object.hasOwn(fixtures, endpoint), `Unexpected fetch: ${url}`);
      return { ok: true, status: 200, json: async () => fixtures[endpoint] };
    },
  });
  const entry = "  init();\n})();";
  assert.ok(source.includes(entry));
  const exports = [
    "state",
    "platformCheckPanel",
    "renderWatchedDaily",
    "renderWatched",
    "renderWatchedReviews",
    "renderWatchedReviewsDom",
    "renderSyncCenter",
    "renderNotify",
    "renderAiConfig",
    "renderAuth",
    "refreshAuthConnections",
    "normalizeProviderModels",
    "buildSceneModelSelectModel",
    "formatAiFallbackReason",
    "reviewStatusMessage",
    "reviewSourceLabel",
    "reviewFallbackMessage",
    "reviewFailureSource",
    "formatReviewTime",
    "startReviewsPolling",
    "groupReviewsForDisplay",
    "resolveReviewCounts",
    "resolveScopedPendingCount",
    "renderReviewBadges",
    "collectVisibleUnhandledReviewKeys",
    "handleAllVisibleReviews",
    "triggerReviewsReclassify",
    "normalizeNotifyScenesMeta",
    "copyTextToClipboard",
    "triggerReviewsFetch",
    "toggleReviewsAutoMonitor",
    "resolveReviewsShop",
    "handleReviewToggle",
    "loadMoreReviews",
    "openReviewMediaDialog",
    "shiftIsoDate",
    "applyDatePreset",
    "calculateReportPaidMetrics",
    "renderSimpleBarChart",
    "postJson",
    "triggerSync",
    "triggerDailyBackfillDates",
    "showToast",
    "hideToast",
    "bindImeSearchInput",
    "bindWatchedCards",
    "isCollectionBusyError",
    "formatApiError",
    "renderActiveTab",
    "switchToTab",
  ].join(", ");
  vm.runInContext(source.replace(entry, `  globalThis.qa = { ${exports} };\n})();`), context);
  return {
    ...context.qa,
    node,
    nodes,
    requests,
    toasts,
    pendingTimers,
    async flushNextTimer(targetMs = null) {
      let idx = -1;
      if (targetMs !== null) {
        idx = pendingTimers.findIndex((t) => t.ms === targetMs);
      } else if (pendingTimers.length > 0) {
        idx = 0;
        for (let i = 1; i < pendingTimers.length; i += 1) {
          if (pendingTimers[i].ms < pendingTimers[idx].ms) idx = i;
        }
      }
      if (idx < 0) return false;
      const [next] = pendingTimers.splice(idx, 1);
      await next.fn();
      return true;
    },
    html: () => node("viewRoot").innerHTML,
    async dailyCsv() {
      node("exportDailyTableBtn").handlers.click();
      const [headers, ...rows] = (await download.blob.text()).split("\r\n").map(
        (line) => line.slice(1, -1).split('\",\"'),
      );
      return {
        name: download.name,
        rows: rows.map((columns) => Object.fromEntries(headers.map((key, i) => [key, columns[i]]))),
      };
    },
  };
}

test("daily page and downloaded CSV share one product and calendar range", async () => {
  const ui = app({ daily: [
    link("100000000001", [
      { date: "2026-11-19", metrics: { pay_amt: 9999 } },
      { date: "2026-11-24", metrics: { ...normal, ztc_gmv: null, crowd_active: true } },
      { date: "2026-11-25", metrics: { pay_amt: 1000, ztc_spend: 0, ztc_gmv: 0 } },
      { date: "2026-11-26", metrics: { ...normal, refund_amt: 150, pay_refund_amt: 50, ztc_roi: 99 } },
    ]),
    link("100000000002", [
      { date: "2026-11-26", metrics: { pay_amt: 1000, ztc_spend: 80, ztc_gmv: 250, ztc_roi: 3.12 } },
    ]),
  ] });
  ui.state.dailyRangeDays = "7";
  await ui.renderWatchedDaily();
  assert.match(ui.html(), /付费合计 <strong>¥200\.00<\/strong> ｜ 归因成交 <strong>¥500\.00/);
  assert.match(ui.html(), /20\.0%/);
  assert.match(ui.html(), /2\.50x/);
  assert.match(ui.html(), />4\.00<\/strong>/);
  assert.match(ui.html(), />1\.00<\/strong>/);
  assert.match(ui.html(), /¥150\.00<\/td>\s*<td class="num">¥50\.00<\/td>\s*<td class="num col-rate">15\.0%/);
  assert.doesNotMatch(ui.html(), /<span class="sub-code">商品 日结/);
  assert.match(ui.html(), /title="[^"]*推广 字段缺失/);
  assert.doesNotMatch(ui.html(), /99\.00|2026-11-19/);
  const csv = await ui.dailyCsv();
  assert.equal(csv.name, "日报_100000000001_近7天_2026-11-20_2026-11-26.csv");
  assert.equal(csv.rows.length, 7);
  const [normalRow, zeroRow, missingField, missingDay] = csv.rows;
  assert.deepEqual(
    ["商品 ID", "成功退款金额", "当日成交退款额", "总退款率", "付费合计", "归因成交", "费比", "ROI", "直通车ROI", "人群ROI", "全站ROI"].map((key) => normalRow[key]),
    ["100000000001", "150.00", "50.00", "15.0%", "200.00", "500.00", "20.0%", "2.50", "4.00", "1.00", ""],
  );
  assert.deepEqual([zeroRow["费比"], zeroRow.ROI, zeroRow["直通车花费"]], ["", "", "0.00"]);
  assert.deepEqual([missingField["费比"], missingField.ROI, missingField["归因成交"]], ["20.0%", "", ""]);
  assert.match(missingDay["数据来源"], /商品 缺数据 · 推广 缺数据 · 搜索 缺数据/);
  assert.equal(missingDay["付费合计"], "");

  ui.state.hourlyFocusItemId = "100000000002";
  await ui.renderWatchedDaily();
  assert.match(ui.html(), /3\.13x/);
  assert.doesNotMatch(ui.html(), /3\.12/);
  const selected = await ui.dailyCsv();
  assert.equal(selected.rows[0]["商品 ID"], "100000000002");
  assert.equal(selected.rows[0].ROI, "3.13");
  assert.equal(selected.rows[0]["直通车ROI"], "3.13");
});

test("live auth failures update the active card, navigation and check record together", async () => {
  const earlier = "2026-12-16T10:50:00+08:00";
  const failure = "2026-12-16T13:45:21+08:00";
  const recovered = "2026-12-16T14:00:00+08:00";
  const healthy = { ok: true, summary: "登录态有效", checked_at: earlier };
  let connections = { alimama: healthy, sycm: healthy };
  const last = {
    ready: true, checked_at: earlier, alimama: healthy, sycm: healthy,
    current_uid: "1", current_account: "当前店", current_logged_in: true,
    saved_accounts: [
      { name: "当前店", uid: "1", active: true, alimama: healthy, sycm: healthy },
      { name: "缓存店", uid: "2", active: false, alimama: healthy, sycm: healthy },
    ],
  };
  const ui = app({
    interactiveDom: true,
    fetchOverride: ({ endpoint, method }) => {
      let data;
      if (endpoint === "/api/auth/config") {
        data = {
          current_platform: "macos", profiles: { macos: { mode: "extension" } },
          platforms_meta: { macos: { name: "macOS" } }, last_check: last, connections,
          managed_browser: {}, builtin_browser: {},
        };
      } else if (endpoint === "/api/auth/status") {
        data = { connections };
      } else if (endpoint === "/api/auth/check" && method === "POST") {
        const passed = { ...healthy, checked_at: recovered };
        Object.assign(last, { checked_at: recovered, alimama: passed, sycm: passed });
        Object.assign(last.saved_accounts[0], { alimama: passed, sycm: passed });
        connections = { alimama: passed, sycm: passed };
        data = { ready: true };
      } else if (endpoint === "/api/system/status") {
        data = null;
      } else {
        return null;
      }
      return { ok: true, status: 200, json: async () => data };
    },
  });
  ui.state.tab = "auth";
  const view = ui.node("viewRoot");
  const warning = ui.node("authNavWarning");
  const cards = () => [...view.innerHTML.matchAll(/<article class="[^"]*auth-account[^"]*">[\s\S]*?<\/article>/g)]
    .map(([html]) => html);
  const summary = () => view.innerHTML.match(/<summary class="[^"]*auth-record-summary[^"]*">[\s\S]*?<\/summary>/)[0];

  await ui.renderAuth();
  assert.equal(warning.classList.contains("hidden"), true);
  assert.match(cards()[0], /10:50 有效/);
  assert.match(summary(), /已连通/);

  connections = { ...connections, sycm: {
    ok: false, category: "login", summary: "生意参谋登录失效，请重新登录", checked_at: failure,
  } };
  await ui.refreshAuthConnections();
  assert.equal(warning.classList.contains("hidden"), false);
  assert.match(warning.title, /生意参谋登录失效.*13:45:21/);
  let [active, cached] = cards();
  assert.match(active, /is-unhealthy/);
  assert.match(active, /13:45 生意参谋 · 登录失效/);
  assert.match(active, /auth-status red"\s+title="生意参谋登录失效，请重新登录 · 2026-12-16 13:45:21">生意参谋 · 登录失效/);
  assert.match(active, /万相台 · 正常/);
  assert.doesNotMatch(active, /10:50 有效/);
  assert.match(cached, /生意参谋 · 正常/);
  assert.doesNotMatch(cached, /is-unhealthy/);
  assert.match(summary(), /13:45[\s\S]*部分异常/);
  assert.doesNotMatch(summary(), /已连通/);

  const checkButtons = view.querySelectorAll('[data-auth-action="check"]');
  assert.equal(checkButtons.length, 1, "one current account check action");
  await checkButtons[0].onclick();
  assert.equal(warning.classList.contains("hidden"), true);
  [active, cached] = cards();
  assert.match(active, /14:00 有效/);
  assert.match(active, /生意参谋 · 正常/);
  assert.doesNotMatch(active, /is-unhealthy/);
  assert.match(cached, /10:50 有效/);
  assert.match(summary(), /14:00[\s\S]*已连通/);

  last.saved_accounts[0].alimama = { ok: true, summary: "历史检测通过" };
  connections = { ...connections, alimama: {
    ok: false, category: "bridge", summary: "万相台取数桥连接异常", checked_at: "2026-12-16T14:05:00+08:00",
  } };
  await ui.refreshAuthConnections();
  assert.match(cards()[0], /14:05 万相台 · 异常/);
  assert.match(cards()[1], /万相台 · 正常/);
  assert.equal(warning.classList.contains("hidden"), false);
  await view.querySelectorAll('[data-auth-action="check"]')[0].onclick();
  assert.equal(warning.classList.contains("hidden"), true);
  assert.match(cards()[0], /万相台 · 正常/);
  assert.match(summary(), /已连通/);
});

test("hourly page shows actual source windows and omits cross-window fee ratios", async () => {
  const aligned = { rank_window: "08:03 → 10:04", ad_window: "08:03 → 10:04", flow_window: null };
  const sequential = {
    rank_window: "12:00:31 → 13:00:32",
    ad_window: "12:03:23 → 13:03:23 / 12:03:45 → 13:03:45",
    flow_window: "12:01:56 → 13:01:55",
  };
  const disjoint = { rank_window: "08:03 → 10:04", ad_window: "09:01 → 10:20", flow_window: "08:02 → 10:01" };
  const sample = { pay_amt: 1000, ztc_spend: 80, ztc_gmv: 250, ztc_roi: 3.12 };
  const ui = app({
    hourly: [link("100000000001", [
      { hour: "10:04", ...aligned, cumulative: normal, delta: sample },
      { hour: "11:00", missing: true, cumulative: {}, delta: {} },
      { hour: "12:00", ...disjoint, cumulative: normal, delta: sample },
      { hour: "13:00", ...sequential, cumulative: normal, delta: sample },
    ])],
    sources: {
      item_hourly: [{
        hour: "10:04", prev_snapshot_at: "2026-11-27T08:03:27+08:00",
        snapshot_at: "2026-11-27T10:04:37+08:00",
      }],
    },
  });

  await ui.renderWatched();
  assert.match(ui.html(), /title="商品 截至 13:00:32 · 推广 截至 13:03:45 · 搜索 截至 13:01:55"/);
  assert.doesNotMatch(ui.html(), /<span class="sub-code">商品 截至/);
  assert.match(ui.html(), /title="商品 截至 10:04 · 推广 截至 10:20 · 搜索 截至 10:01 · 商品与推广窗口不同，费比留空"/);
  assert.match(ui.html(), /<span class="sub-code">窗口不同<\/span>/);
  assert.match(ui.html(), /2\.50x/);
  assert.match(ui.html(), /20\.0%/);
  assert.doesNotMatch(ui.html(), /导出当前表格|下载 CSV/);

  ui.state.hourlyMode = "delta";
  ui.state.hourlyPaidHour = "13:00";
  await ui.renderWatched();
  assert.match(ui.html(), /title="商品 12:00:31 → 13:00:32 · 推广 12:03:23 → 13:03:45 · 搜索 12:01:56 → 13:01:55"/);
  assert.match(ui.html(), /title="商品 08:03:27 → 10:04:37（跨整点） · 推广 08:03 → 10:04（跨整点） · 搜索 缺数据"/);
  assert.match(ui.html(), /title="商品 缺数据 · 推广 缺数据 · 搜索 缺数据"/);
  assert.match(ui.html(), /8\.0%/);
  assert.match(ui.html(), /3\.13x/);
  assert.doesNotMatch(ui.html(), /3\.12/);
});

test("decimal halfway rounding and negative revisions show dash in page and blank in CSV", async () => {
  const ui = app({ daily: [link("100000000001", [
    { date: "2026-11-21", metrics: { pay_amt: 1000, ztc_spend: -30, ztc_gmv: -20, crowd_spend: 30, crowd_gmv: 60 } },
    { date: "2026-11-22", metrics: { pay_amt: 1000, ztc_spend: 0, ztc_gmv: 20 } },
    { date: "2026-11-23", metrics: { pay_amt: 1000, ztc_spend: 50, ztc_gmv: -20 } },
    { date: "2026-11-24", metrics: { pay_amt: 1000, ztc_active: true, crowd_spend: 100, crowd_gmv: 100 } },
    { date: "2026-11-25", metrics: { pay_amt: 1000, ztc_spend: -30, ztc_gmv: -20 } },
    {
      date: "2026-11-26",
      metrics: { pay_amt: 1, ztc_spend: 0.1, ztc_gmv: 0.6975, crowd_spend: 0.2, crowd_gmv: 0.24 },
    },
  ])] });
  await ui.renderWatchedDaily();
  assert.match(ui.html(), /3\.13x/);
  assert.match(ui.html(), /¥-30\.00/);
  assert.match(ui.html(), /推广含负值/);
  const revisedRow = ui.html().match(/<tr>\s*<td[^>]*><strong>2026-11-21<\/strong>[\s\S]+?<\/tr>/)?.[0];
  assert.match(revisedRow, /推广含负值/);
  assert.match(revisedRow, /<strong>—<\/strong><\/td>\s*<td class="num"><strong>—<\/strong><\/td>\s*<\/tr>/);
  const { rows: [tail, bothNeg, missing, negGmv, zeroSpend, revised] } = await ui.dailyCsv();
  assert.deepEqual(
    [revised.ROI, revised["直通车ROI"], revised["费比"], revised["直通车花费"], revised["付费合计"], revised["归因成交"], revised["人群ROI"]],
    ["", "", "", "-30.00", "0.00", "40.00", "2.00"],
  );
  assert.deepEqual([tail.ROI, tail["付费合计"], tail["费比"]], ["3.13", "0.30", "30.0%"]);
  assert.deepEqual(
    [bothNeg.ROI, bothNeg["直通车ROI"], bothNeg["付费合计"], bothNeg["归因成交"], bothNeg["费比"]],
    ["", "", "-30.00", "-20.00", ""],
  );
  assert.match(bothNeg["数据来源"], /推广含负值/);
  assert.deepEqual([missing.ROI, missing["付费合计"], missing["费比"]], ["", "", ""]);
  assert.deepEqual(
    [negGmv.ROI, negGmv["直通车ROI"], negGmv["付费合计"], negGmv["归因成交"], negGmv["费比"]],
    ["", "", "50.00", "-20.00", "5.0%"],
  );
  assert.match(negGmv["数据来源"], /推广含负值/);
  assert.deepEqual(
    [zeroSpend.ROI, zeroSpend["直通车ROI"], zeroSpend["付费合计"], zeroSpend["归因成交"], zeroSpend["费比"]],
    ["", "", "0.00", "20.00", ""],
  );
});

test("hourly negative revision renders blank ratios and keeps its signed amount", async () => {
  const delta = { pay_amt: 100, ztc_spend: -30, ztc_gmv: -20, crowd_spend: 30, crowd_gmv: 60 };
  const ui = app({ hourly: [link("100000000001", [{ hour: "10:00", delta, cumulative: normal }])] });
  ui.state.hourlyMode = "delta";
  await ui.renderWatched();
  const row = ui.html().match(/<tr>\s*<td[^>]*><strong>10:00<\/strong>[\s\S]+?<\/tr>/)?.[0];
  assert.match(row, /推广含负值/);
  assert.match(row, /<strong>—<\/strong><\/td>\s*<td class="num"><strong>—<\/strong><\/td>\s*<\/tr>/);
  assert.match(ui.html(), /data-paid-hour="10:00"[^>]*>[\s\S]*?¥-30\.00<\/strong><\/td>\s*<td class="num"><strong>—/);
});

test("shiftIsoDate and applyDatePreset preserve exact closed intervals in Asia/Shanghai", () => {
  const ui = app();
  assert.equal(ui.shiftIsoDate("2026-11-26", -6), "2026-11-20");
  assert.equal(ui.shiftIsoDate("2026-11-26", -13), "2026-11-13");
  assert.equal(ui.shiftIsoDate("2026-11-26", -29), "2026-10-28");
  assert.equal(ui.shiftIsoDate("2024-03-03", -6), "2024-02-26");
  assert.equal(ui.shiftIsoDate("2026-03-03", -6), "2026-02-25");

  ui.state.meta = { history_range: { min_date: "2026-01-01", max_date: "2026-11-26" } };
  ui.applyDatePreset("7");
  assert.deepEqual([ui.state.start, ui.state.end], ["2026-11-20", "2026-11-26"]);
  ui.applyDatePreset("14");
  assert.deepEqual([ui.state.start, ui.state.end], ["2026-11-13", "2026-11-26"]);
  ui.applyDatePreset("30");
  assert.deepEqual([ui.state.start, ui.state.end], ["2026-10-28", "2026-11-26"]);
});

test("daily bar chart omits 时 suffix while hourly bar chart keeps 时 suffix", async () => {
  const ui = app({
    daily: [link("100000000001", [
      { date: "2026-11-25", metrics: { uv: 120, ztc_spend: 45, ztc_gmv: 180 } },
      { date: "2026-11-26", metrics: { uv: 150, ztc_spend: 60, ztc_gmv: 240 } },
    ])],
    hourly: [link("100000000001", [
      { hour: "10:00", cumulative: { uv: 80, ztc_spend: 20, ztc_gmv: 90 }, delta: {} },
      { hour: "11:00", cumulative: { uv: 130, ztc_spend: 35, ztc_gmv: 140 }, delta: {} },
    ])],
  });
  await ui.renderWatchedDaily();
  assert.match(ui.html(), />11-26<\/text>/);
  assert.doesNotMatch(ui.html(), />11-26时<\/text>/);

  await ui.renderWatched();
  assert.match(ui.html(), />10时<\/text>/);
  assert.match(ui.html(), />11时<\/text>/);
});

test("sync center renders scheduled + manual jobs, watched reorder cards, and passes shop on backfill", async () => {
  let failReorder = false;
  let rejectBackfill = false;
  const initialWatched = [
    { item_id: "100001", title: "主推款A", alias: "A款", qn_state: "出售中", sort_order: 0 },
    { item_id: "200002", title: "主推款B", alias: "B款", qn_state: "出售中", sort_order: 1 },
  ];
  const ui = app({
    jobs: [
      { job_id: "watched_hourly", name: "关注商品-小时报", target_mode: "watched", schedule_hourly: true, capabilities: [] },
      { job_id: "watched_deep_snapshot", name: "关注商品深度快照", target_mode: "watched", schedule_hourly: false, capabilities: [] },
      { job_id: "custom_manual_1", name: "手动核对任务", target_mode: "watched", schedule_hourly: false, capabilities: [] },
    ],
    watched: initialWatched,
    fetchOverride: async ({ endpoint, method, body }) => {
      if (endpoint === "/api/watched" && method === "POST" && body?.action === "reorder") {
        if (failReorder) {
          return { ok: false, status: 500, json: async () => ({ error: "数据库写入失败" }) };
        }
        const reordered = body.item_ids.map((id, idx) => ({
          ...initialWatched.find((w) => w.item_id === id),
          sort_order: idx,
        }));
        return { ok: true, status: 200, json: async () => ({ shop: body.shop || "测试店铺", items: reordered, candidates: [] }) };
      }
      if (endpoint === "/api/sync/backfill_daily" && method === "POST") {
        return { ok: true, status: 200, json: async () => rejectBackfill
          ? { accepted: false, running: true, code: "collection_busy", message: "busy" }
          : { accepted: true, running: true, message: "started" } };
      }
      return null;
    },
  });
  ui.state.tab = "sync";
  ui.state.shop = "测试店铺";
  await ui.renderSyncCenter();
  const syncHtml = ui.html();
  assert.doesNotMatch(syncHtml, /syncReviewAccount|syncReviewBindBtn|reviewBindDialog|千牛账号/);
  assert.ok(!ui.requests.some(r => r.endpoint === "/api/reviews/config"));
  assert.match(syncHtml, /自动整点调度任务/);
  assert.match(syncHtml, /仅手动触发任务/);
  assert.match(syncHtml, /关注商品深度快照/);
  assert.match(syncHtml, /手动核对任务/);
  assert.match(syncHtml, /id="watchedCards"/);
  assert.match(syncHtml, /id="watchAddDialog"/);

  // Bind watched cards against mock DOM nodes and test reorder success + rollback
  const grid = makeMockElement("grid");
  const status = makeMockElement("status");
  const titleEl = ui.node("watchedCardsTitle");
  const section = ui.node("watchedCards");
  section.querySelector = (sel) => {
    if (sel === ".watched-card-grid") return grid;
    if (sel === ".watched-status") return status;
    return null;
  };
  const cardsApi = ui.bindWatchedCards(
    { shop: "测试店铺", items: initialWatched, candidates: [] },
    "测试店铺",
    () => {},
  );
  assert.ok(cardsApi);
  assert.match(grid.innerHTML, /← 前移/);
  assert.match(grid.innerHTML, /后移 →/);
  assert.match(grid.innerHTML, /主推款A/);
  assert.equal(titleEl.textContent, "关注商品卡（2 款）");

  await cardsApi.reorder(1, 0);
  const reorderReq = ui.requests.find((r) => r.endpoint === "/api/watched" && r.method === "POST");
  assert.deepEqual(reorderReq.body, {
    action: "reorder",
    shop: "测试店铺",
    item_ids: ["200002", "100001"],
  });
  assert.deepEqual(cardsApi.getItems().map((x) => x.item_id), ["200002", "100001"]);
  assert.match(status.textContent, /排序已保存 · 全局看板与通知已同步/);
  assert.ok(ui.toasts.some((t) => t.html.includes("排序已保存 · 全局看板与通知已同步")));

  // Failure rolls back order and shows error toast
  failReorder = true;
  await cardsApi.reorder(0, 1);
  assert.deepEqual(cardsApi.getItems().map((x) => x.item_id), ["200002", "100001"]);
  assert.ok(ui.toasts.some((t) => t.className.includes("is-error") && t.html.includes("数据库写入失败")));

  // Verify backfill_daily forwards state.shop
  await ui.node("syncBackfillDailyBtn").handlers.click();
  const bfReq = ui.requests.find((r) => r.endpoint === "/api/sync/backfill_daily");
  assert.deepEqual(bfReq.body, { lookback_days: 30, shop: "测试店铺" });

  rejectBackfill = true;
  await ui.node("syncBackfillDailyBtn").handlers.click();
  assert.ok(ui.toasts.some((t) => t.className.includes("is-error") && t.html.includes("当前正在采集中")));
});

function watchAddDialog(fetchOverride) {
  const ui = app({ fetchOverride });
  const grid = makeMockElement();
  const error = makeMockElement();
  const dialog = ui.node("watchAddDialog");
  const form = ui.node("watchAddForm");
  const submit = makeMockElement();
  ui.node("watchedCards").querySelector = (sel) => sel === ".watched-card-grid" ? grid : null;
  form.querySelector = (sel) => sel === ".watch-form-error" ? error : null;
  dialog.querySelectorAll = () => [submit];
  ui.state.shop = "测试店铺";
  ui.bindWatchedCards({ items: [] }, ui.state.shop, () => {});
  dialog.showModal();
  ui.node("watchItemIdInput").value = "200002";
  ui.node("watchAliasInput").value = " 酒红色 ";
  return { ui, grid, error, dialog, submit, add: () => form.handlers.submit({ preventDefault() {} }) };
}

test("watch add waits through NAS startup, blocks duplicate clicks and keeps other writes at 15 seconds", async () => {
  let finish;
  const { ui, grid, dialog, submit, add } = watchAddDialog(() => new Promise(resolve => { finish = resolve; }));
  const pending = add();
  await add();
  assert.equal(submit.disabled, true);
  assert.equal(ui.requests.length, 1);
  assert.deepEqual(ui.requests[0].body, { action: "add", shop: "测试店铺", item_id: "200002", alias: "酒红色" });
  assert.equal(await ui.flushNextTimer(15000), false);
  assert.ok(ui.pendingTimers.some(t => t.ms === 180000));
  finish({ ok: true, json: async () => ({ shop: "测试店铺", items: [{ item_id: "200002", alias: "酒红色" }] }) });
  await pending;
  assert.equal(dialog.open, false);
  assert.equal(submit.disabled, false);
  assert.match(grid.innerHTML, /酒红色/);
  assert.ok(!ui.pendingTimers.some(t => t.ms === 180000));
  const other = ui.postJson("/api/watched", { action: "remove", item_id: "200002" });
  assert.ok(await ui.flushNextTimer(15000));
  await assert.rejects(other, { name: "TimeoutError" });
});

test("watch add timeout reads back only the requested shop, item and alias without replaying the POST", async () => {
  const saved = { item_id: "200002", alias: "酒红色", enabled: 1 };
  for (const [shop, items, confirmed] of [
    ["测试店铺", [saved], true],
    ["其他店铺", [saved], false],
    ["测试店铺", [{ ...saved, enabled: 0 }], false],
    ["测试店铺", [{ ...saved, alias: "其他备注" }], false],
    ["测试店铺", [{ ...saved, item_id: "100001" }], false],
    ["测试店铺", [], false],
  ]) {
    const { ui, dialog, grid, error, submit, add } = watchAddDialog(({ method }) => method === "POST"
      ? new Promise(() => {})
      : { ok: true, json: async () => ({ shop, items, candidates: [] }) });
    const pending = add();
    assert.ok(await ui.flushNextTimer(180000));
    await pending;
    assert.deepEqual(ui.requests.map(r => [r.method, r.endpoint]), [["POST", "/api/watched"], ["GET", "/api/watched"]]);
    assert.equal(new URL(ui.requests[1].url, "http://localhost").searchParams.get("shop"), "测试店铺");
    assert.equal(dialog.open, !confirmed);
    assert.equal(submit.disabled, false);
    if (confirmed) assert.match(grid.innerHTML, /酒红色/);
    else assert.match(error.textContent, /未能确认.*刷新/);
  }
});

test("watch add checks the list on a lost response and stays unconfirmed if the lookup is unavailable", async () => {
  for (const canRead of [true, false]) {
    const { ui, error, dialog, add } = watchAddDialog(({ method }) => {
      if (method === "POST" || !canRead) throw new TypeError("Failed to fetch");
      return { ok: true, json: async () => ({ shop: "测试店铺", items: [{ item_id: "200002", alias: "酒红色" }] }) };
    });
    await add();
    assert.deepEqual(ui.requests.map(r => r.method), ["POST", "GET"]);
    assert.equal(dialog.open, !canRead);
    if (!canRead) assert.match(error.textContent, /未能确认.*刷新/);
  }
});

test("watch add preserves a definitive server rejection without a readback", async () => {
  const { ui, error, dialog, add } = watchAddDialog(() => ({
    ok: false, status: 409, json: async () => ({ code: "collection_busy" }),
  }));
  await add();
  assert.equal(ui.requests.length, 1);
  assert.equal(dialog.open, true);
  assert.match(error.textContent, /当前正在采集中/);
});

test("HTTP 409 collection_busy produces friendly message and IME search defers during composition", async () => {
  const ui = app({
    fetchOverride: async ({ endpoint }) => {
      if (endpoint === "/api/auth/account") {
        return {
          ok: false,
          status: 409,
          json: async () => ({ code: "collection_busy", error: "collection busy" }),
        };
      }
      return null;
    },
  });
  await assert.rejects(
    () => ui.postJson("/api/auth/account", { action: "use", name: "shopB" }),
    (err) => err.status === 409
      && err.code === "collection_busy"
      && ui.isCollectionBusyError(err)
      && err.message === "当前正在采集中，请等待采集结束后再切换账号或操作",
  );

  // Verify IME composition suppresses intermediate input events
  const input = makeMockElement("titleSearchInput");
  const seen = [];
  ui.bindImeSearchInput(input, { onSearch: (val) => seen.push(val), delay: 0 });
  input.dispatch("compositionstart", {});
  input.value = "pin";
  input.dispatch("input", { target: input, isComposing: true });
  assert.deepEqual(seen, []);
  input.value = "拼色";
  input.dispatch("compositionend", { target: input });
  assert.deepEqual(seen, ["拼色"]);
});

test("HTTP 409 without a busy code preserves the general API error", async () => {
  const cases = [
    { data: {}, code: "", message: "HTTP 409" },
    { data: { error: "账号冲突" }, code: "", message: "账号冲突" },
    { data: { code: "account_conflict", message: "账号冲突" }, code: "account_conflict", message: "账号冲突" },
  ];
  for (const { data, code, message } of cases) {
    const ui = app({
      fetchOverride: async () => ({ ok: false, status: 409, json: async () => data }),
    });
    await assert.rejects(
      () => ui.postJson("/api/auth/account", { action: "use", name: "shopB" }),
      (err) => err.status === 409 && err.code === code && err.message === message
        && !ui.isCollectionBusyError(err) && ui.formatApiError(err) === message,
    );
  }
});

test("no undefined showUpdateBanner or hideUpdateBanner calls remain and red-up/green-down CSS is unified", () => {
  assert.doesNotMatch(source, /\bshowUpdateBanner\b/);
  assert.doesNotMatch(source, /\bhideUpdateBanner\b/);

  const css = fs.readFileSync(path.join(__dirname, "../web/styles.css"), "utf8");
  assert.match(css, /\.delta-up\s*\{\s*color:\s*var\(--red\)/);
  assert.match(css, /\.delta-down\s*\{\s*color:\s*var\(--green\)/);
  assert.match(css, /\.ab-kpi-up\s*\{\s*color:\s*var\(--red\)/);
  assert.match(css, /\.ab-kpi-down\s*\{\s*color:\s*var\(--green\)/);
});

test("sidebar index.html places 评价 under 关注商品 after 投流 with count badge", () => {
  const html = fs.readFileSync(path.join(__dirname, "../web/index.html"), "utf8");
  const adsIdx = html.indexOf('data-tab="watched_ads"');
  const revIdx = html.indexOf('data-tab="watched_reviews"');
  const abIdx = html.indexOf('data-tab="ab_test"');
  assert.ok(adsIdx > 0 && revIdx > adsIdx && abIdx > revIdx);
  assert.match(html, /data-tab="watched_reviews"[\s\S]*?评价[\s\S]*?id="reviewsNavBadge"/);
});

test("watched reviews merges main+append by parent_feed_id, shows standalone append, badges, empty content, and native dialog lightbox", async () => {
  const watched = [
    { item_id: "1001", title: "2026新款宽松纯棉T恤", alias: "188主推", pict_url: "https://img.example.com/p1.jpg" },
    { item_id: "1002", title: "夏季碎花连衣裙", alias: "连衣裙", pict_url: "https://img.example.com/p2.jpg" },
  ];
  const reviewItems = [
    {
      feed_id: "ap_1",
      rate_type: "append",
      parent_feed_id: "m_1",
      item_id: "1001",
      item_title: "2026新款宽松纯棉T恤",
      emotion: "negative",
      labels: ["起球"],
      content: "穿了一次起球挺明显，联系客服还没回复",
      media: [
        { type: "video", thumbnail_url: "https://img.example.com/v1_thumb.jpg", url: "https://img.example.com/v1.mp4" },
      ],
      occurred_at: "2026-12-14 11:32:00",
      append_days: 3,
      buyer_masked: "t**",
      main_order_id: "33000111222333",
      order_id: "33000111222334",
      copy_order_no: "33000111222333",
      qianniu_order_url: "https://trade.taobao.com/trade/detail/trade_item_detail.htm?bizOrderId=33000111222333",
      handled: false,
      handled_at: null,
      seller_replied: false,
    },
    {
      feed_id: "m_1",
      rate_type: "main",
      parent_feed_id: null,
      item_id: "1001",
      item_title: "2026新款宽松纯棉T恤",
      emotion: "negative",
      labels: ["色差", "线头多"],
      content: "衣服收到有点色差，袖口线头也比较多",
      media: [
        { type: "image", thumbnail_url: "https://img.example.com/img1_s.jpg", url: "https://img.example.com/img1_full.jpg" },
      ],
      occurred_at: "2026-12-11 09:15:00",
      append_days: null,
      buyer_masked: "t**",
      main_order_id: "33000111222333",
      order_id: "33000111222334",
      copy_order_no: "33000111222333",
      qianniu_order_url: "https://trade.taobao.com/trade/detail/trade_item_detail.htm?bizOrderId=33000111222333",
      handled: false,
      handled_at: null,
      seller_replied: true,
      reply_content: "亲非常抱歉，已为您安排售后补发",
      reply_at: "2026-12-11 10:00:00",
    },
    {
      feed_id: "ap_orphan",
      rate_type: "append",
      parent_feed_id: "m_not_in_page",
      item_id: "1002",
      item_title: "夏季碎花连衣裙",
      emotion: "negative",
      labels: [],
      content: "洗了一次缩水严重",
      media: [],
      occurred_at: "2026-12-13 20:10:00",
      append_days: 7,
      buyer_masked: "m**",
      main_order_id: "44000999888777",
      order_id: "44000999888778",
      copy_order_no: "",
      qianniu_order_url: "https://trade.taobao.com/trade/detail/trade_item_detail.htm?bizOrderId=44000999888777",
      handled: false,
    },
    {
      feed_id: "m_pending",
      rate_type: "main",
      parent_feed_id: null,
      item_id: "1002",
      item_title: "夏季碎花连衣裙",
      emotion: "pending",
      labels: [],
      content: "   ",
      media: [],
      occurred_at: "2026-12-13 18:00:00",
      buyer_masked: "k**",
      order_id: "55000111000222",
      handled: true,
      handled_at: "2026-12-13 19:00:00",
    },
  ];
  const ui = app({
    interactiveDom: true,
    watched,
    reviews: {
      shop: "测试店铺",
      items: reviewItems,
      next_cursor: null,
      sync: {
        running: false,
        last_sync_at: "2026-12-14 12:00:00",
        coverage: "partial",
        coverage_gap: "仅覆盖最近2页，第3页超时",
      },
      counts: {
        recent_total: 18,
        unhandled_negative: 2,
        by_item: { "1001": 1, "1002": 1 },
      },
    },
  });
  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";

  await ui.renderWatchedReviews();
  const html = ui.html();

  // Top switcher with 全部关注商品 + per-item badge + nav badge
  assert.match(html, /全部关注商品/);
  assert.match(html, /待处理 2/);
  assert.match(html, /188主推/);
  assert.equal(ui.node("reviewsNavBadge").textContent, "2");
  assert.equal(ui.node("reviewsNavBadge").classList.contains("hidden"), false);

  // Sync status + coverage gap
  assert.match(html, /2026-12-14 12:00/);
  assert.match(html, /覆盖缺口/);
  assert.match(html, /仅覆盖最近2页，第3页超时/);

  // 4 raw rows -> 3 cards (m_1 + ap_1 merged into 1 card, ap_orphan standalone, m_pending standalone)
  const cardMatches = html.match(/<article class="review-card/g) || [];
  assert.equal(cardMatches.length, 3);

  // Main review precedes the follow-up
  const appendPos = html.indexOf("3天后追评：");
  const mainPos = html.indexOf("衣服收到有点色差，袖口线头也比较多");
  assert.ok(mainPos > 0 && appendPos > mainPos, "follow-up must appear below the main review");
  assert.match(html, /穿了一次起球挺明显，联系客服还没回复/);
  assert.match(html, /亲非常抱歉，已为您安排售后补发/);
  assert.match(html, /色差/);
  assert.match(html, /线头多/);

  // Standalone append card shows V1.1 badge + 追评 tag
  assert.match(html, /7天后追评：/);
  assert.match(html, /洗了一次缩水严重/);

  // Pending + handled + empty content placeholder
  assert.match(html, /待识别 · AI暂未判定/);
  assert.match(html, /✓ 已通过/);
  assert.match(html, /买家未填写文字评价/);

  // Order no fallback priority (copy_order_no > main_order_id > order_id) & Qianniu link attributes
  assert.match(html, /33000111222333/);
  assert.match(html, /44000999888777/);
  assert.match(html, /55000111000222/);
  assert.match(html, /target="_blank" rel="noopener noreferrer">去千牛处理 →<\/a>/);

  // Clicking media thumbnail opens native <dialog> lightbox for image and video
  const mediaBtns = ui.node("viewRoot").querySelectorAll("[data-review-media-url]");
  assert.equal(mediaBtns.length, 2);
  const videoBtn = mediaBtns.find((b) => b.dataset.reviewMediaType === "video");
  const imageBtn = mediaBtns.find((b) => b.dataset.reviewMediaType === "image");
  assert.ok(videoBtn && imageBtn);

  imageBtn.handlers.click();
  const dialog = ui.node("reviewMediaDialog");
  assert.equal(dialog.open, true);
  assert.match(ui.node("reviewMediaDialogBody").innerHTML, /https:\/\/img\.example\.com\/img1_full\.jpg/);

  // Clicking backdrop closes dialog and clears media body
  dialog.handlers.click({ target: dialog });
  assert.equal(dialog.open, false);
  assert.equal(ui.node("reviewMediaDialogBody").innerHTML, "");

  videoBtn.handlers.click();
  assert.equal(dialog.open, true);
  assert.match(ui.node("reviewMediaDialogBody").innerHTML, /<video[\s\S]*https:\/\/img\.example\.com\/v1\.mp4/);
  ui.node("reviewMediaDialogClose").handlers.click();
  assert.equal(dialog.open, false);
});

test("watched reviews filter switching, product switcher, and next_cursor pagination", async () => {
  const watched = [
    { item_id: "1001", title: "商品A", alias: "A款" },
    { item_id: "1002", title: "商品B", alias: "B款" },
  ];
  const ui = app({
    interactiveDom: true,
    watched,
    fetchOverride: async ({ url, endpoint }) => {
      if (endpoint !== "/api/reviews") return null;
      const params = new URLSearchParams(url.split("?")[1] || "");
      const cursor = params.get("cursor");
      if (cursor === "cur_page_2") {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            shop: "测试店铺",
            items: [{ feed_id: "f_page2", rate_type: "main", item_id: "1001", emotion: "negative", content: "第二页差评内容", occurred_at: "2026-12-10 10:00", handled: false }],
            next_cursor: null,
            sync: { running: false, last_sync_at: "2026-12-14 12:00" },
          }),
        };
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({
          shop: "测试店铺",
          items: [{ feed_id: "f_page1", rate_type: "main", item_id: params.get("item_id") || "1001", emotion: "negative", content: "第一页差评内容", occurred_at: "2026-12-14 10:00", handled: false }],
          next_cursor: "cur_page_2",
          sync: { running: false, last_sync_at: "2026-12-14 12:00" },
        }),
      };
    },
  });
  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";

  // Initial load: default actionable + unhandled, no item_id
  await ui.renderWatchedReviews();
  const revReqs = () => ui.requests.filter((r) => r.endpoint === "/api/reviews");
  assert.equal(revReqs().length, 1);
  assert.match(revReqs()[0].url, /filter=actionable/);
  assert.match(revReqs()[0].url, /handled=unhandled/);
  assert.match(revReqs()[0].url, /limit=20/);
  assert.doesNotMatch(revReqs()[0].url, /item_id=/);
  assert.match(ui.html(), /id="reviewsLoadMoreBtn"/);

  // Load more pagination appends page 2 and hides button when next_cursor is null
  await ui.loadMoreReviews();
  assert.match(revReqs().at(-1).url, /cursor=cur_page_2/);
  assert.match(ui.html(), /第一页差评内容/);
  assert.match(ui.html(), /第二页差评内容/);
  assert.doesNotMatch(ui.html(), /id="reviewsLoadMoreBtn"/);

  // Switch filter -> pending
  const pendingFilterBtn = ui.node("viewRoot").querySelectorAll("[data-review-filter]").find((b) => b.dataset.reviewFilter === "pending");
  pendingFilterBtn.handlers.click();
  await new Promise((r) => setImmediate(r));
  assert.equal(ui.state.reviewsFilter, "pending");
  assert.match(revReqs().at(-1).url, /filter=pending/);

  // Switch filter -> all
  const allFilterBtn = ui.node("viewRoot").querySelectorAll("[data-review-filter]").find((b) => b.dataset.reviewFilter === "all");
  allFilterBtn.handlers.click();
  await new Promise((r) => setImmediate(r));
  assert.equal(ui.state.reviewsFilter, "all");
  assert.match(revReqs().at(-1).url, /filter=all/);

  // Switch filter -> media_review（待复核）
  const mediaBtn = ui.node("viewRoot").querySelectorAll("[data-review-filter]").find((b) => b.dataset.reviewFilter === "media_review");
  mediaBtn.handlers.click();
  await new Promise((r) => setImmediate(r));
  assert.equal(ui.state.reviewsFilter, "media_review");
  assert.match(revReqs().at(-1).url, /filter=media_review/);

  // Switch handled -> all
  const handledAllBtn = ui.node("viewRoot").querySelectorAll("[data-review-handled]").find((b) => b.dataset.reviewHandled === "all");
  handledAllBtn.handlers.click();
  await new Promise((r) => setImmediate(r));
  assert.equal(ui.state.reviewsHandled, "all");
  assert.match(revReqs().at(-1).url, /handled=all/);

  // Switch watched product card -> item_id=1002
  const itemBtn = ui.node("viewRoot").querySelectorAll("[data-review-pick-item]").find((b) => b.dataset.reviewPickItem === "1002");
  itemBtn.handlers.click();
  await new Promise((r) => setImmediate(r));
  assert.equal(ui.state.reviewsItemId, "1002");
  assert.match(revReqs().at(-1).url, /item_id=1002/);
});

test("watched reviews copy order no (clipboard + fallback), mark handled, manual fetch 202 polling, and 409 collection_busy toast", async () => {
  const copied = [];
  let pollStep = 0;
  let fetchBusy = false;
  const ui = app({
    interactiveDom: true,
    watched: [{ item_id: "1001", title: "商品A", alias: "A款" }],
    clipboard: {
      async writeText(val) { copied.push(val); },
    },
    fetchOverride: async ({ endpoint, method, body }) => {
      if (endpoint === "/api/reviews" && method === "GET") {
        if (pollStep === 1) {
          pollStep = 2;
          return {
            ok: true,
            status: 200,
            json: async () => ({
              shop: "测试店铺",
              items: [],
              next_cursor: null,
              sync: { running: true, last_sync_at: "2026-12-14 12:00" },
              counts: { unhandled_negative: 1, by_item: { "1001": 1 } },
            }),
          };
        }
        if (pollStep === 2) {
          pollStep = 3;
          return {
            ok: true,
            status: 200,
            json: async () => ({
              shop: "测试店铺",
              items: [{
                feed_id: "f_new",
                rate_type: "main",
                item_id: "1001",
                emotion: "negative",
                content: "刚刷新拉到的新差评",
                occurred_at: "2026-12-14 12:30",
                buyer_masked: "n**",
                copy_order_no: "998877665544",
                handled: false,
              }],
              next_cursor: null,
              sync: { running: false, last_sync_at: "2026-12-14 12:31" },
              counts: { unhandled_negative: 1, by_item: { "1001": 1 } },
            }),
          };
        }
        return {
          ok: true,
          status: 200,
          json: async () => ({
            shop: "测试店铺",
            items: [{
              feed_id: "f_1",
              rate_type: "main",
              item_id: "1001",
              emotion: "negative",
              content: "包装破损了",
              occurred_at: "2026-12-14 11:00",
              buyer_masked: "a**",
              copy_order_no: "123456789012345678",
              handled: false,
            }],
            next_cursor: null,
            sync: { running: false, last_sync_at: "2026-12-14 12:00" },
            counts: { unhandled_negative: 1, by_item: { "1001": 1 } },
          }),
        };
      }
      if (endpoint === "/api/reviews/handle" && method === "POST") {
        return {
          ok: true,
          status: 200,
          json: async () => ({ ok: true, feed_id: body.feed_id, handled: body.handled, handled_at: "2026-12-14 12:05" }),
        };
      }
      if (endpoint === "/api/reviews/fetch" && method === "POST") {
        if (fetchBusy) {
          return {
            ok: false,
            status: 409,
            json: async () => ({ code: "collection_busy", error: "collection in progress" }),
          };
        }
        pollStep = 1;
        return {
          ok: true,
          status: 202,
          json: async () => ({ accepted: true, running: true }),
        };
      }
      return null;
    },
  });
  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";
  await ui.renderWatchedReviews();

  // Copy order no via clipboard API
  const copyBtn = ui.node("viewRoot").querySelectorAll("[data-copy-order]")[0];
  assert.ok(copyBtn);
  await copyBtn.handlers.click();
  assert.deepEqual(copied, ["123456789012345678"]);
  assert.ok(ui.toasts.some((t) => t.className.includes("is-success") && t.html.includes("订单号已复制")));

  // Copy fallback via document.execCommand when navigator.clipboard unavailable
  let execCopied = false;
  const fallbackUi = app({
    execCommand(cmd) { execCopied = cmd === "copy"; return true; },
  });
  assert.equal(await fallbackUi.copyTextToClipboard("987654321"), true);
  assert.equal(execCopied, true);

  // Mark handled calls POST /api/reviews/handle and updates state, UI, counts & badge
  const handleBtn = ui.node("viewRoot").querySelectorAll("[data-review-handle]")[0];
  assert.ok(handleBtn);
  await handleBtn.handlers.click();
  const handleReq = ui.requests.find((r) => r.endpoint === "/api/reviews/handle" && r.method === "POST");
  assert.deepEqual(handleReq.body, {
    shop: "测试店铺",
    feed_id: "f_1",
    rate_type: "main",
    handled: true,
  });
  assert.match(ui.html(), /✓ 已通过/);
  assert.match(ui.html(), /撤销通过/);
  assert.equal(ui.node("reviewsNavBadge").classList.contains("hidden"), true);
  assert.ok(ui.toasts.some((t) => t.className.includes("is-success") && t.html.includes("已通过该条评价")));

  // Undo handled calls POST /api/reviews/handle with handled: false and restores count + badge
  const undoBtn = ui.node("viewRoot").querySelectorAll("[data-review-handle]")[0];
  await undoBtn.handlers.click();
  const undoReq = ui.requests.filter((r) => r.endpoint === "/api/reviews/handle").at(-1);
  assert.deepEqual(undoReq.body, {
    shop: "测试店铺",
    feed_id: "f_1",
    rate_type: "main",
    handled: false,
  });
  assert.equal(ui.node("reviewsNavBadge").textContent, "1");
  assert.equal(ui.node("reviewsNavBadge").classList.contains("hidden"), false);

  // Manual fetch -> 409 collection_busy shows friendly toast
  fetchBusy = true;
  await ui.triggerReviewsFetch();
  assert.ok(ui.toasts.some((t) => t.className.includes("is-error") && t.html.includes("当前正在采集中，请稍后再试")));

  // Manual fetch -> 202 accepted polls GET /api/reviews until sync.running === false
  fetchBusy = false;
  await ui.triggerReviewsFetch();
  const fetchReq = ui.requests.filter((r) => r.endpoint === "/api/reviews/fetch").at(-1);
  assert.deepEqual(fetchReq.body, { shop: "测试店铺" });
  assert.equal(ui.state.reviewsFetching, true);

  // First poll sees running: true -> schedules another poll
  await ui.flushNextTimer(2000);
  assert.equal(ui.state.reviewsFetching, true);
  assert.match(ui.html(), /同步中\.\.\./);

  // Second poll sees running: false -> stops polling & renders refreshed reviews
  await ui.flushNextTimer(2000);
  assert.equal(ui.state.reviewsFetching, false);
  assert.match(ui.html(), /刚刷新拉到的新差评/);
  assert.equal(ui.node("reviewsNavBadge").textContent, "1");
  assert.ok(ui.toasts.some((t) => t.className.includes("is-success") && t.html.includes("最新评价已刷新")));
});

test("watched reviews empty and paused states show clear hints", async () => {
  const ui = app({
    watched: [{ item_id: "1001", title: "商品A", alias: "A款" }],
    reviews: {
      shop: "测试店铺",
      items: [],
      next_cursor: null,
      sync: { running: false, last_sync_at: "2026-12-14 12:00", paused_reason: "登录态失效，请重新扫码" },
      counts: { unhandled_negative: 0, by_item: { "1001": 0 } },
    },
  });
  ui.state.shop = "测试店铺";
  await ui.renderWatchedReviews();
  assert.match(ui.html(), /已暂停/);
  assert.match(ui.html(), /登录态失效，请重新扫码/);
  assert.match(ui.html(), /暂无待处理评价 🎉/);
  assert.equal(ui.node("reviewsNavBadge").classList.contains("hidden"), true);
});

test("notify page dynamically reads scenes_meta, falls back for negative_review, subscribes on channels, and previews/tests negative_review", async () => {
  const baseConfig = {
    config: {
      enabled: true,
      hourly_report: { only_scheduled: false },
      channel_instances: [
        {
          id: "bark_1",
          name: "我的 iPhone",
          type: "bark",
          enabled: true,
          scenes: ["hourly_report"],
          config: { server_url: "https://api.day.app", device_key: "key123", group: "喵助理", level: "active" },
        },
      ],
    },
    // Intentionally omit negative_review to verify frontend fallback compatibility
    scenes_meta: [
      { id: "hourly_report", name: "小时简报", short: "整点增量与日累计", description: "每整点抓取成功后推送", tone: "blue" },
    ],
    last_result: null,
  };

  let savedPayload = null;
  let testPayload = null;
  const reviewShop = "测试第二店";
  const ui = app({
    interactiveDom: true,
    notifyConfig: baseConfig,
    fetchOverride: async ({ url, endpoint, method, body }) => {
      if (endpoint === "/api/notify/config" && method === "POST") {
        savedPayload = body;
        baseConfig.config.channel_instances = body.channel_instances;
        return { ok: true, status: 200, json: async () => ({ ok: true }) };
      }
      if (endpoint === "/api/notify/preview" && url.includes("scene=negative_review")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            scene: "negative_review",
            meta: { id: "negative_review", name: "评价待审提醒", description: "发现待审评价即时推送", tone: "red" },
            title: "⚠️ 评价待审提醒 · 188主推",
            subtitle: "带图待审 / AI 判定非正面",
            body: "衣服收到有点色差，袖口线头也比较多",
            subscribers: [{ id: "bark_1", name: "我的 iPhone", type: "bark" }],
          }),
        };
      }
      if (endpoint === "/api/notify/test" && method === "POST") {
        testPayload = body;
        return {
          ok: true,
          status: 200,
          json: async () => ({ ok: true, results: [{ ok: true, channel_name: "我的 iPhone" }] }),
        };
      }
      return null;
    },
  });

  ui.state.shop = reviewShop;
  await ui.renderNotify();
  const notifyHtml = ui.html();
  assert.match(notifyHtml, /评价待审提醒/);
  assert.match(notifyHtml, /<span class="notify-scene-icon red">💬<\/span>/);
  assert.match(notifyHtml, /data-preview-scene="negative_review"/);

  // Open channel edit modal for Bark and verify negative_review checkbox is rendered and saveable
  const editCard = ui.node("viewRoot").querySelectorAll("div[data-edit-ch]")[0];
  assert.ok(editCard);
  editCard.handlers.click({ target: {} });
  const modalRoot = ui.node("notifyModalRoot");
  assert.match(modalRoot.innerHTML, /value="negative_review"/);
  assert.match(modalRoot.innerHTML, /评价待审提醒/);

  // Simulate user checking negative_review in modal and clicking Save
  ui.node("mChName").value = "我的 iPhone";
  ui.node("mChEnabled").checked = true;
  ui.node("mBarkKey").value = "key123";
  ui.node("mBarkServer").value = "https://api.day.app";
  ui.node("mBarkGroup").value = "喵助理";
  ui.node("mBarkLevel").value = "active";
  ui.node("mBarkSound").value = "";
  ui.node("mBarkUrl").value = "";
  ui.node("mBarkIcon").value = "";
  const negChk = modalRoot.querySelectorAll('input[name="mChScene"]').find((el) => el.value === "negative_review");
  assert.ok(negChk);
  negChk.checked = true;
  await ui.node("mChSaveBtn").handlers.click();
  assert.ok(savedPayload);
  assert.deepEqual(savedPayload.channel_instances[0].scenes, ["hourly_report", "negative_review"]);

  // Open realtime preview for negative_review and send test push
  const previewBtn = ui.node("viewRoot").querySelectorAll("button[data-preview-scene]").find((b) => b.dataset.previewScene === "negative_review");
  assert.ok(previewBtn);
  await previewBtn.handlers.click();
  assert.ok(ui.requests.some((r) => {
    if (r.endpoint !== "/api/notify/preview") return false;
    const params = new URLSearchParams(r.url.split("?")[1]);
    return params.get("scene") === "negative_review" && params.get("shop") === reviewShop;
  }));
  assert.match(modalRoot.innerHTML, /评价待审提醒 · 实时推送预览/);
  assert.match(modalRoot.innerHTML, /衣服收到有点色差/);

  await ui.node("mSceneSendBtn").handlers.click();
  assert.deepEqual(testPayload, { scene: "negative_review", shop: reviewShop });

  // Verify backend-provided negative_review metadata is preserved without duplication
  const normalized = ui.normalizeNotifyScenesMeta([
    { id: "hourly_report", name: "小时简报", short: "整点", description: "描述", tone: "blue" },
    { id: "negative_review", name: "后端自定义差评名", short: "后端简述", description: "后端详细说明", tone: "red" },
  ]);
  assert.equal(normalized.filter((s) => s.id === "negative_review").length, 1);
  assert.equal(normalized.find((s) => s.id === "negative_review").name, "后端自定义差评名");
});

test("watched reviews renders neutral/positive badges and standalone non-negative append cleanly", async () => {
  const ui = app({
    watched: [{ item_id: "1001", title: "商品A", alias: "A款" }],
    reviews: {
      shop: "测试店铺",
      items: [
        { feed_id: "p1", rate_type: "main", item_id: "1001", emotion: "positive", content: "质量很好非常满意", occurred_at: "2026-12-14 09:00", handled: false },
        { feed_id: "n1", rate_type: "main", item_id: "1001", emotion: "neutral", content: "一般般吧", occurred_at: "2026-12-14 08:00", handled: false },
        { feed_id: "u1", rate_type: "main", item_id: "1001", emotion: null, content: "待确认情感", occurred_at: "2026-12-14 07:00", handled: false },
        { feed_id: "ap_pos", rate_type: "append", parent_feed_id: "missing_main", item_id: "1001", emotion: "positive", append_days: 5, content: "洗后不褪色好评", occurred_at: "2026-12-14 10:00", handled: false },
      ],
      next_cursor: null,
      sync: { running: false, last_sync_at: "2026-12-14 12:00" },
      counts: { unhandled_negative: 0, by_item: { "1001": 0 } },
    },
  });
  ui.state.reviewsFilter = "all";
  await ui.renderWatchedReviews();
  const html = ui.html();
  assert.match(html, />AI判定 · 纯好评<\/span>/);
  assert.match(html, />中性<\/span>/);
  assert.match(html, />未识别<\/span>/);
  assert.match(html, />5天后追评：<\/span>/);
  assert.doesNotMatch(html, /负面追评/);
});

test("watched reviews auto-monitor toggle calls GET/POST /api/reviews/config and resolves fallback shop from /api/watched", async () => {
  let configState = {
    shop: "测试店铺",
    enabled: false,
    enabled_at: null,
    baseline_at: null,
    running: false,
    last_sync_at: null,
  };
  const ui = app({
    interactiveDom: true,
    watched: [{ item_id: "1001", title: "商品A", alias: "A款" }],
    fetchOverride: async ({ endpoint, method, body }) => {
      if (endpoint === "/api/reviews/config" && method === "GET") {
        return { ok: true, status: 200, json: async () => ({ ...configState }) };
      }
      if (endpoint === "/api/reviews/config" && method === "POST") {
        configState = {
          ...configState,
          shop: body.shop,
          enabled: Boolean(body.enabled),
          enabled_at: body.enabled ? "2026-12-14 13:50:00" : configState.enabled_at,
          baseline_at: body.enabled ? "2026-12-14 13:50:00" : configState.baseline_at,
        };
        return { ok: true, status: 200, json: async () => ({ ...configState }) };
      }
      if (endpoint === "/api/reviews" && method === "GET") {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            shop: "测试店铺",
            items: [],
            next_cursor: null,
            sync: { ...configState },
            counts: { global_unhandled_negative: 0, unhandled_negative_by_item: { "1001": 0 } },
          }),
        };
      }
      return null;
    },
  });
  // Intentionally leave ui.state.shop empty to verify fallback to watched.shop
  ui.state.shop = "";
  ui.state.tab = "watched_reviews";

  await ui.renderWatchedReviews();
  const getReviewsReq = ui.requests.find((r) => r.endpoint === "/api/reviews" && r.method === "GET");
  const getConfigReq = ui.requests.find((r) => r.endpoint === "/api/reviews/config" && r.method === "GET");
  assert.ok(getReviewsReq && getReviewsReq.url.includes("shop=%E6%B5%8B%E8%AF%95%E5%BA%97%E9%93%BA"));
  assert.ok(getConfigReq && getConfigReq.url.includes("shop=%E6%B5%8B%E8%AF%95%E5%BA%97%E9%93%BA"));
  assert.match(ui.html(), /id="reviewsInterval"[^>]*value="60"/);
  assert.match(ui.html(), /未开启/);

  // Turn ON auto-monitor via checkbox change event
  await ui.node("reviewsAutoMonitorChk").handlers.change({ target: { checked: true } });
  const enableReq = ui.requests.find((r) => r.endpoint === "/api/reviews/config" && r.method === "POST");
  assert.deepEqual(enableReq.body, { shop: "测试店铺", enabled: true });
  assert.match(ui.html(), /已开启/);
  assert.match(ui.html(), /已建立基线/);
  assert.ok(ui.toasts.some((t) => t.className.includes("is-success") && t.html.includes("已开启自动评价监控，首次同步将建立基线不补发旧差评")));

  // Turn OFF auto-monitor via checkbox change event
  await ui.node("reviewsAutoMonitorChk").handlers.change({ target: { checked: false } });
  const disableReq = ui.requests.filter((r) => r.endpoint === "/api/reviews/config" && r.method === "POST").at(-1);
  assert.deepEqual(disableReq.body, { shop: "测试店铺", enabled: false });
  assert.match(ui.html(), /未开启/);
  assert.ok(ui.toasts.some((t) => t.className.includes("is-info") && t.html.includes("已暂停自动评价监控")));
});

test("watched reviews displays coverage_gap=true, paused_reason, last_error and reads global_unhandled_negative / unhandled_negative_by_item", async () => {
  const ui = app({
    interactiveDom: true,
    watched: [
      { item_id: "1001", title: "主推商品A", alias: "A款" },
      { item_id: "1002", title: "主推商品B", alias: "B款" },
    ],
    reviewsConfig: {
      shop: "测试店铺",
      enabled: true,
      enabled_at: "2026-12-14 10:00:00",
      baseline_at: "2026-12-14 10:00:00",
    },
    fetchOverride: async ({ endpoint, method, body }) => {
      if (endpoint === "/api/reviews/handle" && method === "POST") {
        return { ok: true, status: 200, json: async () => ({ ok: true, handled: body.handled, handled_at: "2026-12-14 13:55:00" }) };
      }
      return null;
    },
    reviews: {
      shop: "测试店铺",
      items: [
        {
          feed_id: "neg_1001",
          rate_type: "main",
          item_id: "1001",
          emotion: "negative",
          content: "尺码偏差太大",
          occurred_at: "2026-12-14 13:00:00",
          buyer_masked: "z**",
          copy_order_no: "880011223344",
          handled: false,
        },
      ],
      next_cursor: null,
      sync: {
        enabled: true,
        running: false,
        last_sync_at: "2026-12-14 13:30:00",
        coverage_gap: true,
        paused_reason: "登录态已过期，请先重新登录",
        last_error: "千牛评价接口限流",
      },
      counts: {
        global_unhandled_negative: 5,
        unhandled_negative_by_item: { "1001": 3, "1002": 2 },
      },
    },
  });
  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";

  await ui.renderWatchedReviews();
  const html = ui.html();

  // Verify coverage_gap=true, paused_reason, and last_error all display cleanly
  assert.match(html, /存在覆盖缺口，部分旧评价未扫全/);
  assert.match(html, /已暂停/);
  assert.match(html, /登录态已过期，请先重新登录/);
  assert.match(html, /同步异常/);
  assert.match(html, /千牛评价接口限流/);

  // Verify PR-B count fields are read for global badge, all-watched card, and per-item switcher cards
  assert.equal(ui.node("reviewsNavBadge").textContent, "5");
  assert.match(html, /待处理 5/);
  assert.match(html, /data-review-pick-item="1001"[\s\S]*?<span class="badge red">3<\/span>/);
  assert.match(html, /data-review-pick-item="1002"[\s\S]*?<span class="badge red">2<\/span>/);

  // Marking handled optimistically decrements global_unhandled_negative and unhandled_negative_by_item["1001"]
  const handleBtn = ui.node("viewRoot").querySelectorAll("[data-review-handle]")[0];
  await handleBtn.handlers.click();
  assert.equal(ui.node("reviewsNavBadge").textContent, "4");
  assert.match(ui.html(), /待处理 4/);
  assert.match(ui.html(), /data-review-pick-item="1001"[\s\S]*?<span class="badge red">2<\/span>/);
});

test("append keeps its original date and read-only parent across filters, pagination and handling", async () => {
  const parent = {content: "该用户觉得商品非常好，给出5星好评", is_default: true,
    occurred_at: "2026-11-24T00:00:00.000000+08:00"};
  const append = {feed_id:"same", parent_feed_id:"same", item_id:"1001", rate_type:"append",
    content:"风力很大", append_days:19, occurred_at:"2026-12-13T00:00:00.000000+08:00",
    sentiment:"non_positive", handled:false, parent_review:parent};
  const ui = app({
    interactiveDom: true, watched:[{item_id:"1001", title:"风扇"}],
    fetchOverride: async ({endpoint, url}) => {
      if (endpoint === "/api/reviews/handle") return {ok:true, json:async () => ({handled:true})};
      if (endpoint !== "/api/reviews") return null;
      const next = url.includes("cursor=more");
      const items = next ? [{...parent, item_id:"1001", rate_type:"main", feed_id:"same"}] : [append];
      return {ok:true, status:200, json:async () => ({items, sync:{}, next_cursor:next ? null : "more"})};
    }
  });
  Object.assign(ui.state, {tab:"watched_reviews", shop:"测试店铺", reviewsFilter:"negative"});
  await ui.renderWatchedReviews();
  const html = ui.html();
  assert.match(html, /2026-11-24[\s\S]*给出5星好评[\s\S]*19天后追评：[\s\S]*风力很大[\s\S]*2026-12-13/);
  assert.doesNotMatch(html, /收货 19/);
  await ui.node("viewRoot").querySelectorAll("[data-review-handle]")[0].handlers.click();
  assert.deepEqual(ui.requests.filter(r => r.endpoint === "/api/reviews/handle").map(r => r.body.rate_type), ["append"]);
  Object.assign(ui.state, {reviewsFilter:"all", reviewsHideDefault:false});
  await ui.renderWatchedReviews();
  await ui.loadMoreReviews();
  assert.equal(ui.html().split(parent.content).length, 2);
  assert.equal(ui.html().split("风力很大").length, 2);
});

test("handling a merged review card updates every changed record and survives a list reload", async () => {
  const rows = [
    { feed_id: "main", rate_type: "main", item_id: "1001", emotion: "negative", handled: false },
    { feed_id: "append", rate_type: "append", parent_feed_id: "main", item_id: "1001", emotion: "negative", handled: false },
    { feed_id: "already", rate_type: "append", parent_feed_id: "main", item_id: "1001", emotion: "negative", handled: true },
  ];
  const ui = app({
    interactiveDom: true,
    watched: [{ item_id: "1001", title: "示例商品" }],
    fetchOverride: async ({ endpoint, method, body, url }) => {
      if (endpoint === "/api/reviews/handle" && method === "POST") {
        const row = rows.find((r) => r.feed_id === body.feed_id && r.rate_type === body.rate_type);
        row.handled = body.handled;
        return { ok: true, status: 200, json: async () => ({ handled: row.handled, handled_at: row.handled ? "2026-12-14T12:00:00+08:00" : null }) };
      }
      if (endpoint === "/api/reviews") {
        const params = new URLSearchParams(url.split("?")[1]);
        const unhandled = rows.filter((r) => !r.handled);
        const items = params.get("handled") === "unhandled" ? unhandled : rows;
        return { ok: true, status: 200, json: async () => ({
          shop: "测试店铺", items: items.map((r) => ({ ...r })), next_cursor: null, sync: {},
          counts: { unhandled_negative: unhandled.length, by_item: { "1001": unhandled.length } },
        }) };
      }
      return null;
    },
  });
  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";
  ui.state.reviewsHandled = "all";
  await ui.renderWatchedReviews();
  const handle = () => ui.node("viewRoot").querySelectorAll("[data-review-handle]")[0].handlers.click();
  const mutations = () => ui.requests.filter((r) => r.endpoint === "/api/reviews/handle").map((r) => r.body);
  await handle();
  assert.deepEqual(mutations().map(({ feed_id, handled }) => [feed_id, handled]), [["main", true], ["append", true]]);
  assert.equal(ui.node("reviewsNavBadge").classList.contains("hidden"), true);
  ui.state.reviewsHandled = "unhandled";
  await ui.renderWatchedReviews();
  assert.equal(ui.node("viewRoot").querySelectorAll("[data-review-handle]").length, 0);

  ui.state.reviewsHandled = "all";
  await ui.renderWatchedReviews();
  assert.match(ui.html(), /撤销通过/);
  await handle();
  assert.deepEqual(mutations().slice(2).map(({ feed_id, handled }) => [feed_id, handled]),
    [["main", false], ["append", false], ["already", false]]);
  assert.equal(ui.node("reviewsNavBadge").textContent, "3");
});

test("review pause codes are translated and a readable fallback is preserved", async () => {
  for (const [reason, message] of [
    ["login", "千牛登录已失效，请重新登录后手动刷新"],
    ["risk", "千牛触发风控，请确认页面状态后重试"],
    ["identity_unverified", "店铺身份未核验，请确认账号绑定后重试"],
    ["评价上游暂不可用", "评价上游暂不可用"],
  ]) {
    const ui = app({ reviews: { shop: "测试店铺", items: [], sync: { paused_reason: reason } } });
    await ui.renderWatchedReviews();
    assert.ok(ui.html().includes(message));
  }
});

test("AI config renders review_sentiment scene card, shows unbound hint, and saves binding/model/notes", async () => {
  const aiPayloadState = {
    config: {
      default_instance_id: "ds_1",
      provider_instances: [
        {
          id: "ds_1",
          name: "DeepSeek 主力",
          type: "deepseek",
          enabled: true,
          config: { base_url: "https://api.deepseek.com", model: "deepseek-chat", has_api_key: true, api_key_masked: "sk-****1111", thinking_mode: "disabled", reasoning_effort: "low", timeout_sec: 60 },
        },
        {
          id: "oai_disabled",
          name: "已停用网关",
          type: "openai_compat",
          enabled: false,
          config: { base_url: "https://gw.example.com/v1", model: "gpt-4o-mini", has_api_key: true, api_key_masked: "sk-****2222", timeout_sec: 30 },
        },
      ],
      scene_bindings: { title_search: "ds_1", review_sentiment: "" },
      scene_models: { review_sentiment: "" },
      prompts: {
        title_search_data_sources: ["own_search_terms"],
        title_search_system_prompt: "default",
        title_search_brand_excludes: "",
        review_sentiment_notes: "",
      },
    },
    providers_meta: {
      deepseek: { name: "DeepSeek 官方", description: "直连 api.deepseek.com" },
      openai_compat: { name: "OpenAI 兼容", description: "兼容网关" },
    },
    scenes_meta: {
      title_search: { name: "标题与搜索词优化", short: "词根诊断", tone: "blue", data_sources: [] },
      review_sentiment: { name: "评价情感严格判定", short: "纯文案严格判定，仅 100% 纯正向免推", tone: "amber" },
    },
    default_runtime: { ai_ready: true, effective_instance_id: "ds_1", effective_instance_name: "DeepSeek 主力", effective_model: "deepseek-chat" },
    title_search_runtime: { ai_ready: true, effective_instance_id: "ds_1", effective_instance_name: "DeepSeek 主力", effective_model: "deepseek-chat" },
    review_sentiment_runtime: { ai_ready: false, effective_instance_id: "", effective_instance_name: "", effective_provider: "", effective_model: "" },
    last_test: null,
    password_protected: true,
  };

  let savedAiBody = null;
  const ui = app({
    interactiveDom: true,
    fetchOverride: async ({ endpoint, method, body }) => {
      if (endpoint === "/api/ai/config" && method === "GET") {
        return { ok: true, status: 200, json: async () => structuredClone(aiPayloadState) };
      }
      if (endpoint === "/api/ai/config" && method === "POST") {
        savedAiBody = body;
        aiPayloadState.config.scene_bindings = { ...aiPayloadState.config.scene_bindings, ...(body.scene_bindings || {}) };
        aiPayloadState.config.scene_models = { ...aiPayloadState.config.scene_models, ...(body.scene_models || {}) };
        aiPayloadState.config.prompts = { ...aiPayloadState.config.prompts, ...(body.prompts || {}) };
        const boundId = aiPayloadState.config.scene_bindings.review_sentiment;
        const boundInst = aiPayloadState.config.provider_instances.find((x) => x.id === boundId);
        aiPayloadState.review_sentiment_runtime = boundInst
          ? {
              ai_ready: true,
              effective_instance_id: boundInst.id,
              effective_instance_name: boundInst.name,
              effective_provider: boundInst.type,
              effective_model: aiPayloadState.config.scene_models.review_sentiment || boundInst.config.model,
            }
          : { ai_ready: false, effective_instance_id: "", effective_instance_name: "", effective_provider: "", effective_model: "" };
        return { ok: true, status: 200, json: async () => ({ ok: true }) };
      }
      return null;
    },
  });

  ui.state.tab = "ai";
  await ui.renderAiConfig();
  const initialHtml = ui.html();

  // Both scene cards exist and unbound soft hint is displayed
  assert.match(initialHtml, /id="aiEditScene"/);
  assert.match(initialHtml, /id="aiEditReviewScene"/);
  assert.match(initialHtml, /评价情感严格判定/);
  assert.match(initialHtml, /暂不绑定（评价留待识别）/);
  assert.match(initialHtml, /未绑定模型，新评价文字将留在『待识别』供人工扫一眼通过/);

  // Click review_sentiment card to open scene config modal
  ui.node("aiEditReviewScene").handlers.click({ currentTarget: ui.node("aiEditReviewScene") });
  const modalRoot = ui.node("aiModalRoot");
  assert.match(modalRoot.innerHTML, /评价情感严格判定 · 场景配置/);
  assert.match(modalRoot.innerHTML, /暂不绑定（评价留待识别）/);
  assert.match(modalRoot.innerHTML, /DeepSeek 主力/);
  assert.doesNotMatch(modalRoot.innerHTML, /已停用网关/);
  assert.match(modalRoot.innerHTML, /核心硬规则与输出格式由系统锁死：只有 100% 纯正向无转折才算正面；此处仅用于补充本店行业用语或反例/);

  // Fill binding, model override, and industry notes, then save
  const modal = modalRoot.firstElementChild;
  modal.querySelector("#mAiReviewBinding").value = "ds_1";
  modal.querySelector("#mAiReviewModel").value = "deepseek-v3-fast";
  modal.querySelector("#mAiReviewNotes").value = "买家提到显瘦但略透一律判非正面";
  await modal.querySelector("#mAiSaveReviewScene").handlers.click();
  await new Promise((r) => setImmediate(r));

  assert.deepEqual(savedAiBody, {
    scene_bindings: { title_search: "ds_1", review_sentiment: "ds_1" },
    scene_models: { review_sentiment: "deepseek-v3-fast" },
    prompts: { review_sentiment_notes: "买家提到显瘦但略透一律判非正面" },
  });

  // Re-rendered AI config page reflects ready review_sentiment_runtime and saved fields
  const afterHtml = ui.html();
  assert.match(afterHtml, /指定：DeepSeek 主力/);
  assert.match(afterHtml, /独立指定：deepseek-v3-fast/);
  assert.match(afterHtml, /已填补充示例/);
  assert.match(afterHtml, /已就绪 · deepseek-v3-fast/);
});

test("watched reviews V1.1 displays actionable/pending counts, 4-segment filters, and all V1.1 badges", async () => {
  const ui = app({
    interactiveDom: true,
    watched: [
      { item_id: "1001", title: "188主推纯棉T恤", alias: "188主推" },
      { item_id: "1002", title: "夏季碎花连衣裙", alias: "夏季连衣裙" },
    ],
    reviews: {
      shop: "测试店铺",
      items: [
        { feed_id: "f_dual", rate_type: "main", item_id: "1001", alert_reason: "media_and_non_positive", sentiment: "non_positive", content: "有色差还起球", media: [{ type: "image", url: "https://img.example.com/a.jpg" }], occurred_at: "2026-12-14 15:20", handled: false, review_version: 2 },
        { feed_id: "f_media", rate_type: "main", item_id: "1001", alert_reason: "media", sentiment: "positive", content: "很好看孩子很喜欢", media: [{ type: "image", url: "https://img.example.com/b.jpg" }], occurred_at: "2026-12-14 15:10", handled: false, review_version: 1 },
        { feed_id: "f_nonpos", rate_type: "main", item_id: "1001", alert_reason: "non_positive", sentiment: "non_positive", content: "用起来不错就是材质不喜欢", media: [], occurred_at: "2026-12-14 15:00", handled: false, review_version: 1 },
        { feed_id: "f_pend", rate_type: "main", item_id: "1002", alert_reason: "pending", sentiment: "pending", content: "物流还可以周末再穿看看", media: [], occurred_at: "2026-12-14 14:50", handled: false, review_version: 1 },
        { feed_id: "f_pos", rate_type: "main", item_id: "1002", alert_reason: "none", sentiment: "positive", content: "非常满意全五分", media: [], occurred_at: "2026-12-14 14:40", handled: false, review_version: 1 },
        { feed_id: "f_empty", rate_type: "main", item_id: "1002", alert_reason: "none", sentiment: "empty", content: "", media: [], occurred_at: "2026-12-14 14:30", handled: false, review_version: 1 },
      ],
      next_cursor: null,
      sync: { enabled: true, running: false, last_sync_at: "2026-12-14 15:25:00" },
      counts: {
        unhandled_actionable: 4,
        unhandled_pending: 1,
        unhandled_media: 2,
        unhandled_non_positive: 2,
        by_item: {
          "1001": { unhandled_actionable: 3, unhandled_pending: 0, unhandled_media: 2, unhandled_non_positive: 2 },
          "1002": 1,
        },
      },
    },
  });
  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";

  await ui.renderWatchedReviews();
  const html = ui.html();

  // Default request uses actionable + unhandled
  const req = ui.requests.find((r) => r.endpoint === "/api/reviews");
  assert.match(req.url, /filter=actionable/);
  assert.match(req.url, /handled=unhandled/);

  // Counts: sidebar badge, all-watched switcher, status bar 待处理 N · 含待识别 M, and segment badges
  assert.equal(ui.node("reviewsNavBadge").textContent, "4");
  assert.match(html, /待处理 4/);
  assert.match(html, /· 含待识别 <strong class="reviews-pending-num">1<\/strong>/);
  assert.match(html, /data-review-filter="actionable"[\s\S]*?待处理[\s\S]*?4/);
  assert.match(html, /data-review-filter="pending"[\s\S]*?待识别[\s\S]*?1/);
  assert.match(html, /data-review-filter="media_review"[\s\S]*?待复核[\s\S]*?2/);
  assert.match(html, /data-review-filter="negative"[\s\S]*?非正面[\s\S]*?2/);
  assert.match(html, /data-review-filter="all">全部最新/);
  assert.match(html, /data-review-handled="unhandled">未通过/);
  assert.match(html, /data-review-handled="all">含已通过/);
  assert.match(html, /data-review-pick-item="1001"[\s\S]*?class="badge red">3</);
  assert.match(html, /data-review-pick-item="1002"[\s\S]*?class="badge red">1</);
  assert.doesNotMatch(html, /\[object Object\]/);

  // All 6 V1.1 badges render cleanly with distinct classes
  assert.match(html, /review-badge-media-nonpos">带图\/视频 · 非正面 ⚠<\/span>/);
  assert.match(html, /review-badge-media">带图\/视频 · 待复核<\/span>/);
  assert.match(html, /review-badge-media-text-pos">文字正面 · 仍需看图<\/span>/);
  assert.match(html, /badge red">AI判定 · 非正面<\/span>/);
  assert.match(html, /badge blue">待识别 · AI暂未判定<\/span>/);
  assert.match(html, /badge green">AI判定 · 纯好评<\/span>/);
  assert.match(html, /review-badge-empty">无图无字<\/span>/);

  // Clean single-card action button text
  assert.match(html, /✓ 通过/);
});

test("watched reviews top-right handle_all confirms in dialog, submits keys with review_version, updates counts, and shows skipped toast", async () => {
  let mode = "all_pass";
  let currentItems = [
    { feed_id: "m_1", rate_type: "main", item_id: "1001", alert_reason: "non_positive", sentiment: "non_positive", content: "主评不满意", occurred_at: "2026-12-14 14:00", handled: false, review_version: 2 },
    { feed_id: "ap_1", rate_type: "append", parent_feed_id: "m_1", item_id: "1001", alert_reason: "media_and_non_positive", sentiment: "non_positive", content: "追评附图吐槽", occurred_at: "2026-12-14 15:00", handled: false, review_version: 3 },
    { feed_id: "m_2", rate_type: "main", item_id: "1001", alert_reason: "pending", sentiment: "pending", content: "待识别评价", occurred_at: "2026-12-14 15:10", handled: false, review_version: 5 },
    { feed_id: "m_done", rate_type: "main", item_id: "1001", alert_reason: "non_positive", sentiment: "non_positive", content: "已通过记录", occurred_at: "2026-12-14 12:00", handled: true, review_version: 1 },
    { feed_id: "m_positive", rate_type: "main", item_id: "1001", alert_reason: null, sentiment: "positive", content: "纯好评", occurred_at: "2026-12-14 12:00", handled: false, review_version: 1 },
  ];
  let currentCounts = {
    unhandled_actionable: 3,
    unhandled_pending: 1,
    unhandled_media: 1,
    unhandled_non_positive: 2,
    by_item: { "1001": 3 },
  };
  const handleAllBodies = [];

  const ui = app({
    interactiveDom: true,
    watched: [{ item_id: "1001", title: "188主推", alias: "188主推" }],
    fetchOverride: async ({ endpoint, method, body }) => {
      if (endpoint === "/api/reviews" && method === "GET") {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            shop: "测试店铺",
            items: currentItems.map((r) => ({ ...r })),
            next_cursor: null,
            sync: { enabled: true, running: false, last_sync_at: "2026-12-14 15:25" },
            counts: structuredClone(currentCounts),
          }),
        };
      }
      if (endpoint === "/api/reviews/handle_all" && method === "POST") {
        handleAllBodies.push(body);
        if (mode === "all_pass") {
          currentItems = [];
          currentCounts = { unhandled_actionable: 0, unhandled_pending: 0, unhandled_media: 0, unhandled_non_positive: 0, by_item: { "1001": 0 } };
          return {
            ok: true,
            status: 200,
            json: async () => ({
              requested: body.keys.length,
              updated: 3,
              already_handled: 0,
              skipped: [],
              counts: structuredClone(currentCounts),
            }),
          };
        }
        currentItems = [
          { feed_id: "m_2", rate_type: "main", item_id: "1001", alert_reason: "non_positive", sentiment: "non_positive", content: "刚被 AI 更新为非正面", occurred_at: "2026-12-14 15:10", handled: false, review_version: 6 },
        ];
        currentCounts = { unhandled_actionable: 1, unhandled_pending: 0, unhandled_media: 0, unhandled_non_positive: 1, by_item: { "1001": 1 } };
        return {
          ok: true,
          status: 200,
          json: async () => ({
            requested: body.keys.length,
            updated: 2,
            already_handled: 0,
            skipped: [{ feed_id: "m_2", rate_type: "main", code: "version_changed" }],
            counts: structuredClone(currentCounts),
          }),
        };
      }
      return null;
    },
  });

  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";
  ui.state.reviewsItemId = "1001";
  await ui.renderWatchedReviews();

  // Top-right button shows exact count of unhandled records (main + merged append + pending = 3, excluding already handled m_done)
  assert.match(ui.html(), /id="reviewsHandleAllBtn"[\s\S]*?✓ 全部通过 \(3\)/);

  // Clicking opens native <dialog> confirmation with exact safe-batch wording
  ui.node("reviewsHandleAllBtn").handlers.click();
  const dialog = ui.node("reviewHandleAllDialog");
  assert.equal(dialog.open, true);
  assert.equal(ui.node("reviewHandleAllDialogMsg").textContent, "确认通过当前已看到的 3 条待处理评价？");
  assert.equal(ui.node("reviewHandleAllDialogSub").textContent, "仅通过屏幕上已展示的这 3 条，点击瞬间新进或刚更新的评价不会被误通过");

  // Confirming submits POST /api/reviews/handle_all with explicit keys + review_version
  await ui.node("reviewHandleAllConfirmBtn").handlers.click();
  assert.equal(dialog.open, false);
  assert.equal(handleAllBodies.length, 1);
  assert.deepEqual(handleAllBodies[0], {
    shop: "测试店铺",
    item_id: "1001",
    filter: "actionable",
    keys: [
      { feed_id: "m_1", rate_type: "main", review_version: 2 },
      { feed_id: "ap_1", rate_type: "append", review_version: 3 },
      { feed_id: "m_2", rate_type: "main", review_version: 5 },
    ],
  });
  assert.equal(ui.node("reviewsNavBadge").classList.contains("hidden"), true);
  assert.match(ui.html(), /✓ 全部通过 \(0\)/);
  assert.ok(ui.toasts.some((t) => t.className.includes("is-success") && t.html.includes("已全部通过 3 条评价")));

  // Partial skipped case: verify skipped toast & remaining count update (and item_id omitted when "all")
  mode = "partial_skip";
  ui.state.reviewsItemId = "all";
  currentItems = [
    { feed_id: "m_1", rate_type: "main", item_id: "1001", alert_reason: "non_positive", sentiment: "non_positive", content: "A", occurred_at: "2026-12-14 14:00", handled: false, review_version: 1 },
    { feed_id: "ap_1", rate_type: "append", parent_feed_id: "m_1", item_id: "1001", alert_reason: "media", sentiment: "positive", content: "B", occurred_at: "2026-12-14 15:00", handled: false, review_version: 1 },
    { feed_id: "m_2", rate_type: "main", item_id: "1001", alert_reason: "pending", sentiment: "pending", content: "C", occurred_at: "2026-12-14 15:10", handled: false, review_version: 5 },
  ];
  currentCounts = { unhandled_actionable: 3, unhandled_pending: 1, unhandled_media: 1, unhandled_non_positive: 1, by_item: { "1001": 3 } };
  await ui.renderWatchedReviews();

  ui.node("reviewsHandleAllBtn").handlers.click();
  await ui.node("reviewHandleAllConfirmBtn").handlers.click();
  assert.equal(handleAllBodies.length, 2);
  assert.equal(Object.hasOwn(handleAllBodies[1], "item_id"), false);
  assert.equal(ui.node("reviewsNavBadge").textContent, "1");
  assert.equal(ui.node("reviewsNavBadge").classList.contains("hidden"), false);
  assert.ok(ui.toasts.some((t) => t.html.includes("已通过 2 条，另有 1 条因状态变动已保留在待处理")));

  // Verify 100-item batch cap
  const manyGroups = Array.from({ length: 120 }, (_, i) => ({
    kind: "main",
    row: { feed_id: `f_${i}`, rate_type: "main", sentiment: "pending", handled: false, review_version: 1 },
    appends: [],
  }));
  assert.equal(ui.collectVisibleUnhandledReviewKeys(manyGroups).length, 100);
});

test("AI V3.3 provider multi-model normalization, add/dedup/set-default, fetch import, and 409 model_in_use one-click reset", async () => {
  const helperUi = app();
  const plain = (v) => JSON.parse(JSON.stringify(v));
  assert.deepEqual(plain(helperUi.normalizeProviderModels({ model: "deepseek-chat" })), {
    models: ["deepseek-chat"],
    defaultModel: "deepseek-chat",
  });
  assert.deepEqual(plain(helperUi.normalizeProviderModels({
    model: "deepseek-v3",
    models: [" deepseek-v3 ", "deepseek-r1", "deepseek-v3", ""],
  })), {
    models: ["deepseek-v3", "deepseek-r1"],
    defaultModel: "deepseek-v3",
  });
  assert.deepEqual(plain(helperUi.normalizeProviderModels({
    model: "legacy-m",
    models: ["m1", "m2"],
  })), {
    models: ["legacy-m", "m1", "m2"],
    defaultModel: "legacy-m",
  });

  const aiState = {
    config: {
      default_instance_id: "sf_1",
      provider_instances: [
        {
          id: "sf_1",
          name: "硅基流动",
          type: "openai_compat",
          enabled: true,
          config: {
            base_url: "https://api.siliconflow.cn/v1",
            model: "deepseek-v3",
            models: ["deepseek-v3", "qwen-2.5-7b"],
            has_api_key: true,
            api_key_masked: "sk-****8888",
            timeout_sec: 30,
          },
        },
      ],
      scene_bindings: { title_search: "sf_1", review_sentiment: "sf_1" },
      scene_models: { title_search: "", review_sentiment: "qwen-2.5-7b" },
      prompts: {
        title_search_data_sources: ["own_search_terms"],
        title_search_system_prompt: "default",
        title_search_brand_excludes: "",
        review_sentiment_notes: "",
      },
    },
    providers_meta: {
      deepseek: { name: "DeepSeek 官方", description: "直连" },
      openai_compat: { name: "OpenAI 兼容", description: "兼容网关" },
    },
    scenes_meta: {
      title_search: { name: "标题与市场分析", short: "词根诊断", tone: "blue", data_sources: [] },
      review_sentiment: { name: "评价情感判定", short: "严格语义判定", tone: "amber" },
    },
    default_runtime: { ai_ready: true, effective_instance_id: "sf_1", effective_instance_name: "硅基流动", effective_model: "deepseek-v3" },
    title_search_runtime: { ai_ready: true, effective_instance_id: "sf_1", effective_instance_name: "硅基流动", effective_model: "deepseek-v3" },
    review_sentiment_runtime: { ai_ready: true, effective_instance_id: "sf_1", effective_instance_name: "硅基流动", effective_model: "qwen-2.5-7b" },
    last_test: null,
    password_protected: true,
  };

  let fetchModelsShouldFail = false;
  const savedPayloads = [];
  const ui = app({
    interactiveDom: true,
    fetchOverride: async ({ endpoint, method, body }) => {
      if (endpoint === "/api/ai/config" && method === "GET") {
        return { ok: true, status: 200, json: async () => structuredClone(aiState) };
      }
      if (endpoint === "/api/ai/models" && method === "POST") {
        if (fetchModelsShouldFail) {
          return { ok: false, status: 502, json: async () => ({ error: "upstream timeout" }) };
        }
        return { ok: true, status: 200, json: async () => ({ models: ["deepseek-v3", "deepseek-r1", "glm-4-flash"] }) };
      }
      if (endpoint === "/api/ai/config" && method === "POST") {
        savedPayloads.push(structuredClone(body));
        const sf = body.provider_instances?.find((x) => x.id === "sf_1");
        const removedQwen = sf && !sf.config.models.includes("qwen-2.5-7b");
        const reviewReset = body.scene_models && body.scene_models.review_sentiment === "";
        if (removedQwen && !reviewReset) {
          return {
            ok: false,
            status: 409,
            json: async () => ({
              code: "model_in_use",
              error: "模型正在被业务场景使用",
              conflicts: [
                { scene: "review_sentiment", scene_label: "评价情感判定（服务器标签）", instance_id: "sf_1", model: "qwen-2.5-7b" },
              ],
            }),
          };
        }
        if (body.provider_instances) aiState.config.provider_instances = body.provider_instances;
        if (body.scene_models) aiState.config.scene_models = { ...aiState.config.scene_models, ...body.scene_models };
        aiState.review_sentiment_runtime.effective_model = aiState.config.scene_models.review_sentiment || sf.config.model;
        return { ok: true, status: 200, json: async () => ({ ok: true }) };
      }
      return null;
    },
  });

  ui.state.tab = "ai";
  await ui.renderAiConfig();
  const mainHtml = ui.html();

  // Main page renders scenes section above provider list, shows default model & model pills
  assert.ok(mainHtml.indexOf('id="aiPromptConfigCard"') < mainHtml.indexOf('id="aiConfigView"'));
  assert.match(mainHtml, /跟随默认 \(deepseek-v3\)/);
  assert.match(mainHtml, /独立指定：qwen-2\.5-7b/);
  assert.match(mainHtml, /★ 默认 · deepseek-v3/);
  assert.match(mainHtml, /已配模型 \(2\)/);
  assert.match(mainHtml, /qwen-2\.5-7b/);

  // Open provider editor modal
  const card = ui.node("viewRoot").querySelectorAll("[data-ai-edit]")[0];
  card.handlers.click({ target: card });
  const modal = ui.node("aiModalRoot").firstElementChild;
  assert.match(ui.node("aiModalRoot").innerHTML, /可用模型列表（至少 1 个，必有 1 个默认）/);

  // Add model & dedup
  const input = modal.querySelector("#mAiModelInput");
  const addBtn = modal.querySelector("#mAiAddModelBtn");
  input.value = "  deepseek-r1  ";
  addBtn.handlers.click();
  assert.match(modal.querySelector("#mAiModelList").innerHTML, /deepseek-r1/);

  // Duplicate add does not duplicate
  input.value = "deepseek-r1";
  addBtn.handlers.click();
  assert.match(modal.querySelector("#mAiModelHint").textContent, /已在列表中/);

  // Fetch models failure keeps existing draft models intact
  fetchModelsShouldFail = true;
  await modal.querySelector("#mAiFetchModels").handlers.click({ currentTarget: modal.querySelector("#mAiFetchModels") });
  assert.match(modal.querySelector("#mAiModelList").innerHTML, /deepseek-v3/);
  assert.match(modal.querySelector("#mAiModelList").innerHTML, /deepseek-r1/);

  // Fetch models success shows candidates and imports checked model into draft without saving yet
  fetchModelsShouldFail = false;
  await modal.querySelector("#mAiFetchModels").handlers.click({ currentTarget: modal.querySelector("#mAiFetchModels") });
  const fetchedBox = modal.querySelector("#mAiFetchedModelsBox");
  const glmChk = fetchedBox.querySelectorAll('input[name="aiFetchedModel"]').find((c) => c.value === "glm-4-flash");
  assert.ok(glmChk);
  glmChk.checked = true;
  fetchedBox.querySelector("#mAiImportModelsBtn").handlers.click();
  assert.match(modal.querySelector("#mAiModelList").innerHTML, /glm-4-flash/);
  assert.equal(savedPayloads.length, 0);

  // Set deepseek-r1 as default model
  const setDefBtn = modal.querySelector("#mAiModelList").querySelectorAll('[data-ai-set-default="deepseek-r1"]')[0];
  setDefBtn.handlers.click();
  assert.match(modal.querySelector("#mAiModelHint").textContent, /deepseek-r1/);

  // Attempting to remove default model opens replacement prompt instead of silently deleting it
  const rmDefBtn = modal.querySelector("#mAiModelList").querySelectorAll('[data-ai-remove-model="deepseek-r1"]')[0];
  rmDefBtn.handlers.click();
  assert.match(modal.querySelector("#mAiDefaultRemoveBox").innerHTML, /不能直接移除当前默认模型/);
  modal.querySelector("#mAiDefaultRemoveBox").querySelector("#mAiCancelReplaceDefault").handlers.click();

  // Remove qwen-2.5-7b (in use by review_sentiment), click Save -> receives 409 model_in_use
  const rmQwenBtn = modal.querySelector("#mAiModelList").querySelectorAll('[data-ai-remove-model="qwen-2.5-7b"]')[0];
  rmQwenBtn.handlers.click();
  await modal.querySelector("#mAiSave").handlers.click({ currentTarget: modal.querySelector("#mAiSave") });
  await new Promise((r) => setImmediate(r));

  assert.equal(savedPayloads.length, 1);
  assert.equal(savedPayloads[0].provider_instances[0].config.model, "deepseek-r1");
  assert.deepEqual(plain(savedPayloads[0].provider_instances[0].config.models), ["deepseek-v3", "deepseek-r1", "glm-4-flash"]);

  // Conflict box displays affected scene + model and offers one-click reset to channel default
  const conflictBox = modal.querySelector("#mAiConflictBox");
  assert.match(conflictBox.innerHTML, /评价情感判定（服务器标签）/);
  assert.match(conflictBox.innerHTML, /qwen-2\.5-7b/);
  assert.match(conflictBox.innerHTML, /将受影响场景切回「跟随渠道默认」并保存/);

  await conflictBox.querySelector("#mAiConflictResolveBtn").handlers.click({
    currentTarget: conflictBox.querySelector("#mAiConflictResolveBtn"),
  });
  await new Promise((r) => setImmediate(r));

  assert.equal(savedPayloads.length, 2);
  assert.equal(savedPayloads[1].scene_models.review_sentiment, "");
  assert.match(ui.html(), /跟随默认 \(deepseek-r1\)/);
});

test("AI V3.3 scene modal dropdown linkage, channel-switch reset, legacy custom model, scene test, fallback_reason, and maxlength=2000", async () => {
  const aiState = {
    config: {
      default_instance_id: "sf_1",
      provider_instances: [
        {
          id: "sf_1",
          name: "硅基流动",
          type: "openai_compat",
          enabled: true,
          config: {
            base_url: "https://api.siliconflow.cn/v1",
            model: "deepseek-v3",
            models: ["deepseek-v3", "deepseek-r1", "qwen-2.5-7b"],
            has_api_key: true,
            api_key_masked: "sk-****1111",
            timeout_sec: 30,
          },
        },
        {
          id: "oai_2",
          name: "OpenAI 官方",
          type: "openai_compat",
          enabled: true,
          config: {
            base_url: "https://api.openai.com/v1",
            model: "gpt-4o-mini",
            models: ["gpt-4o-mini", "gpt-4o"],
            has_api_key: true,
            api_key_masked: "sk-****2222",
            timeout_sec: 30,
          },
        },
      ],
      scene_bindings: { title_search: "sf_1", review_sentiment: "sf_1" },
      scene_models: { title_search: "legacy-custom-v1", review_sentiment: "qwen-2.5-7b" },
      prompts: {
        title_search_data_sources: ["own_search_terms"],
        title_search_system_prompt: "prompt",
        title_search_brand_excludes: "",
        review_sentiment_notes: "有线头判非正面",
      },
    },
    providers_meta: {
      deepseek: { name: "DeepSeek 官方", description: "直连" },
      openai_compat: { name: "OpenAI 兼容", description: "兼容网关" },
    },
    scenes_meta: {
      title_search: { name: "标题与市场分析", short: "词根诊断", tone: "blue", data_sources: [] },
      review_sentiment: { name: "评价情感判定", short: "严格语义判定", tone: "amber" },
    },
    default_runtime: { ai_ready: true, effective_instance_id: "sf_1", effective_instance_name: "硅基流动", effective_model: "deepseek-v3" },
    title_search_runtime: {
      ai_ready: true,
      effective_instance_id: "sf_1",
      effective_instance_name: "硅基流动",
      effective_model: "deepseek-v3",
      fallback_reason: "model_not_in_provider",
    },
    review_sentiment_runtime: {
      ai_ready: true,
      effective_instance_id: "sf_1",
      effective_instance_name: "硅基流动",
      effective_model: "qwen-2.5-7b",
    },
    last_test: null,
    password_protected: true,
  };

  const testPayloads = [];
  const ui = app({
    interactiveDom: true,
    fetchOverride: async ({ endpoint, method, body }) => {
      if (endpoint === "/api/ai/config" && method === "GET") {
        return { ok: true, status: 200, json: async () => structuredClone(aiState) };
      }
      if (endpoint === "/api/ai/test" && method === "POST") {
        testPayloads.push(body);
        return {
          ok: true,
          status: 200,
          json: async () => ({
            ok: true,
            instance_name: body.instance_id === "oai_2" ? "OpenAI 官方" : "硅基流动",
            effective_model: body.model || (body.instance_id === "oai_2" ? "gpt-4o-mini" : "deepseek-v3"),
            using_default_model: body.scene_id === "title_search",
            model: body.model || (body.instance_id === "oai_2" ? "gpt-4o-mini" : "deepseek-v3"),
            latency_ms: 215,
            reply_preview: "OK",
            tested_at: "2026-12-15 12:00:00",
          }),
        };
      }
      return null;
    },
  });

  ui.state.tab = "ai";
  await ui.renderAiConfig();
  assert.match(ui.html(), /回退默认 \(deepseek-v3\)/);
  assert.match(ui.html(), /原指定模型已不在渠道模型列表中，已自动回退至渠道默认模型/);

  // Open title_search modal: preserves legacy custom model & shows channel-default first option
  ui.node("aiEditScene").handlers.click({ currentTarget: ui.node("aiEditScene") });
  let modal = ui.node("aiModalRoot").firstElementChild;
  const titleBinding = modal.querySelector("#mAiSceneBinding");
  const titleModel = modal.querySelector("#mAiSceneModel");
  assert.match(titleModel.innerHTML, /<option value="">跟随渠道默认（当前为 deepseek-v3）<\/option>/);
  assert.match(titleModel.innerHTML, /deepseek-v3 \(渠道默认\)/);
  assert.match(titleModel.innerHTML, /legacy-custom-v1（历史自定义 · 建议切换）/);
  assert.equal(titleModel.value, "legacy-custom-v1");

  // Switch channel to oai_2 -> model resets to "" (follow new channel default gpt-4o-mini)
  titleBinding.value = "oai_2";
  titleBinding.dispatch("change");
  assert.equal(titleModel.value, "");
  assert.match(titleModel.innerHTML, /跟随渠道默认（当前为 gpt-4o-mini）/);
  assert.match(titleModel.innerHTML, /gpt-4o-mini \(渠道默认\)/);

  // Scene-level connection test sends { scene_id, instance_id, model: "" } and echoes instance + default model
  await modal.querySelector("#mAiTestScene").handlers.click();
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(testPayloads[0], { scene_id: "title_search", instance_id: "oai_2", model: "" });
  assert.match(modal.querySelector("#mAiSceneResult").textContent, /已连通 · OpenAI 官方 \/ gpt-4o-mini（渠道默认）/);

  // Open review_sentiment modal: verify maxlength="2000", dropdown linkage, and channel switch reset
  ui.node("aiEditReviewScene").handlers.click({ currentTarget: ui.node("aiEditReviewScene") });
  modal = ui.node("aiModalRoot").firstElementChild;
  const reviewNotesEl = modal.querySelector("#mAiReviewNotes");
  assert.equal(reviewNotesEl.attrs.maxlength, "2000");
  assert.match(ui.node("aiModalRoot").innerHTML, /上限 2000 字/);
  const reviewBinding = modal.querySelector("#mAiReviewBinding");
  const reviewModel = modal.querySelector("#mAiReviewModel");
  assert.equal(reviewModel.value, "qwen-2.5-7b");
  assert.match(reviewModel.innerHTML, /跟随渠道默认（当前为 deepseek-v3）/);

  // Switching review channel to oai_2 resets model override from qwen-2.5-7b to ""
  reviewBinding.value = "oai_2";
  reviewBinding.dispatch("change");
  assert.equal(reviewModel.value, "");
  assert.match(reviewModel.innerHTML, /跟随渠道默认（当前为 gpt-4o-mini）/);
  await modal.querySelector("#mAiTestReviewScene").handlers.click();
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(testPayloads[1], { scene_id: "review_sentiment", instance_id: "oai_2", model: "" });
  assert.doesNotMatch(modal.querySelector("#mAiReviewSceneResult").textContent, /（渠道默认）/);
});

test("watched reviews account setup redirects to account center (probe/bind without triggering a fetch), 409 binding_required, and empty-card primary button", async () => {
  let bound = false;
  let probeMatched = false;
  let bridgeBusy = false;
  let bindConflict = false;
  let releaseFirstProbe;
  const firstProbe = new Promise((resolve) => { releaseFirstProbe = resolve; });
  let fetchMode = "ok";
  const binding = { shop: "测试店铺", uid_masked: "22…5579", bound_at: "2026-12-15T12:30:00+08:00" };
  const ui = app({
    interactiveDom: true,
    watched: [{ item_id: "1001", title: "主推商品A", alias: "A款" }],
    fetchOverride: async ({ endpoint, method, body }) => {
      if (endpoint === "/api/auth/config") {
        return { ok: true, status: 200, json: async () => ({
          current_platform: "macos", profiles: {macos: {mode: "extension"}},
          platforms_meta: {macos: {name: "macOS"}}, connections: {}, builtin_browser: {},
          login_recovery: {enabled: false},
        }) };
      }
      if (endpoint === "/api/system/status") return {ok:true, status:200, json:async () => null};
      if (endpoint === "/api/reviews" && method === "GET") {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            shop: "测试店铺",
            items: [],
            next_cursor: null,
            sync: {
              enabled: false,
              running: false,
              last_sync_at: null,
              bound,
              binding: bound ? binding : null,
            },
            counts: { unhandled_actionable: 0, by_item: { "1001": 0 } },
          }),
        };
      }
      if (endpoint === "/api/reviews/config" && method === "GET") {
        return { ok: true, status: 200, json: async () => ({
          shop: "测试店铺", enabled: false, bound, binding: bound ? binding : null,
        }) };
      }
      if (endpoint === "/api/reviews/bind/probe" && method === "POST") {
        assert.deepEqual(body, { shop: "测试店铺" });
        await firstProbe;
        if (bridgeBusy) {
          return { ok: true, status: 200, json: async () => ({ matched: false, code: "bridge_busy" }) };
        }
        if (!probeMatched) {
          return {
            ok: true,
            status: 200,
            json: async () => ({
              matched: false,
              code: "shop_mismatch",
              bridge_version: "1.2.0",
              detected_shop: "其他测试店",
              detected_account: "其他测试店",
              uid_masked: "99…0001",
            }),
          };
        }
        return {
          ok: true,
          status: 200,
          json: async () => ({
            matched: true,
            bridge_version: "1.2.0",
            detected_shop: "测试店铺",
            detected_account: "测试店铺:十月",
            uid_masked: "22…5579",
          }),
        };
      }
      if (endpoint === "/api/reviews/bind" && method === "POST") {
        assert.deepEqual(body, { shop: "测试店铺" });
        if (bindConflict) {
          return { ok: false, status: 409, json: async () => ({
            code: "binding_conflict", detected_shop: "测试店铺", detected_account: "测试店铺:新账号",
          }) };
        }
        bound = true;
        return {
          ok: true,
          status: 200,
          json: async () => ({ ok: true, bound: true, binding }),
        };
      }
      if (endpoint === "/api/reviews/fetch" && method === "POST") {
        if (fetchMode === "binding_required") {
          return {
            ok: false,
            status: 409,
            json: async () => ({ code: "binding_required", error: "binding_required" }),
          };
        }
        return {
          ok: true,
          status: 202,
          json: async () => ({ accepted: true, running: true, run_id: "run_after_bind" }),
        };
      }
      return null;
    },
  });

  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";
  await ui.renderWatchedReviews();

  assert.doesNotMatch(ui.html(), /reviewsBindBanner|reviewsBindingInfo|reviewBindDialog|去采集中心配置千牛/);
  assert.match(ui.html(), /前往账号与连接/);
  await ui.node("reviewsEmptyActionBtn").handlers.click();
  await new Promise((r) => setImmediate(r));
  assert.equal(ui.state.tab, "auth");
  // 千牛与店铺四平台共用账号自动绑定，账号页不再展示多余的手动「配置千牛」按钮与弹窗。
  assert.doesNotMatch(ui.html(), /id="authQianniuBtn"|id="reviewBindDialog"/);
  assert.equal(ui.requests.some((r) => r.endpoint === "/api/reviews/bind/probe"), false);

  // Bound empty card has primary refresh button that calls POST /api/reviews/fetch
  bound = true;
  ui.state.tab = "watched_reviews";
  ui.state.reviewsFetching = false;
  ui.state.reviewsSync = { ...ui.state.reviewsSync, running: false, bound: true, binding: { uid_masked: "22…5579" } };
  await ui.renderWatchedReviews();
  assert.doesNotMatch(ui.html(), /reviewsBindingInfo|reviewBindDialog|reviewsBindBanner|22…5579/);
  assert.match(ui.html(), /id="reviewsEmptyActionBtn"[\s\S]*?↻ 立即刷新评价/);
  assert.doesNotMatch(ui.html(), /右上角/);
  const fetchCountBefore = ui.requests.filter((r) => r.endpoint === "/api/reviews/fetch").length;
  fetchMode = "binding_required";
  await ui.node("reviewsEmptyActionBtn").handlers.click();

  // A refused refresh should not initiate a probe.
  assert.equal(ui.requests.filter((r) => r.endpoint === "/api/reviews/fetch").length, fetchCountBefore + 1);
  assert.equal(ui.state.reviewsFetching, false);
  assert.doesNotMatch(ui.html(), /id="reviewBindDialog"/);
  assert.ok(ui.toasts.some((t) => t.className.includes("is-error") && t.html.includes("尚未完成千牛账号核验")));
  assert.ok(!ui.toasts.some((t) => t.html.includes("binding_required")));
});

test("reviewStatusMessage translates all error codes without raw English leakage and run_id polling converges accurately", async () => {
  const helperUi = app();
  const requiredCodes = [
    "binding_required",
    "bridge_unavailable",
    "bridge_busy",
    "binding_conflict",
    "bridge_upgrade_required",
    "not_logged_in",
    "shop_mismatch",
    "probe_failed",
    "fetch_failed",
    "collection_busy",
    "timeout",
  ];
  for (const code of requiredCodes) {
    const translated = helperUi.reviewStatusMessage(code);
    assert.ok(translated && translated !== code, `Expected Chinese translation for ${code}, got ${translated}`);
    assert.doesNotMatch(translated, new RegExp(`\\b${code}\\b`));
  }

  // run_id polling: ignores stale run_1 running=false, converges only on last_run_id === run_2 && !running
  let pollIndex = 0;
  const pollResponses = [
    { items: [], sync: { running: false, last_run_id: "run_1", last_sync_at: "2026-12-15 10:00", bound: true } },
    { items: [], sync: { running: true, last_run_id: "run_2", last_sync_at: "2026-12-15 10:00", bound: true } },
    {
      items: [{ feed_id: "f_new", rate_type: "main", item_id: "1001", alert_reason: "non_positive", sentiment: "non_positive", content: "精准轮询到的新评价", occurred_at: "2026-12-15 12:00", handled: false }],
      sync: { running: false, last_run_id: "run_2", last_sync_at: "2026-12-15 12:01", bound: true },
    },
  ];
  const ui = app({
    interactiveDom: true,
    watched: [{ item_id: "1001", title: "商品A", alias: "A款" }],
    fetchOverride: async ({ endpoint, method }) => {
      if (endpoint === "/api/reviews/fetch" && method === "POST") {
        return { ok: true, status: 202, json: async () => ({ accepted: true, running: true, run_id: "run_2" }) };
      }
      if (endpoint === "/api/reviews" && method === "GET") {
        const res = pollResponses[Math.min(pollIndex, pollResponses.length - 1)];
        pollIndex += 1;
        return { ok: true, status: 200, json: async () => ({ shop: "测试店铺", next_cursor: null, counts: { unhandled_actionable: res.items.length }, ...res }) };
      }
      if (endpoint === "/api/reviews/config" && method === "GET") {
        return { ok: true, status: 200, json: async () => ({ shop: "测试店铺", enabled: false, bound: true }) };
      }
      return null;
    },
  });

  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";
  await ui.renderWatchedReviews();
  pollIndex = 0;

  await ui.triggerReviewsFetch();
  assert.equal(ui.state.reviewsFetching, true);
  assert.equal(ui.state.reviewsActiveRunId, "run_2");

  // Poll 1: stale run_1 with running=false must NOT finish polling
  await ui.flushNextTimer(2000);
  assert.equal(ui.state.reviewsFetching, true);

  // Poll 2: run_2 still running
  await ui.flushNextTimer(2000);
  assert.equal(ui.state.reviewsFetching, true);

  // Poll 3: run_2 finished -> stops polling, updates list, shows success toast
  await ui.flushNextTimer(2000);
  assert.equal(ui.state.reviewsFetching, false);
  assert.match(ui.html(), /精准轮询到的新评价/);
  assert.ok(ui.toasts.some((t) => t.className.includes("is-success") && t.html.includes("最新评价已刷新")));

  // Failure convergence maps error code to Chinese and stops polling
  pollIndex = 0;
  pollResponses.splice(0, pollResponses.length, {
    items: [],
    sync: { running: false, last_run_id: "run_err", last_error: "bridge_unavailable", bound: true },
  });
  ui.state.reviewsFetching = true;
  ui.startReviewsPolling(true, "run_err");
  await ui.flushNextTimer(2000);
  assert.equal(ui.state.reviewsFetching, false);
  assert.ok(ui.toasts.some((t) => t.className.includes("is-error") && t.html.includes("未检测到 Chrome 千牛取数桥连接")));
  assert.ok(!ui.toasts.some((t) => t.html.includes("bridge_unavailable")));

  // Timeout convergence shows Chinese timeout toast and restores refresh button clickable
  pollIndex = 0;
  pollResponses.splice(0, pollResponses.length, {
    items: [],
    sync: { running: true, last_run_id: "run_slow", bound: true },
  });
  ui.state.reviewsFetching = true;
  ui.startReviewsPolling(true, "run_slow", { maxAttempts: 2 });
  await ui.flushNextTimer(2000);
  assert.equal(ui.state.reviewsFetching, true);
  await ui.flushNextTimer(2000);
  assert.equal(ui.state.reviewsFetching, false);
  assert.equal(ui.node("reviewsRefreshBtn").disabled, false);
  assert.ok(ui.toasts.some((t) => t.className.includes("is-error") && t.html.includes("评价同步超时")));
});

test("watched reviews AI reclassify button visibility across shop/item scopes, pending tab fallback, and zero-pending hiding", async () => {
  let currentItems = [
    { feed_id: "p_1", rate_type: "main", item_id: "1001", alert_reason: "pending", sentiment: "pending", content: "刚收到还没试穿", occurred_at: "2026-12-15 10:00", handled: false, review_version: 1 },
    { feed_id: "p_2", rate_type: "main", item_id: "1001", alert_reason: "pending", sentiment: "pending", content: "物流挺快周末再看", occurred_at: "2026-12-15 10:05", handled: false, review_version: 1 },
    { feed_id: "n_1", rate_type: "main", item_id: "1002", alert_reason: "non_positive", sentiment: "non_positive", content: "码数偏小", occurred_at: "2026-12-15 09:30", handled: false, review_version: 1 },
  ];
  let currentCounts = {
    unhandled_actionable: 3,
    unhandled_pending: 2,
    unhandled_media: 0,
    unhandled_non_positive: 1,
    by_item: {
      "1001": { unhandled_actionable: 2, unhandled_pending: 2, unhandled_media: 0, unhandled_non_positive: 0 },
      "1002": { unhandled_actionable: 1, unhandled_pending: 0, unhandled_media: 0, unhandled_non_positive: 1 },
    },
  };

  const ui = app({
    interactiveDom: true,
    watched: [
      { item_id: "1001", title: "纯棉长袖T恤", alias: "长袖T" },
      { item_id: "1002", title: "加绒卫衣", alias: "加绒卫衣" },
    ],
    fetchOverride: async ({ url, endpoint, method }) => {
      if (endpoint === "/api/reviews" && method === "GET") {
        const params = new URL(url, "http://localhost").searchParams;
        const itemId = params.get("item_id");
        const filter = params.get("filter");
        const filtered = currentItems.filter((row) => {
          if (itemId && String(row.item_id) !== itemId) return false;
          if (filter === "pending") return row.sentiment === "pending";
          return true;
        });
        return {
          ok: true,
          status: 200,
          json: async () => ({
            shop: "测试店铺",
            items: filtered.map((r) => ({ ...r })),
            next_cursor: null,
            sync: { enabled: true, running: false, last_sync_at: "2026-12-15 10:10", bound: true },
            counts: structuredClone(currentCounts),
          }),
        };
      }
      if (endpoint === "/api/reviews/config" && method === "GET") {
        return { ok: true, status: 200, json: async () => ({ shop: "测试店铺", enabled: true, bound: true }) };
      }
      return null;
    },
  });

  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";
  await ui.renderWatchedReviews();

  // Shop-wide ("all"): shows counts.unhandled_pending = 2
  assert.match(ui.html(), /id="reviewsReclassifyBtn"[\s\S]*?✨ AI 补识别 \(2\)/);
  assert.ok(ui.node("viewRoot").querySelector("#reviewsReclassifyBtn"));

  // Switch to item 1001 (unhandled_pending = 2): still shows 2
  const pick1001 = ui.node("viewRoot").querySelectorAll("[data-review-pick-item]").find((b) => b.dataset.reviewPickItem === "1001");
  pick1001.handlers.click();
  await new Promise((r) => setImmediate(r));
  assert.equal(ui.state.reviewsItemId, "1001");
  assert.match(ui.html(), /id="reviewsReclassifyBtn"[\s\S]*?✨ AI 补识别 \(2\)/);

  // Switch to item 1002 (unhandled_pending = 0): button hidden
  const pick1002 = ui.node("viewRoot").querySelectorAll("[data-review-pick-item]").find((b) => b.dataset.reviewPickItem === "1002");
  pick1002.handlers.click();
  await new Promise((r) => setImmediate(r));
  assert.equal(ui.state.reviewsItemId, "1002");
  assert.doesNotMatch(ui.html(), /id="reviewsReclassifyBtn"/);
  assert.equal(ui.node("viewRoot").querySelector("#reviewsReclassifyBtn"), null);

  // Legacy numeric by_item on pending tab with visible pending row still shows button with visible count
  currentCounts = { unhandled_actionable: 1, unhandled_pending: 1, by_item: { "1002": 1 } };
  currentItems = [
    { feed_id: "p_legacy", rate_type: "main", item_id: "1002", alert_reason: "pending", sentiment: "pending", content: "待识别", occurred_at: "2026-12-15 10:20", handled: false, review_version: 1 },
  ];
  ui.state.reviewsFilter = "pending";
  await ui.renderWatchedReviews();
  assert.match(ui.html(), /id="reviewsReclassifyBtn"[\s\S]*?✨ AI 补识别 \(1\)/);

  // Zero pending across shop hides button even on pending tab
  ui.state.reviewsItemId = "all";
  currentItems = [];
  currentCounts = {
    unhandled_actionable: 0,
    unhandled_pending: 0,
    unhandled_media: 0,
    unhandled_non_positive: 0,
    by_item: {
      "1001": { unhandled_actionable: 0, unhandled_pending: 0 },
      "1002": { unhandled_actionable: 0, unhandled_pending: 0 },
    },
  };
  await ui.renderWatchedReviews();
  assert.doesNotMatch(ui.html(), /id="reviewsReclassifyBtn"/);
});

test("watched reviews AI reclassify submits shop/item_id, disables while busy, refreshes list/badges, shows remaining_pending toast, and handles 409 errors", async () => {
  let currentItems = [
    { feed_id: "p_1", rate_type: "main", item_id: "1001", alert_reason: "pending", sentiment: "pending", content: "线头有点多", occurred_at: "2026-12-15 11:00", handled: false, review_version: 1 },
    { feed_id: "p_2", rate_type: "main", item_id: "1002", alert_reason: "pending", sentiment: "pending", content: "穿两天看看", occurred_at: "2026-12-15 11:05", handled: false, review_version: 1 },
  ];
  let currentCounts = {
    unhandled_actionable: 2,
    unhandled_pending: 3,
    unhandled_media: 0,
    unhandled_non_positive: 0,
    by_item: {
      "1001": { unhandled_actionable: 1, unhandled_pending: 1, unhandled_media: 0, unhandled_non_positive: 0 },
      "1002": { unhandled_actionable: 1, unhandled_pending: 2, unhandled_media: 0, unhandled_non_positive: 0 },
    },
  };

  let reclassifyMode = "partial_remaining";
  let releasePendingPost = null;
  const reclassifyPayloads = [];

  const ui = app({
    interactiveDom: true,
    watched: [
      { item_id: "1001", title: "纯棉长袖T恤", alias: "长袖T" },
      { item_id: "1002", title: "加绒卫衣", alias: "加绒卫衣" },
    ],
    fetchOverride: async ({ url, endpoint, method, body }) => {
      if (endpoint === "/api/reviews" && method === "GET") {
        const params = new URL(url, "http://localhost").searchParams;
        const itemId = params.get("item_id");
        const filtered = itemId
          ? currentItems.filter((r) => String(r.item_id) === itemId)
          : currentItems;
        return {
          ok: true,
          status: 200,
          json: async () => ({
            shop: "测试店铺",
            items: filtered.map((r) => ({ ...r })),
            next_cursor: null,
            sync: { enabled: true, running: false, last_sync_at: "2026-12-15 11:10", bound: true },
            counts: structuredClone(currentCounts),
          }),
        };
      }
      if (endpoint === "/api/reviews/config" && method === "GET") {
        return { ok: true, status: 200, json: async () => ({ shop: "测试店铺", enabled: true, bound: true }) };
      }
      if (endpoint === "/api/reviews/reclassify" && method === "POST") {
        reclassifyPayloads.push(structuredClone(body));
        if (releasePendingPost) {
          await releasePendingPost;
          releasePendingPost = null;
        }
        if (reclassifyMode === "partial_remaining") {
          currentItems = [
            { feed_id: "p_1", rate_type: "main", item_id: "1001", alert_reason: "non_positive", sentiment: "non_positive", content: "线头有点多", occurred_at: "2026-12-15 11:00", handled: false, review_version: 2 },
            { feed_id: "p_2", rate_type: "main", item_id: "1002", alert_reason: "pending", sentiment: "pending", content: "穿两天看看", occurred_at: "2026-12-15 11:05", handled: false, review_version: 1 },
          ];
          currentCounts = {
            unhandled_actionable: 2,
            unhandled_pending: 2,
            unhandled_media: 0,
            unhandled_non_positive: 1,
            by_item: {
              "1001": { unhandled_actionable: 1, unhandled_pending: 0, unhandled_media: 0, unhandled_non_positive: 1 },
              "1002": { unhandled_actionable: 1, unhandled_pending: 2, unhandled_media: 0, unhandled_non_positive: 0 },
            },
          };
          return {
            ok: true,
            status: 200,
            json: async () => ({
              ok: true, shop: "测试店铺", scanned: 2, classified: 1, positive: 0, non_positive: 1,
              still_pending: 1, notified: 0,
              remaining_pending: 2,
              message: "AI 补识别完成：处理 1 条（非正面 1 条，纯好评 0 条），另有 1 条识别失败留在待识别",
            }),
          };
        }
        if (reclassifyMode === "partial_already_mentioned") {
          return {
            ok: true,
            status: 200,
            json: async () => ({
              ok: true, shop: "测试店铺", scanned: 50, classified: 48, positive: 48, non_positive: 0,
              still_pending: 2, notified: 0,
              remaining_pending: 2,
              message: "AI 补识别完成：处理 48 条（非正面 0 条，纯好评 48 条），另有 2 条识别失败留在待识别",
            }),
          };
        }
        if (reclassifyMode === "item_complete") {
          currentItems = [
            { feed_id: "p_1", rate_type: "main", item_id: "1001", alert_reason: "non_positive", sentiment: "non_positive", content: "线头有点多", occurred_at: "2026-12-15 11:00", handled: false, review_version: 2 },
          ];
          currentCounts = {
            unhandled_actionable: 1,
            unhandled_pending: 0,
            unhandled_media: 0,
            unhandled_non_positive: 1,
            by_item: {
              "1001": { unhandled_actionable: 1, unhandled_pending: 0, unhandled_media: 0, unhandled_non_positive: 1 },
              "1002": { unhandled_actionable: 0, unhandled_pending: 0, unhandled_media: 0, unhandled_non_positive: 0 },
            },
          };
          return {
            ok: true,
            status: 200,
            json: async () => ({
              ok: true, shop: "测试店铺", scanned: 2, classified: 2, positive: 2, non_positive: 0,
              still_pending: 0, notified: 0,
              remaining_pending: 0,
              message: "AI 补识别完成：处理 2 条（非正面 0 条，纯好评 2 条）",
            }),
          };
        }
        if (reclassifyMode === "ai_not_configured") {
          return {
            ok: false,
            status: 409,
            json: async () => ({
              code: "ai_not_configured", error: "尚未配置「评价情感判定」AI 模型，请先到 AI 配置页绑定模型",
            }),
          };
        }
        if (reclassifyMode === "reclassify_busy") {
          return {
            ok: false,
            status: 409,
            json: async () => ({ code: "reclassify_busy", error: "AI 补识别正在进行中，请稍候" }),
          };
        }
        return {
          ok: false,
          status: 500,
          json: async () => ({ code: "internal_error", error: "upstream timeout" }),
        };
      }
      return null;
    },
  });

  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";
  await ui.renderWatchedReviews();

  // 1. Shop-wide reclassify: sends { shop } without item_id, enters loading state, blocks duplicate click, refreshes list & appends remaining_pending hint
  let resolvePost;
  releasePendingPost = new Promise((resolve) => { resolvePost = resolve; });
  const reviewsGetBefore = ui.requests.filter((r) => r.endpoint === "/api/reviews" && r.method === "GET").length;
  const inflight = ui.node("reviewsReclassifyBtn").handlers.click();

  assert.equal(ui.state.reviewsReclassifying, true);
  assert.equal(ui.node("reviewsReclassifyBtn").disabled, true);
  assert.equal(ui.node("viewRoot").querySelector("#reviewsReclassifyBtn").disabled, true);
  assert.match(ui.html(), /id="reviewsReclassifyBtn"[\s\S]*?AI 识别中\.\.\./);

  // Duplicate click while loading is ignored
  await ui.node("reviewsReclassifyBtn").handlers.click();
  assert.equal(reclassifyPayloads.length, 1);
  assert.deepEqual(reclassifyPayloads[0], { shop: "测试店铺" });
  assert.equal(Object.hasOwn(reclassifyPayloads[0], "item_id"), false);

  resolvePost();
  await inflight;

  assert.equal(ui.state.reviewsReclassifying, false);
  assert.ok(ui.requests.filter((r) => r.endpoint === "/api/reviews" && r.method === "GET").length > reviewsGetBefore);
  assert.match(ui.html(), /AI判定 · 非正面/);
  assert.match(ui.html(), /id="reviewsReclassifyBtn"[\s\S]*?✨ AI 补识别 \(2\)/);
  assert.equal(ui.node("reviewsReclassifyBtn").disabled, false);
  assert.ok(ui.toasts.some((t) => (
    t.className.includes("is-success")
    && t.html.includes("另有 1 条识别失败留在待识别，还有 2 条可再次点击补识别")
  )));

  // 2. Switch to single item 1002 and test 409 ai_not_configured -> shows clear Chinese config toast & restores button clickable
  ui.state.reviewsItemId = "1002";
  await ui.renderWatchedReviews();
  assert.match(ui.html(), /id="reviewsReclassifyBtn"[\s\S]*?✨ AI 补识别 \(2\)/);

  reclassifyMode = "ai_not_configured";
  await ui.node("reviewsReclassifyBtn").handlers.click();
  assert.deepEqual(reclassifyPayloads[1], { shop: "测试店铺", item_id: "1002" });
  assert.equal(ui.state.reviewsReclassifying, false);
  assert.equal(ui.node("reviewsReclassifyBtn").disabled, false);
  assert.equal(ui.node("viewRoot").querySelector("#reviewsReclassifyBtn").disabled, false);
  assert.match(ui.html(), /id="reviewsReclassifyBtn"[\s\S]*?✨ AI 补识别 \(2\)/);
  assert.ok(ui.toasts.some((t) => (
    t.className.includes("is-error")
    && t.html.includes("尚未配置「评价情感判定」AI 模型，请先到 AI 配置页绑定模型")
  )));
  assert.ok(!ui.toasts.some((t) => t.html.includes("ai_not_configured")));

  // 3. Test 409 reclassify_busy -> prefers backend Chinese data.error, no raw code leak
  reclassifyMode = "reclassify_busy";
  await ui.node("reviewsReclassifyBtn").handlers.click();
  assert.equal(ui.state.reviewsReclassifying, false);
  assert.equal(ui.node("reviewsReclassifyBtn").disabled, false);
  assert.ok(ui.toasts.some((t) => (
    t.className.includes("is-error")
    && t.html.includes("AI 补识别正在进行中，请稍候")
  )));
  assert.ok(!ui.toasts.some((t) => t.html.includes("reclassify_busy")));

  // 4. Test generic 500 with raw English error -> never leaks English error code/text
  reclassifyMode = "server_error";
  await ui.node("reviewsReclassifyBtn").handlers.click();
  assert.equal(ui.state.reviewsReclassifying, false);
  assert.equal(ui.node("reviewsReclassifyBtn").disabled, false);
  assert.ok(ui.toasts.some((t) => (
    t.className.includes("is-error")
    && t.html.includes("AI 补识别失败，请稍后重试")
  )));
  assert.ok(!ui.toasts.some((t) => t.html.includes("internal_error") || t.html.includes("upstream timeout")));

  // 5. When backend message already mentions remaining_pending, do not duplicate suffix
  reclassifyMode = "partial_already_mentioned";
  await ui.node("reviewsReclassifyBtn").handlers.click();
  assert.ok(ui.toasts.some((t) => (
    t.className.includes("is-success")
    && t.html.includes("另有 2 条识别失败留在待识别")
    && !t.html.includes("还有 2 条可再次点击补识别")
  )));

  // 6. Single-item reclassify 200 completes remaining pending -> sends { shop, item_id }, updates nav/item badge, hides button
  reclassifyMode = "item_complete";
  await ui.node("reviewsReclassifyBtn").handlers.click();
  assert.deepEqual(reclassifyPayloads.at(-1), { shop: "测试店铺", item_id: "1002" });
  assert.equal(ui.state.reviewsReclassifying, false);
  assert.equal(ui.node("reviewsNavBadge").textContent, "1");
  assert.doesNotMatch(ui.html(), /id="reviewsReclassifyBtn"/);
  assert.ok(ui.toasts.some((t) => (
    t.className.includes("is-success")
    && t.html.includes("AI 补识别完成：处理 2 条（非正面 0 条，纯好评 2 条）")
    && !t.html.includes("可再次点击补识别")
  )));
});

test("notify page new channel modal leaves hourly_alert unchecked by default", async () => {
  const baseConfig = {
    config: {
      enabled: true,
      hourly_report: { only_scheduled: false },
      channel_instances: [],
    },
    scenes_meta: [
      { id: "hourly_report", name: "小时简报", short: "整点增量与日累计", description: "每整点抓取成功后推送", tone: "blue" },
      { id: "daily_summary", name: "日报总结", short: "昨日正式日结汇总", description: "每日汇总推送", tone: "green" },
      { id: "hourly_alert", name: "异动告警", short: "流量/转化/费比阈值触发", description: "异动明细", tone: "amber" },
      { id: "sync_failure", name: "采集失败 / 掉登录", short: "抓取异常第一时间提醒", description: "失败提醒", tone: "red" },
      { id: "negative_review", name: "评价待审提醒", short: "带图待审 / 非正面即时提醒", description: "评价提醒", tone: "red" },
    ],
    default_scenes: ["hourly_report", "sync_failure", "daily_summary"],
    last_result: null,
  };
  const ui = app({ interactiveDom: true, notifyConfig: baseConfig });
  await ui.renderNotify();
  ui.node("notifyAddChBtn").handlers.click();
  const modalRoot = ui.node("notifyModalRoot");
  const addBarkBtn = modalRoot.querySelectorAll("button[data-add-type]").find((b) => b.dataset.addType === "bark");
  assert.ok(addBarkBtn);
  addBarkBtn.handlers.click();
  const checks = modalRoot.querySelectorAll('input[name="mChScene"]');
  const checkedIds = checks.filter((el) => el.checked).map((el) => el.value);
  assert.ok(checkedIds.includes("hourly_report"));
  assert.ok(checkedIds.includes("daily_summary"));
  assert.ok(checkedIds.includes("sync_failure"));
  assert.ok(!checkedIds.includes("hourly_alert"));
  assert.ok(!checkedIds.includes("negative_review"));
});

test("watched reviews shows source pill, fallback reason, and limited Taobao coverage without misleading login hints", async () => {
  // 1) Taobao fallback after Qianniu login expiry: source pill + fallback note + limited coverage note.
  const fallbackUi = app({
    interactiveDom: true,
    watched: [{ item_id: "1001", title: "主推商品A", alias: "A款" }],
    reviews: {
      shop: "测试店铺",
      items: [],
      next_cursor: null,
      sync: {
        enabled: true,
        running: false,
        last_sync_at: "2026-12-15 10:00",
        bound: true,
        binding: { shop: "测试店铺", uid_masked: "22…5579" },
        last_source: "taobao",
        fallback_reason: "login",
        taobao_available: true,
        coverage: "partial",
      },
      counts: { unhandled_actionable: 0 },
    },
  });
  fallbackUi.state.shop = "测试店铺";
  fallbackUi.state.tab = "watched_reviews";
  await fallbackUi.renderWatchedReviews();
  const fallbackHtml = fallbackUi.html();
  assert.match(fallbackHtml, /id="reviewsSourceInfo"[\s\S]*?来源 <strong>淘宝官网<\/strong>/);
  assert.match(fallbackHtml, /id="reviewsFallbackNote"[\s\S]*?已回退官网/);
  assert.match(fallbackHtml, /千牛登录失效，已改用淘宝官网采集/);
  assert.match(fallbackHtml, /id="reviewsTaobaoScopeNote"[\s\S]*?有限覆盖/);
  assert.match(fallbackHtml, /仅覆盖本店启用的关注商品公开评价，非全店覆盖/);
  // Should not tell the user to re-login when fallback already succeeded
  assert.doesNotMatch(fallbackHtml, /请重新登录后手动刷新/);
  // Raw fallback code must not leak into the DOM text
  assert.doesNotMatch(fallbackHtml, />login</);

  // 2) Qianniu full-shop success: source pill shows 千牛全店, no limited-coverage note, no fallback note.
  const qianniuUi = app({
    interactiveDom: true,
    watched: [{ item_id: "1001", title: "主推商品A", alias: "A款" }],
    reviews: {
      shop: "测试店铺",
      items: [],
      next_cursor: null,
      sync: {
        enabled: true,
        running: false,
        last_sync_at: "2026-12-15 11:00",
        bound: true,
        binding: { shop: "测试店铺", uid_masked: "22…5579" },
        last_source: "qianniu",
        fallback_reason: null,
        taobao_available: true,
      },
      counts: { unhandled_actionable: 0 },
    },
  });
  qianniuUi.state.shop = "测试店铺";
  qianniuUi.state.tab = "watched_reviews";
  await qianniuUi.renderWatchedReviews();
  const qianniuHtml = qianniuUi.html();
  assert.match(qianniuHtml, /id="reviewsSourceInfo"[\s\S]*?来源 <strong>千牛全店<\/strong>/);
  assert.doesNotMatch(qianniuHtml, /id="reviewsTaobaoScopeNote"/);
  assert.doesNotMatch(qianniuHtml, /id="reviewsFallbackNote"/);
  assert.doesNotMatch(qianniuHtml, /有限覆盖/);

  // 3) Legacy payload without any of the new fields: no source pill, no new notes, old behavior unchanged.
  const legacyUi = app({
    interactiveDom: true,
    watched: [{ item_id: "1001", title: "主推商品A", alias: "A款" }],
    reviews: {
      shop: "测试店铺",
      items: [],
      next_cursor: null,
      sync: { enabled: false, running: false, last_sync_at: null, bound: true },
      counts: { unhandled_actionable: 0 },
    },
  });
  legacyUi.state.shop = "测试店铺";
  legacyUi.state.tab = "watched_reviews";
  await legacyUi.renderWatchedReviews();
  const legacyHtml = legacyUi.html();
  assert.doesNotMatch(legacyHtml, /id="reviewsSourceInfo"/);
  assert.doesNotMatch(legacyHtml, /id="reviewsTaobaoScopeNote"/);
  assert.doesNotMatch(legacyHtml, /id="reviewsFallbackNote"/);
  assert.doesNotMatch(legacyHtml, /来源 <strong>/);
});

test("watched reviews: unbound but taobao_available can refresh and enable auto-monitor without forced binding", async () => {
  let enabled = false;
  const configPayload = () => ({
    shop: "测试店铺",
    enabled,
    enabled_at: enabled ? "2026-12-15 12:00:00" : null,
    baseline_at: enabled ? "2026-12-15 12:00:00" : null,
    bound: false,
    binding: null,
    taobao_available: true,
    last_source: "taobao",
    fallback_reason: null,
  });
  const ui = app({
    interactiveDom: true,
    watched: [{ item_id: "1001", title: "主推商品A", alias: "A款" }],
    fetchOverride: async ({ endpoint, method, body }) => {
      if (endpoint === "/api/reviews/config" && method === "GET") {
        return { ok: true, status: 200, json: async () => configPayload() };
      }
      if (endpoint === "/api/reviews/config" && method === "POST") {
        enabled = Boolean(body.enabled);
        return { ok: true, status: 200, json: async () => configPayload() };
      }
      if (endpoint === "/api/reviews" && method === "GET") {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            shop: "测试店铺",
            items: [],
            next_cursor: null,
            sync: { ...configPayload(), running: false, last_sync_at: null },
            counts: { unhandled_actionable: 0 },
          }),
        };
      }
      if (endpoint === "/api/reviews/fetch" && method === "POST") {
        return { ok: true, status: 202, json: async () => ({ accepted: true, running: true, run_id: "run_tb" }) };
      }
      return null;
    },
  });
  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";
  await ui.renderWatchedReviews();

  // Public reviews do not require a separate binding banner.
  const html = ui.html();
  assert.doesNotMatch(html, /reviewsBindBanner|去采集中心配置千牛/);
  assert.doesNotMatch(html, /先绑定千牛店铺/);
  assert.doesNotMatch(html, /请先完成绑定后再拉取最新评价/);
  // Empty state primary button is refresh, not bind
  assert.match(html, /id="reviewsEmptyActionBtn"[\s\S]*?↻ 立即刷新评价/);
  assert.match(html, /有限覆盖/);
  assert.match(html, /仅覆盖本店启用的关注商品公开评价，非全店覆盖/);

  // Clicking the empty-card primary button calls POST /api/reviews/fetch (not open bind dialog)
  await ui.node("reviewsEmptyActionBtn").handlers.click();
  assert.ok(ui.requests.some((r) => r.endpoint === "/api/reviews/fetch" && r.method === "POST"));
  assert.equal(ui.node("reviewBindDialog").open, false);

  // Auto-monitor toggle is allowed while unbound+taobao_available
  await ui.node("reviewsAutoMonitorChk").handlers.change({ target: { checked: true } });
  const cfgReq = ui.requests.filter((r) => r.endpoint === "/api/reviews/config" && r.method === "POST").at(-1);
  assert.deepEqual(cfgReq.body, { shop: "测试店铺", enabled: true });
  assert.ok(ui.toasts.some((t) => t.className.includes("is-success") && t.html.includes("淘宝官网")));

  assert.equal(ui.state.tab, "watched_reviews");
  assert.ok(!ui.requests.some(r => r.endpoint === "/api/reviews/bind/probe"));
});

test("watched reviews: unbound and no watched items (taobao_available=false) guides the user to watch a product", async () => {
  const ui = app({
    interactiveDom: true,
    watched: [],
    reviews: {
      shop: "测试店铺",
      items: [],
      next_cursor: null,
      sync: { enabled: false, running: false, last_sync_at: null, bound: false, taobao_available: false, last_source: null, fallback_reason: null },
      counts: { unhandled_actionable: 0 },
    },
  });
  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";
  await ui.renderWatchedReviews();
  const html = ui.html();
  assert.match(html, /尚未配置关注商品，请先前往「采集中心」添加需要监控的关注商品/);
  assert.doesNotMatch(html, /id="reviewsSourceInfo"/);
  assert.doesNotMatch(html, /有限覆盖/);
});

test("watched reviews: 409 binding_required with taobao_available:false points to account settings and never claims fetched", async () => {
  const ui = app({
    interactiveDom: true,
    watched: [{ item_id: "1001", title: "主推商品A", alias: "A款" }],
    fetchOverride: async ({ endpoint, method }) => {
      if (endpoint === "/api/reviews/config" && method === "GET") {
        return { ok: true, status: 200, json: async () => ({ shop: "测试店铺", enabled: false, bound: false, taobao_available: false }) };
      }
      if (endpoint === "/api/reviews" && method === "GET") {
        return { ok: true, status: 200, json: async () => ({
          shop: "测试店铺", items: [], next_cursor: null,
          sync: { enabled: false, running: false, bound: false, taobao_available: true },
          counts: { unhandled_actionable: 0 },
        }) };
      }
      if (endpoint === "/api/reviews/fetch" && method === "POST") {
        // 后端明确告知：本次未受理，且已无关注商品可走官网
        return { ok: false, status: 409, json: async () => ({ code: "binding_required", error: "binding_required", shop: "测试店铺", taobao_available: false }) };
      }
      return null;
    },
  });
  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";
  await ui.renderWatchedReviews();
  await ui.triggerReviewsFetch();
  // 409 表示未受理：引导到账号与连接，且不能出现「已开始刷新 / 已采集」类成功提示
  assert.doesNotMatch(ui.html(), /id="reviewBindDialog"/);
  assert.ok(!ui.toasts.some((t) => /已开始刷新|已采集|已刷新|走淘宝官网采集/.test(t.html)));
  assert.ok(ui.toasts.some((t) => t.html.includes("尚未完成千牛账号核验")));
  // 409 的 taobao_available:false 覆盖了旧缓存 true，页面不再声称可走官网
  assert.equal(ui.state.reviewsSync.taobao_available, false);
  assert.doesNotMatch(ui.html(), /id="reviewsTaobaoScopeNote"/);
  assert.doesNotMatch(ui.html(), /reviewsBindBanner|reviewBindDialog/);
  assert.ok(ui.toasts.some(t => t.html.includes("账号与连接")));
});

test("watched reviews: 409 binding_required without taobao_available refetches config and drops stale taobao cache", async () => {
  let configCalls = 0;
  const ui = app({
    interactiveDom: true,
    watched: [{ item_id: "1001", title: "主推商品A", alias: "A款" }],
    fetchOverride: async ({ endpoint, method }) => {
      if (endpoint === "/api/reviews/config" && method === "GET") {
        configCalls += 1;
        // 第一次（页面加载）称有可走官网的关注商品；刷新后的真值是没有（用户刚停用了全部关注商品）
        const taobao = configCalls === 1 ? true : false;
        return { ok: true, status: 200, json: async () => ({ shop: "测试店铺", enabled: false, bound: false, taobao_available: taobao }) };
      }
      if (endpoint === "/api/reviews" && method === "GET") {
        return { ok: true, status: 200, json: async () => ({
          shop: "测试店铺", items: [], next_cursor: null,
          sync: { enabled: false, running: false, bound: false, taobao_available: true },
          counts: { unhandled_actionable: 0 },
        }) };
      }
      if (endpoint === "/api/reviews/fetch" && method === "POST") {
        // 旧版后端 409 不带 taobao_available
        return { ok: false, status: 409, json: async () => ({ code: "binding_required", error: "binding_required", shop: "测试店铺" }) };
      }
      return null;
    },
  });
  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";
  await ui.renderWatchedReviews();
  assert.equal(ui.state.reviewsSync.taobao_available, true);
  await ui.triggerReviewsFetch();
  // 缺字段时不沿用陈旧缓存，而是重新取配置（GET /api/reviews/config）
  assert.equal(configCalls, 2);
  assert.equal(ui.state.reviewsSync.taobao_available, false);
  assert.doesNotMatch(ui.html(), /id="reviewBindDialog"/);
  assert.ok(!ui.toasts.some((t) => /已开始刷新|已采集|已刷新|走淘宝官网采集/.test(t.html)));
  assert.ok(!ui.toasts.some((t) => t.html.includes("binding_required")));
});

test("watched reviews: 409 binding_required without taobao_available and config unreachable clears cached taobao flag", async () => {
  let cfgCalls = 0;
  const ui = app({
    interactiveDom: true,
    watched: [{ item_id: "1001", title: "主推商品A", alias: "A款" }],
    fetchOverride: async ({ endpoint, method }) => {
      if (endpoint === "/api/reviews/config" && method === "GET") {
        cfgCalls += 1;
        if (cfgCalls === 1) {
          return { ok: true, status: 200, json: async () => ({ shop: "测试店铺", enabled: false, bound: false, taobao_available: true }) };
        }
        throw new Error("network down"); // 409 后的配置刷新失败
      }
      if (endpoint === "/api/reviews" && method === "GET") {
        return { ok: true, status: 200, json: async () => ({
          shop: "测试店铺", items: [], next_cursor: null,
          sync: { enabled: false, running: false, bound: false, taobao_available: true },
          counts: { unhandled_actionable: 0 },
        }) };
      }
      if (endpoint === "/api/reviews/fetch" && method === "POST") {
        return { ok: false, status: 409, json: async () => ({ code: "binding_required", error: "binding_required", shop: "测试店铺" }) };
      }
      return null;
    },
  });
  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";
  await ui.renderWatchedReviews();
  assert.equal(ui.state.reviewsSync.taobao_available, true);
  await ui.triggerReviewsFetch();
  // 配置刷新失败时：清掉陈旧缓存（不继续信它），仍按未绑定引导绑定，且绝不提示已采集
  assert.ok(cfgCalls >= 2);
  assert.ok(!Object.hasOwn(ui.state.reviewsSync, "taobao_available"));
  assert.doesNotMatch(ui.html(), /id="reviewBindDialog"/);
  assert.ok(!ui.toasts.some((t) => /已开始刷新|已采集|已刷新|走淘宝官网采集/.test(t.html)));
});

test("reviewSourceLabel and reviewFallbackMessage translate known codes and never leak raw English", async () => {
  const ui = app();
  assert.equal(ui.reviewSourceLabel("qianniu"), "千牛全店");
  assert.equal(ui.reviewSourceLabel("taobao"), "淘宝官网");
  assert.equal(ui.reviewSourceLabel(""), "");
  assert.equal(ui.reviewSourceLabel(null), "");
  assert.equal(ui.reviewSourceLabel("unknown_source"), "");
  for (const code of ["login", "fetch_failed", "risk", "bridge_unavailable", "not_logged_in", "timeout"]) {
    const msg = ui.reviewFallbackMessage(code);
    assert.ok(msg && msg.includes("淘宝官网"), `Expected fallback message for ${code}, got ${msg}`);
    assert.doesNotMatch(msg, new RegExp(`\\b${code}\\b`));
  }
  assert.equal(ui.reviewFallbackMessage(""), "");
  assert.equal(ui.reviewFallbackMessage(null), "");
  assert.equal(ui.reviewFallbackMessage("some_unknown_code"), "");
});

test("watched reviews: unbound direct-to-Taobao (fallback_reason=binding_required) does not show 已回退官网 or duplicate notice", async () => {
  const ui = app({
    interactiveDom: true,
    watched: [{ item_id: "1001", title: "主推商品A", alias: "A款" }],
    reviews: {
      shop: "测试店铺", items: [], next_cursor: null,
      sync: {
        enabled: true, running: false, last_sync_at: "2026-12-15 10:00",
        bound: false, binding: null,
        last_source: "taobao", fallback_reason: "binding_required", taobao_available: true,
        coverage: "partial",
      },
      counts: { unhandled_actionable: 0 },
    },
  });
  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";
  await ui.renderWatchedReviews();
  const html = ui.html();
  // 未绑千牛直接走官网不是「回退」：不出现 已回退官网 / 千牛登录失效 这类误导文案
  assert.doesNotMatch(html, /id="reviewsFallbackNote"/);
  assert.doesNotMatch(html, /已回退官网/);
  assert.doesNotMatch(html, /千牛登录已失效/);
  // 只保留一份「有限覆盖」说明（不用横幅 + 提醒各说一遍）
  const scopeNoteMatches = html.match(/仅覆盖本店启用的关注商品公开评价，非全店覆盖/g) || [];
  assert.equal(scopeNoteMatches.length, 1);
  assert.match(html, /id="reviewsTaobaoScopeNote"/);
  assert.doesNotMatch(html, /reviewsBindBanner/);
  assert.match(html, /来源 <strong>淘宝官网<\/strong>/);
});

test("watched reviews: Taobao-side login/risk failure is worded as 淘宝官网, not 千牛", async () => {
  const taobaoFail = app({
    interactiveDom: true,
    watched: [{ item_id: "1001", title: "主推商品A", alias: "A款" }],
    reviews: {
      shop: "测试店铺", items: [], next_cursor: null,
      sync: {
        enabled: true, running: false, last_sync_at: "2026-12-15 10:00",
        bound: false, binding: null,
        last_source: "taobao", fallback_reason: null, taobao_available: true,
        paused_reason: "login", last_error: "login",
      },
      counts: { unhandled_actionable: 0 },
    },
  });
  taobaoFail.state.shop = "测试店铺";
  taobaoFail.state.tab = "watched_reviews";
  await taobaoFail.renderWatchedReviews();
  const html = taobaoFail.html();
  assert.match(html, /淘宝官网登录已失效/);
  assert.doesNotMatch(html, /千牛登录已失效/);
  assert.doesNotMatch(html, /千牛触发风控/);
  // 暂停提示不应自相矛盾地说「已暂停」又「仍可采集」
  assert.doesNotMatch(html, /已暂停[\s\S]{0,10}关注商品仍可走淘宝官网采集/);

  // 风险：同样是官网的措辞
  const riskUi = app({
    interactiveDom: true,
    watched: [{ item_id: "1001", title: "主推商品A", alias: "A款" }],
    reviews: {
      shop: "测试店铺", items: [], next_cursor: null,
      sync: {
        enabled: true, running: false, last_sync_at: "2026-12-15 10:00",
        bound: false, binding: null,
        last_source: "taobao", fallback_reason: null, taobao_available: true,
        paused_reason: "risk", last_error: "risk",
      },
      counts: { unhandled_actionable: 0 },
    },
  });
  riskUi.state.shop = "测试店铺";
  riskUi.state.tab = "watched_reviews";
  await riskUi.renderWatchedReviews();
  assert.match(riskUi.html(), /淘宝官网触发风控/);
  assert.doesNotMatch(riskUi.html(), /千牛触发风控/);
});

test("watched reviews: paused qianniu login with taobao_available is not contradictory and not a plain 已暂停", async () => {
  const ui = app({
    interactiveDom: true,
    watched: [{ item_id: "1001", title: "主推商品A", alias: "A款" }],
    reviews: {
      shop: "测试店铺", items: [], next_cursor: null,
      sync: {
        enabled: true, running: false, last_sync_at: "2026-12-15 10:00",
        bound: true, binding: { shop: "测试店铺", uid_masked: "22…5579" },
        last_source: "qianniu", fallback_reason: null, taobao_available: true,
        paused_reason: "login",
      },
      counts: { unhandled_actionable: 0 },
    },
  });
  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";
  await ui.renderWatchedReviews();
  const html = ui.html();
  assert.match(html, /千牛登录已失效/);
  assert.match(html, /仍可用淘宝官网采集/);
  assert.doesNotMatch(html, /请重新登录后手动刷新/);
  assert.doesNotMatch(html, /badge red[^>]*>已暂停</);
  // 不能同时又说 已暂停 和 可手动刷新/开启自动监控
  assert.doesNotMatch(html, /已暂停[\s\S]{0,20}可手动刷新或开启自动监控/);
});

test("watched reviews: paused qianniu login without taobao_available keeps 已暂停 wording", async () => {
  const ui = app({
    interactiveDom: true,
    watched: [{ item_id: "1001", title: "主推商品A", alias: "A款" }],
    reviews: {
      shop: "测试店铺", items: [], next_cursor: null,
      sync: {
        enabled: true, running: false, last_sync_at: "2026-12-15 10:00",
        bound: true, binding: { shop: "测试店铺", uid_masked: "22…5579" },
        last_source: "qianniu", fallback_reason: null, taobao_available: false,
        paused_reason: "login",
      },
      counts: { unhandled_actionable: 0 },
    },
  });
  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";
  await ui.renderWatchedReviews();
  const html = ui.html();
  assert.match(html, /已暂停/);
  assert.match(html, /千牛登录已失效，请重新登录后手动刷新/);
  assert.doesNotMatch(html, /仍可用淘宝官网采集/);
});

test("reviewStatusMessage covers previously untranslated failure codes (binding_changed/config_changed/source_conflict/interrupted)", async () => {
  const ui = app();
  for (const code of ["binding_changed", "config_changed", "source_conflict", "interrupted"]) {
    const msg = ui.reviewStatusMessage(code);
    assert.ok(msg && !/评价同步异常，请稍后重试/.test(msg), `Expected specific Chinese message for ${code}, got ${msg}`);
    assert.doesNotMatch(msg, new RegExp(`\\b${code}\\b`));
  }
  // 未绑千牛时（只能走官网）login/risk 用官网措辞
  assert.match(ui.reviewStatusMessage("login", undefined, "taobao"), /淘宝官网登录已失效/);
  assert.match(ui.reviewStatusMessage("risk", undefined, "taobao"), /淘宝官网触发风控/);
  // 未指定来源时保持原来的千牛措辞
  assert.match(ui.reviewStatusMessage("login"), /千牛登录已失效/);
  // reviewFailureSource 判定
  assert.equal(ui.reviewFailureSource({ last_source: "taobao" }), "taobao");
  assert.equal(ui.reviewFailureSource({ last_source: "qianniu", taobao_available: true }), "");
  assert.equal(ui.reviewFailureSource({ bound: false, taobao_available: true }), "taobao");
  assert.equal(ui.reviewFailureSource({ bound: true, taobao_available: false }), "");
  assert.equal(ui.reviewFailureSource(null), "");
});

test("review page narrow-screen rules collapse the sidebar only for the reviews view and keep nav reachable", () => {
  const css = fs.readFileSync(path.join(__dirname, "../web/styles.css"), "utf8");
  // 390px 侧栏折叠规则必须限定在评价页（:has(.reviews-status-bar)），不能影响其它页面
  assert.match(css, /@media \(max-width: 640px\) \{[\s\S]*?\.app-shell:has\(\.reviews-status-bar\) \{ flex-direction: column; \}/);
  assert.match(css, /\.app-shell:has\(\.reviews-status-bar\) \.sidebar \{[\s\S]*?width: auto;[\s\S]*?height: auto;/);
  assert.match(css, /\.app-shell:has\(\.reviews-status-bar\) \.nav \{ flex-direction: row;[^}]*overflow-x: auto;/);
  // 只对评价页生效，不能误伤全站 sidebar 规则（原 .sidebar 仍固定 224px 给其它页面）
  assert.match(css, /^\.sidebar \{\n  width: 224px; flex: 0 0 224px;/m);
  // 绑定弹窗徽标不折行 + 760 窄屏隐藏分隔竖线
  assert.match(css, /\.review-bind-status-box \.badge \{\s*flex-shrink: 0;\s*white-space: nowrap;\s*\}/);
  assert.match(css, /@media \(max-width: 760px\) \{\s*\.app-shell:has\(\.reviews-status-bar\) \.reviews-status-divider \{ display: none; \}/);
});

test("reviewFailureSource prefers last_error_source over last successful last_source", async () => {
  const ui = app();
  // 上次成功来自官网，但这次错误来源是千牛 → 不能说成千牛登录失效。
  assert.equal(ui.reviewFailureSource({ last_source: "taobao", last_error_source: "qianniu" }), "qianniu");
  // 上次成功来自千牛，这次错误来源是官网 → 按官网措辞。
  assert.equal(ui.reviewFailureSource({ last_source: "qianniu", last_error_source: "taobao" }), "taobao");
  // 后端明确给 null：本次没有错误来源，不回退到启发式（不再拿 last_source 当本次失败来源）。
  const withNull = { last_source: "taobao", last_error_source: null, taobao_available: true };
  assert.equal(ui.reviewFailureSource(withNull), "");
  // 未绑且可走官网，但 last_error_source 为空 → 不从 taobao_available 推断。
  assert.equal(ui.reviewFailureSource({ bound: false, taobao_available: true, last_error_source: null }), "");
  // 旧版后端（完全没有该字段）才退回启发式。
  assert.equal(ui.reviewFailureSource({ last_source: "taobao" }), "taobao");

  // 千牛错误但上次成功来自官网：错误提示按千牛措辞，不串成官网。
  const qianniuErrUi = app({
    interactiveDom: true,
    watched: [{ item_id: "1001", title: "主推商品A", alias: "A款" }],
    reviews: {
      shop: "测试店铺", items: [], next_cursor: null,
      sync: {
        enabled: true, running: false, last_sync_at: "2026-12-15 10:00",
        bound: true, binding: { shop: "测试店铺", uid_masked: "22…5579" },
        last_source: "taobao", last_error_source: "qianniu",
        fallback_reason: null, taobao_available: true,
        last_error: "login", paused_reason: "login",
      },
      counts: { unhandled_actionable: 0 },
    },
  });
  qianniuErrUi.state.shop = "测试店铺";
  qianniuErrUi.state.tab = "watched_reviews";
  await qianniuErrUi.renderWatchedReviews();
  const qianniuHtml = qianniuErrUi.html();
  assert.match(qianniuHtml, /千牛登录已失效/);
  assert.doesNotMatch(qianniuHtml, /淘宝官网登录已失效/);
  // 有当前错误时，不能拿上次成功的 fallback 记录/「已回退官网」当这次结果提示。
  assert.doesNotMatch(qianniuHtml, /id="reviewsFallbackNote"/);
});

test("watched reviews: active error hides the stale 已回退官网 note from the last successful fallback", async () => {
  const ui = app({
    interactiveDom: true,
    watched: [{ item_id: "1001", title: "主推商品A", alias: "A款" }],
    reviews: {
      shop: "测试店铺", items: [], next_cursor: null,
      sync: {
        enabled: true, running: false, last_sync_at: "2026-12-15 10:00",
        bound: true, binding: { shop: "测试店铺", uid_masked: "22…5579" },
        last_source: "taobao", last_error_source: "taobao",
        fallback_reason: "login", taobao_available: true,
        paused_reason: "login", last_error: "login",
      },
      counts: { unhandled_actionable: 0 },
    },
  });
  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";
  await ui.renderWatchedReviews();
  const html = ui.html();
  assert.doesNotMatch(html, /id="reviewsFallbackNote"/);
  assert.doesNotMatch(html, /已回退官网/);
  // 错误来源是淘宝官网 → 用官网措辞。
  assert.match(html, /淘宝官网登录已失效/);
  // 无当前错误、最近成功确实是回退时，才显示「已回退官网」。
  const okUi = app({
    interactiveDom: true,
    watched: [{ item_id: "1001", title: "主推商品A", alias: "A款" }],
    reviews: {
      shop: "测试店铺", items: [], next_cursor: null,
      sync: {
        enabled: true, running: false, last_sync_at: "2026-12-15 10:00",
        bound: true, binding: { shop: "测试店铺", uid_masked: "22…5579" },
        last_source: "taobao", last_error_source: null,
        fallback_reason: "login", taobao_available: true,
        paused_reason: null, last_error: null,
      },
      counts: { unhandled_actionable: 0 },
    },
  });
  okUi.state.shop = "测试店铺";
  okUi.state.tab = "watched_reviews";
  await okUi.renderWatchedReviews();
  assert.match(okUi.html(), /id="reviewsFallbackNote"/);
  assert.match(okUi.html(), /千牛登录失效，已改用淘宝官网采集/);
});

test("watched reviews: unbound shop has no binding controls or false collection claim", async () => {
  const ui = app({
    interactiveDom: true,
    watched: [{ item_id: "1001", title: "主推商品A", alias: "A款" }],
    reviews: {
      shop: "测试店铺", items: [], next_cursor: null,
      sync: {
        enabled: false, running: false, last_sync_at: null,
        bound: false, binding: null,
        last_source: null, fallback_reason: null, taobao_available: true,
        coverage: null,
      },
      counts: { unhandled_actionable: 0 },
    },
  });
  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";
  await ui.renderWatchedReviews();
  const html = ui.html();
  assert.doesNotMatch(html, /reviews-bind-banner|reviewsBindingInfo|去采集中心配置千牛/);
  assert.match(html, /立即刷新评价/);
  assert.doesNotMatch(html, /已按本店启用的关注商品/);
  assert.doesNotMatch(html, /已采集/);
});

test("formatReviewTime shows date-only for midnight-zero-microsecond timestamps (Taobao date-only) and keeps real times", async () => {
  const ui = app();
  // 官网只有年月日，后端归一为 00:00:00.000000+08:00 → 只显示日期
  assert.equal(ui.formatReviewTime("2026-12-15T00:00:00.000000+08:00", { dateOnlyIfMidnight: true }), "2026-12-15");
  assert.equal(ui.formatReviewTime("2026-12-15 00:00:00", { dateOnlyIfMidnight: true }), "2026-12-15");
  // 非零微秒 / 非午夜的保持原样（带钟点，与不带选项的结果一致）
  assert.equal(
    ui.formatReviewTime("2026-12-15T00:00:00.123456+08:00", { dateOnlyIfMidnight: true }),
    ui.formatReviewTime("2026-12-15T00:00:00.123456+08:00"),
  );
  assert.equal(
    ui.formatReviewTime("2026-12-15T09:10:00.000000+08:00", { dateOnlyIfMidnight: true }),
    ui.formatReviewTime("2026-12-15T09:10:00.000000+08:00"),
  );
  assert.notEqual(ui.formatReviewTime("2026-12-15T09:10:00.000000+08:00", { dateOnlyIfMidnight: true }), "2026-12-15");
  assert.equal(ui.formatReviewTime("2026-12-15 09:10:00", { dateOnlyIfMidnight: true }), "2026-12-15 09:10");
  // 不加 dateOnlyIfMidnight 时保持原行为（状态栏时间仍带钟点）
  assert.match(ui.formatReviewTime("2026-12-15T00:00:00.000000+08:00"), /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$/);
});

test("watched reviews merges last_error_source from /api/reviews/config when sync omits it", async () => {
  const ui = app({
    interactiveDom: true,
    watched: [{ item_id: "1001", title: "主推商品A", alias: "A款" }],
    reviewsConfig: {
      shop: "测试店铺", enabled: true, baseline_at: null,
      bound: true, binding: { shop: "测试店铺", uid_masked: "22…5579" },
      last_source: "taobao", last_error_source: "qianniu",
      taobao_available: true, paused_reason: "login", last_error: "login",
    },
    reviews: {
      shop: "测试店铺", items: [], next_cursor: null,
      // sync 里没有 last_error_source 字段；配置顶层带着 → 要合并进来。
      sync: {
        enabled: true, running: false, last_sync_at: "2026-12-15 09:00",
        bound: true, last_source: "taobao", taobao_available: true,
        paused_reason: "login",
      },
      counts: { unhandled_actionable: 0 },
    },
  });
  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";
  await ui.renderWatchedReviews();
  const html = ui.html();
  assert.match(html, /千牛登录已失效/);
  assert.doesNotMatch(html, /淘宝官网登录已失效/);
});

test("review triage filters expose negative and media_review, send hide_default 1/0, and keep filters in requests", async () => {
  const reqUrls = [];
  const ui = app({
    interactiveDom: true,
    watched: [{ item_id: "1001", title: "主推商品A", alias: "A款" }],
    fetchOverride: async ({ url, endpoint }) => {
      if (endpoint !== "/api/reviews") return null;
      reqUrls.push(url);
      return {
        ok: true, status: 200, json: async () => ({
          shop: "测试店铺",
          items: [
            { feed_id: "n1", rate_type: "main", item_id: "1001", alert_reason: "non_positive", sentiment: "non_positive", content: "有线头不开心", occurred_at: "2026-12-15 10:00", handled: false },
            { feed_id: "m1", rate_type: "main", item_id: "1001", alert_reason: "media", sentiment: "positive", content: "好看", media: [{ type: "image", url: "https://img.example.com/a.jpg" }], occurred_at: "2026-12-15 09:00", handled: false },
          ],
          next_cursor: null,
          sync: { running: false, enabled: true, last_sync_at: "2026-12-15 11:00", bound: true },
          counts: { unhandled_actionable: 5, unhandled_pending: 2, unhandled_media: 2, unhandled_media_review: 2, unhandled_non_positive: 3, unhandled_default: 4 },
        }),
      };
    },
  });
  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";
  await ui.renderWatchedReviews();

  const first = reqUrls[0];
  assert.match(first, /filter=actionable/);
  assert.match(first, /hide_default=1/);           // 默认隐藏默认评价，显式发 1
  assert.equal(ui.state.reviewsHideDefault, true);

  const html = ui.html();
  assert.match(html, /data-review-filter="negative"[\s\S]*?非正面[\s\S]*?3/);
  assert.match(html, /data-review-filter="media_review"[\s\S]*?待复核[\s\S]*?2/);
  assert.match(html, /id="reviewsHideDefaultChk"[^>]*checked/);
  assert.match(html, /reviews-default-hidden-note">已隐藏 4/);
  assert.match(html, /class="reviews-status-item reviews-status-nonpos is-hot" id="reviewsNonPositiveStat"[\s\S]*?非正面 <span class="badge red">3<\/span>/);
  assert.match(html, /id="reviewsMediaReviewStat"[\s\S]*?待复核 <span class="badge amber">2<\/span>/);

  // Hidden-default toggle off → hide_default=0 refetch from page 1
  const toggle = ui.node("reviewsHideDefaultChk");
  toggle.checked = false;
  toggle.handlers.change({ target: toggle });
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.equal(ui.state.reviewsHideDefault, false);
  assert.match(reqUrls.at(-1), /hide_default=0/);
  assert.doesNotMatch(ui.html(), /reviews-default-hidden-note/);

  // Negative filter pill: click switches filter and requests that filter
  const negBtn = ui.node("viewRoot").querySelectorAll("[data-review-filter]").find((b) => b.dataset.reviewFilter === "negative");
  assert.ok(negBtn);
  assert.match(negBtn.attrs.class || negBtn.className || "", /is-negative-pill/);
  negBtn.handlers.click();
  await new Promise((r) => setImmediate(r));
  assert.equal(ui.state.reviewsFilter, "negative");
  assert.match(reqUrls.at(-1), /filter=negative/);
  assert.match(reqUrls.at(-1), /hide_default=0/);

  // 待复核 (media_review) filter still supported
  const mrBtn = ui.node("viewRoot").querySelectorAll("[data-review-filter]").find((b) => b.dataset.reviewFilter === "media_review");
  mrBtn.handlers.click();
  await new Promise((r) => setImmediate(r));
  assert.equal(ui.state.reviewsFilter, "media_review");
  assert.match(reqUrls.at(-1), /filter=media_review/);
});

test("review pills use the selected product and an old page cannot overwrite a refreshed result", async () => {
  let finishOld;
  const ui = app({
    interactiveDom: true,
    watched: [{item_id: "1001", title: "商品 A"}],
    fetchOverride: async ({url, endpoint}) => {
      if (endpoint !== "/api/reviews") return null;
      const old = url.includes("cursor=old");
      if (old) await new Promise(resolve => { finishOld = resolve; });
      return {ok: true, status: 200, json: async () => ({
        shop: "测试店铺", sync: {bound: true, running: false},
        items: [{item_id: "1001", rate_type: "main", feed_id: old ? "stale" : "current",
          content: "掉色", sentiment: "non_positive", handled: false}],
        counts: {unhandled_actionable: 9, unhandled_non_positive: 7,
          by_item: {"1001": {unhandled_actionable: 2, unhandled_non_positive: 1}}},
        next_cursor: url.includes("filter=negative") ? null : "old"
      })};
    },
  });
  Object.assign(ui.state, {tab: "watched_reviews", shop: "测试店铺", reviewsItemId: "1001"});
  await ui.renderWatchedReviews();
  assert.match(ui.html(), /data-review-filter="negative">\s*非正面 <span[^>]*>1<\/span>/);
  const pending = ui.loadMoreReviews();
  ui.state.reviewsFilter = "negative";
  await ui.renderWatchedReviews();
  finishOld();
  await pending;
  assert.equal(ui.state.reviewsNextCursor, null);
  assert.equal(ui.state.reviewsItems.length, 1);
  assert.doesNotMatch(ui.html(), /data-review-card="stale"/);
});

test("media reviews are never plain praise: media text positive is 待复核, media text non-positive is highlighted non-positive", async () => {
  const ui = app({
    interactiveDom: true,
    watched: [{ item_id: "1001", title: "纯棉T恤", alias: "T恤" }],
    reviews: {
      shop: "测试店铺",
      items: [
        { feed_id: "mn", rate_type: "main", item_id: "1001", alert_reason: "media_and_non_positive", sentiment: "non_positive", content: "有图差评", media: [{ type: "image", url: "https://img.example.com/n.jpg" }], occurred_at: "2026-12-15 12:00", handled: false },
        { feed_id: "mp", rate_type: "main", item_id: "1001", alert_reason: "media", sentiment: "positive", content: "小孩说好看", media: [{ type: "video", url: "https://img.example.com/v.mp4" }], occurred_at: "2026-12-15 11:00", handled: false },
        { feed_id: "me", rate_type: "main", item_id: "1001", alert_reason: "media", sentiment: "empty", content: "", media: [{ type: "image", url: "https://img.example.com/e.jpg" }], occurred_at: "2026-12-15 10:00", handled: false },
        { feed_id: "tp", rate_type: "main", item_id: "1001", alert_reason: "none", sentiment: "positive", content: "很满意", occurred_at: "2026-12-15 09:00", handled: false },
      ],
      next_cursor: null,
      sync: { running: false, enabled: true, last_sync_at: "2026-12-15 13:00", bound: true },
      counts: { unhandled_actionable: 2, unhandled_non_positive: 1, unhandled_media_review: 2, unhandled_pending: 0 },
    },
  });
  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";
  await ui.renderWatchedReviews();
  const html = ui.html();

  // 带媒体但文字非正面：属于非正面（分区里红色强调），不混为「待复核」
  assert.match(html, /data-review-card="mn"/);
  const nonPosZone = html.slice(html.indexOf("reviews-zone-non-positive"), html.indexOf('data-review-card="mp"'));
  assert.match(nonPosZone, /data-review-card="mn"/);
  assert.match(nonPosZone, /review-badge-media-nonpos">带图\/视频 · 非正面 ⚠<\/span>/);
  assert.doesNotMatch(nonPosZone, /data-review-card="mp"/);
  const cardOf = (feed) => {
    const start = html.indexOf(`data-review-card="${feed}"`);
    assert.ok(start >= 0, `missing card ${feed}`);
    const end = html.indexOf("</article>", start);
    return html.slice(start, end);
  };
  // 带图 + 正面文字 → 待复核徽标，绝不写「纯好评」
  const mpCard = cardOf("mp");
  assert.match(mpCard, /review-badge-media">带图\/视频 · 待复核<\/span>/);
  assert.match(mpCard, /review-badge-media-text-pos">文字正面 · 仍需看图<\/span>/);
  assert.doesNotMatch(mpCard, /AI判定 · 纯好评/);
  // 带图 + 无有效文字 → 仍需看图
  const meCard = cardOf("me");
  assert.match(meCard, /review-badge-media">带图\/视频 · 待复核<\/span>/);
  assert.match(meCard, /review-badge-empty">无有效文字 · 需看图<\/span>/);
  // 纯文字正面仍显示「AI判定 · 纯好评」
  assert.match(cardOf("tp"), /badge green">AI判定 · 纯好评<\/span>/);
});

test("default actionable first screen puts non-positive cards in a separate top zone above the rest", async () => {
  const ui = app({
    interactiveDom: true,
    watched: [{ item_id: "1001", title: "纯棉T恤", alias: "T恤" }],
    reviews: {
      shop: "测试店铺",
      items: [
        // 服务端全局非正面优先：前两条非正面，然后待复核/待识别
        { feed_id: "np_1", rate_type: "main", item_id: "1001", alert_reason: "non_positive", sentiment: "non_positive", content: "第一条非正面", occurred_at: "2026-12-13 10:00", handled: false },
        { feed_id: "np_2", rate_type: "main", item_id: "1001", alert_reason: "media_and_non_positive", sentiment: "non_positive", content: "第二条带图非正面", media: [{ type: "image", url: "https://img.example.com/n.jpg" }], occurred_at: "2026-12-14 10:00", handled: false },
        { feed_id: "mr_1", rate_type: "main", item_id: "1001", alert_reason: "media", sentiment: "positive", content: "带图好评", media: [{ type: "image", url: "https://img.example.com/m.jpg" }], occurred_at: "2026-12-15 10:00", handled: false },
        { feed_id: "pd_1", rate_type: "main", item_id: "1001", alert_reason: "pending", sentiment: "pending", content: "还没识别", occurred_at: "2026-12-15 11:00", handled: false },
      ],
      next_cursor: null,
      sync: { running: false, enabled: true, last_sync_at: "2026-12-15 12:00", bound: true },
      counts: { unhandled_actionable: 4, unhandled_pending: 1, unhandled_media_review: 1, unhandled_non_positive: 2 },
    },
  });
  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";
  await ui.renderWatchedReviews();
  const html = ui.html();

  const zoneIdx = html.indexOf("reviews-zone-non-positive");
  const restIdx = html.indexOf('data-review-card="mr_1"');
  const np1 = html.indexOf('data-review-card="np_1"');
  const np2 = html.indexOf('data-review-card="np_2"');
  assert.ok(zoneIdx >= 0 && np1 > zoneIdx && np2 > zoneIdx, "non-positive cards live inside the non-positive zone");
  assert.ok(np1 < restIdx && np2 < restIdx, "non-positive zone renders before the rest of the cards");
  assert.match(html, /reviews-zone-head is-non-positive-zone" data-review-zone="non_positive"[\s\S]*?非正面优先[\s\S]*?reviews-zone-count">2</);
  // The remaining zone comes after and is labelled separately
  assert.ok(html.indexOf("reviews-zone-rest") > np2);
  // The zone sits above the filter bar? No — filter bar above feed; check feed contains zones.
  assert.match(html, /class="reviews-feed" id="reviewsFeed">\s*<section class="reviews-zone reviews-zone-non-positive"/);
});

test("resolveReviewCounts exposes unhandled_media_review and unhandled_default from new counts", () => {
  const ui = app();
  const resolved = ui.resolveReviewCounts({
    unhandled_actionable: 6, unhandled_pending: 2, unhandled_media: 1,
    unhandled_media_review: 3, unhandled_non_positive: 4, unhandled_default: 9,
    by_item: { "1001": 6 },
  }, [], "all", "actionable", "unhandled");
  assert.equal(resolved.unhandledActionable, 6);
  assert.equal(resolved.unhandledPending, 2);
  assert.equal(resolved.unhandledMediaReview, 3);
  assert.equal(resolved.unhandledNonPositive, 4);
  assert.equal(resolved.unhandledDefault, 9);
});

test("review exclusions modal: per-shop load, empty state, validation, dedupe, add/remove, refresh, and failure feedback", async () => {
  let exclusions = [];
  let failNextAdd = false;
  const longId = "12345678901234567890123456789012";
  const ui = app({
    interactiveDom: true,
    watched: [{ item_id: "1001", title: "商品A", alias: "A款" }],
    fetchOverride: async ({ url, endpoint, method, body }) => {
      if (endpoint === "/api/reviews/exclusions") {
        if (method === "GET") {
          return { ok: true, status: 200, json: async () => ({ shop: "测试店铺", order_ids: exclusions.slice() }) };
        }
        if (method === "POST") {
          if (failNextAdd && body.action === "add") {
            failNextAdd = false;
            return { ok: false, status: 400, json: async () => ({ error: "订单号格式无效" }) };
          }
          const before = exclusions.slice();
          if (body.action === "add") {
            exclusions = [...new Set([...exclusions, ...body.order_ids])];
          } else {
            exclusions = exclusions.filter((id) => !body.order_ids.includes(id));
          }
          const changed = body.action === "add"
            ? exclusions.filter((id) => !before.includes(id)).length
            : before.filter((id) => !exclusions.includes(id)).length;
          return { ok: true, status: 200, json: async () => ({ shop: body.shop, order_ids: exclusions.slice(), changed }) };
        }
      }
      if (endpoint === "/api/reviews" && method === "GET") {
        const params = new URL(url, "http://localhost").searchParams;
        const hasExclusions = exclusions.length > 0;
        return {
          ok: true,
          status: 200,
          json: async () => ({
            shop: params.get("shop") || "测试店铺",
            items: hasExclusions ? [] : [{
              feed_id: "m_1",
              rate_type: "main",
              item_id: "1001",
              emotion: "negative",
              sentiment: "non_positive",
              alert_reason: "non_positive",
              content: "正常差评",
              occurred_at: "2026-12-15 10:00",
              handled: false,
              copy_order_no: "33000111222333",
              order_status: "normal",
            }],
            next_cursor: null,
            sync: { running: false, last_sync_at: "2026-12-15 12:00", bound: true },
            counts: {
              unhandled_actionable: hasExclusions ? 0 : 1,
              unhandled_pending: 0,
              unhandled_non_positive: hasExclusions ? 0 : 1,
              unhandled_media: 0,
              by_item: { "1001": hasExclusions ? 0 : 1 },
            },
          }),
        };
      }
      if (endpoint === "/api/reviews/config") {
        return { ok: true, status: 200, json: async () => ({ shop: "测试店铺", enabled: true, bound: true }) };
      }
      return null;
    },
  });
  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";
  await ui.renderWatchedReviews();
  assert.equal(ui.node("reviewsNavBadge").textContent, "1");
  assert.match(ui.html(), /id="reviewsExclusionsBtn"[\s\S]*?订单排除名单/);
  assert.match(ui.html(), /id="reviewsExclusionsBtn"[^>]*>\s*订单排除名单\s*<\/button>/);
  assert.doesNotMatch(ui.html(), /订单排除名单\s*\(\d+\)/);
  assert.equal(ui.requests.filter((r) => r.endpoint === "/api/reviews/exclusions").length, 0);
  assert.match(ui.html(), /data-review-filter="excluded"[\s\S]*?已排除/);
  assert.match(ui.html(), /data-review-filter="awaiting_order"[\s\S]*?待补单号/);

  // Open modal -> GET by current shop, empty state and missing-order policy are visible.
  await ui.node("reviewsExclusionsBtn").handlers.click();
  const openReq = ui.requests.find((r) => r.endpoint === "/api/reviews/exclusions" && r.method === "GET");
  assert.match(openReq.url, /shop=/);
  assert.match(decodeURIComponent(openReq.url), /shop=测试店铺/);
  assert.equal(ui.node("reviewExclusionsDialog").open, true);
  let bodyHtml = ui.node("reviewExclusionsBody").innerHTML;
  assert.match(bodyHtml, /当前店铺还没有排除任何订单号/);
  assert.match(bodyHtml, /批量添加订单号/);
  const policyMatch = bodyHtml.match(/id="reviewExclusionsPolicy"[^>]*>([\s\S]*?)<\/div>/);
  assert.ok(policyMatch);
  const policyText = policyMatch[1].replace(/<[^>]+>/g, "").replace(/\s+/g, "");
  assert.ok(policyText.length > 0 && policyText.length <= 82, `exclusion policy should stay concise (got ${policyText.length})`);
  assert.match(policyText, /主单号/);
  assert.match(policyText, /子单号/);
  assert.match(policyText, /待补单号/);
  assert.match(policyText, /AI/);
  assert.match(policyText, /不补发/);
  assert.doesNotMatch(policyText, /缺号策略|沿用旧逻辑|资格/);
  const inputHintMatch = bodyHtml.match(/class="review-exclusions-hint"[^>]*>([\s\S]*?)<\/div>/);
  assert.ok(inputHintMatch);
  const inputHintText = inputHintMatch[1].replace(/<[^>]+>/g, "");
  assert.match(inputHintText, /1–32/);
  assert.match(inputHintText, /去重/);
  assert.match(inputHintText, /500/);
  assert.match(ui.html(), /id="reviewExclusionsCloseTop"[^>]*aria-label="关闭"[^>]*>×<\/button>/);
  assert.match(ui.html(), /id="reviewExclusionsCloseBtn">关闭<\/button>/);

  // Invalid batch is rejected as a whole (no POST), with line-specific feedback and draft preserved.
  const postCount = () => ui.requests.filter((r) => r.endpoint === "/api/reviews/exclusions" && r.method === "POST").length;
  ui.node("reviewExclusionsInput").value = "12345\nabc\n  ";
  await ui.node("reviewExclusionsAddBtn").handlers.click();
  assert.equal(postCount(), 0);
  bodyHtml = ui.node("reviewExclusionsBody").innerHTML;
  assert.match(bodyHtml, /订单号格式无效/);
  assert.match(bodyHtml, /第 2 行/);
  assert.match(bodyHtml, /本次未添加任何订单号/);
  assert.match(bodyHtml, /12345/);

  // Valid paste: trims whitespace, preserves leading zeros, dedupes within batch, accepts 32 digits.
  ui.node("reviewExclusionsInput").value = `  000123  \n\n33000111222333\n000123\n${longId}`;
  await ui.node("reviewExclusionsAddBtn").handlers.click();
  const addReq = ui.requests.filter((r) => r.endpoint === "/api/reviews/exclusions" && r.method === "POST").at(-1);
  assert.deepEqual(addReq.body, {
    shop: "测试店铺",
    action: "add",
    order_ids: ["000123", "33000111222333", longId],
  });
  bodyHtml = ui.node("reviewExclusionsBody").innerHTML;
  assert.match(bodyHtml, /已添加 3 个订单号/);
  assert.match(bodyHtml, /已自动去重 1 个重复单号/);
  assert.match(bodyHtml, /000123/);
  assert.ok(bodyHtml.includes(longId), "long order id must be rendered in full");
  assert.match(bodyHtml, /class="review-exclusions-list-head"[\s\S]*?<span class="badge">3<\/span>/);
  assert.match(ui.html(), /id="reviewsExclusionsBtn"[^>]*>\s*订单排除名单\s*<\/button>/);
  assert.doesNotMatch(ui.html(), /订单排除名单\s*\(\d+\)/);
  // Change refreshes review list and counts.
  assert.match(ui.html(), /暂无待处理评价/);
  assert.equal(ui.node("reviewsNavBadge").classList.contains("hidden"), true);
  const reviewsGetAfterAdd = ui.requests.filter((r) => r.endpoint === "/api/reviews" && r.method === "GET").at(-1);
  assert.match(reviewsGetAfterAdd.url, /filter=actionable/);
  assert.match(reviewsGetAfterAdd.url, /handled=unhandled/);

  // Remove one order id -> POST action remove, list updates, and review list refreshes again.
  const removeBtn = ui.node("reviewExclusionsBody")
    .querySelectorAll("[data-review-exclusion-remove]")
    .find((b) => b.dataset.reviewExclusionRemove === "000123");
  assert.ok(removeBtn);
  await removeBtn.handlers.click();
  const removeReq = ui.requests.filter((r) => r.endpoint === "/api/reviews/exclusions" && r.method === "POST").at(-1);
  assert.deepEqual(removeReq.body, { shop: "测试店铺", action: "remove", order_ids: ["000123"] });
  bodyHtml = ui.node("reviewExclusionsBody").innerHTML;
  assert.match(bodyHtml, /已移除 1 个订单号/);
  assert.doesNotMatch(bodyHtml, /data-review-exclusion-remove="000123"/);
  assert.match(bodyHtml, /data-review-exclusion-remove="33000111222333"/);
  assert.ok(bodyHtml.includes(longId));
  assert.match(bodyHtml, /class="review-exclusions-list-head"[\s\S]*?<span class="badge">2<\/span>/);

  // Failed add keeps the list, preserves the draft, and shows inline + toast feedback.
  failNextAdd = true;
  ui.node("reviewExclusionsInput").value = "999";
  await ui.node("reviewExclusionsAddBtn").handlers.click();
  bodyHtml = ui.node("reviewExclusionsBody").innerHTML;
  assert.match(bodyHtml, /添加失败：订单号格式无效/);
  assert.match(bodyHtml, /999/);
  assert.ok(ui.toasts.some((t) => t.className.includes("is-error") && t.html.includes("添加失败")));
  assert.deepEqual(exclusions, ["33000111222333", longId]);
});

test("review order statuses: badges, hints, excluded/awaiting filters default handled=all, and inactive rows are excluded from counts and batch/AI actions", async () => {
  let items = [
    {
      feed_id: "m_ex",
      rate_type: "main",
      item_id: "1001",
      emotion: "negative",
      sentiment: "non_positive",
      alert_reason: "non_positive",
      content: "已排除差评",
      occurred_at: "2026-12-15 10:00",
      handled: false,
      order_status: "excluded",
      main_order_id: "111",
    },
    {
      feed_id: "m_aw",
      rate_type: "main",
      item_id: "1001",
      emotion: "pending",
      sentiment: "pending",
      alert_reason: "pending",
      content: "待补单号评价",
      occurred_at: "2026-12-15 10:05",
      handled: false,
      order_status: "awaiting_order",
    },
    {
      feed_id: "m_n",
      rate_type: "main",
      item_id: "1001",
      emotion: "negative",
      sentiment: "non_positive",
      alert_reason: "non_positive",
      content: "正常差评",
      occurred_at: "2026-12-15 10:10",
      handled: false,
      order_status: "normal",
      copy_order_no: "33000111222333",
    },
  ];
  const ui = app({
    interactiveDom: true,
    watched: [{ item_id: "1001", title: "商品A", alias: "A款" }],
    fetchOverride: async ({ url, endpoint, method }) => {
      if (endpoint === "/api/reviews" && method === "GET") {
        const params = new URL(url, "http://localhost").searchParams;
        const filter = params.get("filter");
        const filtered = items.filter((row) => {
          if (filter === "excluded") return row.order_status === "excluded";
          if (filter === "awaiting_order") return row.order_status === "awaiting_order";
          if (filter === "actionable") return row.order_status === "normal";
          return true;
        });
        const normalCount = items.filter((row) => row.order_status === "normal" && !row.handled).length;
        return {
          ok: true,
          status: 200,
          json: async () => ({
            shop: "测试店铺",
            items: filtered.map((row) => ({ ...row })),
            next_cursor: null,
            sync: { running: false, last_sync_at: "2026-12-15 12:00", bound: true },
            counts: {
              unhandled_actionable: normalCount,
              unhandled_pending: 0,
              unhandled_non_positive: normalCount,
              unhandled_media: 0,
              by_item: { "1001": normalCount },
            },
          }),
        };
      }
      if (endpoint === "/api/reviews/config") {
        return { ok: true, status: 200, json: async () => ({ shop: "测试店铺", enabled: true, bound: true }) };
      }
      return null;
    },
  });
  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";
  ui.state.reviewsFilter = "all";
  ui.state.reviewsHandled = "all";
  await ui.renderWatchedReviews();

  let html = ui.html();
  assert.match(html, /data-review-order-status="excluded"/);
  assert.match(html, /data-review-order-status="awaiting_order"/);
  assert.match(html, /review-order-status-badge is-excluded[^>]*>已排除/);
  assert.match(html, /review-order-status-badge is-awaiting[^>]*>待补单号/);
  assert.match(html, /review-order-status-hint is-excluded/);
  assert.match(html, /review-order-status-hint is-awaiting/);
  assert.doesNotMatch(html, /id="reviewsOrderStatusHint"/);
  assert.doesNotMatch(html, /id="reviewsOrderPolicyNote"/);
  assert.doesNotMatch(html, /缺号策略|沿用旧逻辑|资格|排除范围/);
  // 非 normal 行只保留真实历史判定，行动性标签和待办强调色被抑制；normal 不变。
  const cardOf = (markup, feedId) => {
    const m = markup.match(new RegExp(`<article[^>]*data-review-card="${feedId}"[^>]*>[\\s\\S]*?</article>`));
    return m ? m[0] : "";
  };
  const excludedCard = cardOf(html, "m_ex");
  const awaitingCard = cardOf(html, "m_aw");
  const normalCard = cardOf(html, "m_n");
  assert.ok(excludedCard && awaitingCard && normalCard);
  assert.match(excludedCard, /AI判定 · 非正面/);
  assert.doesNotMatch(excludedCard, /is-non-positive|is-negative|待识别 · AI暂未判定/);
  assert.match(awaitingCard, /待补单号/);
  assert.doesNotMatch(awaitingCard, /is-pending|is-media|待识别 · AI暂未判定/);
  assert.match(normalCard, /is-non-positive is-negative/);
  assert.match(normalCard, /AI判定 · 非正面/);
  // Batch button counts only the normal actionable row, and inactive rows have disabled handle buttons.
  assert.match(html, /id="reviewsHandleAllBtn"[\s\S]*?✓ 全部通过 \(1\)/);
  const handleButtons = ui.node("viewRoot").querySelectorAll("[data-review-handle]");
  assert.equal(handleButtons.length, 3);
  assert.equal(handleButtons[0].disabled, true);
  assert.equal(handleButtons[1].disabled, true);
  assert.equal(handleButtons[2].disabled, false);
  const keys = ui.collectVisibleUnhandledReviewKeys(ui.groupReviewsForDisplay(items));
  assert.deepEqual(Array.from(keys, (k) => k.feed_id), ["m_n"]);
  const fallbackCounts = ui.resolveReviewCounts(null, items, "all", "actionable", "unhandled");
  assert.equal(fallbackCounts.unhandledActionable, 1);
  assert.equal(fallbackCounts.unhandledPending, 0);

  // Switch to dedicated awaiting_order filter: request defaults to handled=all and AI/batch controls are disabled.
  const awaitingBtn = ui.node("viewRoot").querySelectorAll("[data-review-filter]")
    .find((b) => b.dataset.reviewFilter === "awaiting_order");
  awaitingBtn.handlers.click();
  await new Promise((r) => setImmediate(r));
  let lastReviewReq = ui.requests.filter((r) => r.endpoint === "/api/reviews" && r.method === "GET").at(-1);
  assert.match(lastReviewReq.url, /filter=awaiting_order/);
  assert.match(lastReviewReq.url, /handled=all/);
  html = ui.html();
  assert.equal(ui.node("viewRoot").querySelector("#reviewsReclassifyBtn").disabled, true);
  const awaitingHintMatch = html.match(/id="reviewsOrderStatusHint"[^>]*>([\s\S]*?)<\/div>/);
  assert.ok(awaitingHintMatch);
  const awaitingHintText = awaitingHintMatch[1].replace(/<[^>]+>/g, "").replace(/\s+/g, " ").trim();
  assert.match(awaitingHintText, /待补单号/);
  assert.ok(awaitingHintText.length <= 60, `awaiting hint should be short (got ${awaitingHintText.length})`);
  assert.equal((awaitingHintText.match(/[。！？]/g) || []).length, 1);
  assert.match(html, /id="reviewsHandleAllBtn"[\s\S]*?✓ 全部通过 \(0\)/);
  assert.equal(ui.node("reviewsHandleAllBtn").disabled, true);
  assert.match(html, /data-review-order-status="awaiting_order"/);
  // Manual handled toggle is still honored on the dedicated filter.
  const unhandledBtn = ui.node("viewRoot").querySelectorAll("[data-review-handled]")
    .find((b) => b.dataset.reviewHandled === "unhandled");
  unhandledBtn.handlers.click();
  await new Promise((r) => setImmediate(r));
  lastReviewReq = ui.requests.filter((r) => r.endpoint === "/api/reviews" && r.method === "GET").at(-1);
  assert.match(lastReviewReq.url, /filter=awaiting_order/);
  assert.match(lastReviewReq.url, /handled=unhandled/);
  // Calling AI reclassify directly while on a dedicated filter is blocked.
  const reclassifyBefore = ui.requests.filter((r) => r.endpoint === "/api/reviews/reclassify").length;
  await ui.triggerReviewsReclassify();
  assert.equal(ui.requests.filter((r) => r.endpoint === "/api/reviews/reclassify").length, reclassifyBefore);
  assert.ok(ui.toasts.some((t) => t.html.includes("不参与 AI 重判")));

  // Switch to excluded filter -> defaults back to handled=all.
  const excludedBtn = ui.node("viewRoot").querySelectorAll("[data-review-filter]")
    .find((b) => b.dataset.reviewFilter === "excluded");
  excludedBtn.handlers.click();
  await new Promise((r) => setImmediate(r));
  lastReviewReq = ui.requests.filter((r) => r.endpoint === "/api/reviews" && r.method === "GET").at(-1);
  assert.match(lastReviewReq.url, /filter=excluded/);
  assert.match(lastReviewReq.url, /handled=all/);
  assert.match(ui.html(), /data-review-order-status="excluded"/);
  assert.equal(ui.node("viewRoot").querySelector("#reviewsReclassifyBtn").disabled, true);
  const excludedHintMatch = ui.html().match(/id="reviewsOrderStatusHint"[^>]*>([\s\S]*?)<\/div>/);
  assert.ok(excludedHintMatch);
  const excludedHintText = excludedHintMatch[1].replace(/<[^>]+>/g, "").replace(/\s+/g, " ").trim();
  assert.match(excludedHintText, /已排除/);
  assert.ok(excludedHintText.length <= 60, `excluded hint should be short (got ${excludedHintText.length})`);
  assert.equal((excludedHintText.match(/[。！？]/g) || []).length, 1);

  // Dedicated filters keep a short current-status hint and a concise empty state.
  items = [];
  ui.state.reviewsFilter = "awaiting_order";
  ui.state.reviewsHandledManual = false;
  await ui.renderWatchedReviews();
  html = ui.html();
  assert.match(html, /暂无待补单号评价/);
  assert.match(html, /id="reviewsOrderStatusHint"/);
  assert.doesNotMatch(html, /缺号策略|沿用旧逻辑|资格|排除范围/);
  ui.state.reviewsFilter = "excluded";
  ui.state.reviewsHandledManual = false;
  await ui.renderWatchedReviews();
  html = ui.html();
  assert.match(html, /暂无已排除评价/);
  assert.match(html, /id="reviewsOrderStatusHint"/);
});

test("review filters: dedicated filters default handled=all and leaving restores the saved normal handled state", async () => {
  const ui = app({
    interactiveDom: true,
    watched: [{ item_id: "1001", title: "商品A", alias: "A款" }],
    fetchOverride: async ({ url, endpoint, method }) => {
      if (endpoint === "/api/reviews" && method === "GET") {
        const params = new URL(url, "http://localhost").searchParams;
        return {
          ok: true,
          status: 200,
          json: async () => ({
            shop: params.get("shop") || "测试店铺",
            items: [],
            next_cursor: null,
            sync: { running: false, last_sync_at: "2026-12-15 12:00", bound: true },
            counts: { unhandled_actionable: 0, unhandled_pending: 0, by_item: {} },
          }),
        };
      }
      if (endpoint === "/api/reviews/config") {
        return { ok: true, status: 200, json: async () => ({ shop: "测试店铺", enabled: true, bound: true }) };
      }
      return null;
    },
  });
  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";
  await ui.renderWatchedReviews();

  const lastReq = () => ui.requests.filter((r) => r.endpoint === "/api/reviews" && r.method === "GET").at(-1);
  const reqParams = () => new URL(lastReq().url, "http://localhost").searchParams;
  const filterBtn = (filter) => ui.node("viewRoot").querySelectorAll("[data-review-filter]")
    .find((b) => b.dataset.reviewFilter === filter);
  const handledBtn = (handled) => ui.node("viewRoot").querySelectorAll("[data-review-handled]")
    .find((b) => b.dataset.reviewHandled === handled);
  const clickAndWait = async (btn) => {
    btn.handlers.click();
    await new Promise((r) => setImmediate(r));
  };
  const assertFilter = (filter) => {
    assert.equal(ui.state.reviewsFilter, filter);
    assert.equal(reqParams().get("filter"), filter);
    assert.match(filterBtn(filter).attrs.class || "", /\bactive\b/);
  };
  const assertHandled = (expected) => {
    assert.equal(ui.state.reviewsHandled, expected);
    assert.equal(reqParams().get("handled"), expected);
    assert.match(handledBtn(expected).attrs.class || "", /\bactive\b/);
  };

  assertFilter("actionable");
  assertHandled("unhandled");

  // 普通筛选默认 unhandled -> 进入专属筛选默认 all，且保存普通筛选状态。
  await clickAndWait(filterBtn("excluded"));
  assertFilter("excluded");
  assertHandled("all");
  assert.equal(ui.state.reviewsNormalHandled, "unhandled");
  assert.equal(ui.state.reviewsHandledManual, false);

  // 专属筛选内手动切到 unhandled；专属筛选之间切换仍回到默认 all。
  await clickAndWait(handledBtn("unhandled"));
  assertHandled("unhandled");
  assert.equal(ui.state.reviewsHandledManual, true);
  await clickAndWait(filterBtn("awaiting_order"));
  assertFilter("awaiting_order");
  assertHandled("all");
  assert.equal(ui.state.reviewsHandledManual, false);

  // 离开专属筛选回到普通筛选：恢复之前的 unhandled，不携带「含已通过」。
  await clickAndWait(filterBtn("actionable"));
  assertFilter("actionable");
  assertHandled("unhandled");
  await clickAndWait(filterBtn("pending"));
  assertFilter("pending");
  assertHandled("unhandled");
  await clickAndWait(filterBtn("actionable"));
  assertFilter("actionable");
  assertHandled("unhandled");

  // 普通筛选下用户主动选 all -> 进入专属筛选仍默认 all -> 离开后恢复到普通筛选的 all。
  await clickAndWait(handledBtn("all"));
  assertHandled("all");
  assert.equal(ui.state.reviewsNormalHandled, "all");
  await clickAndWait(filterBtn("excluded"));
  assertFilter("excluded");
  assertHandled("all");
  await clickAndWait(handledBtn("unhandled"));
  assertHandled("unhandled");
  await clickAndWait(filterBtn("all"));
  assertFilter("all");
  assertHandled("all");
  await clickAndWait(filterBtn("negative"));
  assertFilter("negative");
  assertHandled("all");

  // 从任意普通筛选再进专属筛选：保存 all，专属默认 all；离开到任意普通筛选仍恢复 all。
  await clickAndWait(filterBtn("awaiting_order"));
  assertFilter("awaiting_order");
  assertHandled("all");
  assert.equal(ui.state.reviewsNormalHandled, "all");
  await clickAndWait(filterBtn("media_review"));
  assertFilter("media_review");
  assertHandled("all");
});

test("non-normal order rows suppress action badges and todo tones while keeping historical verdicts, handled state, and order status", async () => {
  const items = [
    {
      feed_id: "m_media_pending",
      rate_type: "main",
      item_id: "1001",
      emotion: "pending",
      sentiment: "pending",
      alert_reason: "media",
      content: "带图评价",
      occurred_at: "2026-12-15 10:00",
      handled: false,
      order_status: "excluded",
      main_order_id: "111",
    },
    {
      feed_id: "m_media_pos",
      rate_type: "main",
      item_id: "1001",
      emotion: "positive",
      sentiment: "positive",
      alert_reason: "media",
      content: "文字正面评价",
      occurred_at: "2026-12-15 10:05",
      handled: false,
      order_status: "awaiting_order",
    },
    {
      feed_id: "m_np_handled",
      rate_type: "main",
      item_id: "1001",
      emotion: "negative",
      sentiment: "non_positive",
      alert_reason: "non_positive",
      content: "已处理差评",
      occurred_at: "2026-12-15 10:10",
      handled: true,
      order_status: "excluded",
      main_order_id: "222",
    },
    {
      feed_id: "m_group",
      rate_type: "main",
      item_id: "1001",
      emotion: "negative",
      sentiment: "non_positive",
      alert_reason: "non_positive",
      content: "主评差评",
      occurred_at: "2026-12-15 10:15",
      handled: false,
      order_status: "excluded",
      main_order_id: "333",
    },
    {
      feed_id: "a_group_pending",
      rate_type: "append",
      parent_feed_id: "m_group",
      item_id: "1001",
      emotion: "pending",
      sentiment: "pending",
      alert_reason: "pending",
      content: "追评文字",
      occurred_at: "2026-12-15 10:20",
      handled: false,
      order_status: "excluded",
    },
    {
      feed_id: "a_group_media",
      rate_type: "append",
      parent_feed_id: "m_group",
      item_id: "1001",
      emotion: "positive",
      sentiment: "positive",
      alert_reason: "media",
      content: "追评带图文字",
      occurred_at: "2026-12-15 10:25",
      handled: false,
      order_status: "excluded",
    },
    {
      feed_id: "m_normal_pending",
      rate_type: "main",
      item_id: "1001",
      emotion: "pending",
      sentiment: "pending",
      alert_reason: "pending",
      content: "普通待识别文字",
      occurred_at: "2026-12-15 10:30",
      handled: false,
      order_status: "normal",
    },
    {
      feed_id: "m_normal_media",
      rate_type: "main",
      item_id: "1001",
      emotion: "positive",
      sentiment: "positive",
      alert_reason: "media",
      content: "普通带图文字",
      occurred_at: "2026-12-15 10:35",
      handled: false,
      order_status: "normal",
    },
    {
      feed_id: "m_normal_np",
      rate_type: "main",
      item_id: "1001",
      emotion: "negative",
      sentiment: "non_positive",
      alert_reason: "non_positive",
      content: "普通差评文字",
      occurred_at: "2026-12-15 10:40",
      handled: false,
      order_status: "normal",
    },
  ];
  const ui = app({
    interactiveDom: true,
    watched: [{ item_id: "1001", title: "商品A", alias: "A款" }],
    fetchOverride: async ({ endpoint, method }) => {
      if (endpoint === "/api/reviews" && method === "GET") {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            shop: "测试店铺",
            items: items.map((row) => ({ ...row })),
            next_cursor: null,
            sync: { running: false, last_sync_at: "2026-12-15 12:00", bound: true },
            counts: { unhandled_actionable: 3, unhandled_pending: 1, unhandled_non_positive: 2, by_item: { "1001": 3 } },
          }),
        };
      }
      if (endpoint === "/api/reviews/config") {
        return { ok: true, status: 200, json: async () => ({ shop: "测试店铺", enabled: true, bound: true }) };
      }
      return null;
    },
  });

  // 单元口径：非 normal 抑制行动性标签但保留历史判定；normal 保持原样。
  assert.equal(ui.renderReviewBadges({ order_status: "excluded", sentiment: "pending", alert_reason: "pending" }), "");
  assert.doesNotMatch(
    ui.renderReviewBadges({ order_status: "excluded", sentiment: "pending", alert_reason: "media" }),
    /待识别|待复核/,
  );
  assert.match(
    ui.renderReviewBadges({ order_status: "excluded", sentiment: "non_positive", alert_reason: "media_and_non_positive" }),
    /AI判定 · 非正面/,
  );
  const inactiveMediaPositive = ui.renderReviewBadges({ order_status: "awaiting_order", sentiment: "positive", alert_reason: "media" });
  assert.match(inactiveMediaPositive, /文字正面/);
  assert.doesNotMatch(inactiveMediaPositive, /待复核|仍需看图/);
  const inactiveDefaultMedia = ui.renderReviewBadges({
    order_status: "excluded", is_default: true, sentiment: "pending", alert_reason: "media",
  });
  assert.match(inactiveDefaultMedia, /平台默认评价/);
  assert.doesNotMatch(inactiveDefaultMedia, /待复核|待识别/);
  assert.match(
    ui.renderReviewBadges({ order_status: "normal", sentiment: "pending", alert_reason: "pending" }),
    /待识别 · AI暂未判定/,
  );
  assert.match(
    ui.renderReviewBadges({ order_status: "normal", sentiment: "positive", alert_reason: "media" }),
    /带图\/视频 · 待复核/,
  );

  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";
  ui.state.reviewsFilter = "all";
  ui.state.reviewsHandled = "all";
  await ui.renderWatchedReviews();
  const html = ui.html();
  const cardOf = (feedId) => {
    const m = html.match(new RegExp(`<article[^>]*data-review-card="${feedId}"[^>]*>[\\s\\S]*?</article>`));
    return m ? m[0] : "";
  };

  const pendingCard = cardOf("m_media_pending");
  assert.ok(pendingCard);
  assert.match(pendingCard, /review-order-status-badge is-excluded/);
  assert.doesNotMatch(pendingCard, /待识别|待复核|仍需看图/);
  assert.doesNotMatch(pendingCard, /is-pending|is-media|is-media-review|is-non-positive|is-negative/);

  const mediaPosCard = cardOf("m_media_pos");
  assert.ok(mediaPosCard);
  assert.match(mediaPosCard, /review-order-status-badge is-awaiting/);
  assert.match(mediaPosCard, /文字正面/);
  assert.doesNotMatch(mediaPosCard, /待识别|待复核|仍需看图/);
  assert.doesNotMatch(mediaPosCard, /is-pending|is-media|is-media-review|is-non-positive|is-negative/);

  const handledCard = cardOf("m_np_handled");
  assert.ok(handledCard);
  assert.match(handledCard, /is-handled/);
  assert.match(handledCard, /✓ 已通过/);
  assert.match(handledCard, /AI判定 · 非正面/);
  assert.match(handledCard, /review-order-status-badge is-excluded/);
  assert.doesNotMatch(handledCard, /is-pending|is-media|is-media-review|is-non-positive|is-negative/);

  const groupCard = cardOf("m_group");
  assert.ok(groupCard);
  assert.match(groupCard, /AI判定 · 非正面/);
  assert.match(groupCard, /文字正面/);
  assert.doesNotMatch(groupCard, /待识别|待复核|仍需看图/);
  assert.doesNotMatch(groupCard, /is-pending|is-media|is-media-review|is-non-positive|is-negative/);

  const normalPendingCard = cardOf("m_normal_pending");
  assert.match(normalPendingCard, /class="review-card is-pending/);
  assert.match(normalPendingCard, /待识别 · AI暂未判定/);
  const normalMediaCard = cardOf("m_normal_media");
  assert.match(normalMediaCard, /class="review-card is-media is-media-review/);
  assert.match(normalMediaCard, /带图\/视频 · 待复核/);
  assert.match(normalMediaCard, /文字正面 · 仍需看图/);
  const normalNonPositiveCard = cardOf("m_normal_np");
  assert.match(normalNonPositiveCard, /class="review-card is-non-positive is-negative/);
  assert.match(normalNonPositiveCard, /AI判定 · 非正面/);
});

test("review exclusions: shop switch and stale async responses cannot overwrite the new shop list", async () => {
  const deferred = () => {
    let resolve;
    const promise = new Promise((r) => { resolve = r; });
    return { promise, resolve };
  };
  const shopAExclusions = deferred();
  let pendingPost = null;
  const ui = app({
    interactiveDom: true,
    watched: [{ item_id: "1001", title: "商品A", alias: "A款" }],
    fetchOverride: async ({ url, endpoint, method, body }) => {
      if (endpoint === "/api/reviews/exclusions") {
        const shop = new URL(url, "http://localhost").searchParams.get("shop");
        if (method === "GET") {
          if (shop === "店铺A") {
            const orderIds = await shopAExclusions.promise;
            return { ok: true, status: 200, json: async () => ({ shop, order_ids: orderIds }) };
          }
          return { ok: true, status: 200, json: async () => ({ shop, order_ids: shop === "店铺B" ? ["222"] : [] }) };
        }
        if (method === "POST") {
          if (pendingPost) {
            const orderIds = await pendingPost.promise;
            return { ok: true, status: 200, json: async () => ({ shop: body.shop, order_ids: orderIds, changed: 1 }) };
          }
          return { ok: true, status: 200, json: async () => ({ shop: body.shop, order_ids: body.order_ids, changed: 1 }) };
        }
      }
      if (endpoint === "/api/reviews" && method === "GET") {
        const params = new URL(url, "http://localhost").searchParams;
        return {
          ok: true,
          status: 200,
          json: async () => ({
            shop: params.get("shop") || "",
            items: [],
            next_cursor: null,
            sync: { running: false, last_sync_at: "2026-12-15 12:00", bound: true },
            counts: { unhandled_actionable: 0, unhandled_pending: 0, by_item: {} },
          }),
        };
      }
      if (endpoint === "/api/reviews/config") {
        return { ok: true, status: 200, json: async () => ({ shop: "店铺A", enabled: true, bound: true }) };
      }
      return null;
    },
  });
  ui.state.shop = "店铺A";
  ui.state.tab = "watched_reviews";
  await ui.renderWatchedReviews();

  // Open modal for shop A (GET pending), then switch to shop B and open its modal.
  const openA = ui.node("reviewsExclusionsBtn").handlers.click();
  await new Promise((r) => setImmediate(r));
  assert.equal(ui.node("reviewExclusionsDialog").open, true);
  assert.match(ui.node("reviewExclusionsBody").innerHTML, /正在加载当前店铺的排除名单/);

  ui.state.shop = "店铺B";
  await ui.renderWatchedReviews();
  assert.equal(ui.node("reviewExclusionsDialog").open, false);
  await ui.node("reviewsExclusionsBtn").handlers.click();
  assert.match(ui.node("reviewExclusionsBody").innerHTML, /data-review-exclusion-remove="222"/);
  assert.deepEqual(Array.from(ui.state.reviewsExclusions), ["222"]);
  assert.equal(ui.state.reviewsExclusionsShop, "店铺B");

  // Late shop A response must be ignored.
  shopAExclusions.resolve(["111"]);
  await openA;
  assert.deepEqual(Array.from(ui.state.reviewsExclusions), ["222"]);
  assert.equal(ui.state.reviewsExclusionsShop, "店铺B");
  assert.match(ui.node("reviewExclusionsBody").innerHTML, /data-review-exclusion-remove="222"/);
  assert.doesNotMatch(ui.node("reviewExclusionsBody").innerHTML, /data-review-exclusion-remove="111"/);

  // Start an add on shop B, switch to shop C before the POST resolves, and ensure stale result is ignored.
  pendingPost = deferred();
  ui.node("reviewExclusionsInput").value = "555";
  const addPromise = ui.node("reviewExclusionsAddBtn").handlers.click();
  await new Promise((r) => setImmediate(r));
  ui.state.shop = "店铺C";
  await ui.renderWatchedReviews();
  const reviewsGetsAfterSwitch = ui.requests.filter((r) => r.endpoint === "/api/reviews" && r.method === "GET").length;
  pendingPost.resolve(["222", "555"]);
  await addPromise;
  assert.equal(ui.state.reviewsExclusionsShop, "店铺C");
  assert.deepEqual(Array.from(ui.state.reviewsExclusions), []);
  assert.equal(ui.requests.filter((r) => r.endpoint === "/api/reviews" && r.method === "GET").length, reviewsGetsAfterSwitch);
});

function reviewProductContextHarness({
  watched = [
    { item_id: "1001", title: "高速吹风机", alias: "吹风机" },
    { item_id: "1002", title: "纯棉T恤", alias: "" },
  ],
  store = new Map(),
  fetchOverride = null,
} = {}) {
  const record = (shop, itemId) => store.get(`${shop}|${itemId}`) || { strengths: "", weaknesses: "" };
  return app({
    interactiveDom: true,
    watched,
    fetchOverride: async ({ url, endpoint, method, body }) => {
      if (fetchOverride) {
        const custom = await fetchOverride({ url, endpoint, method, body, store, record });
        if (custom) return custom;
      }
      if (endpoint === "/api/reviews/product-context") {
        if (method === "GET") {
          const params = new URL(url, "http://localhost").searchParams;
          const shop = params.get("shop");
          const itemId = params.get("item_id");
          return { ok: true, status: 200, json: async () => ({ shop, item_id: itemId, ...record(shop, itemId) }) };
        }
        if (method === "POST") {
          const saved = { strengths: body.strengths, weaknesses: body.weaknesses };
          store.set(`${body.shop}|${body.item_id}`, saved);
          return {
            ok: true,
            status: 200,
            json: async () => ({ shop: body.shop, item_id: body.item_id, ...saved }),
          };
        }
      }
      if (endpoint === "/api/reviews" && method === "GET") {
        const params = new URL(url, "http://localhost").searchParams;
        return {
          ok: true,
          status: 200,
          json: async () => ({
            shop: params.get("shop") || "",
            product_contexts: Object.fromEntries(watched.map(({ item_id }) =>
              [item_id, record(params.get("shop"), item_id)])),
            items: [],
            next_cursor: null,
            sync: { running: false, last_sync_at: "2026-12-15 12:00", bound: true },
            counts: { unhandled_actionable: 0, unhandled_pending: 0, by_item: {} },
          }),
        };
      }
      if (endpoint === "/api/reviews/config") {
        return { ok: true, status: 200, json: async () => ({ shop: "测试店铺", enabled: true, bound: true }) };
      }
      return null;
    },
  });
}

function reviewContextInput(ui, id, value) {
  const node = ui.node(id);
  node.value = value;
  node.handlers.input({ target: node });
}

function contextCard(ui, id) {
  return ui.node("viewRoot").querySelector('[data-review-context="' + id + '"]');
}

test("review product context: per-card preview, product picker, load/save/clear and 500 limit", async () => {
  const store = new Map();
  store.set("测试店铺|1002", { strengths: "版型正", weaknesses: "略透" });
  const ui = reviewProductContextHarness({ store });
  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";
  ui.state.reviewsItemId = "1001";
  await ui.renderWatchedReviews();

  assert.doesNotMatch(ui.html(), /reviewsProductContextBtn|data-review-context="all"/);
  assert.equal(ui.node("viewRoot").querySelectorAll("[data-review-context]").length, 2);
  assert.match(ui.html(), /data-review-context="1001"[^>]*>[^]*?添加商品优劣势/);
  assert.match(ui.html(), /data-review-context="1002"[^>]*>[^]*?版型正[^]*?略透/);
  assert.equal(ui.requests.some((r) => r.endpoint === "/api/reviews/product-context"), false);
  await contextCard(ui, "1002").handlers.click();
  assert.equal(ui.state.reviewsItemId, "1001");
  const firstGet = ui.requests.find((r) => r.endpoint === "/api/reviews/product-context" && r.method === "GET");
  assert.match(decodeURIComponent(firstGet.url), /shop=测试店铺/);
  assert.match(decodeURIComponent(firstGet.url), /item_id=1002/);
  assert.equal(ui.node("reviewProductContextDialog").open, true);
  assert.equal(ui.node("reviewProductContextItem").value, "1002");
  const optionsHtml = ui.node("reviewProductContextBody").innerHTML;
  assert.match(optionsHtml, /\[吹风机\] 高速吹风机（ID 1001）/);
  assert.match(optionsHtml, /纯棉T恤（ID 1002）/);
  assert.doesNotMatch(optionsHtml, /maxlength=/);
  assert.match(optionsHtml, /id="reviewProductContextStrengths"[^>]*rows="3"/);
  assert.match(optionsHtml, /id="reviewProductContextWeaknesses"[^>]*rows="3"/);
  assert.match(optionsHtml, /placeholder="例：风力大、噪音小、档位多"/);
  assert.match(optionsHtml, /placeholder="例：电源线偏短、配件较少、包装简单"/);
  assert.match(optionsHtml, /识别时，AI 会参考商品标题和你填写的优劣势。保存不影响已判定的评价。/);
  assert.match(optionsHtml, /两项都留空保存可清除该商品的备注。/);
  assert.match(optionsHtml, /仅保存当前所选商品的设置/);
  assert.doesNotMatch(optionsHtml, /保存后，商品标题与这里填写的优点/);
  assert.doesNotMatch(optionsHtml, /已默认选中第一款/);
  assert.equal(ui.node("reviewProductContextStrengths").value, "版型正");
  assert.equal(ui.node("reviewProductContextWeaknesses").value, "略透");
  assert.equal(ui.node("reviewProductContextStrengthsCount").textContent, "3 / 500");
  assert.equal(ui.node("reviewProductContextSaveBtn").disabled, false);
  assert.equal(ui.node("reviewProductContextCancelBtn").disabled, false);

  // Save trims both fields and posts the strict four-key payload.
  reviewContextInput(ui, "reviewProductContextStrengths", "  版型正、显瘦  \n");
  reviewContextInput(ui, "reviewProductContextWeaknesses", "  略透  ");
  await ui.node("reviewProductContextSaveBtn").handlers.click();
  const firstPost = ui.requests.filter((r) => r.endpoint === "/api/reviews/product-context" && r.method === "POST").at(-1);
  assert.deepEqual(Object.keys(firstPost.body).sort(), ["item_id", "shop", "strengths", "weaknesses"]);
  assert.deepEqual(firstPost.body, {
    shop: "测试店铺",
    item_id: "1002",
    strengths: "版型正、显瘦",
    weaknesses: "略透",
  });
  assert.equal(ui.node("reviewProductContextDialog").open, false);
  assert.ok(ui.toasts.some((t) => t.className.includes("is-success") && t.html.includes("已保存")));

  assert.match(contextCard(ui, "1002").innerHTML, /版型正、显瘦/);
  assert.equal(ui.state.reviewsItemId, "1001");
  // Reopen -> server values shown; clearing both fields saves empty strings (clear).
  await contextCard(ui, "1002").handlers.click();
  assert.equal(ui.node("reviewProductContextStrengths").value, "版型正、显瘦");
  reviewContextInput(ui, "reviewProductContextStrengths", "");
  reviewContextInput(ui, "reviewProductContextWeaknesses", "");
  await ui.node("reviewProductContextSaveBtn").handlers.click();
  assert.match(contextCard(ui, "1002").innerHTML, /添加商品优劣势/);
  const clearPost = ui.requests.filter((r) => r.endpoint === "/api/reviews/product-context" && r.method === "POST").at(-1);
  assert.deepEqual(clearPost.body, { shop: "测试店铺", item_id: "1002", strengths: "", weaknesses: "" });
  assert.ok(ui.toasts.some((t) => t.className.includes("is-success") && t.html.includes("已清除")));
  await contextCard(ui, "1002").handlers.click();
  assert.equal(ui.node("reviewProductContextStrengths").value, "");
  assert.equal(ui.node("reviewProductContextWeaknesses").value, "");

  // Switch product inside the modal -> loads the other item and saves independently.
  const select = ui.node("reviewProductContextItem");
  select.value = "1001";
  await select.handlers.change({ target: select });
  const switchGet = ui.requests.filter((r) => r.endpoint === "/api/reviews/product-context" && r.method === "GET").at(-1);
  assert.match(decodeURIComponent(switchGet.url), /item_id=1001/);
  assert.equal(ui.node("reviewProductContextStrengths").value, "");
  reviewContextInput(ui, "reviewProductContextStrengths", "风力很大");
  await ui.node("reviewProductContextSaveBtn").handlers.click();
  const secondPost = ui.requests.filter((r) => r.endpoint === "/api/reviews/product-context" && r.method === "POST").at(-1);
  assert.deepEqual(secondPost.body, { shop: "测试店铺", item_id: "1001", strengths: "风力很大", weaknesses: "" });

  // 500-char limit is enforced client-side without POSTing.
  await contextCard(ui, "1001").handlers.click();
  reviewContextInput(ui, "reviewProductContextStrengths", "优".repeat(501));
  assert.equal(ui.node("reviewProductContextStrengthsCount").textContent, "501 / 500");
  assert.equal(ui.node("reviewProductContextStrengthsCount").classList.contains("is-over"), true);
  assert.equal(ui.node("reviewProductContextSaveBtn").disabled, true);
  assert.equal(ui.node("reviewProductContextLimitError").hidden, false);
  assert.match(ui.node("reviewProductContextLimitError").textContent, /最多 500 字/);
  assert.match(ui.node("reviewProductContextLimitError").textContent, /超出上限/);
  const postsBeforeOver = ui.requests.filter((r) => r.endpoint === "/api/reviews/product-context" && r.method === "POST").length;
  await ui.node("reviewProductContextSaveBtn").handlers.click();
  assert.equal(ui.requests.filter((r) => r.endpoint === "/api/reviews/product-context" && r.method === "POST").length, postsBeforeOver);
  assert.match(ui.node("reviewProductContextBody").innerHTML, /最多 500 字/);
  // Cancel closes without saving.
  await ui.node("reviewProductContextCancelBtn").handlers.click();
  assert.equal(ui.node("reviewProductContextDialog").open, false);

  // Editing a card from the all-products view keeps the current review scope.
  ui.state.reviewsItemId = "all";
  await ui.renderWatchedReviews();
  await contextCard(ui, "1001").handlers.click();
  assert.equal(ui.node("reviewProductContextItem").value, "1001");
  const allBody = ui.node("reviewProductContextBody").innerHTML;
  assert.match(allBody, /仅保存当前所选商品的设置/);
  assert.doesNotMatch(allBody, /第一款|已默认选中/);
  assert.equal((allBody.match(/高速吹风机/g) || []).length, 1);
  // Switching to the second product must not resurrect a stale "first product" note.
  select.value = "1002";
  await select.handlers.change({ target: select });
  assert.equal(ui.node("reviewProductContextItem").value, "1002");
  const secondBody = ui.node("reviewProductContextBody").innerHTML;
  assert.doesNotMatch(secondBody, /第一款|已默认选中/);
  assert.match(secondBody, /仅保存当前所选商品的设置/);
  assert.equal((secondBody.match(/高速吹风机/g) || []).length, 1);

  // No watched products -> no card editor.
  const emptyUi = reviewProductContextHarness({ watched: [] });
  emptyUi.state.shop = "测试店铺";
  emptyUi.state.tab = "watched_reviews";
  await emptyUi.renderWatchedReviews();
  assert.doesNotMatch(emptyUi.html(), /data-review-context=/);
  assert.match(emptyUi.html(), /id="reviewProductContextEmpty"/);
  assert.equal(emptyUi.node("reviewProductContextSaveBtn").disabled, true);
  assert.equal(emptyUi.node("reviewProductContextItem").disabled, true);
});

test("review product context: load failure blocks empty save, retry recovers, save failure keeps draft", async () => {
  let failLoad = true;
  let failSave = true;
  const store = new Map([["测试店铺|1001", { strengths: "原优点", weaknesses: "原劣势" }]]);
  const ui = reviewProductContextHarness({
    store,
    fetchOverride: async ({ endpoint, method }) => {
      if (endpoint !== "/api/reviews/product-context") return null;
      if (method === "GET" && failLoad) {
        return { ok: false, status: 503, json: async () => ({ error: "数据库不可用" }) };
      }
      if (method === "POST" && failSave) {
        return { ok: false, status: 500, json: async () => ({ error: "写入失败" }) };
      }
      return null;
    },
  });
  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";
  ui.state.reviewsItemId = "1001";
  await ui.renderWatchedReviews();

  await contextCard(ui, "1001").handlers.click();
  assert.match(ui.node("reviewProductContextBody").innerHTML, /加载商品优劣势失败：数据库不可用/);
  assert.match(ui.node("reviewProductContextBody").innerHTML, /id="reviewProductContextRetryBtn"/);
  assert.equal(ui.node("reviewProductContextSaveBtn").disabled, true);
  assert.equal(ui.node("reviewProductContextStrengths").disabled, true);
  assert.equal(ui.node("reviewProductContextWeaknesses").value, "原劣势");
  assert.equal(ui.node("reviewProductContextWeaknesses").disabled, true);

  // Even invoking save directly must not write empty values over existing data.
  const getPosts = () => ui.requests.filter((r) => r.endpoint === "/api/reviews/product-context" && r.method === "POST").length;
  await ui.node("reviewProductContextSaveBtn").handlers.click();
  assert.equal(getPosts(), 0);
  assert.match(ui.node("reviewProductContextBody").innerHTML, /尚未加载成功/);

  // Retry succeeds and populates the saved values.
  failLoad = false;
  await ui.node("reviewProductContextRetryBtn").handlers.click();
  assert.equal(ui.node("reviewProductContextStrengths").value, "原优点");
  assert.equal(ui.node("reviewProductContextWeaknesses").value, "原劣势");
  assert.equal(ui.node("reviewProductContextSaveBtn").disabled, false);

  // Save failure keeps the modal open, shows the error, and preserves the draft for retry.
  reviewContextInput(ui, "reviewProductContextStrengths", "新优点");
  reviewContextInput(ui, "reviewProductContextWeaknesses", "新劣势");
  await ui.node("reviewProductContextSaveBtn").handlers.click();
  assert.equal(ui.node("reviewProductContextDialog").open, true);
  assert.match(ui.node("reviewProductContextBody").innerHTML, /保存失败：写入失败/);
  assert.equal(ui.node("reviewProductContextStrengths").value, "新优点");
  assert.equal(ui.node("reviewProductContextWeaknesses").value, "新劣势");
  assert.equal(ui.node("reviewProductContextSaveBtn").disabled, false);

  failSave = false;
  await ui.node("reviewProductContextSaveBtn").handlers.click();
  assert.equal(ui.node("reviewProductContextDialog").open, false);
  const finalPost = ui.requests.filter((r) => r.endpoint === "/api/reviews/product-context" && r.method === "POST").at(-1);
  assert.deepEqual(finalPost.body, { shop: "测试店铺", item_id: "1001", strengths: "新优点", weaknesses: "新劣势" });
});

test("review product context: product/shop switches avoid stale async writes and keep unsaved drafts; poll redraw keeps edits", async () => {
  const deferred = () => {
    let resolve;
    const promise = new Promise((r) => { resolve = r; });
    return { promise, resolve };
  };
  const slowByItem = new Map();
  const store = new Map([
    ["测试店铺|1001", { strengths: "A服务器优点", weaknesses: "A服务器劣势" }],
    ["测试店铺|1002", { strengths: "B服务器优点", weaknesses: "B服务器劣势" }],
    ["店铺B|1001", { strengths: "B店优点", weaknesses: "B店劣势" }],
  ]);
  const ui = reviewProductContextHarness({
    store,
    fetchOverride: async ({ url, endpoint, method }) => {
      if (endpoint !== "/api/reviews/product-context" || method !== "GET") return null;
      const params = new URL(url, "http://localhost").searchParams;
      const key = `${params.get("shop")}|${params.get("item_id")}`;
      const gate = slowByItem.get(key);
      if (gate) {
        slowByItem.delete(key);
        await gate.promise;
      }
      return null;
    },
  });
  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";
  ui.state.reviewsItemId = "1001";
  await ui.renderWatchedReviews();

  // Load item 1001, type a draft, switch to 1002, then switch back: draft survives server refresh.
  await contextCard(ui, "1001").handlers.click();
  assert.equal(ui.node("reviewProductContextStrengths").value, "A服务器优点");
  reviewContextInput(ui, "reviewProductContextStrengths", "A草稿");
  const select = ui.node("reviewProductContextItem");
  select.value = "1002";
  await select.handlers.change({ target: select });
  assert.equal(ui.node("reviewProductContextStrengths").value, "B服务器优点");
  select.value = "1001";
  await select.handlers.change({ target: select });
  assert.equal(ui.node("reviewProductContextStrengths").value, "A草稿");
  assert.match(ui.node("reviewProductContextBody").innerHTML, /已恢复该商品未保存的草稿/);

  // A stale GET for 1001 must not overwrite 1002 after switching away mid-flight.
  select.value = "1002";
  await select.handlers.change({ target: select });
  assert.equal(ui.node("reviewProductContextStrengths").value, "B服务器优点");
  const slowA = deferred();
  slowByItem.set("测试店铺|1001", slowA);
  select.value = "1001";
  const slowSwitch = select.handlers.change({ target: select });
  await new Promise((r) => setImmediate(r));
  assert.equal(ui.state.reviewsProductContextLoading, true);
  select.value = "1002";
  await select.handlers.change({ target: select });
  assert.equal(ui.state.reviewsProductContextItemId, "1002");
  assert.equal(ui.node("reviewProductContextStrengths").value, "B服务器优点");
  slowA.resolve();
  await slowSwitch;
  assert.equal(ui.state.reviewsProductContextItemId, "1002");
  assert.equal(ui.node("reviewProductContextStrengths").value, "B服务器优点");
  assert.doesNotMatch(ui.node("reviewProductContextBody").innerHTML, /A服务器优点/);

  // Poll redraw while modal is open must keep the modal, draft, and cursor values.
  reviewContextInput(ui, "reviewProductContextStrengths", "轮询前编辑");
  ui.renderWatchedReviewsDom();
  assert.equal(ui.node("reviewProductContextDialog").open, true);
  assert.equal(ui.node("reviewProductContextStrengths").value, "轮询前编辑");
  assert.match(ui.node("reviewProductContextBody").innerHTML, /轮询前编辑/);
  assert.equal(ui.state.reviewsProductContextDirty, true);
  // Even a DOM change without an input event is captured before the poll rebuild.
  ui.node("reviewProductContextStrengths").value = "未派发输入的编辑";
  ui.renderWatchedReviewsDom();
  assert.equal(ui.node("reviewProductContextStrengths").value, "未派发输入的编辑");
  assert.match(ui.node("reviewProductContextBody").innerHTML, /未派发输入的编辑/);

  // Shop switch closes the modal and ignores the late response from the old shop.
  ui.state.reviewsItemId = "1002";
  const slowShop = deferred();
  slowByItem.set("测试店铺|1002", slowShop);
  const reopen = contextCard(ui, "1002").handlers.click();
  await new Promise((r) => setImmediate(r));
  assert.equal(ui.state.reviewsProductContextLoading, true);
  ui.state.shop = "店铺B";
  await ui.renderWatchedReviews();
  assert.equal(ui.state.reviewsProductContextShop, "店铺B");
  assert.equal(ui.state.reviewsProductContextOpen, false);
  assert.equal(ui.node("reviewProductContextDialog").open, false);
  slowShop.resolve();
  await reopen;
  assert.equal(ui.state.reviewsProductContextShop, "店铺B");
  assert.equal(ui.state.reviewsProductContextItemId, "");
  assert.equal(ui.state.reviewsProductContextStrengths, "");

  // Reopening in shop B loads shop B's own context, never the old shop's values.
  ui.state.reviewsItemId = "1001";
  await contextCard(ui, "1001").handlers.click();
  assert.equal(ui.node("reviewProductContextStrengths").value, "B店优点");
  assert.match(ui.node("reviewProductContextTitle").textContent, /店铺B/);
});

test("review product context: AI settings hint mentions title and product context instead of text-only wording", async () => {
  const aiPayload = {
    config: {
      provider_instances: [{
        id: "ds_1", name: "DeepSeek 主力", type: "deepseek", enabled: true,
        config: { base_url: "https://api.deepseek.com", model: "deepseek-chat", has_api_key: true, api_key_masked: "sk-****1111", timeout_sec: 60 },
      }],
      scene_bindings: { title_search: "ds_1", review_sentiment: "ds_1" },
      scene_models: { review_sentiment: "" },
      prompts: { title_search_data_sources: ["own_search_terms"], title_search_system_prompt: "default", title_search_brand_excludes: "", review_sentiment_notes: "全局备注示例" },
    },
    providers_meta: {
      deepseek: { name: "DeepSeek 官方", description: "直连 api.deepseek.com" },
      openai_compat: { name: "OpenAI 兼容", description: "兼容网关" },
    },
    scenes_meta: {
      title_search: { name: "标题与搜索词优化", short: "词根诊断", tone: "blue", data_sources: [] },
      review_sentiment: { name: "评价情感严格判定", short: "严格语义判定", tone: "amber" },
    },
    default_runtime: { ai_ready: true, effective_instance_id: "ds_1", effective_instance_name: "DeepSeek 主力", effective_model: "deepseek-chat" },
    title_search_runtime: { ai_ready: true, effective_instance_id: "ds_1", effective_instance_name: "DeepSeek 主力", effective_model: "deepseek-chat" },
    review_sentiment_runtime: { ai_ready: true, effective_instance_id: "ds_1", effective_instance_name: "DeepSeek 主力", effective_model: "deepseek-chat" },
    last_test: null,
    password_protected: true,
  };
  const ui = app({
    interactiveDom: true,
    fetchOverride: async ({ endpoint, method }) => {
      if (endpoint === "/api/ai/config" && method === "GET") {
        return { ok: true, status: 200, json: async () => structuredClone(aiPayload) };
      }
      return null;
    },
  });
  ui.state.tab = "ai";
  await ui.renderAiConfig();
  ui.node("aiEditReviewScene").handlers.click({ currentTarget: ui.node("aiEditReviewScene") });
  const modalHtml = ui.node("aiModalRoot").innerHTML;
  assert.match(modalHtml, /发送评价文字、商品标题与本商品优劣势/);
  assert.match(modalHtml, /运营备注仅作背景/);
  assert.match(modalHtml, /明确不满、反讽或混合评价/);
  assert.doesNotMatch(modalHtml, /只发送正文/);
  // The global review notes field stays intact.
  assert.match(modalHtml, /补充示例 \/ 行业用语（可选，上限 2000 字）/);
  const reviewNotesNode = ui.node("aiModalRoot").firstElementChild.querySelector("#mAiReviewNotes");
  assert.equal(reviewNotesNode.value, "全局备注示例");
});

test("review product context: Unicode code-point counting handles 500/501 Chinese and emoji without maxlength truncation", async () => {
  const store = new Map();
  const ui = reviewProductContextHarness({ store });
  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";
  ui.state.reviewsItemId = "1001";
  await ui.renderWatchedReviews();
  await contextCard(ui, "1001").handlers.click();

  // Native maxlength counts UTF-16 units and would silently truncate pasted emoji; do not use it.
  const bodyHtml = ui.node("reviewProductContextBody").innerHTML;
  assert.doesNotMatch(bodyHtml, /maxlength=/);
  assert.match(bodyHtml, /id="reviewProductContextStrengths"[^>]*rows="3"/);

  // 300 emoji = 600 UTF-16 units, but 300 Unicode code points -> allowed.
  const emoji300 = "😀".repeat(300);
  assert.equal(emoji300.length, 600);
  reviewContextInput(ui, "reviewProductContextStrengths", emoji300);
  assert.equal(ui.node("reviewProductContextStrengths").value, emoji300);
  assert.equal(ui.node("reviewProductContextStrengthsCount").textContent, "300 / 500");
  assert.equal(ui.node("reviewProductContextSaveBtn").disabled, false);
  assert.equal(ui.node("reviewProductContextLimitError").hidden, true);

  // Composed emoji counts Python-style code points (woman + ZWJ + wrench = 3), not grapheme clusters.
  reviewContextInput(ui, "reviewProductContextStrengths", "👩‍🔧");
  assert.equal(ui.node("reviewProductContextStrengthsCount").textContent, "3 / 500");

  // 501 Chinese characters -> explicit over-limit message and disabled save; direct save sends no POST.
  const zh501 = "优".repeat(501);
  reviewContextInput(ui, "reviewProductContextStrengths", zh501);
  assert.equal(ui.node("reviewProductContextStrengthsCount").textContent, "501 / 500");
  assert.equal(ui.node("reviewProductContextStrengthsCount").classList.contains("is-over"), true);
  assert.equal(ui.node("reviewProductContextSaveBtn").disabled, true);
  assert.equal(ui.node("reviewProductContextLimitError").hidden, false);
  assert.match(ui.node("reviewProductContextLimitError").textContent, /最多 500 字/);
  assert.match(ui.node("reviewProductContextLimitError").textContent, /Unicode 码点/);
  assert.match(ui.node("reviewProductContextLimitError").textContent, /当前优点 501 字/);
  assert.match(ui.node("reviewProductContextLimitError").textContent, /超出上限/);
  const postsBefore = ui.requests.filter((r) => r.endpoint === "/api/reviews/product-context" && r.method === "POST").length;
  await ui.node("reviewProductContextSaveBtn").handlers.click();
  assert.equal(ui.requests.filter((r) => r.endpoint === "/api/reviews/product-context" && r.method === "POST").length, postsBefore);

  // 500 Chinese chars with surrounding whitespace still count 500 (matches Python strip) and save trimmed.
  reviewContextInput(ui, "reviewProductContextStrengths", "  " + "优".repeat(500) + "  ");
  assert.equal(ui.node("reviewProductContextStrengthsCount").textContent, "500 / 500");
  assert.equal(ui.node("reviewProductContextSaveBtn").disabled, false);
  assert.equal(ui.node("reviewProductContextLimitError").hidden, true);
  await ui.node("reviewProductContextSaveBtn").handlers.click();
  const saved500 = ui.requests.filter((r) => r.endpoint === "/api/reviews/product-context" && r.method === "POST").at(-1);
  assert.equal(saved500.body.strengths, "优".repeat(500));
  assert.equal(Array.from(saved500.body.strengths).length, 500);

  // 501 emoji -> still blocked and never truncated; 300 emoji in weaknesses allowed and saved intact.
  await contextCard(ui, "1001").handlers.click();
  const emoji501 = "😀".repeat(501);
  reviewContextInput(ui, "reviewProductContextStrengths", emoji501);
  assert.equal(ui.node("reviewProductContextStrengths").value, emoji501);
  assert.equal(ui.node("reviewProductContextStrengthsCount").textContent, "501 / 500");
  assert.equal(ui.node("reviewProductContextSaveBtn").disabled, true);
  assert.match(ui.node("reviewProductContextLimitError").textContent, /当前优点 501 字/);

  reviewContextInput(ui, "reviewProductContextStrengths", "正常");
  reviewContextInput(ui, "reviewProductContextWeaknesses", emoji300);
  assert.equal(ui.node("reviewProductContextWeaknessesCount").textContent, "300 / 500");
  assert.equal(ui.node("reviewProductContextSaveBtn").disabled, false);
  assert.equal(ui.node("reviewProductContextLimitError").hidden, true);
  await ui.node("reviewProductContextSaveBtn").handlers.click();
  const savedEmoji = ui.requests.filter((r) => r.endpoint === "/api/reviews/product-context" && r.method === "POST").at(-1);
  assert.equal(savedEmoji.body.strengths, "正常");
  assert.equal(savedEmoji.body.weaknesses, emoji300);
  assert.equal(Array.from(savedEmoji.body.weaknesses).length, 300);

  // 501 emoji in weaknesses is over limit and disables save again.
  await contextCard(ui, "1001").handlers.click();
  reviewContextInput(ui, "reviewProductContextWeaknesses", emoji501);
  assert.equal(ui.node("reviewProductContextWeaknessesCount").textContent, "501 / 500");
  assert.equal(ui.node("reviewProductContextSaveBtn").disabled, true);
  assert.match(ui.node("reviewProductContextLimitError").textContent, /当前优点 2 字、劣势 501 字/);
});

test("review interval changes preserve monitor state, require valid minutes and never invoke collection", async () => {
  const ui = app({
    interactiveDom: true,
    reviews: { items: [], sync: { enabled: true } },
    fetchOverride: ({ endpoint, method, body }) => {
      if (endpoint !== "/api/reviews/config") return null;
      return { ok: true, status: 200, json: async () => ({
        shop: "测试店铺", enabled: true, interval_minutes: method === "GET" ? 37 : body.interval_minutes, scheduler_enabled: false,
      }) };
    },
  });
  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";
  await ui.renderWatchedReviews();
  assert.match(ui.html(), /id="reviewsInterval"[^>]*value="37"/);
  assert.match(ui.html(), /本机未启用定时采集/);
  const submit = async (val) => {
    ui.node("reviewsInterval").value = val;
    await ui.node("reviewsIntervalForm").handlers.submit({ preventDefault() {} });
  };
  for (const value of ["", "0", "4", "7.5", "1441"]) await submit(value);
  assert.equal(ui.requests.filter(r => r.method === "POST").length, 0);
  await submit("15");
  assert.deepEqual(ui.requests.filter(r => r.method === "POST").map(r=>r.body), [{shop:"测试店铺", interval_minutes:15}]);
  assert.match(ui.html(), /id="reviewsInterval"[^>]*value="15"/);
  assert.equal(ui.state.reviewsSync.enabled, true);
});

test("account check panel separates browsers, escapes labels and hides evidence for another shop", () => {
  const ui = app();
  const links = { alimama: "https://one.alimama.com/", sycm: "https://sycm.taobao.com/",
    qianniu: "https://qn.taobao.com/", taobao: "https://www.taobao.com/" };
  const snapshot = { shop: "测试店", checked_at: "2026-12-17T13:45:21+08:00", platforms: {
    alimama: {ok:true, browser:"Chrome",method:"直读",summary:"登录有效"},
    sycm: {ok:true,browser:"Chrome",method:"直读",summary:"登录有效"},
    qianniu: {ok:false,status:"login",browser:"Edge 146",method:"取数桥",summary:"需重新登录"},
    taobao: {ok:true,browser:"Chrome 158",method:"取数桥",summary:"登录有效",uid_masked:"<script>"},
  }};
  const panel = ui.platformCheckPanel(snapshot, "测试店", links);
  assert.equal(panel.match(/data-platform-check=/g).length, 4);
  for (const key of Object.keys(links)) {
    const tile = panel.match(new RegExp(`<a [^>]*data-platform-check="${key}"[^>]*>[\\s\\S]*?</a>`))?.[0];
    assert.ok(tile?.includes(`href="${links[key]}"`));
    const icon = key === "taobao" ? "taobao.ico" : key + ".png";
    assert.ok(tile.includes(`src="/icons/${icon}"`));
    assert.ok(fs.statSync(path.join(__dirname, "../web/icons", icon)).size > 0);
  }
  assert.match(panel, /千牛[\s\S]*需重新登录[\s\S]*Edge 146 · 取数桥/);
  assert.match(panel, /淘宝官网[\s\S]*Chrome 158 · 取数桥/);
  assert.match(panel, /Chrome · 直读/);
  assert.doesNotMatch(panel, /<script>/);
  const empty = ui.platformCheckPanel(snapshot, "另一家店", links);
  assert.doesNotMatch(empty, /Chrome|Edge|登录有效/);
  assert.equal(empty.match(/>待检测</g).length, 4);
});

test("only the tested shop card owns the four platform checks and shared login", async () => {
  const stamp = "2026-12-17T13:45:21+08:00";
  const platform = { ok: true, summary: "登录有效", browser: "Chrome 159", method: "取数桥", checked_at: stamp };
  const last = {
    current_uid: "123", current_account: "当前店", current_logged_in: true, tested_account: { uid: "123" },
    saved_accounts: [{ name: "缓存店", uid: "456" }, { name: "当前店", uid: "123", active: true }],
    platform_checks: { shop: "当前店", checked_at: stamp, platforms: {
      alimama: platform, sycm: platform, qianniu: platform, taobao: platform,
    } },
  };
  const info = {
    current_platform: "macos", profiles: { macos: { mode: "extension" } },
    platforms_meta: { macos: { name: "macOS" } }, last_check: last,
    connections: {}, managed_browser: {}, builtin_browser: {},
    login_recovery: { enabled: true, shop: "当前店" },
  };
  const ui = app({ interactiveDom: true, fetchOverride: ({endpoint}) => ({
    ok: true, status: 200, json: async () => endpoint === "/api/auth/config" ? info : null,
  }) });
  ui.state.tab = "auth";
  ui.state.shop = "当前店";
  await ui.renderAuth();
  const html = ui.node("viewRoot").innerHTML;
  const cards = html.match(/<article class="[^"]*auth-account[^"]*">[\s\S]*?<\/article>/g);
  assert.equal(cards.length, 2);
  assert.doesNotMatch(cards.at(-1), /data-platform-check|Chrome 159|data-auth-action="shared"/);
  assert.equal(cards[0].match(/data-platform-check=/g).length, 4);
  assert.equal(cards[0].match(/Chrome 159 · 取数桥/g).length, 1);
  assert.match(cards[0], /上次检测 .*13:45/);
  assert.match(html, /<details class="auth-config">[\s\S]*data-auth-action="shared"/);
  assert.match(html, /<details class="auth-cached">[\s\S]*缓存店/);
  assert.doesNotMatch(cards[0], /auth-account-platforms/);
  assert.equal(html.match(/auth-platform-panel/g).length, 1);
  assert.doesNotMatch(html, /authQianniuBtn|reviewBindDialog/);
  info.connections.sycm = { ok: false, category: "login", checked_at: "2026-12-17T14:20:00+08:00" };
  await ui.renderAuth();
  assert.match(ui.node("viewRoot").innerHTML, /data-platform-check="sycm"[\s\S]*?>登录失效</);
  ui.state.shop = "另一店";
  await ui.renderAuth();
  assert.doesNotMatch(ui.node("viewRoot").innerHTML, /data-platform-check|Chrome 159/);
  ui.state.shop = "当前店";
  last.tested_account.uid = "456";
  await ui.renderAuth();
  assert.doesNotMatch(ui.node("viewRoot").innerHTML, /data-platform-check|Chrome 159/);
});

test("system tabs show saved four-platform history without borrowing local actions or status", async () => {
  const profiles = { macos: { mode: "extension" }, windows: { mode: "extension" }, linux: { mode: "extension" } };
  const info = {
    current_platform: "macos", profiles, platforms_meta: { macos: {name:"Mac"}, windows: {name:"Windows"}, linux: {name:"NAS"} },
    connections: {}, managed_browser: {}, builtin_browser: {},
    login_recovery: { enabled: true, shop: "本机店" },
    platform_history: { windows: { shop: "另端店", checked_at: "2026-12-17T13:45:21+08:00",
      platforms: Object.fromEntries(["qianniu","taobao","sycm","alimama"].map(key =>
        [key, { ok: true, summary: "登录有效", browser: "Edge 152", method: "取数桥" }])) } },
  };
  const ui = app({ interactiveDom: true, fetchOverride: ({endpoint}) => ({
    ok: true, status: 200, json: async () => endpoint === "/api/auth/config" ? info : null,
  }) });
  ui.state.tab = "auth";
  ui.state.shop = "本机店";
  await ui.renderAuth();
  const view = ui.node("viewRoot");
  const select = (system) => view.querySelector('[data-platform="' + system + '"]').onclick();
  assert.doesNotMatch(view.innerHTML, /Edge 152/);
  await select("windows");
  assert.match(view.innerHTML, /另端店/);
  assert.match(view.innerHTML, /Edge 152 · 取数桥/);
  assert.equal(view.innerHTML.match(/data-platform-check=/g).length, 4);
  assert.doesNotMatch(view.innerHTML, /<a class="auth-platform"|data-auth-action="shared"/);
  await select("linux");
  assert.doesNotMatch(view.innerHTML, /另端店|Edge 152|data-platform-check|data-auth-action="shared"/);
  await select("macos");
  assert.doesNotMatch(view.innerHTML, /Edge 152/);
  assert.match(view.innerHTML, /data-auth-action="shared"/);
});

test("Mac task queue: review_ai terminal event refreshes the active review list, badge and pagination (no manual click)", async () => {
  const events = new Map();
  let listCalls = 0;
  let phase = "before";
  const ui = app({
    interactiveDom: true,
    appWindow: {
      addEventListener: (type, fn) => events.set(type, fn),
      MiaoTasks: { refresh() {}, clearError() {}, reportError() {} },
    },
    watched: [{ item_id: "1001", title: "纯棉T恤", alias: "T恤" }],
    fetchOverride: async ({ url, endpoint }) => {
      if (endpoint !== "/api/reviews") return null;
      listCalls += 1;
      const items = phase === "before"
        ? [{ feed_id: "p_1", rate_type: "main", item_id: "1001", alert_reason: "pending", sentiment: "pending", content: "还没识别", occurred_at: "2026-12-15 10:00", handled: false }]
        : [{ feed_id: "p_1", rate_type: "main", item_id: "1001", alert_reason: "non_positive", sentiment: "non_positive", content: "还没识别", occurred_at: "2026-12-15 10:00", handled: false }];
      const counts = phase === "before"
        ? { unhandled_actionable: 1, unhandled_pending: 1, unhandled_non_positive: 0 }
        : { unhandled_actionable: 1, unhandled_pending: 0, unhandled_non_positive: 1 };
      return {
        ok: true, status: 200, json: async () => ({
          shop: "测试店铺", items, next_cursor: "page2",
          sync: { running: false, enabled: true, last_sync_at: "2026-12-15 11:00", bound: true },
          counts,
        }),
      };
    },
  });
  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";
  ui.state.reviewsFilter = "pending";
  await ui.renderWatchedReviews();
  const before = listCalls;
  assert.match(ui.html(), /还没识别/);

  // The queued AI re-classify completes in the background: terminal event carries kind=review_ai
  phase = "after";
  events.get("miao:tasks-terminal")({ detail: { epoch: "e1", seq: 1, delta: 1, last: { id: "t1", kind: "review_ai", state: "done", name: "评价补识别" } } });
  await ui.flushNextTimer(400);
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));

  assert.ok(listCalls > before, "terminal event refreshed the review list from the server");
  // 旧筛选「待识别」会把新判出的非正面挡住 → 自动切到「非正面」立即可见，且徽标同步
  assert.equal(ui.state.reviewsFilter, "negative");
  assert.match(ui.html(), /data-review-card="p_1"[\s\S]*?AI判定 · 非正面/);
  assert.equal(ui.node("reviewsNavBadge").textContent, "1");
  assert.ok(ui.toasts.some((t) => t.html.includes("非正面评价")));
});

test("Mac task queue: non-review terminal keeps the refresh hint and never refetches the review list on other tabs", async () => {
  const events = new Map();
  let reviewCalls = 0;
  const ui = app({
    interactiveDom: true,
    appWindow: {
      addEventListener: (type, fn) => events.set(type, fn),
      MiaoTasks: { refresh() {}, clearError() {}, reportError() {} },
    },
    watched: [{ item_id: "1001", title: "纯棉T恤", alias: "T恤" }],
    reviews: {
      shop: "测试店铺",
      items: [{ feed_id: "p_1", rate_type: "main", item_id: "1001", alert_reason: "non_positive", sentiment: "non_positive", content: "某条评价", occurred_at: "2026-12-15 10:00", handled: false }],
      next_cursor: null,
      sync: { running: false, enabled: true, bound: true, last_sync_at: "2026-12-15 11:00" },
      counts: { unhandled_actionable: 1, unhandled_non_positive: 1 },
    },
    fetchOverride: async ({ endpoint }) => {
      if (endpoint === "/api/reviews") reviewCalls += 1;
      return null;
    },
  });
  ui.state.shop = "测试店铺";
  ui.state.tab = "watched_reviews";
  await ui.renderWatchedReviews();
  const callsAtStart = reviewCalls;

  // review_fetch finished while user is on another tab → only nav badge refresh, page not rebuilt
  ui.state.tab = "watched";
  events.get("miao:tasks-terminal")({ detail: { epoch: "e1", seq: 1, delta: 1, last: { id: "t1", kind: "review_fetch", state: "done", name: "评价采集" } } });
  await ui.flushNextTimer(400);
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  // Only badge call (limit=1) was made; no list re-render happened.
  assert.equal(reviewCalls - callsAtStart, 1);

  // Unrelated task kinds leave the old hint intact
  events.get("miao:tasks-terminal")({ detail: { epoch: "e1", seq: 2, delta: 1, last: { id: "t2", kind: "sync", state: "done", name: "实时采集" } } });
  await ui.flushNextTimer(400);
  assert.ok(ui.toasts.some((t) => t.html.includes("有新任务结果，可点刷新查看")));
});

test("review_ai terminal refresh is shop-safe: a response for the previous shop never paints after shop switch", async () => {
  const events = new Map();
  let resolveStale = null;
  let staleFirst = true;
  const ui = app({
    interactiveDom: true,
    appWindow: {
      addEventListener: (type, fn) => events.set(type, fn),
      MiaoTasks: { refresh() {}, clearError() {}, reportError() {} },
    },
    watched: [{ item_id: "1001", title: "纯棉T恤", alias: "T恤" }],
    fetchOverride: async ({ url, endpoint }) => {
      if (endpoint !== "/api/reviews") return null;
      const shop = new URL(url, "http://localhost").searchParams.get("shop");
      if (shop === "A店" && staleFirst) {
        staleFirst = false;
        return {
          ok: true, status: 200, json: async () => ({
            shop: "A店", items: [{ feed_id: "a_1", rate_type: "main", item_id: "1001", alert_reason: "non_positive", sentiment: "non_positive", content: "A店非正面不串店", occurred_at: "2026-12-15 10:00", handled: false }],
            next_cursor: null, sync: { running: false, enabled: true, bound: true, last_sync_at: "2026-12-15 10:00" },
            counts: { unhandled_actionable: 1, unhandled_non_positive: 1 },
          }),
        };
      }
      if (shop === "B店") {
        return {
          ok: true, status: 200, json: async () => ({
            shop: "B店", items: [{ feed_id: "b_1", rate_type: "main", item_id: "1001", alert_reason: "non_positive", sentiment: "non_positive", content: "B店自己的评价", occurred_at: "2026-12-15 09:00", handled: false }],
            next_cursor: null, sync: { running: false, enabled: true, bound: true, last_sync_at: "2026-12-15 09:00" },
            counts: { unhandled_actionable: 1, unhandled_non_positive: 1 },
          }),
        };
      }
      return { ok: true, status: 200, json: async () => ({ shop, items: [], next_cursor: null, sync: { running: false, enabled: true, bound: true }, counts: { unhandled_actionable: 0 } }) };
    },
  });
  ui.state.shop = "A店";
  ui.state.tab = "watched_reviews";
  await ui.renderWatchedReviews();
  assert.match(ui.html(), /A店非正面不串店/);

  // Terminal event triggers a refresh for A店, but before it resolves the user switches shop to B店
  events.get("miao:tasks-terminal")({ detail: { epoch: "e1", seq: 1, delta: 1, last: { id: "t1", kind: "review_ai", state: "done", name: "评价补识别" } } });
  ui.state.shop = "B店";
  await ui.renderWatchedReviews();
  await ui.flushNextTimer(400);
  await new Promise((r) => setImmediate(r));
  await new Promise((r) => setImmediate(r));
  assert.match(ui.html(), /B店自己的评价/);
  assert.doesNotMatch(ui.html(), /A店非正面不串店/);
});

test("sidebar index.html places 买家秀 under 素材管理 nav-group and renders review_assets inside it", async () => {
  const html = fs.readFileSync(path.join(__dirname, "../web/index.html"), "utf8");
  const watchedEnd = html.indexOf('data-tab="watched_reviews"');
  const groupIdx = html.indexOf('id="assetsNavGroup"');
  const toggleIdx = html.indexOf('id="assetsGroupToggle"');
  const itemIdx = html.indexOf('data-tab="review_assets"');
  const abIdx = html.indexOf('data-tab="ab_test"');
  assert.ok(watchedEnd > 0 && groupIdx > watchedEnd && toggleIdx > groupIdx && itemIdx > toggleIdx && abIdx > itemIdx);
  assert.match(html, /id="assetsNavGroup"[\s\S]*?id="assetsGroupToggle"[\s\S]*?素材管理[\s\S]*?data-tab="review_assets"[\s\S]*?买家秀/);
  assert.doesNotMatch(html, /<nav[\s\S]*?评价素材库[\s\S]*?<\/nav>/);

  assert.match(source, /review_assets:\s*"素材管理 · 买家秀"/);
  assert.match(source, /querySelectorAll\("\.nav-group-head"\)/);
  assert.match(source, /closest\("\.nav-group"\)\?\.classList\.add\("open"\)/);

  const ui = app({
    interactiveDom: true,
    fetchOverride: ({ endpoint }) => {
      if (!endpoint.startsWith("/api/review_assets")) return null;
      return {
        ok: true,
        status: 200,
        json: async () => ({
          assets: [],
          total: 0,
          all_total: 0,
          used_total: 0,
          unused_total: 0,
          copy_empty_total: 0,
          products: [],
          display_forms: [],
          links: [],
          template: "{链接编号}_{商品简称}_{序号}",
        }),
      };
    },
  });
  ui.state.tab = "review_assets";
  await ui.renderActiveTab();
  assert.equal(ui.node("pageTitle").textContent, "素材管理 · 买家秀");
  assert.match(ui.html(), /id="raModeSeg"[\s\S]*?买家秀素材库/);
});

test("account center competitor buyer: browser login, hide sync, coverage, label, clear and capability table stay local-only", async () => {
  const coverage = {
    item_id: "1088705488446",
    captured_at: "2026-12-19T08:30:00+08:00",
    main_images_1x1: 3,
    main_images_3x4: 2,
    main_video: true,
    skus: 4,
    sku_images: 3,
    sku_prices: 4,
    sku_sale_prices: 2,
  };
  const unconfigured = {
    binding: { instance_id: "", label: "", status: "unconfigured", verified_at: null, last_error: null },
    coverage: null,
  };
  let buyerState = unconfigured;
  let browser = {
    role: "buyer",
    supported: true,
    config: { enabled: false, idle_release: true, idle_minutes: 10, bind_instance: "" },
    extension_installed: true,
    extension_enabled: true,
    extension_auto_loaded: false,
    cft: null,
    detected_instance_id: "",
    effective_binding: "",
    running: false,
    visible: false,
    last_error: "",
  };
  const posts = [];
  const ui = app({
    interactiveDom: true,
    fetchOverride: ({ endpoint, method, body }) => {
      if (endpoint === "/api/auth/config") {
        return { ok: true, status: 200, json: async () => ({
          current_platform: "macos", profiles: { macos: { mode: "extension" } },
          platforms_meta: { macos: { name: "macOS" } }, connections: {}, last_check: {},
          managed_browser: {}, builtin_browser: {},
        }) };
      }
      if (endpoint === "/api/system/status" || endpoint === "/api/auth/status") {
        return { ok: true, status: 200, json: async () => null };
      }
      if (endpoint === "/api/auth/competitor-buyer" && method === "GET") {
        return { ok: true, status: 200, json: async () => buyerState };
      }
      if (endpoint === "/api/browser/status" && method === "GET") {
        return { ok: true, status: 200, json: async () => browser };
      }
      if (endpoint === "/api/browser/action" && method === "POST") {
        if (body.action === "login") {
          browser = { ...browser, running: true, visible: true };
          return { ok: true, status: 200, json: async () => ({ ok: true, message: "已打开买家登录窗口", status: browser }) };
        }
        if (body.action === "hide") {
          assert.deepEqual(body, { role: "buyer", action: "hide", enable: true, sync_binding: true });
          buyerState = {
            binding: {
              instance_id: "buyer-inst-2",
              label: "买家小号 A",
              profile_key: "a".repeat(32),
              uid_masked: "42…0506",
              status: "verified",
              verified_at: "2026-12-19T09:00:00+08:00",
              last_error: null,
            },
            coverage,
          };
          browser = {
            ...browser,
            config: { ...browser.config, enabled: true },
            running: false,
            visible: false,
            effective_binding: "buyer-inst-2",
          };
          return { ok: true, status: 200, json: async () => ({
            ok: true, message: "已切回后台", binding_synced: true, buyer: buyerState, status: browser,
          }) };
        }
        return { ok: true, status: 200, json: async () => ({ ok: true, status: browser }) };
      }
      if (endpoint === "/api/auth/competitor-buyer" && method === "POST") {
        posts.push(body);
        if (body.buyer_instance === "") {
          buyerState = unconfigured;
        } else {
          buyerState = { ...buyerState, binding: { ...buyerState.binding, label: body.buyer_label } };
        }
        return { ok: true, status: 200, json: async () => ({ ok: true, ...buyerState }) };
      }
      return null;
    },
  });
  ui.state.tab = "auth";
  await ui.renderAuth();
  const view = ui.node("viewRoot");
  const card = view.querySelector("#competitorBuyerCard");
  assert.ok(card, "competitor buyer card exists");
  const initial = ui.html();
  assert.match(initial, /竞品监控 · 淘宝商品页/);
  assert.match(initial, /尚未绑定买家账号/);
  assert.match(initial, /data-buyer-browser-action="login"[^>]*>打开浏览器登录/);
  assert.doesNotMatch(initial, /发现买家账号|手动填写实例 ID|data-cb-discover|data-cb-manual|data-cb-instance|保存并核验|无感后台浏览器（隔离 Profile）/);
  assert.match(initial, /各渠道可取数据/);
  assert.match(initial, /实际可取字段取决于账号权限和页面返回/);
  assert.equal(initial.match(/data-capability="/g).length, 5);
  for (const [id, name, role, fields] of [
    ["sycm", "生意参谋", "店铺账号", "SKU 销量"],
    ["alimama", "万相台", "店铺账号", "直接成交与总归因成交"],
    ["qianniu", "千牛后台", "店铺账号", "评价、追评、图片和视频"],
    ["taobao", "淘宝官网", "官网登录", "公开评价"],
    ["buyer", "淘宝商品页", "个人账号", "券后价、详情图变化"],
  ]) {
    const row = initial.split(`data-capability="${id}"`)[1]?.split("</tr>")[0];
    for (const value of [name, role, fields, "使用条件"]) assert.ok(row?.includes(value), id + " lists " + value);
  }
  assert.ok(initial.lastIndexOf('id="accountCapabilityTable"') > initial.lastIndexOf('id="authView"'));
  assert.ok(initial.lastIndexOf('id="accountCapabilityTable"') > initial.lastIndexOf("auth-check-record"));
  assert.ok(ui.requests.every((request) =>
    ["/api/auth/config", "/api/system/status", "/api/browser/status",
      "/api/auth/competitor-buyer", "/api/auth/sources"].includes(request.endpoint)));
  assert.match(initial, /data-capability-live>暂无实测记录</);

  // Unbound first use only opens the built-in browser; no discovery or instance selection exists.
  await card.querySelector('[data-buyer-browser-action="login"]').onclick();
  assert.match(card.innerHTML, /浏览器窗口已打开，完成登录后点击「我已登录完成」/);
  assert.doesNotMatch(card.innerHTML, /下方按钮/);
  assert.match(card.innerHTML, /data-buyer-browser-action="hide"[^>]*>我已登录完成/);
  assert.equal(posts.length, 0);

  // Completing login hides the browser and syncs the verified binding, coverage and capability summary.
  await card.querySelector('[data-buyer-browser-action="hide"]').onclick();
  assert.ok(ui.requests.some((request) =>
    request.endpoint === "/api/browser/action" && request.method === "POST" && request.body.sync_binding === true));
  const saved = card.innerHTML;
  assert.match(saved, /data-cb-status>已就绪</);
  assert.match(saved, /买家小号 A/);
  assert.match(saved, /42…0506/);
  assert.match(saved, /上次核验 2026-12-19 09:00:00/);
  assert.match(saved, /商品 1088705488446/);
  assert.match(saved, /1:1 主图[\s\S]*?3 张/);
  assert.match(saved, /3:4 主图[\s\S]*?2 张/);
  assert.match(saved, /主视频[\s\S]*?有/);
  assert.match(saved, /SKU[\s\S]*?4 个/);
  assert.match(saved, /SKU 图[\s\S]*?3 张/);
  assert.match(saved, /优惠前价[\s\S]*?4 项/);
  assert.match(saved, /券后价[\s\S]*?2 项/);
  assert.match(saved, /已登录并完成核验，后续将在后台自动运行/);
  assert.doesNotMatch(saved, /buyer-inst-2|浏览器实例|data-cb-discover|data-cb-manual/);
  assert.match(view.querySelector("[data-capability-live]").textContent, /最近实测 2026-12-19 08:30:00/);
  assert.match(view.querySelector("[data-capability-live]").textContent, /1:1 3 张/);

  // Label management posts only the existing binding and label, never the instance id in the UI.
  const note = card.querySelector("[data-cb-label]");
  note.value = "买家小号 A2";
  note.oninput();
  await card.querySelector("[data-cb-save]").onclick();
  assert.deepEqual(posts.at(-1), { buyer_instance: "buyer-inst-2", buyer_label: "买家小号 A2" });
  assert.match(card.innerHTML, /买家小号 A2/);
  assert.doesNotMatch(card.innerHTML, /buyer-inst-2|浏览器实例/);

  // Clearing sends the explicit empty instance and resets the card and coverage.
  await card.querySelector("[data-cb-clear]").onclick();
  assert.deepEqual(posts.at(-1), { buyer_instance: "" });
  assert.match(card.innerHTML, /尚未绑定买家账号/);
  assert.match(card.innerHTML, /已清空买家账号绑定/);
  assert.doesNotMatch(card.innerHTML, /cb-current is-bound|data-cb-clear|data-cb-reverify/);
  assert.match(view.querySelector("[data-capability-live]").textContent, /暂无实测记录/);
});

test("competitor buyer errors are Chinese, and other system previews neither expose local controls nor write local config", async () => {
  const buyerState = {
    binding: { instance_id: "", label: "", status: "unconfigured", verified_at: null, last_error: null },
    coverage: null,
  };
  let browser = {
    role: "buyer",
    supported: true,
    config: { enabled: true, idle_release: true, idle_minutes: 10, bind_instance: "" },
    extension_installed: true,
    extension_enabled: true,
    extension_auto_loaded: false,
    cft: null,
    detected_instance_id: "",
    effective_binding: "",
    running: false,
    visible: false,
    last_error: "",
  };
  let hideResult = {
    ok: true, binding_synced: false, binding_error_code: "not_logged_in",
    binding_error: "not_logged_in", status: { ...browser, running: false, visible: false },
  };
  const ui = app({
    interactiveDom: true,
    fetchOverride: ({ endpoint, method, body }) => {
      if (endpoint === "/api/auth/config") {
        return { ok: true, status: 200, json: async () => ({
          current_platform: "macos", profiles: { macos: { mode: "extension" }, windows: { mode: "extension" } },
          platforms_meta: { macos: { name: "macOS" }, windows: { name: "Windows" } },
          connections: {}, last_check: {}, managed_browser: {}, builtin_browser: {},
          platform_history: { windows: { shop: "另端店", checked_at: "2026-12-17T13:45:21+08:00",
            platforms: Object.fromEntries(["qianniu", "taobao", "sycm", "alimama"].map((key) =>
              [key, { ok: true, summary: "登录有效", browser: "Edge 152", method: "取数桥" }])) } },
        }) };
      }
      if (endpoint === "/api/system/status" || endpoint === "/api/auth/status") {
        return { ok: true, status: 200, json: async () => null };
      }
      if (endpoint === "/api/auth/competitor-buyer" && method === "GET") {
        return { ok: true, status: 200, json: async () => buyerState };
      }
      if (endpoint === "/api/browser/status" && method === "GET") {
        return { ok: true, status: 200, json: async () => browser };
      }
      if (endpoint === "/api/browser/action" && method === "POST") {
        if (body.action === "login") {
          browser = { ...browser, running: true, visible: true };
          return { ok: true, status: 200, json: async () => ({
            ok: true, message: "已打开买家登录窗口", status: browser,
          }) };
        }
        browser = { ...browser, running: false, visible: false };
        return { ok: true, status: 200, json: async () => hideResult };
      }
      return null;
    },
  });
  ui.state.tab = "auth";
  await ui.renderAuth();
  const view = ui.node("viewRoot");
  const card = () => view.querySelector("#competitorBuyerCard");
  await card().querySelector('[data-buyer-browser-action="login"]').onclick();
  assert.match(card().innerHTML, /data-buyer-browser-action="hide"[^>]*>我已登录完成/);

  hideResult = {
    ok: true, binding_synced: false, binding_error_code: "not_logged_in",
    binding_error: "not_logged_in", status: { ...browser, running: false, visible: false },
  };
  await card().querySelector('[data-buyer-browser-action="hide"]').onclick();
  assert.match(card().innerHTML, /尚未在浏览器中完成登录，请重新打开浏览器窗口登录个人淘宝号后再点「我已登录完成」/);
  assert.doesNotMatch(card().innerHTML, /not_logged_in|实例 ID|发现买家账号|data-cb-manual/);

  hideResult = {
    ok: true, binding_synced: false, binding_error_code: "buyer_identity_conflict",
    binding_error: "buyer_identity_conflict", status: { ...browser, running: false, visible: false },
  };
  await card().querySelector('[data-buyer-browser-action="login"]').onclick();
  await card().querySelector('[data-buyer-browser-action="hide"]').onclick();
  assert.match(card().innerHTML, /该浏览器已用于店铺账号，请改用只登录个人淘宝号的浏览器窗口后再点「我已登录完成」/);
  assert.doesNotMatch(card().innerHTML, /buyer_identity_conflict|实例 ID|data-cb-manual/);

  const requestsBeforePreview = ui.requests.length;
  await view.querySelector('[data-platform="windows"]').onclick();
  const preview = ui.html();
  assert.match(preview, /另端店/);
  assert.match(preview, /Edge 152/);
  assert.match(preview, /仅本机配置/);
  assert.match(preview, /不会读取或修改本机配置/);
  assert.doesNotMatch(preview, /data-cb-discover|data-cb-save|data-cb-manual|data-cb-clear|data-cb-reverify|data-buyer-browser-action/);
  assert.match(preview, /各渠道可取数据/);
  assert.equal(preview.match(/data-capability="/g).length, 5);
  assert.match(preview, /data-capability="buyer"[\s\S]*详情图变化/);
  const previewRequests = ui.requests.slice(requestsBeforePreview);
  assert.equal(previewRequests.some((request) => request.endpoint === "/api/auth/competitor-buyer"), false);
  assert.equal(previewRequests.some((request) => request.method === "POST"), false);

  await view.querySelector('[data-platform="macos"]').onclick();
  assert.match(ui.html(), /data-buyer-browser-action="login"/);
  assert.match(ui.html(), /尚未绑定买家账号/);
});

test("paused competitor buyer status uses the last error in Chinese and hides an instance-equal fallback label", async () => {
  const ui = app({
    interactiveDom: true,
    fetchOverride: ({ endpoint }) => {
      if (endpoint === "/api/auth/config") {
        return { ok: true, status: 200, json: async () => ({
          current_platform: "macos", profiles: { macos: { mode: "extension" } },
          platforms_meta: { macos: { name: "macOS" } }, connections: {}, last_check: {},
          managed_browser: {}, builtin_browser: {},
        }) };
      }
      if (endpoint === "/api/system/status" || endpoint === "/api/auth/status") {
        return { ok: true, status: 200, json: async () => null };
      }
      if (endpoint === "/api/auth/competitor-buyer") {
        return { ok: true, status: 200, json: async () => ({
          binding: {
            instance_id: "5", label: "5", status: "paused",
            verified_at: "2026-12-18T10:00:00+08:00", last_error: "login",
          },
          coverage: null,
        }) };
      }
      return null;
    },
  });
  ui.state.tab = "auth";
  await ui.renderAuth();
  const html = ui.html();
  assert.match(html, /data-cb-status>需登录</);
  assert.match(html, /个人淘宝号登录已失效，请在新打开的浏览器窗口中重新登录/);
  assert.match(html, /data-buyer-browser-action="login"[^>]*>打开窗口重新登录/);
  assert.doesNotMatch(html, /实例 5|浏览器实例|data-cb-discover|data-cb-manual/);
  assert.match(html, /暂无竞品实测记录/);
  assert.doesNotMatch(html, /<strong>5<\/strong>/);
});

test("label save with a compatibility response and GET failure preserves existing verified evidence", async () => {
  const oldCoverage = {
    item_id: "12345678999",
    captured_at: "2026-12-19T09:00:00+08:00",
    skus: 7,
  };
  const oldState = {
    binding: {
      instance_id: "buyer-old", label: "旧买家", status: "verified",
      verified_at: "2026-12-18T10:00:00+08:00", last_error: null,
    },
    coverage: oldCoverage,
  };
  let saved = false;
  let getMode = "fail";
  const json = (data, status = 200) => ({ ok: status < 400, status, json: async () => data });
  const ui = app({
    interactiveDom: true,
    fetchOverride: ({ endpoint, method }) => {
      if (endpoint === "/api/auth/config") return json({
        current_platform: "macos", profiles: { macos: { mode: "extension" } },
        platforms_meta: { macos: { name: "macOS" } }, connections: {}, last_check: {},
        managed_browser: {}, builtin_browser: {},
      });
      if (endpoint === "/api/system/status" || endpoint === "/api/auth/status") return json(null);
      if (endpoint === "/api/auth/competitor-buyer" && method === "POST") {
        saved = true;
        // Compatibility projection only echoes the instance, with no binding/coverage.
        return json({ ok: true, buyer_instance: "buyer-old" });
      }
      if (endpoint === "/api/auth/competitor-buyer" && method === "GET") {
        if (!saved) return json(oldState);
        if (getMode === "fail") return json({ error: "读取失败" }, 503);
        if (getMode === "malformed") return json({ ok: true });
        return json({ ...oldState, binding: { ...oldState.binding, label: "新备注" } });
      }
      return null;
    },
  });
  ui.state.tab = "auth";
  await ui.renderAuth();
  const view = ui.node("viewRoot");
  const card = view.querySelector("#competitorBuyerCard");
  assert.match(ui.html(), /12345678999/);
  assert.match(ui.html(), /上次核验 2026-12-18 10:00:00/);
  const note = card.querySelector("[data-cb-label]");
  note.value = "新备注";
  note.oninput();
  await card.querySelector("[data-cb-save]").onclick();

  assert.match(card.innerHTML, /data-cb-status>已就绪</);
  assert.match(card.innerHTML, /新备注/);
  assert.match(card.innerHTML, /12345678999/);
  assert.match(card.innerHTML, /上次核验 2026-12-18 10:00:00/);
  assert.match(card.innerHTML, /已保存账号备注/);
  assert.doesNotMatch(card.innerHTML, /buyer-old|浏览器实例|data-cb-read-retry/);

  // A malformed GET is also not authoritative; the existing binding and evidence stay intact.
  getMode = "malformed";
  note.value = "再次保存";
  note.oninput();
  await card.querySelector("[data-cb-save]").onclick();
  assert.match(card.innerHTML, /data-cb-status>已就绪</);
  assert.match(card.innerHTML, /12345678999/);
  assert.match(card.innerHTML, /2026-12-18 10:00:00/);
  assert.doesNotMatch(card.innerHTML, /buyer-old|浏览器实例|data-cb-read-retry/);
});

test("same-instance compatibility empty response is not authoritative", async () => {
  const oldCoverage = {
    item_id: "12345678999",
    captured_at: "2026-12-19T09:00:00+08:00",
    skus: 7,
  };
  const oldState = {
    binding: {
      instance_id: "buyer-same", label: "同一实例旧账号", status: "verified",
      verified_at: "2026-12-18T10:00:00+08:00", last_error: null,
    },
    coverage: oldCoverage,
  };
  let saved = false;
  const json = (data, status = 200) => ({ ok: status < 400, status, json: async () => data });
  const ui = app({
    interactiveDom: true,
    fetchOverride: ({ endpoint, method }) => {
      if (endpoint === "/api/auth/config") return json({
        current_platform: "macos", profiles: { macos: { mode: "extension" } },
        platforms_meta: { macos: { name: "macOS" } }, connections: {}, last_check: {},
        managed_browser: {}, builtin_browser: {},
      });
      if (endpoint === "/api/system/status" || endpoint === "/api/auth/status") return json(null);
      if (endpoint === "/api/auth/competitor-buyer" && method === "POST") {
        saved = true;
        // Compatibility projection only returns the instance, with no binding/coverage.
        return json({ ok: true, buyer_instance: "buyer-same" });
      }
      if (endpoint === "/api/auth/competitor-buyer" && method === "GET") {
        if (saved) return json({ error: "读取失败" }, 503);
        return json(oldState);
      }
      return null;
    },
  });
  ui.state.tab = "auth";
  await ui.renderAuth();
  const view = ui.node("viewRoot");
  const card = view.querySelector("#competitorBuyerCard");
  assert.match(ui.html(), /12345678999/);
  const note = card.querySelector("[data-cb-label]");
  note.value = "新备注";
  note.oninput();
  await card.querySelector("[data-cb-save]").onclick();
  assert.match(card.innerHTML, /data-cb-status>已就绪</);
  assert.match(card.innerHTML, /新备注/);
  assert.match(card.innerHTML, /12345678999/);
  assert.match(card.innerHTML, /2026-12-18 10:00:00/);
  assert.match(card.innerHTML, /已保存账号备注/);
  assert.doesNotMatch(card.innerHTML, /buyer-same|浏览器实例|data-cb-read-retry/);
});

test("full POST label projection remains authoritative when the follow-up GET fails", async () => {
  const oldState = {
    binding: {
      instance_id: "buyer-old", label: "旧买家", status: "verified",
      verified_at: "2026-12-18T10:00:00+08:00", last_error: null,
    },
    coverage: { item_id: "12345678999", captured_at: "2026-12-19T09:00:00+08:00", skus: 7 },
  };
  const newCoverage = { item_id: "1088705488446", captured_at: "2026-12-19T09:30:00+08:00", skus: 4 };
  const newBinding = {
    instance_id: "buyer-old", label: "新买家", status: "verified",
    verified_at: "2026-12-19T09:30:00+08:00", last_error: null,
  };
  let saved = false;
  const json = (data, status = 200) => ({ ok: status < 400, status, json: async () => data });
  const ui = app({
    interactiveDom: true,
    fetchOverride: ({ endpoint, method }) => {
      if (endpoint === "/api/auth/config") return json({
        current_platform: "macos", profiles: { macos: { mode: "extension" } },
        platforms_meta: { macos: { name: "macOS" } }, connections: {}, last_check: {},
        managed_browser: {}, builtin_browser: {},
      });
      if (endpoint === "/api/system/status" || endpoint === "/api/auth/status") return json(null);
      if (endpoint === "/api/auth/competitor-buyer" && method === "POST") {
        saved = true;
        return json({ ok: true, binding: newBinding, coverage: newCoverage });
      }
      if (endpoint === "/api/auth/competitor-buyer" && method === "GET") {
        if (saved) return json({ error: "读取失败" }, 503);
        return json(oldState);
      }
      return null;
    },
  });
  ui.state.tab = "auth";
  await ui.renderAuth();
  const view = ui.node("viewRoot");
  const card = view.querySelector("#competitorBuyerCard");
  const note = card.querySelector("[data-cb-label]");
  note.value = "新买家";
  note.oninput();
  await card.querySelector("[data-cb-save]").onclick();
  assert.match(card.innerHTML, /data-cb-status>已就绪</);
  assert.match(card.innerHTML, /新买家/);
  assert.match(card.innerHTML, /商品 1088705488446/);
  assert.match(card.innerHTML, /上次核验 2026-12-19 09:30:00/);
  assert.doesNotMatch(card.innerHTML, /12345678999|buyer-old|浏览器实例|data-cb-read-retry/);
  assert.doesNotMatch(card.innerHTML, /2026-12-18 10:00:00/);
  assert.match(view.querySelector("[data-capability-live]").textContent, /商品 1088705488446/);
});

test("competitors page uses the unified competitor buyer endpoint and sends account edits to account & connections", () => {
  const competitorsSource = fs.readFileSync(path.join(__dirname, "../web/competitors.js"), "utf8");
  const appSource = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
  assert.doesNotMatch(competitorsSource, /\/api\/competitors\/config/);
  assert.match(competitorsSource, /\/api\/auth\/competitor-buyer/);
  assert.match(competitorsSource, /data-comp-go-auth/);
  assert.match(competitorsSource, /前往账号与连接/);
  assert.match(competitorsSource, /goAuth/);
  assert.match(appSource, /goAuth:\s*\(\)\s*=>\s*switchToTab\("auth"\)/);
  assert.doesNotMatch(competitorsSource, /compConfigForm|compBuyerInstance|data-comp-config-input/);
});

test("account cards keep seller platform failures separate from personal identity checks", async () => {
  const stamp = "2026-12-19T10:00:00+08:00";
  const ok = { ok: true, checked_at: stamp, status: "ok", summary: "登录有效" };
  const bridge = { ok: false, category: "bridge", checked_at: stamp };
  const info = {
    current_platform: "macos", profiles: { macos: { mode: "auto" } },
    platforms_meta: { macos: { name: "macOS" } }, managed_browser: {}, builtin_browser: {},
    shop_cache_label: "店铺采集", connections: { alimama: bridge, sycm: bridge },
    last_check: { current_account: "店铺甲", current_logged_in: true,
      saved_accounts: [{ name: "店铺甲", active: true, saved: false }] },
  };
  const binding = { instance_id: "2", label: "个人乙", verified_at: stamp, status: "verified", last_error: "parse_failed" };
  let readError = false;
  const json = (data, status = 200) => ({ ok: status === 200, status, json: async () => data });
  const ui = app({ interactiveDom: true, fetchOverride: ({ endpoint, method }) => {
    if (endpoint === "/api/auth/config") return json(info);
    if (endpoint === "/api/auth/competitor-buyer" && method === "GET") {
      return readError ? json({ error: "读取失败" }, 503) : json({ binding, coverage: null });
    }
    if (endpoint === "/api/auth/competitor-buyer/check" && method === "POST") {
      binding.last_error = "buyer_changed";
      return json({ ok: false, code: "buyer_changed", binding, coverage: null });
    }
    if (endpoint === "/api/auth/sources") return json({ platform: "macos", shops: [] });
    return json(null);
  } });
  ui.state.tab = "auth";
  await ui.renderAuth();
  assert.match(ui.html(), /data-shop-status[^>]*>取数桥未连接/);
  assert.match(ui.html(), /已配置缓存 · 店铺采集/);
  assert.doesNotMatch(ui.html(), /需重登|data-auth-action="relogin"|未缓存/);
  assert.match(ui.html(), /data-cb-status>已就绪/);
  assert.match(ui.html(), /上次采集 · 商品页面解析失败/);
  const buyer = ui.node("viewRoot").querySelector("#competitorBuyerCard");
  await buyer.querySelector("[data-cb-reverify]").onclick();
  assert.match(buyer.innerHTML, /data-cb-status>账号不符/);
  assert.doesNotMatch(buyer.innerHTML, /data-cb-status>已就绪|id="competitorBuyerCard"/);
  assert.deepEqual(ui.requests.filter(r => r.method === "POST").map(r => r.endpoint), ["/api/auth/competitor-buyer/check"]);
  info.connections = { alimama: ok, sycm: ok };
  info.last_check.platform_checks = { checked_at: stamp, platforms: {
    alimama: ok, sycm: ok, qianniu: { ok: false, status: "risk", summary: "需人工验证" }, taobao: ok,
  } };
  await ui.renderAuth();
  assert.match(ui.html(), /data-shop-status[^>]*>需人工验证/);
  assert.match(ui.html(), /data-cb-status>账号不符/);
  info.last_check.platform_checks.platforms.qianniu = ok;
  readError = true;
  await ui.renderAuth();
  assert.match(ui.html(), /data-shop-status[^>]*>上次检测正常/);
  assert.match(ui.html(), /data-cb-status>状态未知/);
  assert.doesNotMatch(ui.html(), /data-cb-status>已就绪/);
});

test("account cards show distinct masked IDs and only the avatars of their bound identities", async () => {
  const key = "a".repeat(32);
  const binding = { instance_id: "23", label: "个人号", verified_at: "2026-12-19T10:00:00+08:00",
    status: "verified", profile_key: key, uid_masked: "42…0506", avatar_url: "/api/auth/avatar?buyer=" + key };
  const seller = { active: true, name: "测试店", uid: "1234567890123", main_user_id: "876543210",
    avatar_uid: "876543210", avatar_url: "/api/auth/avatar?uid=876543210" };
  const info = { current_platform: "macos", profiles: { macos: { mode: "auto" } },
    platforms_meta: { macos: { name: "macOS" } }, managed_browser: {}, builtin_browser: {},
    connections: {}, last_check: { current_uid: seller.uid, current_logged_in: true, saved_accounts: [seller] } };
  const ui = app({ interactiveDom: true, fetchOverride: ({ endpoint }) => ({
    ok: true, status: 200, json: async () => endpoint === "/api/auth/config" ? info :
      endpoint === "/api/auth/competitor-buyer" ? { binding, coverage: null } : null,
  }) });
  ui.state.tab = "auth";
  await ui.renderAuth();
  assert.match(ui.html(), /主账号 ID [^]*87…3210[^]*操作员 ID [^]*12…0123/);
  assert.match(ui.html(), /淘宝 ID [^]*42…0506/);
  assert.doesNotMatch(ui.html(), /浏览器实例 23|实例 23|data-cb-manual/);
  assert.ok(ui.html().includes('src="' + seller.avatar_url + '"'));
  assert.ok(ui.html().includes('src="' + binding.avatar_url + '"'));
  assert.doesNotMatch(ui.html(), /1234567890123/);
  assert.ok(!ui.requests.some(r => r.endpoint.endsWith("/id")));
  binding.profile_key = "b".repeat(32);
  seller.avatar_url = "https://invalid.example/user.jpg";
  await ui.renderAuth();
  assert.doesNotMatch(ui.html(), /class="auth-avatar-img"|invalid.example/);
  assert.equal(ui.html().match(/class="auth-avatar-fallback"/g).length, 2);
});

test("multi-shop account sources render distinct master/operator UIDs, reliable avatars only, historical caveat and disabled state", async () => {
  const stamp = "2026-12-19T12:30:00+08:00";
  const info = {
    current_platform: "macos",
    profiles: { macos: { mode: "auto", shop: "店铺甲" } },
    platforms_meta: { macos: { name: "macOS" }, windows: { name: "Windows" } },
    managed_browser: {},
    builtin_browser: {},
    connections: {},
    last_check: {
      current_uid: "9988776655",
      current_logged_in: true,
      saved_accounts: [
        {
          name: "店铺甲",
          uid: "9988776655",
          main_user_id: "1122334455",
          avatar_uid: "1122334455",
          avatar_url: "/api/auth/avatar?uid=1122334455",
          active: true,
        },
        {
          name: "店铺乙操作员",
          uid: "7766554433",
          main_user_id: "2233445566",
          avatar_uid: "7766554433",
          avatar_url: "/api/auth/avatar?uid=7766554433",
          active: false,
        },
      ],
    },
  };
  const sourcesPayload = {
    platform: "macos",
    shops: [
      {
        shop: "店铺甲",
        shop_uid: "1122334455",
        operator_uid: "9988776655",
        instance_id: "inst-alpha",
        account_source_id: "src-alpha-1",
        version: 3,
        egress_profile_id: "default",
        enabled: true,
        verified_at: stamp,
        nickname: "甲店子账号",
        watched_count: 5,
      },
      {
        shop: "店铺乙",
        shop_uid: "2233445566",
        operator_uid: "2233445566",
        instance_id: "inst-beta",
        account_source_id: "src-beta-2",
        version: 2,
        egress_profile_id: "default",
        enabled: false,
        verified_at: stamp,
        nickname: "店铺乙",
        watched_count: 2,
        avatar_url: "https://untrusted.example/avatar.png",
      },
    ],
  };
  const json = (data, status = 200) => ({ ok: status === 200, status, json: async () => data });
  const ui = app({
    interactiveDom: true,
    fetchOverride: ({ endpoint }) => {
      if (endpoint === "/api/auth/config") return json(info);
      if (endpoint === "/api/auth/competitor-buyer") return json({ binding: { instance_id: "buyer-9" }, coverage: null });
      if (endpoint === "/api/auth/sources") return json(sourcesPayload);
      return json(null);
    },
  });
  ui.state.tab = "auth";
  await ui.renderAuth();
  assert.ok(ui.node("viewRoot").querySelector("#shopSourcesCard"), "renders #shopSourcesCard");
  const fullHtml = ui.html();
  const ssStart = fullHtml.indexOf('id="shopSourcesCard"');
  const ssEnd = fullHtml.indexOf("</section>", ssStart);
  const html = fullHtml.slice(ssStart, ssEnd);
  assert.match(html, /2 家/);
  assert.match(html, /店铺甲/);
  assert.match(html, /甲店子账号/);
  assert.match(html, /主号/);
  assert.match(html, /主账号 UID/);
  assert.match(html, /11…4455/);
  assert.match(html, /操作员/);
  assert.match(html, /操作员 UID/);
  assert.match(html, /99…6655/);
  assert.match(html, /子账号/);
  assert.doesNotMatch(html, /1122334455"[^>]*>1122334455|9988776655<\/span>/);
  assert.match(html, /关注 5 款/);
  assert.match(html, /非实时在线/);
  // Technical fields live inside collapsed <details class="ss-tech-details">
  assert.match(html, /<details class="ss-tech-details">[\s\S]*?<summary>连接详情<\/summary>[\s\S]*?inst-alpha[\s\S]*?来源 ID src-alpha-1[\s\S]*?版本 v3[\s\S]*?出口 default[\s\S]*?<\/details>/);
  assert.doesNotMatch(html, /<details class="ss-tech-details" open/);
  // Reliable avatar for 店铺甲 (matches main_user_id === shop_uid)
  assert.ok(html.includes('src="/api/auth/avatar?uid=1122334455"'));
  // Untrusted external avatar and mismatched operator avatar MUST be rejected
  assert.doesNotMatch(html, /untrusted\.example/);
  assert.doesNotMatch(html, /uid=7766554433/);
  // Disabled shop shows clear status, same-master label and no-fallback warning
  assert.match(html, /已停用/);
  assert.match(html, /同主账号/);
  assert.match(html, /不会自动改用其他账号/);
  assert.match(html, /重新启用/);
  assert.match(html, /关注 2 款/);
});

test("multi-shop account sources: bind add/reverify/disable follow exact contract, exclude buyer instance and show errors", async () => {
  const stamp = "2026-12-19T13:00:00+08:00";
  const info = {
    current_platform: "macos",
    profiles: { macos: { mode: "auto", shop: "店铺甲" } },
    platforms_meta: { macos: { name: "macOS" }, windows: { name: "Windows" } },
    managed_browser: { effective_binding: "seller-managed-1" },
    builtin_browser: {},
    connections: {},
    last_check: { saved_accounts: [] },
  };
  let sourcesPayload = {
    platform: "macos",
    shops: [
      {
        shop: "店铺甲",
        shop_uid: "1122334455",
        operator_uid: "1122334455",
        instance_id: "inst-a",
        account_source_id: "src-a",
        version: 2,
        egress_profile_id: "default",
        enabled: true,
        verified_at: stamp,
        nickname: "店铺甲",
        watched_count: 3,
      },
    ],
  };
  let postError = null;
  const json = (data, status = 200) => ({ ok: status >= 200 && status < 300, status, json: async () => data });
  const ui = app({
    interactiveDom: true,
    fetchOverride: ({ endpoint, method, body }) => {
      if (endpoint === "/api/auth/config") return json(info);
      if (endpoint === "/api/auth/competitor-buyer") {
        return json({ binding: { instance_id: "buyer-only-99", label: "买家号", status: "verified", verified_at: stamp }, coverage: null });
      }
      if (endpoint === "/api/auth/sources" && method === "GET") return json(sourcesPayload);
      if (endpoint === "/api/auth/sources" && method === "POST") {
        if (postError) return json({ error: postError.message, code: postError.code || "invalid" }, postError.status || 400);
        if (body.action === "bind") {
          const nextVersion = Number(body.expected_version) + 1;
          const nextRow = {
            shop: body.shop,
            shop_uid: body.shop_uid,
            operator_uid: "5544332211",
            instance_id: body.instance_id,
            account_source_id: `src-${body.shop}`,
            version: nextVersion,
            egress_profile_id: "default",
            enabled: true,
            verified_at: stamp,
            nickname: body.shop,
            watched_count: 1,
          };
          sourcesPayload = {
            platform: "macos",
            shops: [...sourcesPayload.shops.filter((s) => s.shop !== body.shop), nextRow],
          };
          return json(sourcesPayload);
        }
        if (body.action === "disable") {
          sourcesPayload = {
            platform: "macos",
            shops: sourcesPayload.shops.map((s) =>
              s.shop === body.shop ? { ...s, enabled: false, version: Number(body.expected_version) + 1 } : s),
          };
          return json(sourcesPayload);
        }
      }
      return json(null);
    },
  });
  ui.state.tab = "auth";
  await ui.renderAuth();
  const root = ui.node("viewRoot");
  const card = () => root.querySelector("#shopSourcesCard");

  // Open Add dialog: instance starts empty and never suggests competitor buyer instance
  card().querySelector("[data-ss-add]").onclick();
  const addDialog = root.children.at(-1);
  assert.ok(addDialog?.open, "add modal opens");
  const modalBody = addDialog.querySelector(".notify-modal-body");
  assert.doesNotMatch(modalBody.innerHTML, /buyer-only-99/);
  assert.match(modalBody.innerHTML, /inst-a/);
  assert.match(modalBody.innerHTML, /店铺全名/);
  assert.match(modalBody.innerHTML, /不要填操作员或备注昵称/);
  assert.match(modalBody.innerHTML, /bridge\.instance/);
  assert.doesNotMatch(modalBody.innerHTML, /expected_version/);
  assert.doesNotMatch(modalBody.innerHTML, /前端声称已核验/);
  assert.doesNotMatch(modalBody.innerHTML, /出口[:：]\s*default/);
  const form = modalBody.querySelector("#shopSourceBindForm");
  const shopInput = form.querySelector("#ssFormShop");
  const uidInput = form.querySelector("#ssFormShopUid");
  const instInput = form.querySelector("#ssFormInstance");
  const feedback = modalBody.querySelector("[data-auth-feedback]");
  assert.equal(instInput.value, "", "instance_id must start empty on add");

  // Validation rejects missing instance_id and non-numeric shop_uid
  shopInput.value = "新店铺乙";
  uidInput.value = "abc";
  instInput.value = "inst-new";
  await form.onsubmit({ preventDefault() {} });
  assert.match(feedback.textContent, /纯数字/);
  assert.equal(ui.requests.filter((r) => r.endpoint === "/api/auth/sources" && r.method === "POST").length, 0);

  uidInput.value = "3344556677";
  instInput.value = "bad instance";
  await form.onsubmit({ preventDefault() {} });
  assert.match(feedback.textContent, /实例 ID/);
  assert.equal(ui.requests.filter((r) => r.endpoint === "/api/auth/sources" && r.method === "POST").length, 0);

  // Valid dotted instance (e.g. bridge.instance) is accepted by client validation
  instInput.value = "bridge.instance";
  postError = { status: 400, message: "指定实例主账号不匹配，请核对后重试" };
  await form.onsubmit({ preventDefault() {} });
  assert.equal(addDialog.open, true);
  assert.match(feedback.textContent, /指定实例主账号不匹配/);
  const dottedPost = ui.requests.filter((r) => r.endpoint === "/api/auth/sources" && r.method === "POST").at(-1);
  assert.equal(dottedPost.body.instance_id, "bridge.instance");

  // Server failure stays visible and keeps dialog open
  instInput.value = "inst-new-2";
  postError = { status: 400, message: "指定实例主账号不匹配，请核对后重试" };
  await form.onsubmit({ preventDefault() {} });
  assert.equal(addDialog.open, true);
  assert.match(feedback.textContent, /指定实例主账号不匹配/);

  // Valid bind succeeds with exact contract payload (no verified flag or credentials)
  postError = null;
  await form.onsubmit({ preventDefault() {} });
  const addPost = ui.requests.filter((r) => r.endpoint === "/api/auth/sources" && r.method === "POST").at(-1);
  assert.deepEqual(addPost.body, {
    action: "bind",
    shop: "新店铺乙",
    shop_uid: "3344556677",
    instance_id: "inst-new-2",
    expected_version: 0,
  });
  assert.equal(addDialog.open, false);
  assert.match(root.innerHTML, /新店铺乙/);
  assert.match(root.innerHTML, /55…2211/);

  // Re-verify existing shop sends current expected_version without exposing it in UI
  card().querySelector('[data-ss-reverify="0"]').onclick();
  const reverifyDialog = root.children.at(-1);
  const rvBody = reverifyDialog.querySelector(".notify-modal-body");
  const rvForm = rvBody.querySelector("#shopSourceBindForm");
  assert.doesNotMatch(rvBody.innerHTML, /expected_version/);
  rvForm.querySelector("#ssFormInstance").value = "inst-a-v2";
  await rvForm.onsubmit({ preventDefault() {} });
  const rvPost = ui.requests.filter((r) => r.endpoint === "/api/auth/sources" && r.method === "POST").at(-1);
  assert.deepEqual(rvPost.body, {
    action: "bind",
    shop: "店铺甲",
    shop_uid: "1122334455",
    instance_id: "inst-a-v2",
    expected_version: 2,
  });

  // Disable failure keeps enabled state and displays visible alert
  postError = { status: 409, message: "版本已变化，请刷新后再停用" };
  await card().querySelector('[data-ss-disable="0"]').onclick();
  assert.match(root.innerHTML, /版本已变化/);
  assert.match(root.innerHTML, /已启用/);

  // Disable success sends exact payload with incremented version
  postError = null;
  await card().querySelector('[data-ss-disable="0"]').onclick();
  const disPost = ui.requests.filter((r) => r.endpoint === "/api/auth/sources" && r.method === "POST").at(-1);
  assert.deepEqual(disPost.body, {
    action: "disable",
    shop: "新店铺乙",
    expected_version: 1,
  });
  assert.match(root.innerHTML, /已停用/);
});

test("multi-shop account sources: non-local preview is read-only and unavailable API preserves original page", async () => {
  const info = {
    current_platform: "macos",
    profiles: { macos: { mode: "auto" }, windows: { mode: "extension" } },
    platforms_meta: { macos: { name: "macOS" }, windows: { name: "Windows" } },
    managed_browser: {},
    builtin_browser: {},
    connections: {},
    last_check: { current_account: "原店铺", current_logged_in: true, saved_accounts: [{ name: "原店铺", active: true }] },
  };
  let sourcesStatus = 404;
  let sourcesBody = { bad: true };
  const json = (data, status = 200) => ({ ok: status >= 200 && status < 300, status, json: async () => data });
  const ui = app({
    interactiveDom: true,
    fetchOverride: ({ endpoint }) => {
      if (endpoint === "/api/auth/config") return json(info);
      if (endpoint === "/api/auth/competitor-buyer") return json({ binding: {}, coverage: null });
      if (endpoint === "/api/auth/sources") {
        return sourcesStatus === 404 ? json({ error: "Not Found" }, 404) : json(sourcesBody, 200);
      }
      return json(null);
    },
  });
  ui.state.tab = "auth";
  await ui.renderAuth();
  const html = ui.html();
  // Original auth page sections remain intact when /api/auth/sources returns 404
  assert.match(html, /id="authView"/);
  assert.match(html, /原店铺/);
  assert.match(html, /id="competitorBuyerCard"/);
  assert.match(html, /id="accountCapabilityTable"/);
  assert.match(html, /接口不可用/);
  assert.match(html, /不会视为未绑定/);
  assert.match(html, /保留原页面/);
  assert.doesNotMatch(html, /data-ss-add|data-ss-disable|data-ss-reverify/);

  // Malformed 200 payload is treated as query failure, NEVER as unbound
  sourcesStatus = 200;
  await ui.renderAuth();
  assert.match(ui.html(), /授权查询失败/);
  assert.match(ui.html(), /不能视为未绑定|不会视为未绑定/);
  assert.doesNotMatch(ui.html(), /暂无多店授权记录/);

  // Non-local OS preview does not fetch /api/auth/sources or show multi-shop controls
  ui.requests.length = 0;
  const winTab = ui.node("viewRoot").querySelector('[data-platform="windows"]');
  await winTab.onclick();
  assert.ok(!ui.requests.some((r) => r.endpoint === "/api/auth/sources"));
  assert.doesNotMatch(ui.html(), /class="auth-sources"|data-ss-add|data-ss-disable|data-ss-reverify/);

  // Single-shop local mode (0 multi-shop bindings) hides multi-shop section & add-account button
  sourcesStatus = 200;
  sourcesBody = { platform: "macos", shops: [] };
  const macTab = ui.node("viewRoot").querySelector('[data-platform="macos"]');
  await macTab.onclick();
  assert.doesNotMatch(ui.html(), /class="auth-sources"|data-auth-action="add"/);
});

test("watched page and add-watch flow show owning shop and honest backend account state (bound, disabled, legacy, unavailable)", async () => {
  const stamp = "2026-12-19T14:00:00+08:00";
  let sourcesResp = {
    status: 200,
    data: {
      platform: "macos",
      shops: [
        {
          shop: "A店",
          shop_uid: "1122334455",
          operator_uid: "9988776655",
          instance_id: "inst-a",
          account_source_id: "src-a",
          version: 4,
          egress_profile_id: "default",
          enabled: true,
          verified_at: stamp,
          nickname: "A店运营",
          watched_count: 1,
        },
        {
          shop: "B店",
          shop_uid: "2233445566",
          operator_uid: "2233445566",
          instance_id: "inst-b",
          account_source_id: "src-b",
          version: 2,
          egress_profile_id: "default",
          enabled: false,
          verified_at: stamp,
          nickname: "B店",
          watched_count: 1,
        },
      ],
    },
  };
  let currentShop = "A店";
  const ui = app({
    interactiveDom: true,
    fetchOverride: ({ endpoint }) => {
      if (endpoint === "/api/auth/sources") {
        return { ok: sourcesResp.status === 200, status: sourcesResp.status, json: async () => sourcesResp.data };
      }
      if (endpoint === "/api/watched") {
        return { ok: true, status: 200, json: async () => ({ shop: currentShop, items: [], candidates: [] }) };
      }
      if (endpoint === "/api/hourly") {
        return { ok: true, status: 200, json: async () => ({ shop: currentShop, link_hourly_board: [], report_date: "2026-12-19" }) };
      }
      if (endpoint === "/api/jobs") {
        return { ok: true, status: 200, json: async () => ({ jobs: [], capabilities: [], scheduler: {} }) };
      }
      if (endpoint === "/api/sync/status") {
        return { ok: true, status: 200, json: async () => ({ runs: [] }) };
      }
      return null;
    },
  });

  // 1. Bound & enabled shop
  ui.state.shop = "A店";
  await ui.renderWatched();
  assert.match(ui.html(), /所属店铺：<strong>A店<\/strong>/);
  assert.match(ui.html(), /已授权/);
  assert.match(ui.html(), /主账号 11…4455/);
  assert.match(ui.html(), /操作员 99…6655/);
  assert.match(ui.html(), /非实时在线/);

  // 2. Disabled shop warns no fallback
  currentShop = "B店";
  ui.state.shop = "B店";
  await ui.renderWatched();
  assert.match(ui.html(), /所属店铺：<strong>B店<\/strong>/);
  assert.match(ui.html(), /授权已停用/);
  assert.doesNotMatch(ui.html(), /class="badge green">已授权/);

  // 3. Never-bound shop clearly states legacy config, never pretends authorized
  currentShop = "C店";
  ui.state.shop = "C店";
  await ui.renderWatched();
  assert.match(ui.html(), /所属店铺：<strong>C店<\/strong>/);
  assert.match(ui.html(), /未绑定/);
  assert.match(ui.html(), /沿用原店铺配置/);
  assert.doesNotMatch(ui.html(), /class="badge green">已授权/);

  // 4. Query failure (HTTP 500) must NEVER be displayed as unbound
  sourcesResp = { status: 500, data: { error: "数据库读取异常" } };
  await ui.renderWatched();
  assert.match(ui.html(), /授权查询失败/);
  assert.match(ui.html(), /不能视为未绑定/);
  assert.doesNotMatch(ui.html(), /沿用原店铺配置/);
  assert.doesNotMatch(ui.html(), /class="badge green">已授权/);

  // 5. Add-watch flow banner inside #watchedCards & #watchAddDialog when API unavailable (404)
  sourcesResp = { status: 404, data: { error: "Not Found" } };
  await ui.renderSyncCenter();
  assert.match(ui.html(), /id="watchedShopSourceBanner"/);
  assert.match(ui.html(), /id="watchAddShopSourceBanner"/);
  const section = ui.node("watchedCards");
  const titleEl = ui.node("watchedCardsTitle");
  const grid = ui.node("grid");
  const banner = ui.node("watchedShopSourceBanner");
  const addBanner = ui.node("watchAddShopSourceBanner");
  section.querySelector = (sel) => (sel === ".watched-card-grid" ? grid : null);
  ui.bindWatchedCards({ shop: "C店", items: [], candidates: [] }, "C店", () => {});
  assert.match(banner.innerHTML, /所属店铺：<strong>C店<\/strong>/);
  assert.match(banner.innerHTML, /授权状态未知/);
  assert.match(banner.innerHTML, /无法确认是否已绑定/);
  assert.match(addBanner.innerHTML, /新关注商品将归属此店铺/);
  assert.doesNotMatch(addBanner.innerHTML, /沿用原店铺配置|已授权/);
});

test("multi-shop account sources escape untrusted HTML in shop, nickname, instance and IDs", async () => {
  const xss = '<img src=x onerror="alert(1)">';
  const ui = app({
    interactiveDom: true,
    fetchOverride: ({ endpoint }) => {
      if (endpoint === "/api/auth/config") {
        return { ok: true, status: 200, json: async () => ({
          current_platform: "macos",
          profiles: { macos: { mode: "auto" } },
          platforms_meta: { macos: { name: "macOS" } },
          managed_browser: {},
          builtin_browser: {},
          connections: {},
          last_check: { saved_accounts: [] },
        }) };
      }
      if (endpoint === "/api/auth/competitor-buyer") {
        return { ok: true, status: 200, json: async () => ({ binding: {}, coverage: null }) };
      }
      if (endpoint === "/api/auth/sources") {
        return { ok: true, status: 200, json: async () => ({
          platform: "macos",
          shops: [{
            shop: xss,
            shop_uid: "1122334455",
            operator_uid: xss,
            instance_id: xss,
            account_source_id: xss,
            version: 1,
            egress_profile_id: "default",
            enabled: true,
            verified_at: "2026-12-19T10:00:00+08:00",
            nickname: xss,
            watched_count: 0,
          }],
        }) };
      }
      return { ok: true, status: 200, json: async () => null };
    },
  });
  ui.state.tab = "auth";
  await ui.renderAuth();
  assert.ok(ui.node("viewRoot").querySelector("#shopSourcesCard"));
  assert.doesNotMatch(ui.html(), /<img src=x/i);
  assert.match(ui.html(), /&lt;img src=x/);
});

test("connection overview separates defaults, shared login, individual failures and pinned stores", async () => {
  const ok = { ok: true, summary: "登录有效", method: "取数桥", status: "ok" };
  const platforms = { alimama: ok, sycm: ok, qianniu: ok, taobao: ok };
  const info = {
    current_platform: "macos", profiles: { macos: { mode: "auto", shop: "当前店" } },
    platforms_meta: { macos: { name: "macOS" } }, connections: {},
    last_check: { current_uid: "123", current_account: "店员", browser_binding: "bridge.one",
      saved_accounts: [{ name: "店员", active: true, uid: "123", main_user_id: "5678" }],
      platform_checks: { shop: "当前店", platforms } },
    login_recovery: { enabled: true, shop: "当前店" },
  };
  const sources = { platform: "macos", shops: [] };
  const ui = app({ interactiveDom: true, fetchOverride: ({ endpoint }) => ({
    ok: true, status: 200, json: async () => ({
      "/api/auth/config": info, "/api/auth/sources": sources,
      "/api/auth/competitor-buyer": { binding: { instance_id: "personal", status: "bridge_unavailable" }, coverage: null },
    })[endpoint] || null,
  }) });
  ui.state.tab = "auth";
  await ui.renderAuth();
  assert.match(ui.html(), /data-shop-route>取数桥 · 四平台共享登录/);
  assert.match(ui.html(), /<details class="auth-config">[\s\S]*默认 · 自动/);
  assert.match(ui.html(), /data-mode="cookies" disabled/);
  assert.match(ui.html(), /data-shop-status[^>]*>上次检测正常/);
  assert.match(ui.html(), /data-cb-status>取数桥未连接/);
  assert.match(ui.html(), /内置浏览器尚未就绪或登录态已失效，请在新打开的浏览器窗口中重新登录个人淘宝号/);
  assert.match(ui.html(), /data-buyer-browser-action="login"[^>]*>打开窗口重新登录/);
  assert.doesNotMatch(ui.html(), /实例 ID|发现买家账号|data-cb-manual|未检测到取数桥，请先安装/);
  platforms.sycm = { ok: false, status: "login", summary: "需重新登录", method: "取数桥" };
  await ui.renderAuth();
  assert.match(ui.html(), /data-shop-status[^>]*>部分平台需登录/);
  assert.match(ui.html(), /class="auth-issue"><strong>生意参谋<\/strong><span>请重新登录后检测/);
  info.login_recovery = { enabled: true, shop: "另一家店" };
  await ui.renderAuth();
  assert.match(ui.html(), /data-shop-status[^>]*>共享登录店铺不符/);
  assert.match(ui.html(), /共享登录用于「另一家店」/);
  assert.doesNotMatch(ui.html(), /data-platform-check=/);
  info.login_recovery = { enabled: false };
  sources.shops.push({ shop: "当前店", shop_uid: "5678", operator_uid: "123", enabled: true, instance_id: "bridge.two" });
  await ui.renderAuth();
  assert.match(ui.html(), /data-shop-route>取数桥 · 指定实例 bridge.two/);
  assert.match(ui.html(), /data-shop-status[^>]*>已授权 · 未检测/);
  assert.doesNotMatch(ui.html(), /data-platform-check=/);
  sources.shops[0].instance_id = "bridge.one";
  await ui.renderAuth();
  assert.match(ui.html(), /data-shop-status[^>]*>部分平台需登录/);
  sources.shops[0].enabled = false;
  await ui.renderAuth();
  assert.match(ui.html(), /data-shop-status[^>]*>授权已停用/);
  assert.match(ui.html(), /data-shop-route>店铺授权已停用/);
  assert.doesNotMatch(ui.html(), /data-platform-check=/);
  assert.ok(ui.requests.every(request => request.method === "GET"));
});

test("daily report shows specific reasons for empty fee ratio and ROI", async () => {
  const dailyData = {
    link_daily_board: [link("100000000001", [
      {
        date: "2026-11-25",
        ad_channel_status: { ztc: "mapping_unknown", crowd: "inactive", site: "inactive" },
        metrics: { pay_amt: 1000, ztc_active: true, crowd_active: false, site_active: false },
      },
      {
        date: "2026-11-26",
        ad_channel_status: { ztc: "unallocated", crowd: "inactive", site: "inactive" },
        metrics: { pay_amt: 1000, ztc_active: true, crowd_active: false, site_active: false },
      },
    ])],
    date_range: { max_date: "2026-11-26" },
    daily_ad_totals: {
      "2026-11-25": { coverage: "complete", unmapped_plan_count: 1, unmapped_channels: ["ztc"] },
      "2026-11-26": { coverage: "complete", unallocated_plan_count: 1 },
    },
  };
  const ui = app({
    fetchOverride: ({ endpoint }) => endpoint === "/api/watched_daily"
      ? { ok: true, status: 200, json: async () => dailyData } : null,
  });
  ui.state.dailyRangeDays = "7";
  await ui.renderWatchedDaily();
  const html = ui.html();
  const row = (date) => html.match(new RegExp(`<tr>\\s*<td[^>]*><strong>${date}<\\/strong>[\\s\\S]+?<\\/tr>`))?.[0];

  const mappingRow = row("2026-11-25");
  assert.ok(mappingRow);
  assert.match(mappingRow, /data-daily-reason="mapping_unknown"/);
  assert.match(mappingRow, /直通车缺映射/);
  assert.match(mappingRow, /mapping_unknown：推广计划未映射到当前商品/);
  assert.match(mappingRow, /<strong>—<\/strong><\/td>\s*<td class="num"><strong>—<\/strong><\/td>\s*<\/tr>/);

  const unallocatedRow = row("2026-11-26");
  assert.ok(unallocatedRow);
  assert.match(unallocatedRow, /data-daily-reason="unallocated"/);
  assert.match(unallocatedRow, /直通车未分配/);

  const missingRow = row("2026-11-24");
  assert.ok(missingRow);
  assert.match(missingRow, /data-daily-reason="missing"/);
  assert.match(missingRow, /日结未出/);

  assert.match(html, /<div class="card" data-daily-state="partial">/);
  assert.match(html, /data-daily-state="partial"[^>]*>部分日结/);
  assert.match(html, /付费统计 · 2026-11-26 <span class="badge amber" data-daily-state="partial"/);
  assert.match(html, /总费比<\/div>\s*<div class="mini-kpi-val">—<\/div>\s*<div class="mini-kpi-reason" data-daily-reason="unallocated"/);
  assert.match(html, /综合 ROI<\/div>\s*<div class="mini-kpi-val">—<\/div>\s*<div class="mini-kpi-reason" data-daily-reason="unallocated"/);
  assert.match(
    html,
    /data-daily-paid-date="2026-11-26"[\s\S]*?<td class="num" title="unallocated：推广计划跨商品无法分配"><strong>—<\/strong><span class="daily-reason" data-daily-reason="unallocated">未分配<\/span><\/td>/,
  );
});

test("daily report distinguishes coverage gaps, missing pay amount and no-spend rows", async () => {
  const dailyData = {
    link_daily_board: [link("100000000001", [
      { date: "2026-11-24", metrics: { pay_amt: 1000 } },
      {
        date: "2026-11-25",
        ad_channel_status: { ztc: "available", crowd: "inactive", site: "inactive" },
        metrics: { pay_amt: null, ztc_spend: 100, ztc_gmv: 250, crowd_active: false, site_active: false },
      },
      {
        date: "2026-11-26",
        ad_channel_status: { ztc: "inactive", crowd: "inactive", site: "inactive" },
        metrics: { pay_amt: 1000, ztc_active: false, crowd_active: false, site_active: false },
      },
    ])],
    date_range: { max_date: "2026-11-26" },
    daily_ad_totals: {
      "2026-11-24": { coverage: "truncated" },
      "2026-11-25": { coverage: "complete" },
      "2026-11-26": { coverage: "complete" },
    },
  };
  const ui = app({
    fetchOverride: ({ endpoint }) => endpoint === "/api/watched_daily"
      ? { ok: true, status: 200, json: async () => dailyData } : null,
  });
  ui.state.dailyRangeDays = "7";
  await ui.renderWatchedDaily();
  const html = ui.html();
  const row = (date) => html.match(new RegExp(`<tr>\\s*<td[^>]*><strong>${date}<\\/strong>[\\s\\S]+?<\\/tr>`))?.[0];

  const coverageRow = row("2026-11-24");
  assert.ok(coverageRow);
  assert.match(coverageRow, /data-daily-reason="truncated"/);
  assert.match(coverageRow, /日结不全/);

  const payMissingRow = row("2026-11-25");
  assert.ok(payMissingRow);
  assert.match(payMissingRow, /data-daily-reason="missing_pay"/);
  assert.match(payMissingRow, /费比 成交缺失/);
  assert.doesNotMatch(payMissingRow, /ROI /);
  assert.match(payMissingRow, /<strong>2\.50x<\/strong>/);

  const noSpendRow = row("2026-11-26");
  assert.ok(noSpendRow);
  assert.match(noSpendRow, /data-daily-reason="inactive"/);
  assert.match(noSpendRow, />无投放<\/span>/);

  assert.match(html, /总费比<\/div>\s*<div class="mini-kpi-val">—<\/div>\s*<div class="mini-kpi-reason" data-daily-reason="inactive"/);
  assert.match(html, /综合 ROI<\/div>\s*<div class="mini-kpi-val">—<\/div>\s*<div class="mini-kpi-reason" data-daily-reason="inactive"/);
});

test("daily backfill covers mapping-unknown dates and shows real partial state", async () => {
  const completeMetrics = { pay_amt: 1000, ztc_spend: 100, ztc_gmv: 250, crowd_active: false, site_active: false };
  const dailyData = {
    link_daily_board: [link("100000000001", [
      {
        date: "2026-11-24",
        ad_channel_status: { ztc: "available", crowd: "inactive", site: "inactive" },
        metrics: completeMetrics,
      },
      {
        date: "2026-11-25",
        ad_channel_status: { ztc: "mapping_unknown", crowd: "inactive", site: "inactive" },
        metrics: { pay_amt: 1000, ztc_active: true, crowd_active: false, site_active: false },
      },
      {
        date: "2026-11-26",
        ad_channel_status: { ztc: "available", crowd: "inactive", site: "inactive" },
        metrics: completeMetrics,
      },
    ])],
    date_range: { max_date: "2026-11-26" },
    missing_daily_dates: ["2026-11-24"],
    daily_ad_totals: {
      "2026-11-23": { coverage: "truncated" },
      "2026-11-24": { coverage: "complete" },
      "2026-11-25": { coverage: "complete", unmapped_plan_count: 1 },
      "2026-11-26": { coverage: "complete" },
    },
  };
  const ui = app({
    fetchOverride: ({ endpoint, method }) => {
      if (endpoint === "/api/watched_daily") {
        return { ok: true, status: 200, json: async () => dailyData };
      }
      if (endpoint === "/api/sync/backfill_daily" && method === "POST") {
        return { ok: true, status: 200, json: async () => ({ accepted: true, task_id: "daily-backfill" }) };
      }
      return null;
    },
  });
  ui.state.shop = "测试店";
  ui.state.dailyRangeDays = "7";
  await ui.renderWatchedDaily();
  const html = ui.html();
  assert.match(html, /id="backfillDailyBtn"[^>]*data-daily-repair-count="3"/);
  assert.match(html, /补全往日日结 \(3 天待补\)/);
  assert.match(html, /data-daily-state="partial"/);
  assert.match(html, /部分日结/);

  await ui.node("backfillDailyBtn").handlers.click();
  const request = ui.requests.find((r) => r.endpoint === "/api/sync/backfill_daily");
  assert.ok(request);
  assert.deepEqual(request.body.dates, ["2026-11-23", "2026-11-24", "2026-11-25"]);
  assert.equal(request.body.lookback_days, 30);
  assert.equal(request.body.shop, "测试店");
});

test("daily backfill keeps lookback-only payload when all displayed dates are complete", async () => {
  const rows = Array.from({ length: 7 }, (_, index) => ({
    date: `2026-11-${String(20 + index).padStart(2, "0")}`,
    ad_channel_status: { ztc: "available", crowd: "inactive", site: "inactive" },
    metrics: { pay_amt: 1000, ztc_spend: 100, ztc_gmv: 250, crowd_active: false, site_active: false },
  }));
  const totals = Object.fromEntries(rows.map((row) => [row.date, { coverage: "complete" }]));
  const dailyData = {
    link_daily_board: [link("100000000001", rows)],
    date_range: { max_date: "2026-11-26" },
    missing_daily_dates: [],
    daily_ad_totals: totals,
  };
  const ui = app({
    fetchOverride: ({ endpoint, method }) => {
      if (endpoint === "/api/watched_daily") {
        return { ok: true, status: 200, json: async () => dailyData };
      }
      if (endpoint === "/api/sync/backfill_daily" && method === "POST") {
        return { ok: true, status: 200, json: async () => ({ accepted: true, task_id: "daily-backfill" }) };
      }
      return null;
    },
  });
  ui.state.shop = "测试店";
  ui.state.dailyRangeDays = "7";
  await ui.renderWatchedDaily();
  const html = ui.html();
  assert.match(html, /<div class="card" data-daily-state="complete">/);
  assert.doesNotMatch(html, /部分日结/);
  assert.match(html, /id="backfillDailyBtn"[^>]*data-daily-repair-count="0"/);
  assert.match(html, /检查\/补全往日日结/);

  await ui.node("backfillDailyBtn").handlers.click();
  const request = ui.requests.find((r) => r.endpoint === "/api/sync/backfill_daily");
  assert.ok(request);
  assert.deepEqual(request.body, { lookback_days: 30, shop: "测试店" });
});

test("daily report treats missing_daily_dates empty rows as pending settlement, not no-delivery", async () => {
  const completeDays = ["2026-11-20", "2026-11-21", "2026-11-22", "2026-11-23", "2026-11-24"];
  const completeRows = completeDays.map((date) => ({
    date,
    ad_channel_status: { ztc: "available", crowd: "inactive", site: "inactive" },
    metrics: {
      pay_amt: 1000, uv: 100, ztc_spend: 100, ztc_gmv: 250,
      ztc_active: true, crowd_active: false, site_active: false,
    },
  }));
  const completeTotals = Object.fromEntries(completeDays.map((date) => [date, { coverage: "complete" }]));
  const dailyData = {
    link_daily_board: [link("100000000001", [
      ...completeRows,
      {
        date: "2026-11-25",
        ad_channel_status: { ztc: "mapping_unknown", crowd: "inactive", site: "inactive" },
        metrics: { pay_amt: 1860, uv: 220, ztc_active: true, crowd_active: false, site_active: false },
      },
      {
        date: "2026-11-26",
        ad_channel_status: { ztc: "inactive", crowd: "inactive", site: "inactive" },
        metrics: {
          pay_amt: null, uv: null, search_item_uv: 0, search_item_pay_buyers: 0,
          ztc_active: false, crowd_active: false, site_active: false,
        },
      },
    ])],
    date_range: { max_date: "2026-11-26" },
    missing_daily_dates: ["2026-11-25", "2026-11-26"],
    daily_ad_totals: {
      ...completeTotals,
      "2026-11-25": { coverage: "complete", unmapped_plan_count: 1, unmapped_channels: ["ztc"] },
      "2026-11-26": { coverage: "empty" },
    },
  };
  const ui = app({
    fetchOverride: ({ endpoint }) => endpoint === "/api/watched_daily"
      ? { ok: true, status: 200, json: async () => dailyData } : null,
  });
  ui.state.dailyRangeDays = "7";
  await ui.renderWatchedDaily();
  const html = ui.html();
  const row = (date) => html.match(new RegExp(`<tr>\\s*<td[^>]*><strong>${date}<\\/strong>[\\s\\S]+?<\\/tr>`))?.[0];

  const pendingRow = row("2026-11-26");
  assert.ok(pendingRow);
  assert.match(pendingRow, /data-daily-reason="missing"/);
  assert.match(pendingRow, /日结未出/);
  assert.doesNotMatch(pendingRow, /无投放/);

  const mappingRow = row("2026-11-25");
  assert.ok(mappingRow);
  assert.match(mappingRow, /data-daily-reason="mapping_unknown"/);
  assert.match(mappingRow, /直通车缺映射/);
  assert.doesNotMatch(mappingRow, /日结未出/);

  assert.match(html, /<div class="card" data-daily-state="partial">/);
  assert.match(html, /data-daily-state="partial"[^>]*data-daily-repair-count="2"[^>]*data-daily-pending-count="1"[^>]*>部分日结 · 待补 2 天 · 日结待出 1 天/);
  assert.match(html, /id="backfillDailyBtn"[^>]*data-daily-repair-count="2"[^>]*data-daily-pending-count="1"/);
  assert.match(html, /补全往日日结 \(2 天待补\)/);
  assert.match(html, /class="card-sub daily-pending-note" data-daily-pending-count="1">日结待出 1 天：2026-11-26（等待官方日结出数，非无投放）/);
  assert.match(html, /付费统计 · 2026-11-26 <span class="badge amber" data-daily-state="partial"[^>]*>部分日结 · 待补 2 天 · 日结待出 1 天/);
  assert.doesNotMatch(html, /付费统计 · 2026-11-26 <span class="badge blue"/);
  assert.match(html, /总费比<\/div>\s*<div class="mini-kpi-val">—<\/div>\s*<div class="mini-kpi-reason" data-daily-reason="missing"[^>]*>日结未出<\/div>/);
  assert.match(html, /综合 ROI<\/div>\s*<div class="mini-kpi-val">—<\/div>\s*<div class="mini-kpi-reason" data-daily-reason="missing"[^>]*>日结未出<\/div>/);

  const paidPendingRow = html.match(/<tr class="clickable" data-daily-paid-date="2026-11-26"[\s\S]*?<\/tr>/)?.[0];
  assert.ok(paidPendingRow);
  assert.equal((paidPendingRow.match(/data-daily-reason="missing">日结未出/g) || []).length, 4);
  assert.doesNotMatch(paidPendingRow, /无投放/);

  const csv = await ui.dailyCsv();
  const pendingCsvRow = csv.rows.find((item) => item["日期"] === "2026-11-26");
  assert.ok(pendingCsvRow);
  assert.match(pendingCsvRow["数据来源"], /推广 日结未出/);
  assert.doesNotMatch(pendingCsvRow["数据来源"], /推广 无投放/);
});

test("daily report keeps real no-delivery rows distinct from pending settlement", async () => {
  const dailyData = {
    link_daily_board: [link("100000000001", [
      {
        date: "2026-11-26",
        ad_channel_status: { ztc: "inactive", crowd: "inactive", site: "inactive" },
        metrics: {
          pay_amt: 1000, uv: 100,
          ztc_active: false, crowd_active: false, site_active: false,
        },
      },
    ])],
    date_range: { max_date: "2026-11-26" },
    missing_daily_dates: [],
    daily_ad_totals: { "2026-11-26": { coverage: "empty" } },
  };
  const ui = app({
    fetchOverride: ({ endpoint }) => endpoint === "/api/watched_daily"
      ? { ok: true, status: 200, json: async () => dailyData } : null,
  });
  ui.state.dailyRangeDays = "1";
  await ui.renderWatchedDaily();
  const html = ui.html();
  const row = html.match(/<tr>\s*<td[^>]*><strong>2026-11-26<\/strong>[\s\S]+?<\/tr>/)?.[0];
  assert.ok(row);
  assert.match(row, /data-daily-reason="inactive"[^>]*>无投放<\/span>/);
  assert.doesNotMatch(row, /日结未出|日结待出/);
  assert.match(html, /<div class="card" data-daily-state="complete">/);
  assert.match(html, /付费统计 · 2026-11-26 <span class="badge blue" data-daily-state="complete">正式日结<\/span>/);
  assert.match(html, /总费比<\/div>\s*<div class="mini-kpi-val">—<\/div>\s*<div class="mini-kpi-reason" data-daily-reason="inactive"[^>]*>无投放<\/div>/);
  assert.match(html, /id="backfillDailyBtn"[^>]*data-daily-repair-count="0"[^>]*data-daily-pending-count="0"/);
  assert.doesNotMatch(html, /部分日结|日结待出|日结未出/);
});
