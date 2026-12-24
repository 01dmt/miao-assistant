const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");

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

function app({ fetchOverride = null } = {}) {
  const nodes = new Map();
  const node = (id) => {
    if (!nodes.has(id)) nodes.set(id, makeMockElement(id, { interactiveDom: true }));
    return nodes.get(id);
  };
  const requests = [];
  const toasts = [];
  const pendingTimers = [];
  let nextTimerId = 1;
  const noOp = () => {};
  const body = makeMockElement("body");
  class MockURL extends URL {}
  MockURL.createObjectURL = () => "blob:report";
  MockURL.revokeObjectURL = noOp;
  const context = vm.createContext({
    Blob,
    URLSearchParams,
    URL: MockURL,
    window: { location: { hostname: "localhost" }, addEventListener: noOp },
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
      if (typeof fn === "function" && ms === 0) fn();
      else if (typeof fn === "function") pendingTimers.push({ id, ms, fn });
      return id;
    },
    document: {
      getElementById(id) {
        if (id === "miaoToastContainer" && !nodes.has(id)) return null;
        return node(id);
      },
      createElement(tag) {
        const el = makeMockElement("", { interactiveDom: true });
        el.tagName = String(tag || "").toUpperCase();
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
      const request = { url, endpoint, method: opts.method || "GET", body: parsedBody };
      requests.push(request);
      if (fetchOverride) {
        const custom = await fetchOverride(request);
        if (custom) return custom;
      }
      throw new Error(`Unexpected fetch: ${url}`);
    },
  });
  const entry = "  init();\n})();";
  assert.ok(source.includes(entry));
  const exports = [
    "state",
    "renderAuth",
    "renderActiveTab",
    "competitorBuyerState",
    "postJson",
    "showToast",
  ].join(", ");
  vm.runInContext(source.replace(entry, `  globalThis.qa = { ${exports} };\n})();`), context);
  return {
    ...context.qa,
    node,
    nodes,
    requests,
    toasts,
    pendingTimers,
    takeTimer(ms) {
      const idx = pendingTimers.findIndex((timer) => timer.ms === ms);
      if (idx < 0) return null;
      return pendingTimers.splice(idx, 1)[0];
    },
    html: () => node("viewRoot").innerHTML,
  };
}

const jsonResponse = (data, status = 200) => ({
  ok: status >= 200 && status < 300,
  status,
  json: async () => data,
});

function authConfig() {
  return {
    current_platform: "macos",
    profiles: { macos: { mode: "extension" }, windows: { mode: "extension" } },
    platforms_meta: { macos: { name: "macOS" }, windows: { name: "Windows" } },
    connections: {},
    last_check: {},
    managed_browser: {},
    builtin_browser: {},
  };
}

function buyerBrowserFixture(overrides = {}) {
  return {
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
    ...overrides,
  };
}

function setupBuyerUi({
  buyerState, browser, onAction, onConfig, onDiscover, onStatus, includeBuyerBrowser = true,
} = {}) {
  const state = buyerState;
  const browserState = browser;
  if (includeBuyerBrowser) state.buyer_browser = browserState;
  const ui = app({
    fetchOverride: ({ url, endpoint, method, body }) => {
      if (endpoint === "/api/auth/config") return jsonResponse(authConfig());
      if (endpoint === "/api/system/status") return jsonResponse(null);
      if (endpoint === "/api/auth/sources") return jsonResponse({ platform: "macos", shops: [] });
      if (endpoint === "/api/browser/status" && method === "GET") {
        return jsonResponse(onStatus ? onStatus({ url, method, body }) : browserState);
      }
      if (endpoint === "/api/auth/competitor-buyer" && method === "GET") return jsonResponse(state);
      if (endpoint === "/api/auth/competitor-buyer/discover" && method === "POST") {
        return jsonResponse(onDiscover ? onDiscover(body) : { instances: [] });
      }
      if (endpoint === "/api/browser/action" && method === "POST") {
        return jsonResponse(onAction ? onAction(body) : { ok: true, message: "已处理", status: browserState });
      }
      if (endpoint === "/api/browser/config" && method === "POST") {
        return jsonResponse(onConfig ? onConfig(body) : { ok: true, config: browserState.config, status: browserState });
      }
      return null;
    },
  });
  ui.state.tab = "auth";
  return ui;
}

