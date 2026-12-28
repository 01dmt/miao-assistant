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
  buyerState, browser, onAction, onConfig, onSave, onCheck, onStatus, includeBuyerBrowser = true,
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
      if (endpoint === "/api/auth/competitor-buyer" && method === "POST") {
        return jsonResponse(onSave ? onSave(body) : { ok: true, ...state });
      }
      if (endpoint === "/api/auth/competitor-buyer/check" && method === "POST") {
        return jsonResponse(onCheck ? onCheck(body) : { ok: true, ...state });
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
function cardHtml(ui) {
  const card = cardOf(ui);
  if (card && card.innerHTML) return card.innerHTML;
  const html = ui.html();
  const marker = 'id="competitorBuyerCard"';
  const start = html.indexOf(marker);
  if (start < 0) return "";
  const end = html.indexOf('<section class="card auth-section auth-routing"', start);
  return html.slice(start, end > start ? end : html.length);
}

test("first-time unbound card only offers open-browser login and never exposes instance discovery UI", async () => {
  const buyerState = emptyBuyerState();
  const browser = buyerBrowserFixture();
  const ui = setupBuyerUi({ buyerState, browser });
  await ui.renderAuth();
  const card = cardOf(ui);
  assert.ok(card, "competitor buyer card exists");
  const html = cardHtml(ui);
  assert.match(html, /尚未绑定买家账号/);
  assert.match(html, /data-cb-browser-status>首次使用</);
  assert.match(html, /data-buyer-browser-action="login"[^>]*>打开浏览器登录/);
  assert.doesNotMatch(html, /data-cb-discover|data-cb-instance|data-cb-manual|data-cb-save|data-buyer-browser-action="refresh_binding"/);
  assert.doesNotMatch(html, /发现买家账号|手动填写实例 ID|浏览器实例|已识别实例|固定绑定|识别实例|保存并核验|无感后台浏览器（隔离 Profile）/);
  assert.doesNotMatch(html, /data-buyer-browser-action="hide"/);
});

test("unsupported browsers keep a minimal card without manual discovery or instance controls", async () => {
  const buyerState = emptyBuyerState();
  const browser = buyerBrowserFixture({ supported: false });
  const ui = setupBuyerUi({ buyerState, browser });
  await ui.renderAuth();
  let html = cardHtml(ui);
  assert.match(html, /暂不支持内置浏览器/);
  assert.equal(cardOf(ui).querySelector('[data-buyer-browser-action="login"]').disabled, true);
  assert.doesNotMatch(html, /data-cb-discover|data-cb-manual|data-cb-save|data-cb-instance|refresh_binding|发现买家账号|实例 ID|保存并核验/);

  buyerState.binding = {
    instance_id: "secret-hex-9",
    label: "买家号",
    uid_masked: "12…3456",
    profile_key: "b".repeat(32),
    status: "verified",
    verified_at: "2026-12-19T09:00:00+08:00",
    last_error: null,
  };
  await ui.renderAuth();
  html = cardHtml(ui);
  assert.match(html, /买家号/);
  assert.match(html, /12…3456/);
  assert.match(html, /data-cb-status>已就绪</);
  assert.doesNotMatch(html, /secret-hex-9|浏览器实例|data-cb-manual|data-cb-discover/);
});

test("non-local system previews never render or mutate local buyer browser controls", async () => {
  const buyerState = emptyBuyerState();
  const browser = buyerBrowserFixture();
  const ui = setupBuyerUi({ buyerState, browser });
  await ui.renderAuth();
  const before = ui.requests.filter((request) => request.endpoint === "/api/browser/status").length;
  await ui.node("viewRoot").querySelector('[data-platform="windows"]').onclick();
  assert.doesNotMatch(ui.html(), /data-cb-browser|data-buyer-browser-action|打开浏览器登录|无感后台浏览器/);
  assert.match(ui.html(), /仅本机配置/);
  assert.equal(ui.requests.some((request) => request.method === "POST"), false);
  assert.equal(ui.requests.filter((request) => request.endpoint === "/api/browser/status").length, before);
});

test("first auth render reads /api/browser/status?role=buyer when competitor-buyer omits buyer_browser", async () => {
  const buyerState = emptyBuyerState();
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
  const html = cardHtml(ui);
  assert.match(html, /尚未绑定买家账号/);
  assert.match(html, /data-buyer-browser-action="login"[^>]*>打开浏览器登录/);
  assert.doesNotMatch(html, /data-cb-discover|data-cb-manual|data-cb-save|refresh_binding|实例 ID/);
});

test("clicking open-browser login then 我已登录完成 hides to headless and syncs the verified binding", async () => {
  const buyerState = emptyBuyerState();
  const browser = buyerBrowserFixture({
    config: { enabled: false, idle_release: true, idle_minutes: 10, bind_instance: "" },
  });
  const actions = [];
  const synced = {
    binding: {
      instance_id: "buyer-inst-1",
      label: "买家小号",
      uid_masked: "42…0506",
      profile_key: "a".repeat(32),
      status: "verified",
      verified_at: "2026-12-19T10:00:00+08:00",
      last_error: "",
    },
    coverage: { item_id: "1088705488446", captured_at: "2026-12-19T09:30:00+08:00", main_images_1x1: 2 },
  };
  const ui = setupBuyerUi({
    buyerState,
    browser,
    onAction: (body) => {
      actions.push(body);
      if (body.action === "login") {
        return { ok: true, message: "已打开买家登录窗口", status: { ...browser, running: true, visible: true } };
      }
      return {
        ok: true,
        message: "已切回后台",
        binding_synced: true,
        buyer: synced,
        status: { ...browser, config: { ...browser.config, enabled: true }, running: false, visible: false,
          effective_binding: "buyer-inst-1" },
      };
    },
  });
  await ui.renderAuth();
  await cardOf(ui).querySelector('[data-buyer-browser-action="login"]').onclick();
  assert.deepEqual(actions.at(-1), { role: "buyer", action: "login" });
  let html = cardHtml(ui);
  assert.match(html, /浏览器窗口已打开，完成登录后点击「我已登录完成」/);
  assert.doesNotMatch(html, /下方按钮/);
  assert.match(html, /data-buyer-browser-action="hide"[^>]*>我已登录完成/);
  assert.match(html, /data-buyer-browser-action="login"[^>]*>重新打开窗口/);

  await cardOf(ui).querySelector('[data-buyer-browser-action="hide"]').onclick();
  assert.deepEqual(actions.at(-1), { role: "buyer", action: "hide", enable: true, sync_binding: true });
  const request = ui.requests.at(-1);
  assert.equal(request.endpoint, "/api/browser/action");
  assert.equal(request.method, "POST");
  html = cardHtml(ui);
  assert.match(html, /data-cb-status>已就绪</);
  assert.match(html, /买家小号/);
  assert.match(html, /42…0506/);
  assert.match(html, /上次核验/);
  assert.match(html, /<div class="cb-current-actions"><button[^>]*data-cb-reverify[^>]*>重新核验<\/button><\/div>/);
  assert.match(html, /已登录并完成核验，后续将在后台自动运行/);
  assert.match(html, /<details class="cb-settings"/);
  assert.match(html, /<summary>管理个人账号<\/summary>/);
  assert.doesNotMatch(html.slice(html.indexOf('<details class="cb-settings"'), html.indexOf("</details>", html.indexOf('<details class="cb-settings"'))), /data-cb-reverify/);
  assert.doesNotMatch(html, /打开浏览器登录|打开窗口处理验证|打开窗口重新登录|我已登录完成/);
  assert.doesNotMatch(html, /data-cb-discover|data-cb-manual|data-cb-instance|refresh_binding|浏览器实例|buyer-inst-1|无感后台浏览器（隔离 Profile）/);
});

test("ready state keeps the main area clean and moves account management into collapsed details", async () => {
  const buyerState = {
    binding: {
      instance_id: "secret-hex-77",
      label: "买家小号",
      uid_masked: "42…0506",
      profile_key: "a".repeat(32),
      status: "verified",
      verified_at: "2026-12-19T09:00:00+08:00",
      last_error: null,
    },
    coverage: null,
  };
  const browser = buyerBrowserFixture({
    config: { enabled: true, idle_release: true, idle_minutes: 10, bind_instance: "secret-hex-77" },
    effective_binding: "secret-hex-77",
  });
  const ui = setupBuyerUi({ buyerState, browser });
  await ui.renderAuth();
  const card = cardOf(ui);
  const html = cardHtml(ui);
  assert.match(html, /data-cb-status>已就绪</);
  assert.match(html, /买家小号/);
  assert.match(html, /42…0506/);
  assert.match(html, /上次核验/);
  assert.match(html, /data-cb-reverify/);
  assert.doesNotMatch(html, /打开浏览器登录|打开窗口处理验证|打开窗口重新登录|我已登录完成|已完成验证，恢复监控/);
  assert.doesNotMatch(html, /secret-hex-77|浏览器实例|无感后台浏览器（隔离 Profile）/);
  assert.match(html, /<details class="cb-settings"\s*>/);
  assert.doesNotMatch(html, /<details class="cb-settings" open/);
  const detailsStart = html.indexOf('<details class="cb-settings"');
  const detailsEnd = html.indexOf("</details>", detailsStart);
  const detailsHtml = html.slice(detailsStart, detailsEnd);
  assert.match(detailsHtml, /<summary>管理个人账号<\/summary>/);
  assert.match(detailsHtml, /data-cb-label/);
  assert.match(detailsHtml, /data-cb-save[^>]*>保存备注/);
  assert.match(detailsHtml, /data-buyer-browser-action="login"[^>]*>切换 \/ 重新登录个人号/);
  assert.match(detailsHtml, /data-cb-clear[^>]*>清空绑定/);
  assert.match(detailsHtml, /data-buyer-browser-config="disable"[^>]*>停用无感后台/);
  assert.doesNotMatch(detailsHtml, /data-cb-reverify/);
  assert.ok(card.querySelector("[data-cb-label]"));
  assert.ok(card.querySelector("[data-cb-save]"));
  assert.doesNotMatch(html, /data-buyer-browser-action="hide"|data-buyer-browser-action="refresh_binding"/);
});

test("saving account label posts only the existing binding and new label without showing the instance id", async () => {
  const buyerState = {
    binding: {
      instance_id: "secret-hex-77",
      label: "旧备注",
      uid_masked: "42…0506",
      profile_key: "a".repeat(32),
      status: "verified",
      verified_at: "2026-12-19T09:00:00+08:00",
      last_error: null,
    },
    coverage: null,
  };
  const browser = buyerBrowserFixture({
    config: { enabled: false, idle_release: true, idle_minutes: 10, bind_instance: "" },
  });
  const posts = [];
  const ui = setupBuyerUi({
    buyerState,
    browser,
    onSave: (body) => {
      posts.push(body);
      if (body.buyer_instance === "") {
        buyerState.binding = { instance_id: "", label: "", status: "unconfigured", verified_at: null, last_error: null };
        buyerState.coverage = null;
      } else {
        buyerState.binding = { ...buyerState.binding, label: body.buyer_label };
      }
      return { ok: true, ...buyerState };
    },
  });
  await ui.renderAuth();
  const input = cardOf(ui).querySelector("[data-cb-label]");
  assert.ok(input, "label input exists");
  input.value = "新备注名";
  input.oninput();
  await cardOf(ui).querySelector("[data-cb-save]").onclick();
  assert.deepEqual(posts, [{ buyer_instance: "secret-hex-77", buyer_label: "新备注名" }]);
  let html = cardHtml(ui);
  assert.match(html, /新备注名/);
  assert.match(html, /已保存账号备注/);
  assert.doesNotMatch(html, /secret-hex-77|浏览器实例/);

  await cardOf(ui).querySelector("[data-cb-clear]").onclick();
  assert.deepEqual(posts.at(-1), { buyer_instance: "" });
  html = cardHtml(ui);
  assert.match(html, /data-buyer-browser-action="login"[^>]*>打开浏览器登录/);
  assert.doesNotMatch(html, /secret-hex-77|data-cb-manual|data-cb-discover/);
});

test("switching buyer account from settings sends allow_switch on hide and resets afterwards", async () => {
  const buyerState = {
    binding: {
      instance_id: "buyer-inst-6",
      label: "买家小号",
      uid_masked: "42…0506",
      profile_key: "a".repeat(32),
      status: "verified",
      verified_at: "2026-12-19T09:00:00+08:00",
      last_error: null,
    },
    coverage: null,
  };
  const browser = buyerBrowserFixture({
    config: { enabled: true, idle_release: true, idle_minutes: 10, bind_instance: "buyer-inst-6" },
    effective_binding: "buyer-inst-6",
  });
  const actions = [];
  const ui = setupBuyerUi({
    buyerState,
    browser,
    onAction: (body) => {
      actions.push(body);
      if (body.action === "login") {
        return { ok: true, message: "已打开买家登录窗口", status: { ...browser, running: true, visible: true } };
      }
      return {
        ok: true,
        binding_synced: true,
        buyer: buyerState,
        status: { ...browser, config: { ...browser.config, enabled: true }, running: false, visible: false,
          effective_binding: "buyer-inst-6" },
      };
    },
  });
  await ui.renderAuth();
  await cardOf(ui).querySelector("[data-cb-switch-login]").onclick();
  assert.deepEqual(actions.at(-1), { role: "buyer", action: "login" });
  assert.match(cardHtml(ui), /浏览器窗口已打开，完成登录后点击「我已登录完成」/);

  await cardOf(ui).querySelector('[data-buyer-browser-action="hide"]').onclick();
  assert.deepEqual(actions.at(-1), {
    role: "buyer", action: "hide", enable: true, sync_binding: true, allow_switch: true,
  });
  assert.equal(ui.competitorBuyerState.allowSwitchOnHide, false);
});

test("switching buyer account keeps allow_switch across CfT install polling", async () => {
  const buyerState = {
    binding: {
      instance_id: "buyer-inst-6",
      label: "买家小号",
      uid_masked: "42…0506",
      profile_key: "a".repeat(32),
      status: "verified",
      verified_at: "2026-12-19T09:00:00+08:00",
      last_error: null,
    },
    coverage: null,
  };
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
    config: { enabled: true, idle_release: true, idle_minutes: 10, bind_instance: "buyer-inst-6" },
    effective_binding: "buyer-inst-6",
    extension_installed: false,
    extension_enabled: false,
    extension_auto_loaded: true,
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
  let status = browser;
  const actions = [];
  const ui = setupBuyerUi({
    buyerState,
    browser,
    onStatus: () => status,
    onAction: (body) => {
      actions.push(body);
      if (body.action === "install_cft") {
        status = { ...browser, cft: installingCft };
        return { ok: true, message: "开始准备内置浏览器", cft: installingCft, status };
      }
      if (body.action === "login") {
        status = {
          ...browser,
          extension_installed: true,
          extension_enabled: true,
          cft: installedCft,
          running: true,
          visible: true,
        };
        return { ok: true, message: "已打开买家登录窗口", status };
      }
      return {
        ok: true,
        binding_synced: true,
        buyer: buyerState,
        status: {
          ...browser,
          extension_installed: true,
          extension_enabled: true,
          cft: installedCft,
          config: { ...browser.config, enabled: true },
          running: false,
          visible: false,
          effective_binding: "buyer-inst-6",
        },
      };
    },
  });
  await ui.renderAuth();
  await cardOf(ui).querySelector("[data-cb-switch-login]").onclick();
  assert.deepEqual(actions, [{ role: "buyer", action: "install_cft" }]);
  assert.equal(ui.competitorBuyerState.allowSwitchOnHide, true);
  const timer = ui.takeTimer(1500);
  assert.ok(timer, "cft polling timer is scheduled");

  status = {
    ...browser,
    extension_installed: true,
    extension_enabled: true,
    cft: installedCft,
  };
  await timer.fn();
  assert.deepEqual(actions.at(-1), { role: "buyer", action: "login" });
  assert.equal(ui.competitorBuyerState.allowSwitchOnHide, true);

  await cardOf(ui).querySelector('[data-buyer-browser-action="hide"]').onclick();
  assert.deepEqual(actions.at(-1), {
    role: "buyer", action: "hide", enable: true, sync_binding: true, allow_switch: true,
  });
  assert.equal(ui.competitorBuyerState.allowSwitchOnHide, false);
});

test("reverify posts buyer check and keeps the ready state", async () => {
  const buyerState = {
    binding: {
      instance_id: "buyer-inst-4",
      label: "买家小号",
      uid_masked: "42…0506",
      profile_key: "a".repeat(32),
      status: "verified",
      verified_at: "2026-12-19T09:00:00+08:00",
      last_error: null,
    },
    coverage: null,
  };
  const browser = buyerBrowserFixture();
  const checks = [];
  const ui = setupBuyerUi({
    buyerState,
    browser,
    onCheck: (body) => {
      checks.push(body);
      return { ok: true, ...buyerState };
    },
  });
  await ui.renderAuth();
  await cardOf(ui).querySelector("[data-cb-reverify]").onclick();
  assert.deepEqual(checks, [{ buyer_instance: "buyer-inst-4" }]);
  assert.match(cardHtml(ui), /个人账号核验通过，已就绪/);
  assert.match(cardHtml(ui), /data-cb-status>已就绪</);
});

test("intervention states show verify or relogin prompts and recover after hide", async () => {
  const makeState = (code) => ({
    binding: {
      instance_id: "buyer-inst-5",
      label: "买家小号",
      uid_masked: "42…0506",
      profile_key: "d".repeat(32),
      status: "paused",
      verified_at: "2026-12-19T09:00:00+08:00",
      last_error: code,
      paused_reason: code,
    },
    coverage: null,
  });
  for (const code of ["risk", "identity_unverified"]) {
    const ui = setupBuyerUi({ buyerState: makeState(code), browser: buyerBrowserFixture() });
    await ui.renderAuth();
    const html = cardHtml(ui);
    assert.match(html, /data-cb-intervention="verify"/, code);
    assert.match(html, /data-buyer-browser-action="login"[^>]*>打开窗口处理验证/, code);
    assert.match(html, /data-cb-reverify/, code);
    assert.equal((html.match(/需人工验证/g) || []).length, 1, code);
    assert.match(html, /<section class="cb-current" data-cb-browser data-cb-intervention="verify"/, code);
    assert.doesNotMatch(html, /打开浏览器登录|打开窗口重新登录|buyer-inst-5|浏览器实例/, code);
  }
  for (const code of ["login", "buyer_changed", "buyer_identity_conflict", "bridge_unavailable", "buyer_identity_required"]) {
    const ui = setupBuyerUi({ buyerState: makeState(code), browser: buyerBrowserFixture() });
    await ui.renderAuth();
    const html = cardHtml(ui);
    assert.match(html, /data-cb-intervention="relogin"/, code);
    assert.match(html, /data-buyer-browser-action="login"[^>]*>打开窗口重新登录/, code);
    assert.match(html, /data-cb-reverify/, code);
    assert.doesNotMatch(html, /打开浏览器登录|打开窗口处理验证|buyer-inst-5|浏览器实例/, code);
  }

  const verifiedBuyer = {
    binding: {
      instance_id: "buyer-inst-5",
      label: "买家小号",
      uid_masked: "42…0506",
      profile_key: "a".repeat(32),
      status: "verified",
      verified_at: "2026-12-19T11:00:00+08:00",
      last_error: "",
    },
    coverage: null,
  };
  const verifyActions = [];
  const verifyUi = setupBuyerUi({
    buyerState: makeState("risk"),
    browser: buyerBrowserFixture(),
    onAction: (body) => {
      verifyActions.push(body);
      if (body.action === "login") {
        return { ok: true, message: "已打开买家登录窗口", status: { ...buyerBrowserFixture(), running: true, visible: true } };
      }
      return {
        ok: true,
        binding_synced: true,
        buyer: verifiedBuyer,
        status: { ...buyerBrowserFixture(), config: { enabled: true, idle_release: true, idle_minutes: 10, bind_instance: "" }, running: false, visible: false },
      };
    },
  });
  await verifyUi.renderAuth();
  await cardOf(verifyUi).querySelector('[data-buyer-browser-action="login"]').onclick();
  let html = cardHtml(verifyUi);
  assert.match(html, /浏览器窗口已打开，完成验证后点击「已完成验证，恢复监控」/);
  assert.doesNotMatch(html, /遇到平台验证（滑块或安全验证），请/);
  assert.match(html, /data-buyer-browser-action="hide"[^>]*>已完成验证，恢复监控/);
  assert.match(html, /data-buyer-browser-action="login"[^>]*>重新打开窗口/);
  await cardOf(verifyUi).querySelector('[data-buyer-browser-action="hide"]').onclick();
  assert.deepEqual(verifyActions.at(-1), { role: "buyer", action: "hide", enable: true, sync_binding: true });
  html = cardHtml(verifyUi);
  assert.match(html, /已完成验证，竞品监控已恢复/);
  assert.match(html, /data-cb-status>已就绪</);
  assert.doesNotMatch(html, /data-buyer-browser-action="hide"/);

  const loginActions = [];
  const loginUi = setupBuyerUi({
    buyerState: makeState("login"),
    browser: buyerBrowserFixture(),
    onAction: (body) => {
      loginActions.push(body);
      if (body.action === "login") {
        return { ok: true, message: "已打开买家登录窗口", status: { ...buyerBrowserFixture(), running: true, visible: true } };
      }
      return {
        ok: true,
        binding_synced: true,
        buyer: verifiedBuyer,
        status: { ...buyerBrowserFixture(), config: { enabled: true, idle_release: true, idle_minutes: 10, bind_instance: "" }, running: false, visible: false },
      };
    },
  });
  await loginUi.renderAuth();
  await cardOf(loginUi).querySelector('[data-buyer-browser-action="login"]').onclick();
  html = cardHtml(loginUi);
  assert.match(html, /data-buyer-browser-action="hide"[^>]*>我已登录完成/);
  assert.match(html, /data-buyer-browser-action="login"[^>]*>重新打开窗口/);
  await cardOf(loginUi).querySelector('[data-buyer-browser-action="hide"]').onclick();
  assert.deepEqual(loginActions.at(-1), { role: "buyer", action: "hide", enable: true, sync_binding: true });
  html = cardHtml(loginUi);
  assert.match(html, /已登录并完成核验，后续将在后台自动运行/);
  assert.match(html, /data-cb-status>已就绪</);
});

test("hide failures guide users back to the browser window without instance id copy", async () => {
  const browser = buyerBrowserFixture({
    config: { enabled: true, idle_release: true, idle_minutes: 10, bind_instance: "" },
  });
  const ui = setupBuyerUi({
    buyerState: emptyBuyerState(),
    browser,
    onAction: (body) => {
      if (body.action === "login") {
        return { ok: true, message: "已打开买家登录窗口", status: { ...browser, running: true, visible: true } };
      }
      return { ok: false, error: "尚未登录", code: "not_logged_in" };
    },
  });
  await ui.renderAuth();
  await cardOf(ui).querySelector('[data-buyer-browser-action="login"]').onclick();
  await cardOf(ui).querySelector('[data-buyer-browser-action="hide"]').onclick();
  let html = cardHtml(ui);
  assert.match(html, /尚未在浏览器中完成登录，请重新打开浏览器窗口登录个人淘宝号后再点「我已登录完成」/);
  assert.match(html, /data-buyer-browser-action="hide"/);
  assert.doesNotMatch(html, /实例 ID|手动填写|发现买家账号|请选择或填写/);

  const browser2 = buyerBrowserFixture({
    config: { enabled: true, idle_release: true, idle_minutes: 10, bind_instance: "" },
  });
  const ui2 = setupBuyerUi({
    buyerState: emptyBuyerState(),
    browser: browser2,
    onAction: (body) => {
      if (body.action === "login") {
        return { ok: true, message: "已打开买家登录窗口", status: { ...browser2, running: true, visible: true } };
      }
      return {
        ok: true,
        binding_synced: false,
        binding_error_code: "not_logged_in",
        binding_error: "not_logged_in",
        status: { ...browser2, running: false, visible: false },
      };
    },
  });
  await ui2.renderAuth();
  await cardOf(ui2).querySelector('[data-buyer-browser-action="login"]').onclick();
  await cardOf(ui2).querySelector('[data-buyer-browser-action="hide"]').onclick();
  html = cardHtml(ui2);
  assert.match(html, /尚未在浏览器中完成登录，请重新打开浏览器窗口登录个人淘宝号后再点「我已登录完成」/);
  assert.match(html, /data-buyer-browser-action="login"[^>]*>打开浏览器登录/);
  assert.doesNotMatch(html, /实例 ID|手动填写|发现买家账号/);
});

test("enabled silent browser replaces bridge_unavailable copy with wake-up guidance", async () => {
  const binding = {
    instance_id: "buyer-inst-1",
    label: "买家号",
    uid_masked: "42…0506",
    status: "bridge_unavailable",
    verified_at: "",
    last_error: "bridge_unavailable",
  };
  const browser = buyerBrowserFixture({
    config: { enabled: true, idle_release: true, idle_minutes: 10, bind_instance: "" },
    effective_binding: "buyer-inst-1",
  });
  const ui = setupBuyerUi({ buyerState: { binding, coverage: null }, browser });
  await ui.renderAuth();
  let html = ui.html();
  assert.match(html, /后台买家浏览器尚未唤醒或未完成登录/);
  assert.match(html, /重新核验/);
  assert.match(html, /data-cb-status>取数桥未连接</);
  assert.match(html, /data-buyer-browser-action="login"[^>]*>打开窗口重新登录/);
  assert.doesNotMatch(html, /启动独立 Chrome|实例 ID|buyer-inst-1/);

  browser.config.enabled = false;
  await ui.renderAuth();
  html = ui.html();
  assert.match(html, /内置浏览器尚未就绪或登录态已失效，请在新打开的浏览器窗口中重新登录个人淘宝号/);
  assert.doesNotMatch(html, /后台买家浏览器尚未唤醒/);
});

test("disable silent mode posts buyer scoped config and removes the control", async () => {
  const buyerState = {
    binding: {
      instance_id: "buyer-inst-2",
      label: "买家号",
      uid_masked: "42…0506",
      profile_key: "a".repeat(32),
      status: "verified",
      verified_at: "2026-12-19T09:00:00+08:00",
      last_error: null,
    },
    coverage: null,
  };
  const browser = buyerBrowserFixture({
    config: { enabled: true, idle_release: true, idle_minutes: 10, bind_instance: "" },
    effective_binding: "buyer-inst-2",
  });
  const configCalls = [];
  const ui = setupBuyerUi({
    buyerState,
    browser,
    onConfig: (body) => {
      configCalls.push(body);
      browser.config = { ...browser.config, enabled: false };
      return { ok: true, config: browser.config, status: { ...browser } };
    },
  });
  await ui.renderAuth();
  await cardOf(ui).querySelector('[data-buyer-browser-config="disable"]').onclick();
  assert.deepEqual(configCalls, [{ role: "buyer", enabled: false }]);
  assert.equal(ui.requests.at(-1).endpoint, "/api/browser/config");
  const html = cardHtml(ui);
  assert.match(html, /已停用无感后台/);
  assert.doesNotMatch(html, /data-buyer-browser-config="disable"|data-buyer-browser-action="refresh_binding"/);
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
  assert.doesNotMatch(cardHtml(ui), /data-cb-cft-ready|已内置自动加载取数桥/);
  assert.match(html, /data-buyer-browser-action="login"[^>]*>打开浏览器登录/);
  assert.doesNotMatch(html, /data-buyer-browser-action="system_chrome"|正在准备内置浏览器/);

  await cardOf(ui).querySelector('[data-buyer-browser-action="login"]').onclick();
  assert.deepEqual(actions, [{ role: "buyer", action: "login" }]);
  const actionRequests = ui.requests.filter((request) => request.endpoint === "/api/browser/action");
  assert.equal(actionRequests.length, 1);
  assert.equal(actionRequests[0].method, "POST");
  assert.equal(actionRequests[0].body.action, "login");
  assert.match(cardHtml(ui), /已打开买家登录窗口/);
  assert.match(cardHtml(ui), /data-buyer-browser-action="hide"[^>]*>我已登录完成/);
  assert.doesNotMatch(cardHtml(ui), /data-cb-cft-ready|已内置自动加载取数桥/);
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
  assert.match(ui.html(), /data-buyer-browser-action="login"[^>]*>打开浏览器登录</);
  assert.equal(cardOf(ui).querySelector('[data-buyer-browser-action="login"]').disabled, false);

  await cardOf(ui).querySelector('[data-buyer-browser-action="login"]').onclick();
  assert.deepEqual(actions, [{ role: "buyer", action: "install_cft" }]);
  const actionRequest = ui.requests.find((request) => request.endpoint === "/api/browser/action");
  assert.equal(actionRequest.method, "POST");
  assert.deepEqual(actionRequest.body, { role: "buyer", action: "install_cft" });
  const html = cardHtml(ui);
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
  assert.match(ui.html(), /尚未绑定买家账号/);
  await cardOf(ui).querySelector('[data-buyer-browser-action="login"]').onclick();
  assert.deepEqual(actions, [{ role: "buyer", action: "install_cft" }]);
  assert.match(cardHtml(ui), /正在准备内置浏览器 5%\.\.\./);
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
  html = cardHtml(ui);
  assert.doesNotMatch(html, /data-cb-cft-ready|已内置自动加载取数桥/);
  assert.match(html, /data-buyer-browser-action="hide"[^>]*>我已登录完成/);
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
  assert.match(cardHtml(ui), /已打开配置窗口/);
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
  assert.match(cardHtml(readyUi), /已打开买家登录窗口/);
  assert.doesNotMatch(cardHtml(readyUi), /data-cb-cft-ready|已内置自动加载取数桥/);
  assert.match(cardHtml(readyUi), /data-buyer-browser-action="hide"[^>]*>我已登录完成/);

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
  assert.match(cardHtml(failedUi), /内置浏览器自动准备失败：下载内置浏览器失败：磁盘已满/);
  assert.match(cardHtml(failedUi), /data-buyer-browser-action="system_chrome"[^>]*>仍用系统 Chrome 打开</);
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
  assert.match(cardHtml(ui), /已打开配置窗口/);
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
