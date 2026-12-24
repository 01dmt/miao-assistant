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
    "shopBrowserState",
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
    ...overrides,
  };
}

function shopBrowserFixture(overrides = {}) {
  return {
    role: "shop",
    supported: true,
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
    detected_instance_id: "",
    effective_binding: "",
    running: false,
    visible: false,
    last_error: "",
    vault_account: null,
    ...overrides,
  };
}

function setupUi({ buyerState, buyerBrowser, shopBrowser = null, onStatus, onAction, onConfig } = {}) {
  buyerState.buyer_browser = buyerBrowser;
  return app({
    fetchOverride: ({ url, endpoint, method, body }) => {
      if (endpoint === "/api/auth/config") return jsonResponse(authConfig());
      if (endpoint === "/api/system/status") return jsonResponse(null);
      if (endpoint === "/api/auth/sources") return jsonResponse({ platform: "macos", shops: [] });
      if (endpoint === "/api/browser/status" && method === "GET") {
        if (onStatus) return jsonResponse(onStatus({ url, role: new URL(url, "http://localhost").searchParams.get("role") }));
        const role = new URL(url, "http://localhost").searchParams.get("role");
        if (role === "shop") return jsonResponse(shopBrowser);
        return jsonResponse(buyerBrowser);
      }
      if (endpoint === "/api/auth/competitor-buyer" && method === "GET") return jsonResponse(buyerState);
      if (endpoint === "/api/auth/competitor-buyer/discover" && method === "POST") {
        return jsonResponse({ instances: [] });
      }
      if (endpoint === "/api/browser/action" && method === "POST") {
        return jsonResponse(onAction ? onAction(body) : { ok: true, message: "已处理", status: buyerBrowser });
      }
      if (endpoint === "/api/browser/config" && method === "POST") {
        return jsonResponse(onConfig ? onConfig(body) : { ok: true, config: { enabled: false }, status: buyerBrowser });
      }
      return null;
    },
  });
}

const cardOf = (ui) => ui.node("viewRoot").querySelector("#competitorBuyerCard");
const shopMountHtml = (ui) => ui.node("viewRoot").querySelector("#shopBrowserMount")?.innerHTML || "";

function buyerStateWith(instanceId, label = "旧买家") {
  return {
    binding: {
      instance_id: instanceId,
      label,
      status: "verified",
      verified_at: "2026-12-19T09:00:00+08:00",
      last_error: null,
    },
    coverage: null,
  };
}

test("buyer hide sends sync_binding and adopts the synced buyer binding with a success message", async () => {
  const buyerState = buyerStateWith("old-instance");
  const browser = buyerBrowserFixture({ effective_binding: "old-instance" });
  const actions = [];
  const syncedBuyer = {
    binding: {
      instance_id: "buyer-inst-2",
      label: "新买家号",
      status: "verified",
      verified_at: "2026-12-19T10:00:00+08:00",
      last_error: "",
    },
    coverage: {
      item_id: "1088705488446",
      captured_at: "2026-12-19T09:30:00+08:00",
      main_images_1x1: 2,
    },
  };
  const ui = setupUi({
    buyerState,
    buyerBrowser: browser,
    shopBrowser: null,
    onStatus: ({ role }) => (role === "shop" ? null : browser),
    onAction: (body) => {
      actions.push(body);
      return {
        ok: true,
        message: "已切回后台",
        binding_synced: true,
        buyer: syncedBuyer,
        status: { ...browser, config: { ...browser.config, enabled: true }, running: false, visible: false,
          effective_binding: "buyer-inst-2" },
      };
    },
  });
  ui.state.tab = "auth";
  await ui.renderAuth();
  await cardOf(ui).querySelector('[data-buyer-browser-action="hide"]').onclick();

  assert.deepEqual(actions.at(-1), { role: "buyer", action: "hide", enable: true, sync_binding: true });
  const request = ui.requests.find((row) => row.endpoint === "/api/browser/action");
  assert.equal(request.method, "POST");
  assert.equal(request.body.sync_binding, true);
  const card = cardOf(ui);
  const html = card.innerHTML;
  assert.match(html, /新买家号/);
  assert.match(html, /实例 buyer-inst-2/);
  assert.match(html, /已切回后台启用无感，并自动切换绑定且核验通过/);
  assert.match(html, /data-cb-feedback[^>]*is-success|cb-feedback is-success/);
  assert.equal(card.querySelector("[data-cb-manual]").value, "");
  assert.equal(ui.competitorBuyerState.binding.instance_id, "buyer-inst-2");
  assert.equal(ui.competitorBuyerState.feedbackTone, "success");
});