const cardOf = (ui) => ui.node("viewRoot").querySelector("#competitorBuyerCard");

test("competitor buyer card renders silent browser states only for local supported buyers", async () => {
  const buyerState = {
    binding: { instance_id: "", label: "", status: "unconfigured", verified_at: null, last_error: null },
    coverage: null,
  };
  const browser = buyerBrowserFixture();
  const ui = setupBuyerUi({ buyerState, browser });
  await ui.renderAuth();
  let card = cardOf(ui);
  assert.ok(card, "competitor buyer card exists");
  assert.match(ui.html(), /无感后台浏览器（隔离 Profile）/);
  assert.match(ui.html(), /data-cb-browser-status>未启用无感后台（需手动保持独立 Chrome 开启）</);
  assert.match(ui.html(), /data-buyer-browser-action="login"[^>]*>打开买家登录\/配置窗/);
  assert.match(ui.html(), /data-buyer-browser-action="hide"[^>]*>切回后台并启用无感/);
  assert.doesNotMatch(ui.html(), /停用无感后台|data-buyer-browser-action="refresh_binding"/);

  browser.config.enabled = true;
  browser.running = false;
  await ui.renderAuth();
  assert.match(ui.html(), /data-cb-browser-status>无感待命（采集时自动后台唤醒）</);
  assert.match(ui.html(), /class="btn" data-buyer-browser-config="disable"[^>]*>停用无感后台/);
  assert.match(ui.html(), /class="btn" data-buyer-browser-action="refresh_binding"[^>]*>识别实例/);
  assert.match(ui.html(), /data-cb-browser-note style="display:flex;flex-wrap:wrap;gap:2px 8px"/);

  browser.running = true;
  browser.visible = false;
  await ui.renderAuth();
  assert.match(ui.html(), /data-cb-browser-status>无感后台运行中</);

  browser.extension_installed = false;
  browser.extension_enabled = false;
  await ui.renderAuth();
  assert.match(ui.html(), /data-cb-browser-status>待加载取数桥插件</);

  // Unsupported backends keep the original card untouched.
  browser.supported = false;
  browser.config.enabled = true;
  browser.running = true;
  await ui.renderAuth();
  card = cardOf(ui);
  assert.doesNotMatch(ui.html(), /无感后台浏览器|data-cb-browser|data-buyer-browser-action/);
  assert.ok(card);
  assert.match(ui.html(), /保存并核验/);
  assert.match(ui.html(), /发现买家账号/);

  // Non-local system previews never show or mutate the local silent browser controls.
  browser.supported = true;
  browser.extension_installed = true;
  browser.extension_enabled = true;
  browser.config.enabled = true;
  browser.running = false;
  await ui.renderAuth();
  const statusBeforePreview = ui.requests.filter((request) => request.endpoint === "/api/browser/status").length;
  await ui.node("viewRoot").querySelector('[data-platform="windows"]').onclick();
  assert.doesNotMatch(ui.html(), /data-cb-browser|data-buyer-browser-action|无感后台浏览器/);
  assert.match(ui.html(), /仅本机配置/);
  assert.equal(ui.requests.some((request) => request.method === "POST"), false);
  assert.equal(ui.requests.filter((request) => request.endpoint === "/api/browser/status").length,
    statusBeforePreview);
  await ui.node("viewRoot").querySelector('[data-platform="macos"]').onclick();
  assert.match(ui.html(), /data-cb-browser-status>无感待命（采集时自动后台唤醒）</);
});

