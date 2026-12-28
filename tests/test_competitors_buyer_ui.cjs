const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../web/competitors.js"), "utf8");

function decodeHtml(str) {
  return String(str ?? "")
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&amp;/g, "&");
}

function matchSelector(el, sel) {
  return String(sel || "").split(",").some((part) => {
    const s = part.trim();
    const m = s.match(/^([a-zA-Z0-9-]+)?\[([a-zA-Z0-9-]+)(?:="([^"]*)")?\]$/);
    if (!m) return false;
    const [, tag, attr, value] = m;
    if (tag && el.tagName.toLowerCase() !== tag.toLowerCase()) return false;
    if (!Object.hasOwn(el.attrs, attr)) return false;
    if (value !== undefined && el.attrs[attr] !== value) return false;
    return true;
  });
}

class MockElement {
  constructor(tagName = "div", attrs = {}) {
    this.tagName = String(tagName || "div").toUpperCase();
    this.attrs = { ...attrs };
    this.dataset = {};
    for (const [key, value] of Object.entries(this.attrs)) {
      if (!key.startsWith("data-")) continue;
      const camel = key.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
      this.dataset[camel] = value;
    }
    this.hidden = false;
    this.disabled = Object.hasOwn(this.attrs, "disabled");
    this.style = {};
    this.textContent = "";
  }
  getAttribute(name) {
    return Object.hasOwn(this.attrs, name) ? this.attrs[name] : null;
  }
  hasAttribute(name) {
    return Object.hasOwn(this.attrs, name);
  }
  setAttribute(name, value) {
    this.attrs[name] = String(value ?? "");
  }
  removeAttribute(name) {
    delete this.attrs[name];
  }
  closest(sel) {
    return matchSelector(this, sel) ? this : null;
  }
  matches(sel) {
    return matchSelector(this, sel);
  }
  querySelector() { return null; }
  querySelectorAll() { return []; }
  focus() {}
  select() {}
  scrollIntoView() {}
  append() {}
  remove() {}
}

function parseButtons(html) {
  const buttons = [];
  const re = /<button\b([^>]*)>([\s\S]*?)<\/button>/gi;
  let m;
  while ((m = re.exec(String(html || "")))) {
    const attrs = {};
    const attrRe = /([a-zA-Z0-9:-]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'))?/g;
    let a;
    while ((a = attrRe.exec(m[1]))) {
      const name = a[1].toLowerCase();
      attrs[name] = a[2] !== undefined ? decodeHtml(a[2]) : (a[3] !== undefined ? decodeHtml(a[3]) : "");
    }
    buttons.push({
      attrs,
      label: decodeHtml(m[2].replace(/<[^>]*>/g, "")).trim(),
      html: m[0],
    });
  }
  return buttons;
}

function makeRoot() {
  const listeners = new Map();
  return {
    id: "compRoot",
    innerHTML: "",
    scrollTop: 0,
    addEventListener(type, handler) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(handler);
    },
    removeEventListener(type, handler) {
      const list = listeners.get(type) || [];
      const index = list.indexOf(handler);
      if (index >= 0) list.splice(index, 1);
    },
    dispatch(type, event) {
      return (listeners.get(type) || []).map((handler) => handler(event));
    },
    contains() { return false; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    focus() {},
  };
}

function jsonTextResponse(data, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => JSON.stringify(data),
  };
}

function loadCompetitors({ fetchHandler = null } = {}) {
  const requests = [];
  const opened = [];
  const toasts = [];
  const root = makeRoot();
  const context = vm.createContext({
    console,
    URL,
    URLSearchParams,
    Blob,
    AbortController: globalThis.AbortController,
    setTimeout: () => 1,
    clearTimeout: () => {},
    setInterval: () => 1,
    clearInterval: () => {},
    Element: MockElement,
    document: {
      getElementById: () => null,
      createElement: () => new MockElement(),
      body: { append() {} },
      addEventListener() {},
      removeEventListener() {},
      activeElement: null,
      hidden: false,
      querySelector: () => null,
      querySelectorAll: () => [],
    },
    location: { hostname: "localhost" },
    window: {
      location: { hostname: "localhost" },
      open(...args) { opened.push(args); return {}; },
      addEventListener() {},
    },
    navigator: {},
    async fetch(url, init = {}) {
      const method = init.method || "GET";
      const endpoint = String(url).split("?")[0];
      const body = init.body ? JSON.parse(init.body) : undefined;
      const request = { url: String(url), endpoint, method, body };
      requests.push(request);
      if (fetchHandler) {
        const custom = await fetchHandler(request);
        if (custom) return custom;
      }
      return jsonTextResponse({ error: "unexpected request", code: "not_found" }, 404);
    },
  });
  vm.runInContext(source, context);
  const api = context.MiaoCompetitors;
  const host = {
    root,
    isActive: () => true,
    showToast: (message, type) => toasts.push({ message, type }),
  };
  return { api, root, host, requests, opened, toasts };
}

function buyerPayload(binding, extra = {}) {
  return { binding, coverage: null, ...extra };
}

function healthyBinding(overrides = {}) {
  return {
    instance_id: "e88270bc",
    label: "买家账号",
    status: "verified",
    verified_at: "2026-12-19T09:00:00+08:00",
    last_error: null,
    paused_reason: null,
    ...overrides,
  };
}

function createUi({ buyerState, list, onAction }) {
  let currentBuyer = buyerState;
  const ui = loadCompetitors({
    fetchHandler: ({ endpoint, method, body }) => {
      if (endpoint === "/api/auth/competitor-buyer" && method === "GET") {
        return jsonTextResponse(currentBuyer);
      }
      if (endpoint === "/api/competitors" && method === "GET") {
        return jsonTextResponse(list || { items: [], config: { buyer_instance: "", scheduler_enabled: null } });
      }
      if (endpoint === "/api/browser/action" && method === "POST") {
        return jsonTextResponse(onAction ? onAction(body, { setBuyer: (v) => { currentBuyer = v; } }) : { ok: true });
      }
      return null;
    },
  });
  return {
    ...ui,
    setBuyer(value) { currentBuyer = value; },
    get buyer() { return currentBuyer; },
  };
}

function htmlOf(ui) {
  return ui.root.innerHTML;
}

function buyerActionsHtml(html) {
  return html.match(/<div class="comp-buyer-actions">([\s\S]*?)<\/div>/)?.[1] || "";
}

async function clickButton(ui, attr, value) {
  const buttons = parseButtons(htmlOf(ui));
  const found = buttons.find((button) => button.attrs[attr] === value);
  assert.ok(found, `expected button with ${attr}="${value}"`);
  const target = new MockElement("button", found.attrs);
  target.textContent = found.label;
  const results = ui.root.dispatch("click", {
    target,
    preventDefault() {},
    stopPropagation() {},
  });
  for (const result of results) {
    if (result && typeof result.then === "function") await result;
  }
  await new Promise((resolve) => setImmediate(resolve));
  return found;
}

test("healthy competitor buyer row hides instance ids and only offers account settings", async () => {
  const ui = createUi({
    buyerState: buyerPayload(healthyBinding(), { browser: { visible: false } }),
  });
  await ui.api.render(ui.host);
  const html = htmlOf(ui);
  assert.doesNotMatch(html, /e88270bc/);
  assert.doesNotMatch(html, /实例/);
  assert.doesNotMatch(html, /选择独立 Chrome|实例 ID/);
  assert.doesNotMatch(html, /data-comp-buyer-action/);
  const actions = buyerActionsHtml(html);
  assert.match(actions, /data-comp-go-auth[^>]*>账号设置</);
  assert.equal((actions.match(/<button/g) || []).length, 1);
  assert.equal(ui.api.state.buyerAction.windowOpen, false);
  assert.equal(ui.api.describeErrorCode("buyer_instance_required").includes("实例 ID"), false);
  assert.equal(ui.api.describeErrorCode("buyer_instance_required").includes("独立 Chrome"), false);
});

test("unbound buyer can open the built-in browser, finish login, and auto refresh", async () => {
  const unbound = buyerPayload({
    instance_id: "", label: "", status: "unconfigured", verified_at: null, last_error: null,
  }, { browser: { visible: false } });
  const verified = buyerPayload(healthyBinding({ instance_id: "buyer-inst-1" }));
  let hideCalls = 0;
  const ui = createUi({
    buyerState: unbound,
    onAction: (body, { setBuyer }) => {
      if (body.action === "login") {
        return { ok: true, message: "已打开买家浏览器窗口" };
      }
      if (body.action === "hide") {
        hideCalls += 1;
        setBuyer(verified);
        return { ok: true, binding_synced: true, message: "已切回后台并恢复监控", buyer: verified };
      }
      return { ok: true };
    },
  });
  await ui.api.render(ui.host);
  let html = htmlOf(ui);
  assert.match(html, /data-comp-buyer-action="login"[^>]*>打开浏览器登录</);
  assert.match(html, /data-comp-go-auth[^>]*>账号设置</);
  assert.match(html, /尚未登录买家账号/);

  const buyerGetsBefore = ui.requests.filter((r) => r.endpoint === "/api/auth/competitor-buyer" && r.method === "GET").length;
  await clickButton(ui, "data-comp-buyer-action", "login");
  const loginReq = ui.requests.filter((r) => r.endpoint === "/api/browser/action").at(-1);
  assert.equal(loginReq.method, "POST");
  assert.deepEqual(loginReq.body, { role: "buyer", action: "login" });
  assert.equal(ui.api.state.buyerAction.windowOpen, true);
  html = htmlOf(ui);
  assert.match(html, /浏览器窗口已打开，完成登录后点击「我已登录完成」/);
  assert.doesNotMatch(html, /尚未登录买家账号，点击「打开浏览器登录」完成登录/);
  assert.match(html, /data-comp-buyer-action="hide"[^>]*>我已登录完成</);
  assert.match(html, /data-comp-buyer-action="login"[^>]*>重新打开窗口</);

  await clickButton(ui, "data-comp-buyer-action", "hide");
  const hideReq = ui.requests.filter((r) => r.endpoint === "/api/browser/action").at(-1);
  assert.equal(hideReq.method, "POST");
  assert.deepEqual(hideReq.body, { role: "buyer", action: "hide", enable: true, sync_binding: true });
  assert.equal(hideCalls, 1);
  const buyerGetsAfter = ui.requests.filter((r) => r.endpoint === "/api/auth/competitor-buyer" && r.method === "GET").length;
  assert.ok(buyerGetsAfter > buyerGetsBefore, "hide success refreshes competitor buyer state");
  assert.equal(ui.api.state.buyerAction.windowOpen, false);
  assert.equal(ui.api.state.buyer.binding.instance_id, "buyer-inst-1");
  html = htmlOf(ui);
  assert.doesNotMatch(html, /data-comp-buyer-action/);
  assert.match(html, /data-comp-go-auth[^>]*>账号设置</);
  assert.match(html, /已切回后台并恢复监控/);
});

test("risk verification opens remote display url and lets the user resume monitoring", async () => {
  const risky = buyerPayload(healthyBinding({
    status: "paused", last_error: "risk", paused_reason: "risk",
  }));
  const recovered = buyerPayload(healthyBinding({ status: "verified", last_error: null, paused_reason: null }));
  const remotePath = "/vnc.html?autoconnect=true&resize=scale";
  const ui = createUi({
    buyerState: risky,
    onAction: (body, { setBuyer }) => {
      if (body.action === "login") {
        return {
          ok: true,
          message: "已按需拉起远程买家窗口",
          remote_display_port: 6080,
          remote_display_url_path: remotePath,
        };
      }
      if (body.action === "hide") {
        setBuyer(recovered);
        return { ok: true, binding_synced: true, message: "已完成验证，恢复监控", buyer: recovered };
      }
      return { ok: true };
    },
  });
  await ui.api.render(ui.host);
  let html = htmlOf(ui);
  assert.match(html, /data-comp-buyer-action="login"[^>]*>打开窗口处理验证</);
  assert.doesNotMatch(html, /e88270bc/);
  assert.doesNotMatch(html, /实例/);

  await clickButton(ui, "data-comp-buyer-action", "login");
  assert.equal(ui.opened.length, 1);
  assert.deepEqual(ui.opened[0], [
    "http://localhost:6080/vnc.html?autoconnect=true&resize=scale", "_blank", "noopener",
  ]);
  assert.equal(ui.api.state.buyerAction.remoteUrl, "http://localhost:6080/vnc.html?autoconnect=true&resize=scale");
  html = htmlOf(ui);
  assert.match(html, /远程画面：http:\/\/localhost:6080\/vnc\.html\?autoconnect=true&amp;resize=scale/);
  assert.match(html, /data-comp-buyer-feedback/);
  assert.match(html, /浏览器窗口已打开，完成验证后点击「已完成验证，恢复监控」/);
  assert.doesNotMatch(html, /买家账号遇到平台验证，请打开窗口完成验证后再试/);
  assert.match(html, /class="comp-buyer-feedback is-success"/);
  assert.doesNotMatch(html, /style="margin-top:6px/);
  assert.match(html, /href="http:\/\/localhost:6080\/vnc\.html\?autoconnect=true&amp;resize=scale"/);
  assert.match(html, /data-comp-buyer-action="hide"[^>]*>已完成验证，恢复监控</);
  assert.match(html, /data-comp-buyer-action="login"[^>]*>重新打开窗口</);

  const getsBefore = ui.requests.filter((r) => r.endpoint === "/api/competitors" && r.method === "GET").length;
  await clickButton(ui, "data-comp-buyer-action", "hide");
  const hideReq = ui.requests.filter((r) => r.endpoint === "/api/browser/action").at(-1);
  assert.deepEqual(hideReq.body, { role: "buyer", action: "hide", enable: true, sync_binding: true });
  const getsAfter = ui.requests.filter((r) => r.endpoint === "/api/competitors" && r.method === "GET").length;
  assert.ok(getsAfter > getsBefore, "verification completion refreshes the competitor list");
  html = htmlOf(ui);
  assert.doesNotMatch(html, /data-comp-buyer-action/);
  assert.match(html, /已完成验证，恢复监控/);
  assert.equal(ui.api.state.buyerAction.windowOpen, false);
});

test("login loss shows the relogin window button", async () => {
  for (const [bindingOverrides, expected] of [
    [{ status: "paused", last_error: "login", paused_reason: "login" }, "打开窗口重新登录"],
    [{ status: "verified", last_error: "buyer_changed" }, "打开窗口重新登录"],
    [{ status: "verified", last_error: "buyer_identity_conflict" }, "打开窗口重新登录"],
    [{ status: "bridge_unavailable", last_error: "bridge_unavailable" }, "打开窗口重新登录"],
    [{ status: "pending", last_error: "buyer_identity_required" }, "打开窗口重新登录"],
    [{ status: "verified", last_error: "identity_unverified" }, "打开窗口处理验证"],
  ]) {
    const ui = createUi({ buyerState: buyerPayload(healthyBinding(bindingOverrides)) });
    await ui.api.render(ui.host);
    const html = htmlOf(ui);
    assert.match(html, new RegExp(`data-comp-buyer-action="login"[^>]*>${expected}<`));
    assert.doesNotMatch(html, /e88270bc/);
    assert.doesNotMatch(html, /实例/);
    assert.equal(ui.api.state.buyerAction.windowOpen, false);
  }
});

test("competitor buyer browser.visible opens the completion state on refresh", async () => {
  const ui = createUi({
    buyerState: buyerPayload(healthyBinding(), { browser: { visible: true } }),
  });
  await ui.api.render(ui.host);
  assert.equal(ui.api.state.buyerAction.windowOpen, true);
  const html = htmlOf(ui);
  assert.match(html, /data-comp-buyer-action="hide"[^>]*>我已登录完成</);
  assert.doesNotMatch(html, /data-comp-buyer-action="login"[^>]*>打开浏览器登录</);
});

test("unsynced buyer binding keeps the completion buttons and shows a Chinese error", async () => {
  const ui = createUi({
    buyerState: buyerPayload(healthyBinding({ status: "paused", last_error: "login", paused_reason: "login" })),
    onAction: (body) => {
      if (body.action === "login") return { ok: true, message: "已打开买家浏览器窗口" };
      if (body.action === "hide") {
        return {
          ok: true,
          binding_synced: false,
          binding_error_code: "login",
          binding_error: "login",
        };
      }
      return { ok: true };
    },
  });
  await ui.api.render(ui.host);
  await clickButton(ui, "data-comp-buyer-action", "login");
  await clickButton(ui, "data-comp-buyer-action", "hide");
  const html = htmlOf(ui);
  assert.match(html, /买家账号绑定未同步：买家账号尚未登录，请打开浏览器登录后再试/);
  assert.match(html, /data-comp-buyer-action="hide"[^>]*>我已登录完成</);
  assert.match(html, /data-comp-buyer-action="login"[^>]*>重新打开窗口</);
  assert.equal(ui.api.state.buyerAction.windowOpen, true);
  assert.equal(ui.api.state.buyerAction.feedbackTone, "error");
});

test("competitor buyer action bar and feedback define spacing and status colors in CSS", () => {
  const css = fs.readFileSync(path.join(__dirname, "../web/styles.css"), "utf8");
  assert.match(css, /\.comp-buyer-actions\s*\{[^}]*display:\s*flex;[^}]*flex-wrap:\s*wrap;[^}]*gap:\s*8px;/);
  assert.match(css, /\.comp-buyer-feedback\s*\{[^}]*flex:\s*1 0 100%;[^}]*width:\s*100%;[^}]*font-size:\s*12px;/);
  assert.match(css, /\.comp-buyer-feedback\.is-success\s*\{[^}]*color:\s*var\(--green\)/);
  assert.match(css, /\.comp-buyer-feedback\.is-error\s*\{[^}]*color:\s*var\(--red\)/);
  assert.match(css, /\.comp-buyer-feedback\.is-info\s*\{[^}]*color:\s*var\(--accent-2\)/);
});