test("buyer hide reports why binding sync failed and fills the effective instance as draft", async () => {
  const buyerState = buyerStateWith("old-instance");
  const browser = buyerBrowserFixture({ effective_binding: "buyer-inst-7" });
  const ui = setupUi({
    buyerState,
    buyerBrowser: browser,
    shopBrowser: null,
    onStatus: ({ role }) => (role === "shop" ? null : browser),
    onAction: () => ({
      ok: true,
      binding_synced: false,
      binding_error: "not_logged_in",
      instance_id: "buyer-inst-7",
      status: { ...browser, config: { ...browser.config, enabled: true }, running: false, visible: false,
        effective_binding: "buyer-inst-7" },
    }),
  });
  ui.state.tab = "auth";
  await ui.renderAuth();
  await cardOf(ui).querySelector('[data-buyer-browser-action="hide"]').onclick();

  const card = cardOf(ui);
  assert.match(card.innerHTML, /已切回后台，但买家账号尚未登录，请打开买家登录窗扫码登录/);
  assert.equal(card.querySelector("[data-cb-manual]").value, "buyer-inst-7");
  assert.equal(ui.competitorBuyerState.feedbackTone, "error");
  assert.equal(ui.competitorBuyerState.binding.instance_id, "old-instance");

  const otherState = buyerStateWith("old-instance");
  const otherBrowser = buyerBrowserFixture({ effective_binding: "buyer-inst-8" });
  const otherUi = setupUi({
    buyerState: otherState,
    buyerBrowser: otherBrowser,
    shopBrowser: null,
    onStatus: ({ role }) => (role === "shop" ? null : otherBrowser),
    onAction: () => ({
      ok: true,
      binding_synced: false,
      binding_error: "buyer_changed",
      instance_id: "buyer-inst-8",
      status: { ...otherBrowser, config: { ...otherBrowser.config, enabled: true }, effective_binding: "buyer-inst-8" },
    }),
  });
  otherUi.state.tab = "auth";
  await otherUi.renderAuth();
  await cardOf(otherUi).querySelector('[data-buyer-browser-action="hide"]').onclick();
  assert.match(cardOf(otherUi).innerHTML, /已切回后台，但自动切换绑定未完成：当前登录的个人账号与绑定不符/);
  assert.equal(cardOf(otherUi).querySelector("[data-cb-manual]").value, "buyer-inst-8");
});