test("first auth render reads /api/browser/status?role=buyer when competitor-buyer omits buyer_browser", async () => {
  const buyerState = {
    binding: { instance_id: "", label: "", status: "unconfigured", verified_at: null, last_error: null },
    coverage: null,
  };
  const browser = buyerBrowserFixture();
  const statusUrls = [];
  const ui = setupBuyerUi({
    buyerState,
    browser,
    includeBuyerBrowser: false,
    onStatus: ({ url }) => {
      statusUrls.push(url);
      return browser;
    },
  });
  assert.equal(Object.hasOwn(buyerState, "buyer_browser"), false);
  await ui.renderAuth();
  const statusRequests = ui.requests.filter((request) => request.endpoint === "/api/browser/status");
  assert.equal(statusRequests.length, 2);
  assert.equal(statusRequests[0].method, "GET");
  assert.match(statusRequests[0].url, /^\/api\/browser\/status\?role=buyer$/);
  assert.match(statusRequests[1].url, /^\/api\/browser\/status\?role=shop$/);
  assert.deepEqual(statusUrls, ["/api/browser/status?role=buyer", "/api/browser/status?role=shop"]);
  assert.match(ui.html(), /无感后台浏览器（隔离 Profile）/);
  assert.match(ui.html(), /data-cb-browser-status>未启用无感后台（需手动保持独立 Chrome 开启）</);
  assert.match(ui.html(), /data-buyer-browser-action="login"[^>]*>打开买家登录\/配置窗/);
  assert.match(ui.html(), /data-buyer-browser-action="hide"[^>]*>切回后台并启用无感/);
  assert.doesNotMatch(ui.html(), /停用无感后台|data-buyer-browser-action="refresh_binding"/);
});

test("login action posts role buyer and switches to setup when the bridge extension is missing", async () => {
  const buyerState = {
    binding: { instance_id: "", label: "", status: "unconfigured", verified_at: null, last_error: null },
    coverage: null,
  };
  const browser = buyerBrowserFixture({
    config: { enabled: true, idle_release: true, idle_minutes: 10, bind_instance: "" },
  });
  const actions = [];
  let responseStatus = { ...browser, running: true, visible: true };
  const ui = setupBuyerUi({
    buyerState,
    browser,
    onAction: (body) => {
      actions.push(body);
      return {
        ok: true,
        message: body.action === "setup" ? "已打开配置窗口" : "已打开买家登录窗口",
        status: responseStatus,
      };
    },
  });
  await ui.renderAuth();
  await cardOf(ui).querySelector('[data-buyer-browser-action="login"]').onclick();
  assert.deepEqual(actions.at(-1), { role: "buyer", action: "login" });
  const request = ui.requests.at(-1);
  assert.equal(request.endpoint, "/api/browser/action");
  assert.equal(request.method, "POST");
  assert.match(cardOf(ui).innerHTML, /已打开买家登录窗口/);
  assert.match(cardOf(ui).innerHTML, /data-cb-browser-status>无感后台运行中</);

  browser.extension_installed = false;
  browser.extension_enabled = false;
  browser.running = false;
  responseStatus = { ...browser };
  await ui.renderAuth();
  assert.match(ui.html(), /data-cb-browser-status>待加载取数桥插件</);
  await cardOf(ui).querySelector('[data-buyer-browser-action="login"]').onclick();
  assert.deepEqual(actions.at(-1), { role: "buyer", action: "setup" });
  assert.match(cardOf(ui).innerHTML, /已打开配置窗口/);
});

test("hide action enables silent mode and auto-fills the effective binding instance", async () => {
  const buyerState = {
    binding: { instance_id: "old-instance", label: "旧买家", status: "verified",
      verified_at: "2026-12-19T09:00:00+08:00", last_error: null },
    coverage: null,
  };
  const browser = buyerBrowserFixture({
    config: { enabled: true, idle_release: true, idle_minutes: 10, bind_instance: "" },
    effective_binding: "buyer-inst-9",
    running: true,
    visible: true,
  });
  const actions = [];
  const ui = setupBuyerUi({
    buyerState,
    browser,
    onDiscover: () => ({ instances: [{ instance_id: "buyer-inst-9", label: "买家小号", logged_in: true }] }),
    onAction: (body) => {
      actions.push(body);
      const status = { ...browser, config: { ...browser.config, enabled: true }, running: false, visible: false,
        effective_binding: "buyer-inst-9", detected_instance_id: "buyer-inst-9" };
      return { ok: true, message: "已切回后台", instance_id: "buyer-inst-9", status };
    },
  });
  await ui.renderAuth();
  await cardOf(ui).querySelector('[data-buyer-browser-action="hide"]').onclick();
  assert.deepEqual(actions.at(-1), { role: "buyer", action: "hide", enable: true, sync_binding: true });
  const request = ui.requests.at(-1);
  assert.equal(request.endpoint, "/api/browser/action");
  assert.equal(request.method, "POST");
  assert.equal(cardOf(ui).querySelector("[data-cb-manual]").value, "buyer-inst-9");
  assert.match(cardOf(ui).innerHTML, /已切回后台并启用无感/);
  assert.match(cardOf(ui).innerHTML, /保存并核验/);
  assert.match(cardOf(ui).innerHTML, /data-cb-browser-status>无感待命（采集时自动后台唤醒）</);
  assert.match(cardOf(ui).innerHTML, /<span style="white-space:nowrap">已识别实例 buyer-inst-9<\/span>/);

  // When the discovered instance list contains the binding, select the radio instead of the manual field.
  await cardOf(ui).querySelector("[data-cb-discover]").onclick();
  await cardOf(ui).querySelector('[data-buyer-browser-action="hide"]').onclick();
  const radio = cardOf(ui).querySelector('[data-cb-instance="buyer-inst-9"]');
  assert.ok(radio, "discovered instance radio is rendered");
  assert.equal(radio.checked, true);
  assert.equal(cardOf(ui).querySelector("[data-cb-manual]").value, "");
});

test("enabled silent browser replaces bridge_unavailable copy with wake-up guidance", async () => {
  const binding = {
    instance_id: "buyer-inst-1",
    label: "买家号",
    status: "bridge_unavailable",
    verified_at: "",
    last_error: "bridge_unavailable",
  };
  const buyerState = { binding, coverage: null };
  const browser = buyerBrowserFixture({
    config: { enabled: true, idle_release: true, idle_minutes: 10, bind_instance: "" },
    effective_binding: "buyer-inst-1",
  });
  const ui = setupBuyerUi({
    buyerState,
    browser,
    onDiscover: () => ({
      ok: false,
      code: "bridge_unavailable",
      message: "取数桥未连接",
      error: "取数桥未连接",
      instances: [],
    }),
  });
  await ui.renderAuth();
  let html = ui.html();
  assert.match(html, /后台买家浏览器尚未唤醒或未完成登录/);
  assert.match(html, /重新核验/);
  assert.match(html, /data-cb-status>取数桥未连接</);
  assert.doesNotMatch(html, /启动独立 Chrome/);

  // Discovery errors in silent mode also avoid telling the user to start a separate Chrome.
  await cardOf(ui).querySelector("[data-cb-discover]").onclick();
  html = cardOf(ui).innerHTML;
  assert.match(html, /后台买家浏览器尚未唤醒或未完成登录/);
  assert.doesNotMatch(html, /启动独立 Chrome/);

  // Disabling silent mode restores the legacy manual-Chrome guidance.
  browser.config.enabled = false;
  ui.competitorBuyerState.discover.error = "";
  await ui.renderAuth();
  html = ui.html();
  assert.match(html, /未检测到取数桥，请先安装并启动独立 Chrome/);
  assert.doesNotMatch(html, /后台买家浏览器尚未唤醒/);
});