test("buyer low-frequency browser controls live inside the advanced details but remain clickable", async () => {
  const buyerState = buyerStateWith("old-instance");
  const browser = buyerBrowserFixture({
    config: { enabled: true, idle_release: true, idle_minutes: 10, bind_instance: "" },
  });
  const configCalls = [];
  const actionCalls = [];
  const ui = setupUi({
    buyerState,
    buyerBrowser: browser,
    shopBrowser: null,
    onStatus: ({ role }) => (role === "shop" ? null : browser),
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
  ui.state.tab = "auth";
  await ui.renderAuth();

  const html = ui.html();
  const detailsStart = html.indexOf('<details class="cb-browser-advanced"');
  assert.ok(detailsStart >= 0, "advanced details exists when silent mode is enabled");
  const detailsEnd = html.indexOf("</details>", detailsStart);
  assert.ok(detailsEnd > detailsStart);
  const detailsHtml = html.slice(detailsStart, detailsEnd);
  assert.match(detailsHtml, /高级选项（实例识别 \/ 停用无感）/);
  assert.match(detailsHtml, /data-buyer-browser-config="disable"/);
  assert.match(detailsHtml, /data-buyer-browser-action="refresh_binding"/);

  const browserSectionStart = html.indexOf('data-cb-browser');
  assert.ok(browserSectionStart >= 0, "buyer browser section exists");
  const actionsStart = html.indexOf('<div class="cb-current-actions">', browserSectionStart);
  const actionsEnd = html.indexOf("</div>", actionsStart);
  const actionsHtml = html.slice(actionsStart, actionsEnd);
  assert.match(actionsHtml, /data-buyer-browser-action="login"/);
  assert.match(actionsHtml, /data-buyer-browser-action="hide"/);
  assert.doesNotMatch(actionsHtml, /data-buyer-browser-config="disable"|data-buyer-browser-action="refresh_binding"/);

  await cardOf(ui).querySelector('[data-buyer-browser-config="disable"]').onclick();
  assert.deepEqual(configCalls, [{ role: "buyer", enabled: false }]);
  assert.equal(ui.requests.at(-1).endpoint, "/api/browser/config");

  browser.config = { ...browser.config, enabled: true };
  await ui.renderAuth();
  await cardOf(ui).querySelector('[data-buyer-browser-action="refresh_binding"]').onclick();
  assert.deepEqual(actionCalls, [{ role: "buyer", action: "refresh_binding" }]);
  assert.equal(cardOf(ui).querySelector("[data-cb-manual]").value, "buyer-inst-3");
  assert.match(cardOf(ui).innerHTML, /已识别买家实例 buyer-inst-3/);
});

test("shop silent browser bar renders, installs CfT, auto logs in after polling and hides with idle_release", async () => {
  const buyerState = { binding: { instance_id: "", label: "", status: "unconfigured", verified_at: null, last_error: null }, coverage: null };
  const buyerBrowser = buyerBrowserFixture({ config: { enabled: false, idle_release: true, idle_minutes: 10, bind_instance: "" } });
  const idleShop = shopBrowserFixture({
    config: { enabled: false, idle_release: true, idle_minutes: 10, bind_instance: "" },
    cft: { installed: false, version: "", installing: false, stage: "idle", percent: 0, downloaded_mb: 0, total_mb: 152.0, error: "" },
  });
  let shopStatus = idleShop;
  const actions = [];
  const ui = setupUi({
    buyerState,
    buyerBrowser,
    shopBrowser: idleShop,
    onStatus: ({ role }) => (role === "shop" ? shopStatus : buyerBrowser),
    onAction: (body) => {
      actions.push(body);
      if (body.action === "install_cft") {
        shopStatus = shopBrowserFixture({
          config: { enabled: false, idle_release: true, idle_minutes: 10, bind_instance: "" },
          cft: { installed: false, version: "", installing: true, stage: "downloading", percent: 40, downloaded_mb: 60.0, total_mb: 152.0, error: "" },
        });
        return { ok: true, message: "开始准备内置浏览器", status: shopStatus };
      }
      if (body.action === "login") {
        return { ok: true, message: "已打开店铺登录窗", status: { ...shopStatus, running: true, visible: true } };
      }
      if (body.action === "hide") {
        shopStatus = shopBrowserFixture({
          config: { enabled: true, idle_release: true, idle_minutes: 10, bind_instance: "" },
          vault_account: { ready: true, saved_at: "2026-12-19T11:00:00+08:00" },
        });
        return {
          ok: true,
          message: "已切回后台并启用无感",
          vault_account: { ready: true, saved_at: "2026-12-19T11:00:00+08:00" },
          status: shopStatus,
        };
      }
      return { ok: true, message: "已处理", status: shopStatus };
    },
  });
  ui.state.tab = "auth";
  await ui.renderAuth();

  let html = ui.html();
  assert.match(html, /店铺无感后台浏览器/);
  assert.match(html, /data-shop-browser-action="login"[^>]*>打开店铺登录窗/);
  assert.match(html, /data-shop-browser-action="hide"[^>]*>切回后台并启用无感/);
  assert.match(html, /data-shop-browser-status/);

  await ui.node("viewRoot").querySelector('[data-shop-browser-action="login"]').onclick();
  assert.deepEqual(actions.at(-1), { role: "shop", action: "install_cft" });
  html = shopMountHtml(ui);
  assert.match(html, /正在准备内置浏览器 40%/);
  assert.match(html, /正在自动下载内置浏览器（60\.0 \/ 152\.0 MB），完成后将自动打开店铺登录窗/);
  const timer = ui.takeTimer(1500);
  assert.ok(timer, "shop CfT polling timer is scheduled");

  shopStatus = shopBrowserFixture({
    config: { enabled: false, idle_release: true, idle_minutes: 10, bind_instance: "" },
  });
  await timer.fn();
  assert.deepEqual(actions, [
    { role: "shop", action: "install_cft" },
    { role: "shop", action: "login" },
  ]);
  const pollRequest = ui.requests.filter((row) => row.endpoint === "/api/browser/status").at(-1);
  assert.match(pollRequest.url, /role=shop/);
  assert.equal(ui.takeTimer(1500), null, "polling stops once CfT is installed");
  assert.match(shopMountHtml(ui), /data-shop-cft-ready>已内置自动加载取数桥/);
  assert.match(shopMountHtml(ui), /已打开店铺登录窗/);

  await ui.node("viewRoot").querySelector('[data-shop-browser-action="login"]').onclick();
  assert.deepEqual(actions.at(-1), { role: "shop", action: "login" });

  await ui.node("viewRoot").querySelector('[data-shop-browser-action="hide"]').onclick();
  assert.deepEqual(actions.at(-1), { role: "shop", action: "hide", enable: true, idle_release: true });
  html = shopMountHtml(ui);
  assert.match(html, /已切回后台并启用无感/);
  assert.match(html, /vault_account 快照已就绪/);
});

test("shop browser bar shows installed CfT badge and skips install_cft when already installed", async () => {
  const buyerState = { binding: { instance_id: "", label: "", status: "unconfigured", verified_at: null, last_error: null }, coverage: null };
  const buyerBrowser = buyerBrowserFixture({ config: { enabled: false, idle_release: true, idle_minutes: 10, bind_instance: "" } });
  const installedShop = shopBrowserFixture({
    config: { enabled: true, idle_release: true, idle_minutes: 10, bind_instance: "" },
    vault_account: { ready: true, saved_at: "2026-12-19T10:00:00+08:00" },
  });
  const actions = [];
  const ui = setupUi({
    buyerState,
    buyerBrowser,
    shopBrowser: installedShop,
    onStatus: ({ role }) => (role === "shop" ? installedShop : buyerBrowser),
    onAction: (body) => {
      actions.push(body);
      return { ok: true, message: body.action === "login" ? "已打开店铺登录窗" : "已切回后台", status: installedShop };
    },
  });
  ui.state.tab = "auth";
  await ui.renderAuth();
  const html = ui.html();
  assert.match(html, /data-shop-cft-ready>已内置自动加载取数桥/);
  assert.match(html, /vault_account 快照已就绪/);

  await ui.node("viewRoot").querySelector('[data-shop-browser-action="login"]').onclick();
  assert.deepEqual(actions, [{ role: "shop", action: "login" }]);
});

test("leaving the account tab clears shop CfT polling timers", async () => {
  const buyerState = { binding: { instance_id: "", label: "", status: "unconfigured", verified_at: null, last_error: null }, coverage: null };
  const buyerBrowser = buyerBrowserFixture({ config: { enabled: false, idle_release: true, idle_minutes: 10, bind_instance: "" } });
  const idleShop = shopBrowserFixture({
    config: { enabled: false, idle_release: true, idle_minutes: 10, bind_instance: "" },
    cft: { installed: false, version: "", installing: false, stage: "idle", percent: 0, downloaded_mb: 0, total_mb: 152.0, error: "" },
  });
  const installingShop = shopBrowserFixture({
    config: { enabled: false, idle_release: true, idle_minutes: 10, bind_instance: "" },
    cft: { installed: false, version: "", installing: true, stage: "downloading", percent: 25, downloaded_mb: 38.0, total_mb: 152.0, error: "" },
  });
  const ui = setupUi({
    buyerState,
    buyerBrowser,
    shopBrowser: idleShop,
    onStatus: ({ role }) => (role === "shop" ? idleShop : buyerBrowser),
    onAction: () => ({ ok: true, message: "开始准备内置浏览器", status: installingShop }),
  });
  ui.state.tab = "auth";
  await ui.renderAuth();
  await ui.node("viewRoot").querySelector('[data-shop-browser-action="login"]').onclick();
  assert.ok(ui.takeTimer(1500), "shop polling timer exists on the account tab");

  ui.state.tab = "overview";
  const pending = ui.renderActiveTab();
  assert.equal(ui.takeTimer(1500), null, "shop polling timer is cleared when leaving the account tab");
  await pending.catch(() => {});
});