test("disable and refresh_binding controls post buyer scoped payloads", async () => {
  const buyerState = {
    binding: { instance_id: "old-instance", label: "旧买家", status: "verified",
      verified_at: "2026-12-19T09:00:00+08:00", last_error: null },
    coverage: null,
  };
  const browser = buyerBrowserFixture({
    config: { enabled: true, idle_release: true, idle_minutes: 10, bind_instance: "" },
    effective_binding: "buyer-inst-2",
  });
  const configCalls = [];
  const actionCalls = [];
  const ui = setupBuyerUi({
    buyerState,
    browser,
    onConfig: (body) => {
      configCalls.push(body);
      browser.config = { ...browser.config, enabled: false };
      return { ok: true, config: browser.config, status: { ...browser } };
    },
    onAction: (body) => {
      actionCalls.push(body);
      return {
        ok: true,
        message: "已识别并绑定专用浏览器实例：buyer-inst-3",
        instance_id: "buyer-inst-3",
        status: { ...browser, effective_binding: "buyer-inst-3", detected_instance_id: "buyer-inst-3" },
      };
    },
  });
  await ui.renderAuth();
  await cardOf(ui).querySelector('[data-buyer-browser-config="disable"]').onclick();
  assert.deepEqual(configCalls, [{ role: "buyer", enabled: false }]);
  assert.equal(ui.requests.at(-1).endpoint, "/api/browser/config");
  assert.match(cardOf(ui).innerHTML, /data-cb-browser-status>未启用无感后台（需手动保持独立 Chrome 开启）</);

  browser.config = { ...browser.config, enabled: true };
  await ui.renderAuth();
  await cardOf(ui).querySelector('[data-buyer-browser-action="refresh_binding"]').onclick();
  assert.deepEqual(actionCalls, [{ role: "buyer", action: "refresh_binding" }]);
  assert.equal(cardOf(ui).querySelector("[data-cb-manual]").value, "buyer-inst-3");
  assert.match(cardOf(ui).innerHTML, /已识别买家实例 buyer-inst-3/);
  assert.match(cardOf(ui).innerHTML, /保存并核验/);
});

function emptyBuyerState() {
  return {
    binding: { instance_id: "", label: "", status: "unconfigured", verified_at: null, last_error: null },
    coverage: null,
  };
}

test("built-in CfT with auto-loaded bridge shows the badge and opens login directly", async () => {
  const browser = buyerBrowserFixture({
    config: { enabled: true, idle_release: true, idle_minutes: 10, bind_instance: "" },
    extension_installed: true,
    extension_enabled: true,
    extension_auto_loaded: true,
    cft: {
      installed: true,
      version: "131.0.6778.85",
      installing: false,
      stage: "done",
      percent: 100,
      downloaded_mb: 152.0,
      total_mb: 152.0,
      error: "",
    },
  });
  const actions = [];
  const ui = setupBuyerUi({
    buyerState: emptyBuyerState(),
    browser,
    onAction: (body) => {
      actions.push(body);
      return {
        ok: true,
        message: "已打开买家登录窗口",
        status: { ...browser, running: true, visible: true },
      };
    },
  });
  await ui.renderAuth();
  let html = ui.html();
  assert.match(html, /data-cb-cft-ready>已内置自动加载取数桥</);
  assert.match(html, /打开登录窗后只需扫码登录买家号，无需手动添加插件/);
  assert.match(html, /data-buyer-browser-action="login"[^>]*>打开买家登录窗</);
  assert.doesNotMatch(html, /data-buyer-browser-action="system_chrome"|正在准备内置浏览器/);

  await cardOf(ui).querySelector('[data-buyer-browser-action="login"]').onclick();
  assert.deepEqual(actions, [{ role: "buyer", action: "login" }]);
  const actionRequests = ui.requests.filter((request) => request.endpoint === "/api/browser/action");
  assert.equal(actionRequests.length, 1);
  assert.equal(actionRequests[0].method, "POST");
  assert.equal(actionRequests[0].body.action, "login");
  assert.match(cardOf(ui).innerHTML, /已打开买家登录窗口/);
  assert.match(cardOf(ui).innerHTML, /data-cb-cft-ready>已内置自动加载取数桥</);
});

test("missing built-in CfT triggers install_cft first and shows download progress", async () => {
  const browser = buyerBrowserFixture({
    config: { enabled: true, idle_release: true, idle_minutes: 10, bind_instance: "" },
    extension_installed: false,
    extension_enabled: false,
    extension_auto_loaded: false,
    cft: {
      installed: false,
      version: "",
      installing: false,
      stage: "idle",
      percent: 0,
      downloaded_mb: 0,
      total_mb: 0,
      error: "",
    },
  });
  const installingCft = {
    installed: false,
    version: "",
    installing: true,
    stage: "downloading",
    percent: 45,
    downloaded_mb: 68.2,
    total_mb: 152.0,
    error: "",
  };
  const installingStatus = { ...browser, cft: installingCft };
  const actions = [];
  const ui = setupBuyerUi({
    buyerState: emptyBuyerState(),
    browser,
    onAction: (body) => {
      actions.push(body);
      if (body.action === "install_cft") {
        return { ok: true, message: "开始准备内置浏览器", cft: installingCft, status: installingStatus };
      }
      return { ok: true, message: "已处理", status: installingStatus };
    },
  });
  await ui.renderAuth();
  assert.match(ui.html(), /data-buyer-browser-action="login"[^>]*>打开买家登录\/配置窗</);
  assert.equal(cardOf(ui).querySelector('[data-buyer-browser-action="login"]').disabled, false);

  await cardOf(ui).querySelector('[data-buyer-browser-action="login"]').onclick();
  assert.deepEqual(actions, [{ role: "buyer", action: "install_cft" }]);
  const actionRequest = ui.requests.find((request) => request.endpoint === "/api/browser/action");
  assert.equal(actionRequest.method, "POST");
  assert.deepEqual(actionRequest.body, { role: "buyer", action: "install_cft" });
  const html = cardOf(ui).innerHTML;
  assert.match(html, /正在准备内置浏览器 45%\.\.\./);
  assert.match(html, /正在自动下载内置浏览器（68\.2 \/ 152\.0 MB），完成后将自动打开买家登录窗/);
  assert.equal(cardOf(ui).querySelector('[data-buyer-browser-action="login"]').disabled, true);
  assert.ok(ui.takeTimer(1500), "cft polling timer is scheduled after install_cft");
});

test("built-in CfT controls stay available when no system browser is detected yet", async () => {
  const browser = buyerBrowserFixture({
    supported: false,
    extension_installed: false,
    extension_enabled: false,
    extension_auto_loaded: false,
    cft: {
      installed: false,
      version: "",
      installing: false,
      stage: "idle",
      percent: 0,
      downloaded_mb: 0,
      total_mb: 0,
      error: "",
    },
  });
  const actions = [];
  const ui = setupBuyerUi({
    buyerState: emptyBuyerState(),
    browser,
    onAction: (body) => {
      actions.push(body);
      return {
        ok: true,
        cft: { ...browser.cft, installing: true, stage: "downloading", percent: 5, total_mb: 152.0 },
        status: { ...browser, cft: { ...browser.cft, installing: true, stage: "downloading", percent: 5, total_mb: 152.0 } },
      };
    },
  });
  await ui.renderAuth();
  assert.match(ui.html(), /无感后台浏览器（隔离 Profile）/);
  await cardOf(ui).querySelector('[data-buyer-browser-action="login"]').onclick();
  assert.deepEqual(actions, [{ role: "buyer", action: "install_cft" }]);
  assert.match(cardOf(ui).innerHTML, /正在准备内置浏览器 5%\.\.\./);
});

test("installing CfT polls status and auto opens the buyer login window once ready", async () => {
  const installingCft = {
    installed: false,
    version: "",
    installing: true,
    stage: "downloading",
    percent: 45,
    downloaded_mb: 68.2,
    total_mb: 152.0,
    error: "",
  };
  const installedCft = {
    installed: true,
    version: "131.0.6778.85",
    installing: false,
    stage: "done",
    percent: 100,
    downloaded_mb: 152.0,
    total_mb: 152.0,
    error: "",
  };
  const browser = buyerBrowserFixture({
    config: { enabled: false, idle_release: true, idle_minutes: 10, bind_instance: "" },
    extension_installed: false,
    extension_enabled: false,
    extension_auto_loaded: true,
    cft: installingCft,
  });
  let status = browser;
  const statusUrls = [];
  const actions = [];
  const ui = setupBuyerUi({
    buyerState: emptyBuyerState(),
    browser,
    onStatus: ({ url }) => {
      statusUrls.push(url);
      return status;
    },
    onAction: (body) => {
      actions.push(body);
      return {
        ok: true,
        message: "已打开买家登录窗口",
        status: { ...status, running: true, visible: true },
      };
    },
  });
  await ui.renderAuth();
  let html = ui.html();
  assert.match(html, /正在准备内置浏览器 45%\.\.\./);
  assert.match(html, /正在自动下载内置浏览器（68\.2 \/ 152\.0 MB），完成后将自动打开买家登录窗/);
  assert.equal(cardOf(ui).querySelector('[data-buyer-browser-action="login"]').disabled, true);
  const timer = ui.takeTimer(1500);
  assert.ok(timer, "polling timer is scheduled while cft is installing");

  const statusRequestsBefore = ui.requests.filter((request) => request.endpoint === "/api/browser/status").length;
  status = {
    ...browser,
    extension_installed: true,
    extension_enabled: true,
    extension_auto_loaded: true,
    cft: installedCft,
  };
  await timer.fn();
  const statusRequests = ui.requests.filter((request) => request.endpoint === "/api/browser/status");
  assert.equal(statusRequests.length, statusRequestsBefore + 1);
  assert.match(statusRequests.at(-1).url, /^\/api\/browser\/status\?role=buyer$/);
  assert.match(statusUrls.at(-1), /^\/api\/browser\/status\?role=buyer$/);
  assert.deepEqual(actions, [{ role: "buyer", action: "login" }]);
  assert.equal(ui.takeTimer(1500), null, "polling stops once CfT is installed");
  html = cardOf(ui).innerHTML;
  assert.match(html, /已内置自动加载取数桥/);
  assert.match(html, /打开买家登录窗/);
  assert.match(html, /已打开买家登录窗口/);
});

test("install_cft responses without cft state fall back to legacy login or setup", async () => {
  const browser = buyerBrowserFixture({
    config: { enabled: true, idle_release: true, idle_minutes: 10, bind_instance: "" },
    extension_installed: false,
    extension_enabled: false,
    extension_auto_loaded: false,
    cft: {
      installed: false,
      version: "",
      installing: false,
      stage: "idle",
      percent: 0,
      downloaded_mb: 0,
      total_mb: 0,
      error: "",
    },
  });
  const actions = [];
  const ui = setupBuyerUi({
    buyerState: emptyBuyerState(),
    browser,
    onAction: (body) => {
      actions.push(body);
      if (body.action === "install_cft") return { ok: true, message: "老后端不支持内置浏览器" };
      return { ok: true, message: "已打开配置窗口", status: { ...browser, visible: true } };
    },
  });
  await ui.renderAuth();
  await cardOf(ui).querySelector('[data-buyer-browser-action="login"]').onclick();
  assert.deepEqual(actions, [
    { role: "buyer", action: "install_cft" },
    { role: "buyer", action: "setup" },
  ]);
  assert.match(cardOf(ui).innerHTML, /已打开配置窗口/);
});

test("install_cft that finishes immediately opens login, while explicit install failures surface the error", async () => {
  const installedCft = {
    installed: true,
    version: "131.0.6778.85",
    installing: false,
    stage: "done",
    percent: 100,
    downloaded_mb: 152.0,
    total_mb: 152.0,
    error: "",
  };
  const readyBrowser = buyerBrowserFixture({
    extension_installed: true,
    extension_enabled: true,
    extension_auto_loaded: true,
    cft: installedCft,
  });
  const readyActions = [];
  const readyUi = setupBuyerUi({
    buyerState: emptyBuyerState(),
    browser: buyerBrowserFixture({
      extension_installed: false,
      extension_enabled: false,
      extension_auto_loaded: true,
      cft: { ...installedCft, installed: false, installing: false, percent: 0, stage: "idle" },
    }),
    onAction: (body) => {
      readyActions.push(body);
      if (body.action === "install_cft") {
        return { ok: true, message: "已准备内置浏览器", cft: installedCft, status: readyBrowser };
      }
      return { ok: true, message: "已打开买家登录窗口", status: readyBrowser };
    },
  });
  await readyUi.renderAuth();
  await cardOf(readyUi).querySelector('[data-buyer-browser-action="login"]').onclick();
  assert.deepEqual(readyActions, [
    { role: "buyer", action: "install_cft" },
    { role: "buyer", action: "login" },
  ]);
  assert.match(cardOf(readyUi).innerHTML, /已打开买家登录窗口/);
  assert.match(cardOf(readyUi).innerHTML, /已内置自动加载取数桥/);

  const failedActions = [];
  const failedUi = setupBuyerUi({
    buyerState: emptyBuyerState(),
    browser: buyerBrowserFixture({
      extension_installed: false,
      extension_enabled: false,
      cft: {
        installed: false,
        version: "",
        installing: false,
        stage: "idle",
        percent: 0,
        downloaded_mb: 0,
        total_mb: 0,
        error: "",
      },
    }),
    onAction: (body) => {
      failedActions.push(body);
      return { ok: false, error: "下载内置浏览器失败：磁盘已满" };
    },
  });
  await failedUi.renderAuth();
  await cardOf(failedUi).querySelector('[data-buyer-browser-action="login"]').onclick();
  assert.deepEqual(failedActions, [{ role: "buyer", action: "install_cft" }]);
  assert.match(cardOf(failedUi).innerHTML, /内置浏览器自动准备失败：下载内置浏览器失败：磁盘已满/);
  assert.match(cardOf(failedUi).innerHTML, /data-buyer-browser-action="system_chrome"[^>]*>仍用系统 Chrome 打开</);
});

test("cft download errors stop polling and keep retry plus system Chrome fallbacks", async () => {
  const browser = buyerBrowserFixture({
    config: { enabled: false, idle_release: true, idle_minutes: 10, bind_instance: "" },
    extension_installed: false,
    extension_enabled: false,
    extension_auto_loaded: false,
    cft: {
      installed: false,
      version: "",
      installing: false,
      stage: "error",
      percent: 12,
      downloaded_mb: 18.2,
      total_mb: 152.0,
      error: "下载内置浏览器失败：网络超时",
    },
  });
  const actions = [];
  const ui = setupBuyerUi({
    buyerState: emptyBuyerState(),
    browser,
    onAction: (body) => {
      actions.push(body);
      return { ok: true, message: "已打开配置窗口", status: { ...browser, visible: true } };
    },
  });
  await ui.renderAuth();
  let html = ui.html();
  assert.match(html, /内置浏览器准备失败/);
  assert.match(html, /下载内置浏览器失败：网络超时/);
  assert.match(html, /data-buyer-browser-action="login"[^>]*>重试准备内置浏览器</);
  assert.match(html, /data-buyer-browser-action="system_chrome"[^>]*>仍用系统 Chrome 打开</);
  assert.equal(ui.takeTimer(1500), null, "error state does not poll");

  await cardOf(ui).querySelector('[data-buyer-browser-action="system_chrome"]').onclick();
  assert.deepEqual(actions, [{ role: "buyer", action: "setup" }]);
  assert.match(cardOf(ui).innerHTML, /已打开配置窗口/);
});

test("leaving the account tab clears the CfT polling timer", async () => {
  const browser = buyerBrowserFixture({
    config: { enabled: false, idle_release: true, idle_minutes: 10, bind_instance: "" },
    extension_installed: false,
    extension_enabled: false,
    extension_auto_loaded: true,
    cft: {
      installed: false,
      version: "",
      installing: true,
      stage: "downloading",
      percent: 30,
      downloaded_mb: 45.0,
      total_mb: 152.0,
      error: "",
    },
  });
  const ui = setupBuyerUi({ buyerState: emptyBuyerState(), browser });
  await ui.renderAuth();
  assert.ok(ui.takeTimer(1500), "polling timer exists on the account tab");

  ui.state.tab = "overview";
  const pending = ui.renderActiveTab();
  assert.equal(ui.takeTimer(1500), null, "polling timer is cleared when leaving the account tab");
  await pending.catch(() => {});
});
