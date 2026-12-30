const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
const indexHtml = fs.readFileSync(path.join(__dirname, "../web/index.html"), "utf8");
const styles = fs.readFileSync(path.join(__dirname, "../web/styles.css"), "utf8");
const link = (item_id, rows) => ({ item_id, title: item_id, rows });
function normalizeMockChannel(value) {
  const key = String(value ?? "").trim().toLowerCase();
  return key === "ztc" || key === "search" ? key : "none";
}

function shopBrowserStatusFixture(overrides = {}) {
  return {
    role: "shop",
    supported: true,
    config: { enabled: false, idle_release: true, idle_minutes: 10, bind_instance: "" },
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

const jsonResponse = (data, status = 200) => ({
  ok: status >= 200 && status < 300,
  status,
  json: async () => data,
});

class MockAbortController {
  constructor() {
    this.signal = {
      aborted: false,
      listeners: new Set(),
      addEventListener(type, fn) {
        if (type === "abort" && typeof fn === "function") this.listeners.add(fn);
      },
      removeEventListener(type, fn) {
        if (type === "abort") this.listeners.delete(fn);
      },
    };
  }

  abort() {
    if (this.signal.aborted) return;
    this.signal.aborted = true;
    for (const fn of Array.from(this.signal.listeners)) {
      try { fn(); } catch (_) {}
    }
  }
}

function decodeHtml(str) {
  return String(str ?? "")
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&amp;/g, "&");
}

function matchSimpleMockSelector(el, sel) {
  let rest = String(sel || "").trim();
  if (!rest) return false;
  const tagMatch = rest.match(/^([a-zA-Z0-9-]+|\*)/);
  if (tagMatch) {
    const tag = tagMatch[1];
    if (tag !== "*" && String(el.tagName || "").toLowerCase() !== tag.toLowerCase()) return false;
    rest = rest.slice(tagMatch[0].length);
  }
  while (rest.length) {
    if (rest.startsWith("#")) {
      const m = rest.match(/^#([a-zA-Z0-9_-]+)/);
      if (!m || el.id !== m[1]) return false;
      rest = rest.slice(m[0].length);
    } else if (rest.startsWith(".")) {
      const m = rest.match(/^\.([a-zA-Z0-9_-]+)/);
      if (!m || !String(el.attrs?.class || "").split(/\s+/).includes(m[1])) return false;
      rest = rest.slice(m[0].length);
    } else if (rest.startsWith("[")) {
      const end = rest.indexOf("]");
      if (end < 0) return false;
      const body = rest.slice(1, end).trim();
      const m = body.match(/^([a-zA-Z0-9:-]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s\]]+)))?$/);
      if (!m) return false;
      const attr = m[1].toLowerCase();
      if (!Object.hasOwn(el.attrs || {}, attr)) return false;
      const expected = m[2] !== undefined ? m[2] : (m[3] !== undefined ? m[3] : m[4]);
      if (expected !== undefined && String(el.attrs[attr]) !== expected) return false;
      rest = rest.slice(end + 1);
    } else if (rest.startsWith(":")) {
      if (rest.startsWith(":checked")) {
        if (!el.checked) return false;
        rest = rest.slice(":checked".length);
      } else if (rest.startsWith(":disabled")) {
        if (!el.disabled) return false;
        rest = rest.slice(":disabled".length);
      } else if (rest.startsWith(":enabled")) {
        if (el.disabled) return false;
        rest = rest.slice(":enabled".length);
      } else if (rest.startsWith(":not(")) {
        let depth = 0;
        let end = -1;
        for (let i = 5; i < rest.length; i += 1) {
          if (rest[i] === "(") depth += 1;
          else if (rest[i] === ")") {
            if (depth === 0) { end = i; break; }
            depth -= 1;
          }
        }
        if (end < 0) return false;
        if (matchMockSelector(el, rest.slice(5, end))) return false;
        rest = rest.slice(end + 1);
      } else {
        return false;
      }
    } else {
      return false;
    }
  }
  return true;
}

function matchMockSelector(el, sel) {
  return String(sel || "").split(",").some((part) => {
    const tokens = part.trim().replace(/\s*>\s*/g, " > ").split(/\s+/).filter(Boolean);
    if (!tokens.length) return false;
    if (!matchSimpleMockSelector(el, tokens[tokens.length - 1])) return false;
    let current = el;
    let index = tokens.length - 2;
    while (index >= 0) {
      if (tokens[index] === ">") {
        index -= 1;
        if (index < 0) return false;
        const parent = current.parentNode;
        if (!parent || !matchSimpleMockSelector(parent, tokens[index])) return false;
        current = parent;
        index -= 1;
      } else {
        let ancestor = current.parentNode;
        let found = null;
        while (ancestor) {
          if (matchSimpleMockSelector(ancestor, tokens[index])) { found = ancestor; break; }
          ancestor = ancestor.parentNode;
        }
        if (!found) return false;
        current = found;
        index -= 1;
      }
    }
    return true;
  });
}

function parseTagsFromHtml(html, root = null) {
  const tags = [];
  const stack = [];
  const sourceHtml = String(html || "");
  const voidTags = new Set(["img", "input", "br", "hr", "meta", "link", "area", "base", "col", "embed", "param", "source", "track", "wbr"]);
  const tagRe = /<(\/?)([a-zA-Z0-9-]+)((?:\s+[^<>]*?)?)\s*(\/?)>/g;
  let m;
  let lastIndex = 0;
  while ((m = tagRe.exec(sourceHtml))) {
    const textBetween = sourceHtml.slice(lastIndex, m.index);
    if (textBetween && stack.length && stack[stack.length - 1].tagName.toLowerCase() === "textarea") {
      stack[stack.length - 1].value += decodeHtml(textBetween);
    }
    lastIndex = tagRe.lastIndex;
    const isClosing = m[1] === "/";
    const tagName = m[2].toLowerCase();
    const selfClosing = m[4] === "/" || voidTags.has(tagName);
    if (isClosing) {
      for (let i = stack.length - 1; i >= 0; i -= 1) {
        if (stack[i].tagName.toLowerCase() === tagName) {
          if (tagName === "select") {
            const selectEl = stack[i];
            if (!selectEl._hasSelectedOption && selectEl._firstOptionValue !== null) {
              selectEl.value = selectEl._firstOptionValue;
            }
          }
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
    String(attrs.class || "").split(/\s+/).filter(Boolean).forEach((cls) => el.classList.add(cls));
    el.value = attrs.value ?? "";
    el.checked = Object.hasOwn(attrs, "checked");
    el.disabled = Object.hasOwn(attrs, "disabled");
    if (tagName === "select") {
      el._firstOptionValue = null;
      el._hasSelectedOption = false;
    }
    const openSelect = [...stack].reverse().find((parent) => parent.tagName.toLowerCase() === "select");
    if (openSelect && tagName === "option") {
      const optionValue = attrs.value ?? "";
      if (openSelect._firstOptionValue === null) openSelect._firstOptionValue = optionValue;
      if (Object.hasOwn(attrs, "selected")) {
        openSelect.value = optionValue;
        openSelect._hasSelectedOption = true;
      }
    }
    el._descendants = [];
    el._hasDynamicHtml = false;
    el.querySelectorAll = (sel) => {
      if (el._hasDynamicHtml) {
        el._descendants = parseTagsFromHtml(el.innerHTML, el);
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
    el.parentNode = stack.length ? stack[stack.length - 1] : root;
    el.parentElement = el.parentNode;
    if (el.parentNode?.children) el.parentNode.children.push(el);
    for (const ancestor of stack) ancestor._descendants.push(el);
    tags.push(el);
    if (!selfClosing) stack.push(el);
  }
  return tags;
}

function makeMockElement(id = "") {
  const listeners = new Map();
  const classes = new Set();
  const syncClassAttr = () => {
    if (el.attrs) el.attrs.class = [...classes].join(" ");
  };
  let _innerHTML = "";
  let _parsed = null;
  let _firstChild = null;
  const getParsed = () => {
    if (!_parsed) _parsed = parseTagsFromHtml(_innerHTML, el);
    return _parsed;
  };
  const queryParsed = (sel) => getParsed().filter((el) => matchMockSelector(el, sel));
  const el = {
    id,
    attrs: {},
    tagName: "",
    isConnected: true,
    get innerHTML() { return _innerHTML; },
    set innerHTML(val) {
      _innerHTML = String(val ?? "");
      _parsed = null;
      _firstChild = null;
      el._hasDynamicHtml = true;
    },
    get firstElementChild() {
      if (!_innerHTML.trim()) return null;
      if (!_firstChild) {
        const child = makeMockElement("");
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
    _listeners: listeners,
    children: [],
    parentNode: null,
    parentElement: null,
    classList: {
      add(...cls) { cls.forEach((c) => classes.add(c)); syncClassAttr(); },
      remove(...cls) { cls.forEach((c) => classes.delete(c)); syncClassAttr(); },
      toggle(c, force) {
        if (force === undefined) {
          if (classes.has(c)) classes.delete(c);
          else classes.add(c);
        } else if (force) classes.add(c);
        else classes.delete(c);
        syncClassAttr();
      },
      contains: (c) => classes.has(c),
    },
    setAttribute(name, value) {
      const key = String(name || "").toLowerCase();
      const val = String(value ?? "");
      el.attrs[key] = val;
      if (key === "id") el.id = val;
      if (key === "class") el.attrs.class = val;
      if (key.startsWith("data-")) {
        const camel = key.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
        el.dataset[camel] = val;
      }
      if (key === "disabled") el.disabled = true;
      if (key === "checked") el.checked = true;
      if (key === "value") el.value = val;
    },
    getAttribute(name) {
      const key = String(name || "").toLowerCase();
      return Object.hasOwn(el.attrs || {}, key) ? el.attrs[key] : null;
    },
    removeAttribute(name) {
      const key = String(name || "").toLowerCase();
      delete el.attrs[key];
      if (key === "disabled") el.disabled = false;
      if (key === "checked") el.checked = false;
    },
    toggleAttribute(name, force) {
      const key = String(name || "").toLowerCase();
      const has = Object.hasOwn(el.attrs || {}, key);
      const next = force === undefined ? !has : Boolean(force);
      if (next) el.setAttribute(key, "");
      else el.removeAttribute(key);
      return next;
    },
    closest(sel) {
      let current = el;
      while (current) {
        if (matchMockSelector(current, sel)) return current;
        current = current.parentNode;
      }
      return null;
    },
    getClientRects() { return [{}]; },
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; },
    querySelectorAll(sel) { return queryParsed(sel); },
    addEventListener(event, handler) {
      this.handlers[event] = handler;
      if (!listeners.has(event)) listeners.set(event, []);
      listeners.get(event).push(handler);
    },
    dispatch(event, payload = {}) {
      const ev = {
        target: el,
        currentTarget: el,
        preventDefault() {},
        stopPropagation() { ev._stopped = true; },
        ...(payload && typeof payload === "object" ? payload : {}),
      };
      let current = el;
      while (current) {
        ev.currentTarget = current;
        for (const fn of (current._listeners?.get(event) || [])) fn(ev);
        if (ev._stopped) break;
        current = current.parentNode;
      }
    },
    click() {
      el.dispatch("click");
    },
    append(child) {
      this.children.push(child);
      if (child && typeof child === "object") child.parentNode = this;
    },
    remove() { this.isConnected = false; },
    focus() {},
    select() {},
    scrollIntoView() {},
    showModal() { this.open = true; },
    close() { this.open = false; },
  };
  Object.defineProperty(el, "src", {
    configurable: true,
    get() { return el.attrs.src || ""; },
    set(value) { el.attrs.src = String(value ?? ""); },
  });
  return el;
}

function app({
  daily = [], hourly = [], sources = {}, watched = [], watchedShop = "测试店",
  candidates = [],
  supplements = [], fetchOverride = null, confirmHandler = () => true,
  clipboard = null,
  bookmarklet = "javascript:(()=>{alert('qn');})();",
  shopBrowserStatus = shopBrowserStatusFixture(),
  onBrowserAction = null,
} = {}) {
  const nodes = new Map();
  const node = (id) => {
    if (!nodes.has(id)) nodes.set(id, makeMockElement(id));
    return nodes.get(id);
  };
  let download;
  let pendingBlob;
  const requests = [];
  const toasts = [];
  const pendingTimers = [];
  const consoleLogs = [];
  let nextTimerId = 1;
  const storageBuckets = { local: {}, session: {} };
  const makeStorage = (bucket) => ({
    getItem: (key) => (Object.hasOwn(bucket, key) ? bucket[key] : null),
    setItem: (key, value) => { bucket[String(key)] = String(value); },
    removeItem: (key) => { delete bucket[String(key)]; },
    clear: () => { for (const key of Object.keys(bucket)) delete bucket[key]; },
    key: (index) => Object.keys(bucket)[index] ?? null,
    get length() { return Object.keys(bucket).length; },
  });
  const localStorageMock = makeStorage(storageBuckets.local);
  const sessionStorageMock = makeStorage(storageBuckets.session);
  const noOp = () => {};
  const fixtures = {
    "/api/watched_daily": { link_daily_board: daily, date_range: { max_date: "2026-12-17" } },
    "/api/hourly": { ...sources, link_hourly_board: hourly, report_date: "2026-12-17" },
    "/api/watched": { shop: watchedShop, items: watched, candidates },
  };
  const body = makeMockElement("body");
  class MockURL extends URL {}
  MockURL.createObjectURL = (blob) => { pendingBlob = blob; return "blob:report"; };
  MockURL.revokeObjectURL = noOp;
  const context = vm.createContext({
    Blob,
    URLSearchParams,
    URL: MockURL,
    AbortController: MockAbortController,
    localStorage: localStorageMock,
    sessionStorage: sessionStorageMock,
    console: {
      log: (...args) => consoleLogs.push(args.map(String).join(" ")),
      info: (...args) => consoleLogs.push(args.map(String).join(" ")),
      warn: (...args) => consoleLogs.push(args.map(String).join(" ")),
      error: (...args) => consoleLogs.push(args.map(String).join(" ")),
      debug: (...args) => consoleLogs.push(args.map(String).join(" ")),
    },
    window: {
      location: { hostname: "localhost" },
      addEventListener: noOp,
      localStorage: localStorageMock,
      sessionStorage: sessionStorageMock,
    },
    navigator: clipboard
      ? { clipboard: { writeText: async (text) => { clipboard.push(String(text)); } } }
      : {},
    confirm: confirmHandler,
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
        const el = makeMockElement();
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
      const method = opts.method || "GET";
      const parsedBody = opts.body ? JSON.parse(opts.body) : undefined;
      requests.push({ url, endpoint, method, body: parsedBody, headers: opts.headers });
      if (fetchOverride) {
        const custom = await fetchOverride({ url, endpoint, method, body: parsedBody });
        if (custom) return custom;
      }
      if (endpoint === "/api/watched" && method === "POST") {
        const action = String(parsedBody?.action || "");
        if (action === "add") {
          const iid = String(parsedBody?.item_id ?? "");
          if (!watched.some((item) => String(item.item_id) === iid)) {
            watched.push({ item_id: iid, title: `关注商品 ${iid}`, alias: parsedBody?.alias || "" });
          }
          return jsonResponse({
            shop: watchedShop,
            items: watched.map((item) => ({ ...item })),
            candidates: candidates.map((item) => ({ ...item })),
            added: { shop: watchedShop, item_id: iid, title: `关注商品 ${iid}` },
          });
        }
        if (action === "remove") {
          const idx = watched.findIndex((item) => String(item.item_id) === String(parsedBody?.item_id ?? ""));
          if (idx >= 0) watched.splice(idx, 1);
        }
        return jsonResponse({
          shop: watchedShop,
          items: watched.map((item) => ({ ...item })),
          candidates: candidates.map((item) => ({ ...item })),
        });
      }
      if (endpoint === "/api/browser/status" && method === "GET") {
        const role = new URL(url, "http://localhost").searchParams.get("role") || "";
        if (role !== "shop") throw new Error(`Unexpected browser status role: ${role || "(missing)"}`);
        const status = typeof shopBrowserStatus === "function"
          ? shopBrowserStatus({ url, role }) : shopBrowserStatus;
        return jsonResponse(status);
      }
      if (endpoint === "/api/browser/action" && method === "POST") {
        if (parsedBody?.role !== "shop") {
          throw new Error(`Unexpected browser action role: ${parsedBody?.role}`);
        }
        if (onBrowserAction) {
          const custom = await onBrowserAction(parsedBody, { url });
          if (custom) return custom;
        }
        return jsonResponse({
          ok: true,
          message: parsedBody?.action === "login" ? "已打开店铺登录窗" : "已处理",
          status: typeof shopBrowserStatus === "function" ? shopBrowserStatus({ url, role: "shop" }) : shopBrowserStatus,
        });
      }
      if (endpoint === "/api/supplements/bookmarklet" && method === "GET") {
        return jsonResponse({ bookmarklet });
      }
      if (endpoint === "/api/supplements") {
        if (method === "POST" && parsedBody?.action === "add") {
          const { action, ...record } = parsedBody;
          const idx = supplements.findIndex((item) => (
            String(item.shop) === String(record.shop)
            && String(item.item_id) === String(record.item_id)
            && String(item.order_id) === String(record.order_id)
          ));
          if (idx >= 0) supplements[idx] = record;
          else supplements.push(record);
        } else if (method === "POST" && parsedBody?.action === "add_group") {
          const groupId = `grp-${supplements.filter((item) => item.group_id).length + 1}`;
          const orders = [...(parsedBody.orders || [])].sort((a, b) => (
            String(a.paid_at).localeCompare(String(b.paid_at)) || String(a.order_id).localeCompare(String(b.order_id))
          ));
          orders.forEach((order, index) => {
            supplements.push({
              shop: parsedBody.shop,
              item_id: parsedBody.item_id,
              order_id: order.order_id,
              paid_at: order.paid_at,
              amount: order.amount,
              units: order.units,
              buyers: index === 0 ? Number(parsedBody.buyers) : 0,
              uv: index === 0 ? Number(parsedBody.uv) : 0,
              channel: parsedBody.channel || "none",
              group_id: groupId,
            });
          });
        } else if (method === "POST" && parsedBody?.action === "append_group") {
          const anchor = supplements.find((item) => (
            String(item.shop) === String(parsedBody.shop)
            && String(item.item_id) === String(parsedBody.item_id)
            && String(item.order_id) === String(parsedBody.anchor_order_id)
          ));
          if (!anchor) {
            return jsonResponse({ error: "锚点订单不存在" }, 400);
          }
          const existingGroupId = String(anchor.group_id ?? "").trim();
          const groupId = existingGroupId || `grp-${new Set(supplements.map((item) => item.group_id).filter(Boolean)).size + 1}`;
          const existingMembers = existingGroupId
            ? supplements.filter((item) => (
              String(item.shop) === String(parsedBody.shop)
              && String(item.item_id) === String(parsedBody.item_id)
              && String(item.group_id ?? "").trim() === existingGroupId
            ))
            : [anchor];
          const groupBuyers = existingMembers.reduce((max, item) => Math.max(max, Number(item.buyers) || 0), 0);
          const groupUv = existingMembers.reduce((max, item) => Math.max(max, Number(item.uv) || 0), 0);
          const inheritedChannel = normalizeMockChannel(anchor.channel);
          existingMembers.forEach((item) => {
            item.group_id = groupId;
            item.buyers = 0;
            item.uv = 0;
            item.channel = inheritedChannel;
          });
          const orders = [...(parsedBody.orders || [])].sort((a, b) => (
            String(a.paid_at).localeCompare(String(b.paid_at)) || String(a.order_id).localeCompare(String(b.order_id))
          ));
          orders.forEach((order) => {
            supplements.push({
              shop: parsedBody.shop,
              item_id: parsedBody.item_id,
              order_id: order.order_id,
              paid_at: order.paid_at,
              amount: order.amount,
              units: order.units,
              buyers: 0,
              uv: 0,
              channel: inheritedChannel,
              group_id: groupId,
            });
          });
          const groupMembers = supplements.filter((item) => (
            String(item.shop) === String(parsedBody.shop)
            && String(item.item_id) === String(parsedBody.item_id)
            && String(item.group_id ?? "").trim() === groupId
          )).sort((a, b) => (
            String(a.paid_at).localeCompare(String(b.paid_at)) || String(a.order_id).localeCompare(String(b.order_id))
          ));
          if (groupMembers[0]) {
            groupMembers[0].buyers = groupBuyers;
            groupMembers[0].uv = groupUv;
          }
        } else if (method === "POST" && parsedBody?.action === "set_channel") {
          const target = supplements.find((item) => (
            String(item.shop) === String(parsedBody.shop)
            && String(item.item_id) === String(parsedBody.item_id)
            && String(item.order_id) === String(parsedBody.order_id)
          ));
          const groupId = target?.group_id || "";
          supplements.forEach((item, index) => {
            if (String(item.shop) !== String(parsedBody.shop) || String(item.item_id) !== String(parsedBody.item_id)) return;
            if (String(item.order_id) === String(parsedBody.order_id) || (groupId && item.group_id === groupId)) {
              supplements[index] = { ...item, channel: parsedBody.channel };
            }
          });
        } else if (method === "POST" && parsedBody?.action === "remove") {
          const target = supplements.find((item) => (
            String(item.shop) === String(parsedBody.shop)
            && String(item.item_id) === String(parsedBody.item_id)
            && String(item.order_id) === String(parsedBody.order_id)
          ));
          const groupId = target?.group_id || "";
          for (let index = supplements.length - 1; index >= 0; index -= 1) {
            const item = supplements[index];
            if (String(item.shop) !== String(parsedBody.shop) || String(item.item_id) !== String(parsedBody.item_id)) continue;
            if (String(item.order_id) === String(parsedBody.order_id) || (groupId && item.group_id === groupId)) {
              supplements.splice(index, 1);
            }
          }
        }
        return { ok: true, status: 200, json: async () => ({ items: supplements.map((item) => ({ ...item })) }) };
      }
      assert.ok(Object.hasOwn(fixtures, endpoint), `Unexpected fetch: ${url}`);
      return { ok: true, status: 200, json: async () => fixtures[endpoint] };
    },
  });
  const entry = "  init();\n})();";
  assert.ok(source.includes(entry));
  const exports = [
    "state",
    "TAB_TITLES",
    "renderWatchedSupplements",
    "renderWatchedDaily",
    "renderWatched",
    "addSupplementRecord",
    "removeSupplementRecord",
    "readSupplementForm",
    "beijingNowMinute",
    "normalizeSupplementPaidAt",
    "supplementCountOf",
    "renderSupplementDeductHint",
    "lookupSupplementOrder",
    "addSupplementWatchItem",
    "confirmSupplementLookup",
    "normalizeSupplementLookupItems",
  ];
  const optionalExports = [
    "retrySupplementOrder",
    "recheckSupplementOrder",
    "normalizeSupplementBuyerTag",
    "supplementSameBuyerGroups",
    "supplementMergeGroups",
    "supplementGroupState",
    "supplementGroupTotals",
    "addSupplementGroup",
    "appendSupplementGroup",
    "supplementBatchBuyerStats",
    "renderSupplementDeductHint",
  ];
  const exportEntries = [
    ...exports,
    ...optionalExports.map((name) => `${name}: typeof ${name} === "function" ? ${name} : undefined`),
  ].join(", ");
  vm.runInContext(source.replace(entry, `  globalThis.qa = { ${exportEntries} };\n})();`), context);
  return {
    ...context.qa,
    node,
    nodes,
    requests,
    toasts,
    pendingTimers,
    consoleLogs,
    localStorage: localStorageMock,
    sessionStorage: sessionStorageMock,
    storageDump: () => JSON.stringify(storageBuckets),
    supplements,
    watched,
    candidates,
    html: () => node("viewRoot").innerHTML,
    previewHtml: () => node("supplementLookupPreview").innerHTML,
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

async function settle(times = 12) {
  for (let i = 0; i < times; i += 1) await new Promise((resolve) => setImmediate(resolve));
}

function preview(ui) {
  return ui.node("supplementLookupPreview");
}

function rowsOf(ui) {
  return preview(ui).querySelectorAll("tr[data-supplement-row]");
}

function rowOf(ui, key) {
  return preview(ui).querySelector(`tr[data-supplement-row="${key}"]`);
}

function rowByOrder(ui, orderId) {
  return preview(ui).querySelectorAll("tr.supplement-result-row")
    .find((row) => row.dataset.supplementOrder === orderId);
}

function click(el) {
  return el.handlers?.click?.();
}

function toggle(el, checked = true) {
  el.checked = checked;
  return el.handlers?.change?.();
}

function channelButtonsOf(ui, key) {
  return preview(ui).querySelectorAll(`[data-supplement-channel-row="${key}"]`);
}

function channelButtonOf(ui, key, option) {
  return channelButtonsOf(ui, key).find((btn) => btn.dataset.supplementChannelOption === option);
}

function activeChannelOf(ui, key) {
  const active = channelButtonsOf(ui, key).find((btn) => (
    btn.attrs?.["aria-pressed"] === "true"
    || String(btn.attrs?.class || "").split(/\s+/).includes("is-active")
  ));
  return active?.dataset.supplementChannelOption || "";
}

async function submitLookup(ui, text) {
  const input = ui.node("supplementLookupOrderId");
  input.value = text;
  input.handlers.input?.();
  return ui.node("supplementLookupForm").handlers.submit({ preventDefault() {} });
}

// 兼容单笔与批量查询的模拟响应：单笔请求原样返回 payloads[order_id]，
// 批量请求按 order_ids 组装 {shop, results, halted}（去重/顺序由被测前端保证）。
function lookupFixtureResponse(body, payloads, options = {}) {
  const shop = options.shop || body?.shop || "测试店";
  const halted = Boolean(options.halted);
  const ids = Array.isArray(body?.order_ids) ? body.order_ids : [body?.order_id];
  const results = ids.map((id) => {
    const raw = payloads?.[String(id)];
    if (raw === undefined) return { shop, order_id: String(id), error: "千牛未返回订单信息" };
    if (raw && typeof raw === "object" && raw.error) {
      return {
        shop: raw.shop || shop,
        order_id: raw.order_id || String(id),
        error: raw.error,
      };
    }
    return { shop, order_id: String(id), ...(raw || {}) };
  });
  if (Array.isArray(body?.order_ids)) {
    return jsonResponse({ shop, results, halted });
  }
  return jsonResponse(payloads?.[String(body?.order_id)]);
}

async function addManualRecord(ui, fields = {}) {
  const values = {
    supplementItemId: "1001",
    supplementOrderId: "ORD-MANUAL-1",
    supplementPaidAt: "2026-12-17T12:00",
    supplementAmount: "10",
    supplementUnits: "1",
    supplementBuyers: "1",
    supplementUv: "1",
    ...fields,
  };
  Object.entries(values).forEach(([id, value]) => { ui.node(id).value = String(value); });
  await ui.node("supplementForm").handlers.submit({ preventDefault() {} });
}

test("supplement menu registers, lists and deletes records with the shared contract", async () => {
  assert.match(indexHtml, /data-tab="watched_supplements"[\s\S]*?补单登记/);
  const ui = app({ watched: [{ item_id: "1001", title: "测试商品", alias: "主推" }] });
  assert.equal(ui.TAB_TITLES.watched_supplements, "关注商品 · 补单登记");
  ui.state.shop = "测试店";
  ui.state.tab = "watched_supplements";
  await ui.renderWatchedSupplements();

  const listRequest = ui.requests.find((request) => request.endpoint === "/api/supplements");
  assert.equal(listRequest.method, "GET");
  assert.equal(decodeURIComponent(listRequest.url.split("shop=")[1]), "测试店");
  const page = ui.html();
  assert.match(page, /<div id="supplementsView" class="supplement-page">/);
  assert.match(page, /id="supplementBatchCard"/);
  assert.match(page, /id="supplementResultsCard"/);
  assert.match(page, /id="supplementLookupOrderId"[^>]*rows="4"/);
  assert.match(page, /每行一个订单号，自动忽略空行和重复单号/);
  assert.match(page, /id="supplementOrderCount"[^>]*>共 0 单</);
  assert.match(page, /id="supplementLookupBtn"[^>]*>查询千牛订单</);
  assert.match(page, /id="supplementManualOpenBtn"[^>]*>手工登记</);
  assert.match(page, /id="supplementSnapshotOpenBtn"[^>]*>快照导入</);
  assert.match(page, /<details id="supplementManualFallback"/);
  assert.match(page, /<details id="supplementImportFallback"/);
  assert.match(page, /<details id="supplementRegisteredFallback"/);
  assert.match(page, /id="supplementForm"/);
  assert.match(page, /id="supplementUnits"[^>]*value="1"/);
  assert.match(page, /id="supplementBuyers"[^>]*value="1"/);
  assert.match(page, /id="supplementUv"[^>]*value="1"/);
  assert.match(page, /id="supplementPaidAt"[^>]*type="datetime-local"/);
  assert.match(page, /无订单明细/);
  assert.match(page, /手动填写/);
  assert.match(page, /默认件数、买家、访客均为 1，可按实际修改/);
  assert.match(page, /补单扣除口径/);
  assert.match(page, /同日同品同买家合并后按组只扣 1 笔/);
  assert.doesNotMatch(page, /每单 ?1|每单扣/);
  assert.match(page, /搜索按应扣买家\/访客扣搜索买家与访客/);
  assert.match(page, /费比 = 推广花费 ÷ 扣减后商品成交金额，转化率按扣减后的分子\/分母计算/);
  assert.doesNotMatch(page, /渠道归因不扣/);
  assert.match(page, /<input type="hidden" id="supplementChannel" value="none"/);
  assert.doesNotMatch(page, /<select[^>]*id="supplementChannel"/);
  assert.doesNotMatch(page, /<option value="none" selected>未指定<\/option>/);
  assert.match(page, /data-supplement-channel-target="manual"/);
  assert.match(page, /data-supplement-channel-option="ztc"[^>]*aria-pressed="false"[^>]*>.*?直通车<\/button>/s);
  assert.match(page, /data-supplement-channel-option="search"[^>]*aria-pressed="false"[^>]*>.*?搜索<\/button>/s);
  assert.match(page, /data-supplement-channel-option="none"[^>]*aria-pressed="true"[^>]*>.*?未指定<\/button>/s);
  assert.match(page, /暂无补单记录/);

  const manualButtons = ui.node("viewRoot").querySelectorAll("[data-supplement-channel-option]")
    .filter((btn) => btn.dataset.supplementChannelTarget === "manual");
  assert.equal(manualButtons.length, 3);
  click(manualButtons.find((btn) => btn.dataset.supplementChannelOption === "search"));
  assert.equal(ui.node("supplementChannel").value, "search");
  assert.equal(
    manualButtons.find((btn) => btn.dataset.supplementChannelOption === "search").attrs["aria-pressed"],
    "true",
  );
  assert.equal(
    manualButtons.find((btn) => btn.dataset.supplementChannelOption === "none").attrs["aria-pressed"],
    "false",
  );

  ui.node("supplementItemId").value = "1001";
  ui.node("supplementOrderId").value = "ORD-1";
  ui.node("supplementPaidAt").value = "2026-12-17T09:30";
  ui.node("supplementAmount").value = "88.5";
  ui.node("supplementUnits").value = "2";
  ui.node("supplementBuyers").value = "2";
  ui.node("supplementUv").value = "0";
  await ui.node("supplementForm").handlers.submit({ preventDefault() {} });
  assert.equal(ui.requests.filter((request) => request.method === "POST").length, 0);
  assert.match(ui.node("supplementFormError").textContent, /0 或 1/);

  ui.node("supplementBuyers").value = "1";
  await ui.node("supplementForm").handlers.submit({ preventDefault() {} });
  const addRequest = ui.requests.find((request) => request.method === "POST" && request.body?.action === "add");
  assert.deepEqual(addRequest.body, {
    action: "add",
    shop: "测试店",
    item_id: "1001",
    order_id: "ORD-1",
    paid_at: "2026-12-17T09:30",
    amount: 88.5,
    units: 2,
    buyers: 1,
    uv: 0,
    channel: "search",
  });
  assert.equal(ui.supplements.length, 1);
  const listed = ui.html();
  assert.match(listed, /ORD-1/);
  assert.match(listed, /2026-12-17 09:30/);
  assert.match(listed, /¥88\.50/);
  assert.match(listed, /已登记 <strong>1<\/strong> 个商品明细/);
  assert.match(listed, /主推/);

  const removeBtn = ui.node("viewRoot").querySelectorAll("[data-supplement-remove]")
    .find((btn) => btn.dataset.supplementOrder === "ORD-1");
  assert.ok(removeBtn);
  click(removeBtn);
  await settle();
  const removeRequest = ui.requests.find((request) => request.method === "POST" && request.body?.action === "remove");
  assert.deepEqual(removeRequest.body, {
    action: "remove",
    shop: "测试店",
    item_id: "1001",
    order_id: "ORD-1",
  });
  assert.equal(ui.supplements.length, 0);
  assert.match(ui.html(), /暂无补单记录/);
});

test("daily report marks deducted supplement rows and exports the count", async () => {
  const ui = app({
    daily: [link("1001", [
      {
        date: "2026-12-16",
        metrics: {
          pay_amt: 1000, uv: 100, pay_units: 5, pay_buyers: 4,
          ztc_spend: 0, ztc_gmv: 0, supplement_count: 2,
        },
      },
      {
        date: "2026-12-17",
        metrics: {
          pay_amt: 800, uv: 80, pay_units: 4, pay_buyers: 3,
          ztc_spend: 0, ztc_gmv: 0,
        },
      },
    ])],
  });
  ui.state.shop = "测试店";
  ui.state.dailyRangeDays = "7";
  await ui.renderWatchedDaily();

  const html = ui.html();
  assert.match(html, /补单扣除已计入本表：商品成交金额、支付件数、支付人数、访客各扣一次；同日同品同买家合并后按组只扣 1 笔/);
  assert.match(html, /title="本行已按补单登记扣除 2 笔：商品成交金额、支付件数、支付人数、访客各扣一次；同日同品同买家合并后按组只扣 1 笔/);
  assert.match(html, /补单扣除：商品成交金额\/件数\/买家\/访客各扣一次；同日同品同买家合并后按组只扣 1 笔（直通车扣直接成交笔数、归因金额、归因订单（保留点击花费）或搜索买家\/访客）/);
  assert.doesNotMatch(html, /渠道归因不扣/);
  assert.doesNotMatch(html, /每单 ?1|每单扣/);
  assert.match(html, /title="费比 = 推广花费 ÷ 补单扣减后商品成交金额；直通车补单保留点击花费"/);
  assert.match(html, /title="支付率 = 补单扣减后支付人数 ÷ 补单扣减后访客"/);
  const rows = [...html.matchAll(/<tr>\s*<td[^>]*><strong>(2026-12-1[67])<\/strong>[\s\S]*?<\/tr>/g)]
    .map((match) => [match[1], match[0]]);
  const byDate = Object.fromEntries(rows);
  assert.match(byDate["2026-12-16"], /已扣补单 2 笔/);
  assert.doesNotMatch(byDate["2026-12-17"], /已扣补单/);

  const csv = await ui.dailyCsv();
  const row16 = csv.rows.find((row) => row["日期"] === "2026-12-16");
  const row17 = csv.rows.find((row) => row["日期"] === "2026-12-17");
  assert.equal(row16["补单扣除笔数"], "2");
  assert.match(row16["数据来源"], /已扣补单 2 笔/);
  assert.equal(row17["补单扣除笔数"], "");
  assert.doesNotMatch(row17["数据来源"], /已扣补单/);
});

test("hourly report shows supplement deduction hints for cumulative and delta modes", async () => {
  const ui = app({
    hourly: [link("1001", [
      {
        hour: "10:00",
        cumulative: { pay_amt: 500, uv: 50, pay_units: 3, pay_buyers: 2, supplement_count: 1 },
        delta: { pay_amt: 200, uv: 20, pay_units: 1, pay_buyers: 1, supplement_count: 0 },
      },
      {
        hour: "11:00",
        cumulative: { pay_amt: 900, uv: 90, pay_units: 5, pay_buyers: 4, supplement_count: 2 },
        delta: { pay_amt: 400, uv: 40, pay_units: 2, pay_buyers: 2, supplement_count: 1 },
      },
    ])],
  });
  ui.state.shop = "测试店";
  await ui.renderWatched();

  let html = ui.html();
  assert.match(html, /含补单扣除/);
  assert.match(html, /title="本行已按补单登记扣除 1 笔：商品成交金额、支付件数、支付人数、访客各扣一次；同日同品同买家合并后按组只扣 1 笔/);
  assert.match(html, /title="本行已按补单登记扣除 2 笔：商品成交金额、支付件数、支付人数、访客各扣一次；同日同品同买家合并后按组只扣 1 笔/);
  assert.match(html, /补单扣除已计入本表：商品成交金额、支付件数、支付人数、访客各扣一次；同日同品同买家合并后按组只扣 1 笔/);
  assert.doesNotMatch(html, /渠道归因不扣/);
  assert.doesNotMatch(html, /每单 ?1|每单扣/);
  const cumulativeRows = [...html.matchAll(/<tr[^>]*>\s*<td title="[^"]*"><strong>(1[01]:00)<\/strong>[\s\S]*?<\/tr>/g)]
    .map((match) => [match[1], match[0]]);
  const cumulativeByHour = Object.fromEntries(cumulativeRows);
  assert.match(cumulativeByHour["10:00"], /已扣补单 1 笔/);
  assert.match(cumulativeByHour["11:00"], /已扣补单 2 笔/);

  ui.state.hourlyMode = "delta";
  ui.state.hourlyPaidHour = "11:00";
  await ui.renderWatched();
  html = ui.html();
  const deltaRows = [...html.matchAll(/<tr[^>]*>\s*<td title="[^"]*"><strong>(1[01]:00)<\/strong>[\s\S]*?<\/tr>/g)]
    .map((match) => [match[1], match[0]]);
  const deltaByHour = Object.fromEntries(deltaRows);
  assert.doesNotMatch(deltaByHour["10:00"], /已扣补单/);
  assert.match(deltaByHour["11:00"], /已扣补单 1 笔/);
  assert.doesNotMatch(html, /已扣补单 2 笔/);
});

test("empty shop falls back to the watched shop for reads and writes", async () => {
  const ui = app({
    watched: [{ item_id: "1001", title: "测试商品" }],
    watchedShop: "有效店铺",
  });
  ui.state.shop = "";
  await ui.renderWatchedSupplements();

  const watchedRequest = ui.requests.find((request) => request.endpoint === "/api/watched");
  assert.ok(watchedRequest);
  const listRequest = ui.requests.find((request) => (
    request.endpoint === "/api/supplements" && request.method === "GET"
  ));
  assert.equal(decodeURIComponent(listRequest.url.split("shop=")[1]), "有效店铺");
  assert.equal(ui.state.supplementsShop, "有效店铺");
  assert.doesNotMatch(ui.html(), /当前没有可用店铺/);

  ui.node("supplementItemId").value = "1001";
  ui.node("supplementOrderId").value = "ORD-EMPTY-1";
  ui.node("supplementPaidAt").value = "2026-12-17T12:00";
  ui.node("supplementAmount").value = "10";
  ui.node("supplementUnits").value = "1";
  ui.node("supplementBuyers").value = "1";
  ui.node("supplementUv").value = "1";
  await ui.node("supplementForm").handlers.submit({ preventDefault() {} });
  const addRequest = ui.requests.find((request) => (
    request.method === "POST" && request.body?.action === "add"
  ));
  assert.equal(addRequest.body.shop, "有效店铺");

  const removeBtn = ui.node("viewRoot").querySelectorAll("[data-supplement-remove]")[0];
  assert.ok(removeBtn);
  assert.equal(removeBtn.dataset.supplementShop, "有效店铺");
  click(removeBtn);
  await settle();
  const removeRequest = ui.requests.find((request) => (
    request.method === "POST" && request.body?.action === "remove"
  ));
  assert.equal(removeRequest.body.shop, "有效店铺");
});

test("no shop shows a clear warning and disables submission and deletion", async () => {
  const ui = app({
    watched: [],
    watchedShop: "",
    supplements: [{
      shop: "默认店铺", item_id: "1001", order_id: "OLD-1", paid_at: "2026-12-16T10:00",
      amount: 50, units: 1, buyers: 1, uv: 1,
    }],
  });
  ui.state.shop = "";
  await ui.renderWatchedSupplements();

  const page = ui.html();
  assert.match(page, /当前没有可用店铺/);
  assert.match(page, /无法新增、修改或删除补单记录/);
  assert.match(page, /id="supplementAddBtn" disabled/);
  const removeBtn = ui.node("viewRoot").querySelectorAll("[data-supplement-remove]")[0];
  assert.ok(removeBtn);
  assert.equal(removeBtn.disabled, true);
  const channelButtons = ui.node("viewRoot").querySelectorAll("[data-supplement-channel-option]")
    .filter((btn) => btn.dataset.supplementChannelTarget === "registered");
  const channelSaveBtn = ui.node("viewRoot").querySelectorAll("[data-supplement-channel-save]")[0];
  assert.equal(channelButtons.length, 3);
  assert.ok(channelButtons.every((btn) => btn.disabled));
  assert.ok(channelSaveBtn);
  assert.equal(channelSaveBtn.disabled, true);

  ui.node("supplementItemId").value = "1001";
  ui.node("supplementOrderId").value = "ORD-2";
  ui.node("supplementPaidAt").value = "2026-12-17T12:00";
  ui.node("supplementAmount").value = "10";
  ui.node("supplementUnits").value = "1";
  ui.node("supplementBuyers").value = "1";
  ui.node("supplementUv").value = "1";
  await ui.node("supplementForm").handlers.submit({ preventDefault() {} });
  assert.equal(ui.requests.filter((request) => request.method === "POST").length, 0);
  assert.match(ui.node("supplementFormError").textContent, /没有可用店铺/);

  click(removeBtn);
  await settle();
  assert.equal(ui.requests.filter((request) => request.method === "POST").length, 0);
  assert.equal(ui.supplements.length, 1);
  assert.match(ui.toasts.at(-1).html, /没有可用店铺/);

  click(channelSaveBtn);
  await settle();
  assert.equal(ui.requests.filter((request) => request.method === "POST").length, 0);
  assert.equal(ui.supplements[0].channel, undefined);
  assert.match(ui.toasts.at(-1).html, /没有可用店铺/);
});

test("supplement badge layout, narrow table labels and nav shortcut are scoped", async () => {
  assert.doesNotMatch(styles, /\.supplement-deduct-badge\s*\{[^}]*white-space:\s*normal/);
  assert.match(styles, /\.hourly-main-table \.supplement-deduct-badge\s*\{[^}]*display:\s*flex[^}]*width:\s*fit-content[^}]*white-space:\s*nowrap/);
  assert.match(styles, /\.supplement-table tbody td::before\s*\{[^}]*content:\s*attr\(data-label\)/);
  assert.match(styles, /\.supplement-table thead\s*\{\s*display:\s*none/);
  assert.match(styles, /\.supplement-results-table thead th\s*\{/);
  assert.match(styles, /\.supplement-results-table tbody tr\.supplement-result-row\.is-selected > td\s*\{[^}]*background:/);
  assert.match(styles, /\.supplement-channel-btn\.is-active\s*\{/);
  assert.match(styles, /\.supplement-image-dialog\.hidden\s*\{\s*display:\s*none;\s*\}/);
  assert.match(styles, /\.app-shell:has\(#supplementsView\) \.sidebar \.nav-group\s*\{\s*order:\s*0/);
  assert.match(styles, /\.sidebar \.supplement-mobile-shortcut\s*\{\s*display:\s*flex;\s*order:\s*-1/);
  assert.match(indexHtml, /class="nav-item supplement-mobile-shortcut" data-tab="watched_supplements"/);

  const ui = app({
    watched: [{ item_id: "1001", title: "测试商品" }],
    supplements: [{
      shop: "测试店", item_id: "1001", order_id: "ORD-9", paid_at: "2026-12-17T09:00",
      amount: 10, units: 1, buyers: 1, uv: 1,
    }],
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  const page = ui.html();
  assert.match(page, /<div id="supplementsView" class="supplement-page">/);
  assert.match(page, /<table class="supplement-table">/);
  assert.match(page, /data-label="商品"/);
  assert.match(page, /data-label="订单号"/);
  assert.match(page, /data-label="操作"/);
  assert.match(page, /id="supplementResultsCard"/);
  assert.match(page, /id="supplementLookupPreview"[^>]*aria-live="polite"/);
  assert.doesNotMatch(page, /class="supplement-batch-tabs"/);
});

test("order lookup is read-only, renders flat rows with real IDs and SKUs, and writes only after explicit confirmation", async () => {
  let allowConfirm = false;
  let confirmCalls = 0;
  const lookupData = {
    shop: "测试店",
    order_id: "ORD-LOOK-1",
    items: [
      {
        item_id: "1001", title: "已关注商品", sku: "红色-M",
        paid_at: "2026-12-17T09:30", amount: 88.5, units: 2,
      },
      {
        item_id: "2002", title: "未关注商品", sku: "蓝色-L",
        paid_at: "2026-12-17T09:31", amount: 66, units: 1,
      },
    ],
  };
  const ui = app({
    watched: [
      { item_id: "1001", title: "已关注商品", alias: "主推" },
      { item_id: "1002", title: "另一关注商品" },
    ],
    confirmHandler: () => { confirmCalls += 1; return allowConfirm; },
    fetchOverride: async ({ endpoint }) => (
      endpoint === "/api/supplements/lookup" ? jsonResponse(lookupData) : null
    ),
  });
  ui.state.shop = "测试店";
  ui.state.tab = "watched_supplements";
  await ui.renderWatchedSupplements();
  const page = ui.html();
  assert.ok(page.indexOf('id="supplementBatchCard"') > 0);
  assert.ok(page.indexOf('id="supplementBatchCard"') < page.indexOf('id="supplementResultsCard"'));
  assert.ok(page.indexOf('id="supplementResultsCard"') < page.indexOf('id="supplementManualFallback"'));
  assert.match(page, /查询不会自动登记/);

  await submitLookup(ui, "ORD-LOOK-1");
  const lookupRequest = ui.requests.find((request) => request.endpoint === "/api/supplements/lookup");
  assert.equal(lookupRequest.method, "POST");
  assert.deepEqual(lookupRequest.body, { shop: "测试店", order_id: "ORD-LOOK-1" });
  assert.equal(ui.requests.filter((request) => (
    request.method === "POST" && request.endpoint !== "/api/supplements/lookup"
  )).length, 0, "lookup must never auto-write");

  const html = ui.previewHtml();
  assert.match(html, /<table class="supplement-results-table">/);
  assert.match(html, /本次查询 <strong id="supplementBatchTotal">1<\/strong> 笔原单/);
  assert.match(html, /id="supplementCountReady"[^>]*>可登记 1</);
  assert.match(html, /id="supplementCountRegistered"[^>]*>已登记 0</);
  assert.match(html, /id="supplementCountFailed"[^>]*>查询失败 0</);
  assert.doesNotMatch(html, /supplement-batch-tab|data-supplement-batch-order/);
  assert.match(html, /ORD-LOOK-1/);
  assert.match(html, /1001/);
  assert.match(html, /已关注商品/);
  assert.match(html, /红色-M/);
  assert.match(html, /¥88\.50/);
  assert.match(html, /2 件/);
  assert.match(html, /2002/);
  assert.match(html, /未关注商品/);
  assert.match(html, /蓝色-L/);
  assert.match(html, /添加关注/);
  assert.match(html, /修改明细/);
  assert.match(html, /data-label="商品 \/ 规格"/);
  assert.match(html, /data-label="订单号 \/ 付款时间"/);
  assert.match(html, /data-label="成交渠道"/);
  assert.match(html, /data-label="登记状态"/);
  assert.match(html, /点击商品图可放大 · 渠道单选/);

  const firstRow = rowOf(ui, "0-0");
  const secondRow = rowOf(ui, "0-1");
  assert.equal(firstRow.dataset.supplementRowState, "ready");
  assert.equal(firstRow.dataset.supplementOrder, "ORD-LOOK-1");
  assert.equal(firstRow.dataset.supplementItem, "1001");
  assert.equal(secondRow.dataset.supplementRowState, "unwatched");
  assert.equal(secondRow.dataset.supplementItem, "2002");
  assert.equal(preview(ui).querySelector("#supplementRowSelect-0-0").disabled, false);
  assert.equal(preview(ui).querySelector("#supplementRowSelect-0-1").disabled, true);
  assert.equal(activeChannelOf(ui, "0-0"), "none");
  assert.equal(channelButtonsOf(ui, "0-0").length, 3);

  const watchBtn = preview(ui).querySelector("#supplementWatchAdd-0-1");
  assert.ok(watchBtn);
  await click(watchBtn);
  const watchRequest = ui.requests.find((request) => (
    request.endpoint === "/api/watched" && request.method === "POST"
  ));
  assert.deepEqual(watchRequest.body, { action: "add", shop: "测试店", item_id: "2002" });
  assert.equal(rowOf(ui, "0-1").dataset.supplementRowState, "ready");
  assert.equal(preview(ui).querySelector("#supplementRowSelect-0-1").disabled, false);
  assert.equal(ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST"
  )).length, 0, "watching must not register a supplement");

  toggle(preview(ui).querySelector("#supplementRowSelect-0-0"), true);
  assert.equal(preview(ui).querySelector("#supplementSelectedSummary").textContent, "已选 0 个买家下单（另有 1 笔未识别） / 1 个原单 / 1 个商品明细 / 2 件");
  assert.equal(preview(ui).querySelector("#supplementSelectedChannels").textContent, "未指定 1 个商品明细");
  assert.equal(preview(ui).querySelector("#supplementSelectedAmount").textContent, "¥88.50");
  assert.equal(preview(ui).querySelector("#supplementBatchConfirmBtn").textContent, "确认登记所选 0 个买家下单（另有 1 笔未识别）");
  assert.equal(preview(ui).querySelector("#supplementBatchConfirmBtn").disabled, false);
  assert.equal(ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST"
  )).length, 0, "selection must not write");

  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  assert.equal(confirmCalls, 1);
  assert.equal(ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST"
  )).length, 0, "cancelling confirm must not write");
  assert.equal(ui.supplements.length, 0);

  allowConfirm = true;
  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  assert.equal(confirmCalls, 2);
  const addRequest = ui.requests.find((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST" && request.body?.action === "add"
  ));
  assert.deepEqual(addRequest.body, {
    action: "add",
    shop: "测试店",
    item_id: "1001",
    order_id: "ORD-LOOK-1",
    paid_at: "2026-12-17T09:30",
    amount: 88.5,
    units: 2,
    buyers: 1,
    uv: 1,
    channel: "none",
  });
  assert.equal(ui.supplements.length, 1);
  assert.equal(ui.node("supplementLookupOrderId").value, "ORD-LOOK-1");
  assert.equal(rowOf(ui, "0-0").dataset.supplementRowState, "registered");
  assert.equal(preview(ui).querySelector("#supplementRowSelect-0-0").disabled, true);
  assert.match(preview(ui).querySelector("#supplementCountRegistered").textContent, /已登记 1/);
  assert.match(preview(ui).querySelector("#supplementCountReady").textContent, /可登记 1/);
  assert.equal(preview(ui).querySelector("#supplementSelectedSummary").textContent, "已选 0 个买家下单 / 0 个原单 / 0 个商品明细 / 0 件");
});

test("same order with multiple items displays as one order while select-all selects every product", async () => {
  const ui = app({
    watched: [
      { item_id: "1001", title: "同单商品一" },
      { item_id: "2002", title: "同单商品二" },
      { item_id: "3003", title: "同单商品三" },
    ],
    fetchOverride: async ({ endpoint }) => (
      endpoint === "/api/supplements/lookup"
        ? jsonResponse({
          shop: "测试店",
          order_id: "ORD-MULTI-ITEMS",
          items: [
            { item_id: "1001", title: "同单商品一", sku: "SKU-1", paid_at: "2026-12-17T09:00", amount: 10, units: 1 },
            { item_id: "2002", title: "同单商品二", sku: "SKU-2", paid_at: "2026-12-17T09:01", amount: 20, units: 2 },
            { item_id: "3003", title: "同单商品三", sku: "SKU-3", paid_at: "2026-12-17T09:02", amount: 30, units: 3 },
          ],
        })
        : null
    ),
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-MULTI-ITEMS");

  const previewHtml = ui.previewHtml();
  assert.match(previewHtml, /本次查询 <strong id="supplementBatchTotal">1<\/strong> 笔原单/);
  assert.equal(rowsOf(ui).length, 3, "all products from the same order stay visible as flat rows");
  assert.equal(ui.requests.filter((request) => request.endpoint === "/api/supplements/lookup").length, 1);
  assert.equal(preview(ui).querySelector("#supplementCountReady").textContent, "可登记 3");
  ["0-0", "0-1", "0-2"].forEach((key) => {
    assert.equal(rowOf(ui, key).dataset.supplementOrder, "ORD-MULTI-ITEMS");
    assert.equal(preview(ui).querySelector(`#supplementRowSelect-${key}`).disabled, false);
  });
  assert.equal(activeChannelOf(ui, "0-0"), "none");
  assert.equal(activeChannelOf(ui, "0-1"), "none");
  assert.equal(activeChannelOf(ui, "0-2"), "none");

  toggle(preview(ui).querySelector("#supplementSelectAll"), true);
  assert.equal(preview(ui).querySelector("#supplementSelectAll").checked, true);
  assert.equal(preview(ui).querySelector("#supplementRowSelect-0-0").checked, true);
  assert.equal(preview(ui).querySelector("#supplementRowSelect-0-1").checked, true);
  assert.equal(preview(ui).querySelector("#supplementRowSelect-0-2").checked, true);
  assert.equal(preview(ui).querySelector("#supplementSelectedAmount").textContent, "¥60.00");
  assert.match(preview(ui).querySelector("#supplementSelectedSummary").textContent, /6 件/);
  assert.equal(preview(ui).querySelector("#supplementBatchConfirmBtn").disabled, false);

  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  const addRequests = ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST" && request.body?.action === "add"
  ));
  assert.equal(addRequests.length, 3);
  assert.deepEqual(addRequests.map((request) => [request.body.order_id, request.body.item_id]), [
    ["ORD-MULTI-ITEMS", "1001"],
    ["ORD-MULTI-ITEMS", "2002"],
    ["ORD-MULTI-ITEMS", "3003"],
  ]);
  assert.equal(ui.supplements.length, 3);
  assert.equal(preview(ui).querySelector("#supplementSelectedSummary").textContent, "已选 0 个买家下单 / 0 个原单 / 0 个商品明细 / 0 件");
  assert.equal(ui.node("supplementLookupOrderId").value, "ORD-MULTI-ITEMS");
});

test("multi-line batch lookup sends one batch request, renders flat rows, trims and dedupes long numbers, and retries only failed orders", async () => {
  const payloads = {
    "0001234567890123456789": {
      shop: "测试店",
      order_id: "0001234567890123456789",
      items: [{
        item_id: "1001", title: "长单号商品", sku: "SKU-LONG",
        paid_at: "2026-12-17T09:00", amount: 12, units: 1,
      }],
    },
    "ORD-FAIL-1": { error: "千牛订单查询暂不可用，请稍后重试", code: "lookup_unavailable" },
    "ORD-EMPTY-1": { shop: "测试店", order_id: "ORD-EMPTY-1", items: [] },
    "ORD-OK-1": {
      shop: "测试店",
      order_id: "ORD-OK-1",
      items: [{
        item_id: "2002", title: "普通商品", sku: "SKU-OK",
        paid_at: "2026-12-17T09:10", amount: 20, units: 2,
      }],
    },
  };
  const pending = [];
  let retryMode = false;
  const retryPayload = {
    shop: "测试店",
    order_id: "ORD-FAIL-1",
    items: [{
      item_id: "1001", title: "重试成功商品", sku: "SKU-RETRY",
      paid_at: "2026-12-17T09:20", amount: 15, units: 1,
    }],
  };
  const ui = app({
    watched: [
      { item_id: "1001", title: "长单号商品" },
      { item_id: "2002", title: "普通商品" },
    ],
    fetchOverride: async ({ endpoint, body }) => {
      if (endpoint !== "/api/supplements/lookup") return null;
      if (retryMode) {
        if (Array.isArray(body.order_ids)) {
          return lookupFixtureResponse(body, { ...payloads, "ORD-FAIL-1": retryPayload });
        }
        return jsonResponse(body.order_id === "ORD-FAIL-1" ? retryPayload : payloads[body.order_id]);
      }
      return new Promise((resolve) => pending.push({ body, resolve }));
    },
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  const page = ui.html();
  assert.match(page, /<textarea[^>]*id="supplementLookupOrderId"[^>]*rows="4"/);
  assert.doesNotMatch(page, /<input[^>]*id="supplementLookupOrderId"/);
  assert.match(page, /每行一单/);
  assert.match(page, /保留长数字字符串和前导零/);

  const input = ui.node("supplementLookupOrderId");
  input.value = "  0001234567890123456789  \r\n\r\n ORD-FAIL-1 \n0001234567890123456789\nORD-EMPTY-1\n   \nORD-OK-1  \n";
  input.handlers.input();
  assert.equal(ui.node("supplementOrderCount").textContent, "共 4 单");
  const submit = ui.node("supplementLookupForm").handlers.submit({ preventDefault() {} });
  await settle(3);
  assert.equal(pending.length, 1, "multi-order lookup must be submitted as one batch request");
  assert.deepEqual(pending[0].body, {
    shop: "测试店",
    order_ids: ["0001234567890123456789", "ORD-FAIL-1", "ORD-EMPTY-1", "ORD-OK-1"],
  });
  assert.match(ui.previewHtml(), /正在批量查询第 1-4 单/);
  assert.match(ui.previewHtml(), /正在只读查询千牛订单 <code>0001234567890123456789<\/code>/);
  assert.match(ui.previewHtml(), /data-supplement-row-state="loading"/);

  pending[0].resolve(lookupFixtureResponse(pending[0].body, payloads));
  await submit;
  const lookupRequests = ui.requests.filter((request) => request.endpoint === "/api/supplements/lookup");
  assert.equal(lookupRequests.length, 1);
  assert.deepEqual(lookupRequests[0].body, {
    shop: "测试店",
    order_ids: ["0001234567890123456789", "ORD-FAIL-1", "ORD-EMPTY-1", "ORD-OK-1"],
  });
  assert.equal(ui.requests.filter((request) => (
    request.method === "POST" && ["/api/supplements", "/api/watched"].includes(request.endpoint)
  )).length, 0, "batch lookup must never auto-write");

  const previewHtml = ui.previewHtml();
  assert.match(previewHtml, /查询完成 4\/4 单：成功 2 · 无结果 1 · 失败 1/);
  assert.equal(ui.node("supplementLookupPreview").querySelector("#supplementBatchProgress").textContent,
    "查询完成 4/4 单：成功 2 · 无结果 1 · 失败 1");
  assert.match(previewHtml, /本次查询 <strong id="supplementBatchTotal">4<\/strong> 笔原单/);
  assert.equal(preview(ui).querySelector("#supplementCountReady").textContent, "可登记 2");
  assert.equal(preview(ui).querySelector("#supplementCountFailed").textContent, "查询失败 1");
  assert.equal(preview(ui).querySelector("#supplementCountEmpty").textContent, "无结果 1");
  assert.doesNotMatch(previewHtml, /supplement-batch-tab|data-supplement-batch-order/);
  assert.match(previewHtml, /长单号商品/);
  assert.match(previewHtml, /普通商品/);
  assert.match(previewHtml, /ORD-FAIL-1/);
  assert.match(previewHtml, /ORD-EMPTY-1/);
  assert.equal(rowsOf(ui).length, 2, "only successful orders render item rows; failed/empty are state rows");
  assert.equal(rowByOrder(ui, "0001234567890123456789").dataset.supplementRowState, "ready");
  assert.equal(rowByOrder(ui, "ORD-OK-1").dataset.supplementRowState, "ready");
  const failedRow = rowByOrder(ui, "ORD-FAIL-1");
  assert.equal(failedRow.dataset.supplementRowState, "error");
  assert.match(previewHtml, /查询失败/);
  assert.match(previewHtml, /千牛订单查询暂不可用，请稍后重试/);
  assert.ok(failedRow.querySelector('[data-supplement-retry="ORD-FAIL-1"]'));
  const emptyRow = rowByOrder(ui, "ORD-EMPTY-1");
  assert.equal(emptyRow.dataset.supplementRowState, "empty");
  assert.match(previewHtml, /无结果/);
  assert.match(previewHtml, /千牛未返回订单信息/);
  assert.ok(emptyRow.querySelector('[data-supplement-retry="ORD-EMPTY-1"]'));

  retryMode = true;
  const retryBtn = rowByOrder(ui, "ORD-FAIL-1").querySelector('[data-supplement-retry="ORD-FAIL-1"]');
  await click(retryBtn);
  const retriedLookups = ui.requests.filter((request) => request.endpoint === "/api/supplements/lookup");
  assert.equal(retriedLookups.length, 2, "retry must send only the failed single order");
  assert.deepEqual(retriedLookups[1].body, { shop: "测试店", order_id: "ORD-FAIL-1" });
  assert.equal(rowByOrder(ui, "ORD-FAIL-1").dataset.supplementRowState, "ready");
  assert.equal(preview(ui).querySelector("#supplementCountReady").textContent, "可登记 3");
  assert.equal(preview(ui).querySelector("#supplementCountFailed").textContent, "查询失败 0");
  assert.equal(preview(ui).querySelector("#supplementCountEmpty").textContent, "无结果 1");
  assert.match(ui.previewHtml(), /长单号商品/);
  assert.match(ui.previewHtml(), /普通商品/);
  assert.equal(ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST"
  )).length, 0, "retry must not auto-write");
});

test("batch selection summary and confirm cover multiple orders with select-all and duplicate protection", async () => {
  let allowConfirm = false;
  let confirmCalls = 0;
  const payloads = {
    "ORD-A": {
      shop: "测试店",
      order_id: "ORD-A",
      items: [
        { item_id: "1001", title: "商品A1", sku: "SKU-A1", paid_at: "2026-12-17T10:00", amount: 10, units: 2 },
        { item_id: "2002", title: "商品A2", sku: "SKU-A2", paid_at: "2026-12-17T10:01", amount: 20, units: 1 },
      ],
    },
    "ORD-B": {
      shop: "测试店",
      order_id: "ORD-B",
      items: [{ item_id: "3003", title: "商品B", sku: "SKU-B", paid_at: "2026-12-17T11:00", amount: 30, units: 3 }],
    },
    "ORD-C": {
      shop: "测试店",
      order_id: "ORD-C",
      items: [{ item_id: "4004", title: "商品C", sku: "SKU-C", paid_at: "2026-12-17T12:00", amount: 40, units: 1 }],
    },
  };
  const ui = app({
    watched: [
      { item_id: "1001", title: "商品A1" },
      { item_id: "2002", title: "商品A2" },
      { item_id: "3003", title: "商品B" },
      { item_id: "4004", title: "商品C" },
    ],
    supplements: [{
      shop: "测试店", item_id: "1001", order_id: "ORD-A", paid_at: "2026-12-17T10:00",
      amount: 10, units: 2, buyers: 1, uv: 1,
    }],
    confirmHandler: () => { confirmCalls += 1; return allowConfirm; },
    fetchOverride: async ({ endpoint, body }) => (
      endpoint === "/api/supplements/lookup" ? lookupFixtureResponse(body, payloads) : null
    ),
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-A\nORD-B\nORD-C");
  const lookupRequests = ui.requests.filter((request) => request.endpoint === "/api/supplements/lookup");
  assert.equal(lookupRequests.length, 1);
  assert.deepEqual(lookupRequests[0].body, { shop: "测试店", order_ids: ["ORD-B", "ORD-C"] });
  const skippedOld = rowByOrder(ui, "ORD-A");
  assert.equal(skippedOld.dataset.supplementRowState, "skipped");
  assert.equal(skippedOld.dataset.supplementSkippedRegistered, "1");
  assert.match(ui.previewHtml(), /已跳过千牛查询（不访问千牛）/);
  assert.match(ui.previewHtml(), /已跳过 1 笔本店已登记原单/);
  assert.ok(skippedOld.querySelector('[data-supplement-recheck="ORD-A"]'));
  assert.equal(preview(ui).querySelector("#supplementCountSkipped").textContent, "已跳过 1");
  assert.ok(preview(ui).querySelector("#supplementSkippedNotice"));

  await click(skippedOld.querySelector('[data-supplement-recheck="ORD-A"]'));
  await settle();
  const recheckRequest = ui.requests.filter((request) => request.endpoint === "/api/supplements/lookup")[1];
  assert.deepEqual(recheckRequest.body, { shop: "测试店", order_id: "ORD-A", recheck_registered: true });

  assert.equal(preview(ui).querySelector("#supplementCountReady").textContent, "可登记 3");
  assert.equal(preview(ui).querySelector("#supplementCountRegistered").textContent, "已登记 1");
  assert.equal(rowOf(ui, "0-0").dataset.supplementRowState, "registered");
  assert.equal(rowOf(ui, "0-1").dataset.supplementRowState, "ready");
  assert.equal(rowOf(ui, "1-0").dataset.supplementRowState, "ready");
  assert.equal(rowOf(ui, "2-0").dataset.supplementRowState, "ready");
  assert.equal(preview(ui).querySelector("#supplementRowSelect-0-0").disabled, true);

  toggle(preview(ui).querySelector("#supplementSelectAll"), true);
  assert.equal(preview(ui).querySelector("#supplementRowSelect-0-0").checked, false);
  assert.equal(preview(ui).querySelector("#supplementRowSelect-0-1").checked, true);
  assert.equal(preview(ui).querySelector("#supplementRowSelect-1-0").checked, true);
  assert.equal(preview(ui).querySelector("#supplementRowSelect-2-0").checked, true);
  assert.equal(preview(ui).querySelector("#supplementSelectedSummary").textContent, "已选 0 个买家下单（另有 3 笔未识别） / 3 个原单 / 3 个商品明细 / 5 件");
  assert.equal(preview(ui).querySelector("#supplementSelectedChannels").textContent, "未指定 3 个商品明细");
  assert.equal(preview(ui).querySelector("#supplementSelectedAmount").textContent, "¥90.00");
  assert.equal(preview(ui).querySelector("#supplementBatchConfirmBtn").textContent, "确认登记所选 0 个买家下单（另有 3 笔未识别）");
  assert.equal(preview(ui).querySelector("#supplementBatchConfirmBtn").disabled, false);

  toggle(preview(ui).querySelector("#supplementRowSelect-1-0"), false);
  assert.equal(preview(ui).querySelector("#supplementSelectedSummary").textContent, "已选 0 个买家下单（另有 2 笔未识别） / 2 个原单 / 2 个商品明细 / 2 件");
  assert.equal(preview(ui).querySelector("#supplementSelectedAmount").textContent, "¥60.00");
  assert.equal(preview(ui).querySelector("#supplementBatchConfirmBtn").textContent, "确认登记所选 0 个买家下单（另有 2 笔未识别）");
  assert.equal(preview(ui).querySelector("#supplementSelectAll").checked, false);
  assert.equal(preview(ui).querySelector("#supplementSelectAll").indeterminate, true);

  click(channelButtonOf(ui, "0-1", "ztc"));
  click(channelButtonOf(ui, "2-0", "search"));
  assert.equal(activeChannelOf(ui, "0-1"), "ztc");
  assert.equal(activeChannelOf(ui, "2-0"), "search");
  assert.equal(preview(ui).querySelector("#supplementSelectedSummary").textContent, "已选 0 个买家下单（另有 2 笔未识别） / 2 个原单 / 2 个商品明细 / 2 件");
  assert.equal(preview(ui).querySelector("#supplementSelectedChannels").textContent, "直通车 1 个商品明细 · 搜索 1 个商品明细");
  assert.equal(preview(ui).querySelector("#supplementSelectedAmount").textContent, "¥60.00");
  assert.equal(ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST"
  )).length, 0, "selection/channel changes must not write");

  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  assert.equal(confirmCalls, 1);
  assert.equal(ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST"
  )).length, 0, "cancelled confirm must not write");

  allowConfirm = true;
  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  assert.equal(confirmCalls, 2);
  const addRequests = ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST" && request.body?.action === "add"
  ));
  assert.equal(addRequests.length, 2);
  assert.deepEqual(addRequests.map((request) => ({
    item_id: request.body.item_id,
    order_id: request.body.order_id,
    buyers: request.body.buyers,
    uv: request.body.uv,
    channel: request.body.channel,
    amount: request.body.amount,
    units: request.body.units,
  })), [
    { item_id: "2002", order_id: "ORD-A", buyers: 1, uv: 1, channel: "ztc", amount: 20, units: 1 },
    { item_id: "4004", order_id: "ORD-C", buyers: 1, uv: 1, channel: "search", amount: 40, units: 1 },
  ]);
  assert.equal(ui.supplements.length, 3);
  assert.equal(rowOf(ui, "0-1").dataset.supplementRowState, "registered");
  assert.equal(rowOf(ui, "2-0").dataset.supplementRowState, "registered");
  assert.equal(rowOf(ui, "1-0").dataset.supplementRowState, "ready");
  assert.equal(preview(ui).querySelector("#supplementSelectedSummary").textContent, "已选 0 个买家下单 / 0 个原单 / 0 个商品明细 / 0 件");
  assert.equal(preview(ui).querySelector("#supplementBatchConfirmBtn").disabled, true);
  assert.equal(ui.node("supplementLookupOrderId").value, "ORD-A\nORD-B\nORD-C");

  const registeredBox = preview(ui).querySelector("#supplementRowSelect-0-0");
  assert.equal(registeredBox.disabled, true);
  registeredBox.disabled = false;
  toggle(registeredBox, true);
  assert.equal(preview(ui).querySelector("#supplementSelectedSummary").textContent, "已选 0 个买家下单 / 0 个原单 / 0 个商品明细 / 0 件");
  assert.equal(preview(ui).querySelector("#supplementBatchConfirmBtn").disabled, true);
  assert.equal(ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST" && request.body?.action === "add"
  )).length, 2, "selecting a registered row must never write");

  const bypassBox = preview(ui).querySelector("#supplementRowSelect-0-0");
  bypassBox.checked = true;
  await ui.confirmSupplementLookup();
  assert.equal(ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST" && request.body?.action === "add"
  )).length, 2, "confirm must skip already registered rows even if forced selected");
  assert.match(preview(ui).querySelector("#supplementBatchConfirmError").textContent, /已登记.*请勿重复登记|已自动取消勾选/);
});

test("same order multi-product counts once in footer, dialog and toast while select-all stays per row and missing amount is not zero", async () => {
  const confirmMessages = [];
  const ui = app({
    watched: [
      { item_id: "1001", title: "商品一" },
      { item_id: "2002", title: "商品二" },
    ],
    confirmHandler: (message) => { confirmMessages.push(String(message)); return true; },
    fetchOverride: async ({ endpoint, body }) => {
      if (endpoint !== "/api/supplements/lookup") return null;
      return jsonResponse({
        shop: "测试店",
        order_id: body.order_id,
        items: [
          { item_id: "1001", title: "商品一", sku: "SKU-1", paid_at: "2026-12-17T09:00", amount: 10, units: 1 },
          { item_id: "2002", title: "商品二", sku: "SKU-2", paid_at: "2026-12-17T09:01", amount: 20, units: 2 },
        ],
      });
    },
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-SAME-1");

  toggle(preview(ui).querySelector("#supplementSelectAll"), true);
  const summary = preview(ui).querySelector("#supplementSelectedSummary");
  assert.equal(summary.textContent, "已选 0 个买家下单（另有 1 笔未识别） / 1 个原单 / 2 个商品明细 / 3 件");
  assert.equal(summary.attrs["data-supplement-order-count"], "0");
  assert.equal(summary.attrs["data-supplement-buyer-count"], "0");
  assert.equal(summary.attrs["data-supplement-unidentified-count"], "1");
  assert.equal(summary.attrs["data-supplement-original-count"], "1");
  assert.equal(summary.attrs["data-supplement-row-count"], "2");
  assert.equal(summary.attrs["data-supplement-detail-count"], "2");
  assert.equal(preview(ui).querySelector("#supplementSelectAll").checked, true);
  assert.equal(preview(ui).querySelector("#supplementRowSelect-0-0").checked, true);
  assert.equal(preview(ui).querySelector("#supplementRowSelect-0-1").checked, true);
  assert.equal(preview(ui).querySelector("#supplementSelectedChannels").textContent,
    "未指定 2 个商品明细");
  assert.equal(preview(ui).querySelector("#supplementSelectedChannels").attrs["data-supplement-count-basis"], "item");
  assert.equal(preview(ui).querySelector("#supplementSelectedAmount").textContent, "¥30.00");
  assert.equal(preview(ui).querySelector("#supplementBatchConfirmBtn").textContent, "确认登记所选 0 个买家下单（另有 1 笔未识别）");

  click(channelButtonOf(ui, "0-0", "ztc"));
  click(channelButtonOf(ui, "0-1", "search"));
  assert.equal(preview(ui).querySelector("#supplementSelectedChannels").textContent,
    "直通车 1 个商品明细 · 搜索 1 个商品明细");
  assert.equal(preview(ui).querySelector("#supplementSelectedSummary").textContent,
    "已选 0 个买家下单（另有 1 笔未识别） / 1 个原单 / 2 个商品明细 / 3 件");

  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  assert.equal(confirmMessages.length, 1);
  assert.match(confirmMessages[0], /确认登记所选 0 个买家下单（另有 1 笔未识别）/);
  assert.doesNotMatch(confirmMessages[0], /确认登记所选 1 单/);
  assert.match(confirmMessages[0], /ORD-SAME-1 商品 1001/);
  assert.match(confirmMessages[0], /ORD-SAME-1 商品 2002/);
  const addRequests = ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST" && request.body?.action === "add"
  ));
  assert.equal(addRequests.length, 2);
  assert.deepEqual(addRequests.map((request) => request.body.channel), ["ztc", "search"]);
  assert.match(ui.toasts.map((toast) => toast.html).join("\n"), /已登记 0 个买家下单（另有 1 笔未识别）补单（1 个原单 \/ 2 个商品明细）/);
  assert.doesNotMatch(ui.toasts.map((toast) => toast.html).join("\n"), /已登记 2 单/);

  const missingAmountUi = app({
    watched: [{ item_id: "1001", title: "缺金额商品" }],
    fetchOverride: async ({ endpoint, body }) => {
      if (endpoint !== "/api/supplements/lookup") return null;
      return jsonResponse({
        shop: "测试店",
        order_id: body.order_id,
        items: [{
          item_id: "1001", title: "缺金额商品", sku: "SKU-MISS-AMOUNT",
          paid_at: "2026-12-17T09:00", amount: null, units: 1,
        }],
      });
    },
  });
  missingAmountUi.state.shop = "测试店";
  await missingAmountUi.renderWatchedSupplements();
  await submitLookup(missingAmountUi, "ORD-NO-AMOUNT");
  toggle(preview(missingAmountUi).querySelector("#supplementRowSelect-0-0"), true);
  const missingAmount = preview(missingAmountUi).querySelector("#supplementSelectedAmount");
  assert.equal(missingAmount.textContent, "—（1 行缺金额）");
  assert.notEqual(missingAmount.textContent, "¥0.00");
  assert.equal(missingAmount.attrs["data-supplement-amount-missing"], "1");
  assert.equal(preview(missingAmountUi).querySelector("#supplementBatchConfirmBtn").disabled, false);
  await click(preview(missingAmountUi).querySelector("#supplementBatchConfirmBtn"));
  assert.match(preview(missingAmountUi).querySelector("#supplementBatchConfirmError").textContent, /成交金额缺失或无效/);
  assert.equal(missingAmountUi.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST"
  )).length, 0);
});

test("per-row channel buttons are mutually exclusive and drafts survive detail edits, repaint and validation", async () => {
  let allowConfirm = true;
  const ui = app({
    watched: [
      { item_id: "1001", title: "商品一" },
      { item_id: "2002", title: "商品二" },
    ],
    confirmHandler: () => allowConfirm,
    fetchOverride: async ({ endpoint, body }) => {
      if (endpoint !== "/api/supplements/lookup") return null;
      return jsonResponse({
        shop: "测试店",
        order_id: body.order_id,
        items: [
          {
            item_id: "1001", title: "商品一", sku: "SKU-1",
            paid_at: "2026-12-17T10:00", amount: 10, units: 1,
          },
          {
            item_id: "2002", title: "商品二", sku: "SKU-2",
            paid_at: "2026-12-17T10:01", amount: 20, units: 2,
          },
        ],
      });
    },
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-CH-1");

  const activeCount = (key) => channelButtonsOf(ui, key).filter((btn) => (
    btn.attrs?.["aria-pressed"] === "true"
    || String(btn.attrs?.class || "").split(/\s+/).includes("is-active")
  )).length;
  assert.equal(activeChannelOf(ui, "0-0"), "none");
  assert.equal(activeChannelOf(ui, "0-1"), "none");
  assert.equal(activeCount("0-0"), 1);

  click(channelButtonOf(ui, "0-0", "ztc"));
  assert.equal(activeChannelOf(ui, "0-0"), "ztc");
  assert.equal(activeCount("0-0"), 1);
  assert.equal(channelButtonOf(ui, "0-0", "none").attrs["aria-pressed"], "false");
  assert.equal(channelButtonOf(ui, "0-0", "search").attrs["aria-pressed"], "false");
  assert.equal(activeChannelOf(ui, "0-1"), "none");

  click(channelButtonOf(ui, "0-0", "search"));
  assert.equal(activeChannelOf(ui, "0-0"), "search");
  assert.equal(activeCount("0-0"), 1);
  assert.equal(channelButtonOf(ui, "0-0", "ztc").attrs["aria-pressed"], "false");
  assert.equal(activeChannelOf(ui, "0-1"), "none");

  click(channelButtonOf(ui, "0-1", "ztc"));
  assert.equal(activeChannelOf(ui, "0-0"), "search");
  assert.equal(activeChannelOf(ui, "0-1"), "ztc");
  assert.equal(activeCount("0-1"), 1);

  click(preview(ui).querySelector('[data-supplement-row-edit-toggle="0-0"]'));
  assert.ok(preview(ui).querySelector('[data-supplement-detail="0-0"]'));
  assert.equal(preview(ui).querySelector("#supplementDetail-0-0-paid_at").value, "2026-12-17T10:00");
  assert.equal(preview(ui).querySelector("#supplementDetail-0-0-amount").value, "10");
  assert.equal(preview(ui).querySelector("#supplementDetail-0-0-units").value, "1");
  assert.equal(preview(ui).querySelector("#supplementDetail-0-0-buyers").value, "1");
  assert.equal(preview(ui).querySelector("#supplementDetail-0-0-uv").value, "1");

  const setDetail = (key, field, value) => {
    const input = preview(ui).querySelector(`#supplementDetail-${key}-${field}`);
    assert.ok(input, `detail input ${key} ${field}`);
    input.value = value;
    input.handlers.input();
  };
  setDetail("0-0", "paid_at", "2026-12-17T12:30");
  setDetail("0-0", "amount", "99.5");
  setDetail("0-0", "units", "5");
  setDetail("0-0", "buyers", "0");
  setDetail("0-0", "uv", "0");
  assert.equal(rowOf(ui, "0-0").querySelector(".supplement-amount").textContent, "¥99.50");
  assert.equal(rowOf(ui, "0-0").querySelector(".supplement-units").textContent, "5 件");
  assert.equal(rowOf(ui, "0-0").querySelector(".supplement-order-time").textContent, "12-17 12:30");

  toggle(preview(ui).querySelector("#supplementRowSelect-0-0"), true);
  assert.ok(preview(ui).querySelector('[data-supplement-detail="0-0"]'), "detail stays expanded after repaint");
  assert.equal(preview(ui).querySelector("#supplementDetail-0-0-paid_at").value, "2026-12-17T12:30");
  assert.equal(preview(ui).querySelector("#supplementDetail-0-0-amount").value, "99.5");
  assert.equal(preview(ui).querySelector("#supplementDetail-0-0-units").value, "5");
  assert.equal(preview(ui).querySelector("#supplementDetail-0-0-buyers").value, "0");
  assert.equal(preview(ui).querySelector("#supplementDetail-0-0-uv").value, "0");
  assert.equal(activeChannelOf(ui, "0-0"), "search");
  assert.equal(activeChannelOf(ui, "0-1"), "ztc");

  setDetail("0-0", "buyers", "2");
  allowConfirm = false;
  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  assert.match(preview(ui).querySelector("#supplementBatchConfirmError").textContent, /应扣买家数需为 0 或 1/);
  assert.equal(ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST"
  )).length, 0);

  setDetail("0-0", "buyers", "0");
  allowConfirm = true;
  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  const addA = ui.requests.find((request) => (
    request.method === "POST" && request.body?.action === "add" && request.body?.order_id === "ORD-CH-1"
    && request.body?.item_id === "1001"
  ));
  assert.ok(addA);
  assert.deepEqual(addA.body, {
    action: "add",
    shop: "测试店",
    item_id: "1001",
    order_id: "ORD-CH-1",
    paid_at: "2026-12-17T12:30",
    amount: 99.5,
    units: 5,
    buyers: 0,
    uv: 0,
    channel: "search",
  });

  toggle(preview(ui).querySelector("#supplementRowSelect-0-1"), true);
  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  const addB = ui.requests.find((request) => (
    request.method === "POST" && request.body?.action === "add" && request.body?.item_id === "2002"
  ));
  assert.ok(addB);
  assert.equal(addB.body.channel, "ztc");
  assert.equal(addB.body.buyers, 1);
  assert.equal(addB.body.uv, 1);
  assert.equal(addB.body.amount, 20);
  assert.equal(addB.body.units, 2);
});

test("missing lookup fields stay blank for manual entry and never use creation time as payment time", async () => {
  let confirmCalls = 0;
  const lookupData = {
    shop: "测试店",
    order_id: "ORD-MISSING-1",
    items: [{
      item_id: "1001",
      title: "缺字段商品",
      sku: "SKU-MISS",
      paid_at: null,
      amount: null,
      units: null,
      created_at: "2026-12-17T08:00:00+08:00",
    }],
  };
  const ui = app({
    watched: [{ item_id: "1001", title: "缺字段商品" }],
    confirmHandler: () => { confirmCalls += 1; return true; },
    fetchOverride: async ({ endpoint }) => (
      endpoint === "/api/supplements/lookup" ? jsonResponse(lookupData) : null
    ),
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-MISSING-1");

  const previewHtml = ui.previewHtml();
  assert.match(previewHtml, /付款时间缺失/);
  assert.match(previewHtml, /成交金额缺失或无效/);
  assert.match(previewHtml, /件数缺失或无效/);
  assert.doesNotMatch(previewHtml, /2026-12-17T08:00|08:00/);
  assert.match(previewHtml, /—/);
  click(preview(ui).querySelector('[data-supplement-row-edit-toggle="0-0"]'));
  assert.equal(preview(ui).querySelector("#supplementDetail-0-0-paid_at").value, "");
  assert.equal(preview(ui).querySelector("#supplementDetail-0-0-amount").value, "");
  assert.equal(preview(ui).querySelector("#supplementDetail-0-0-units").value, "");
  assert.equal(preview(ui).querySelector("#supplementDetail-0-0-buyers").value, "1");
  assert.equal(preview(ui).querySelector("#supplementDetail-0-0-uv").value, "1");

  toggle(preview(ui).querySelector("#supplementRowSelect-0-0"), true);
  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  const confirmError = preview(ui).querySelector("#supplementBatchConfirmError").textContent;
  assert.match(confirmError, /付款时间缺失或无效/);
  assert.match(confirmError, /成交金额缺失或无效/);
  assert.match(confirmError, /件数缺失或无效/);
  assert.equal(confirmCalls, 0);
  assert.equal(ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST"
  )).length, 0);

  const setDetail = (field, value) => {
    const input = preview(ui).querySelector(`#supplementDetail-0-0-${field}`);
    input.value = value;
    input.handlers.input();
  };
  setDetail("paid_at", "2026-12-17T10:15");
  setDetail("amount", "12.34");
  setDetail("units", "3");
  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  const addRequest = ui.requests.find((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST" && request.body?.action === "add"
  ));
  assert.ok(addRequest);
  assert.equal(addRequest.body.paid_at, "2026-12-17T10:15");
  assert.equal(addRequest.body.amount, 12.34);
  assert.equal(addRequest.body.units, 3);
  assert.equal(addRequest.body.buyers, 1);
  assert.equal(addRequest.body.uv, 1);
  assert.doesNotMatch(JSON.stringify(addRequest.body), /08:00/);
});

test("missing item IDs are never guessed from titles while unfollowed items can be added by exact real item ID", async () => {
  const lookupData = {
    shop: "测试店",
    order_id: "ORD-NO-ID-2",
    items: [
      {
        item_id: "",
        title: "1001",
        sku: "NO-ID",
        paid_at: "2026-12-17T09:00",
        amount: 10,
        units: 1,
      },
      {
        item_id: "3003",
        title: "与关注商品同标题",
        sku: "REAL-ID",
        paid_at: "2026-12-17T09:05",
        amount: 20,
        units: 1,
      },
    ],
  };
  const ui = app({
    watched: [{ item_id: "1001", title: "与关注商品同标题" }],
    fetchOverride: async ({ endpoint }) => (
      endpoint === "/api/supplements/lookup" ? jsonResponse(lookupData) : null
    ),
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-NO-ID-2");

  const missingRow = rowOf(ui, "0-0");
  assert.equal(missingRow.dataset.supplementRowState, "missing");
  assert.match(ui.previewHtml(), /缺少真实商品 ID，禁止按标题猜商品 ID/);
  assert.match(ui.previewHtml(), /缺少商品 ID/);
  assert.equal(missingRow.querySelector("#supplementRowSelect-0-0").disabled, true);
  assert.equal(missingRow.querySelector("[data-supplement-watch-add]"), null);
  assert.equal(preview(ui).querySelector('[data-supplement-row-edit-toggle="0-0"]'), null);
  assert.ok(channelButtonsOf(ui, "0-0").every((btn) => btn.disabled));
  assert.match(ui.html(), /手工登记/);
  assert.match(ui.html(), /手动填写真实商品 ID 与订单信息/);

  const unfollowedRow = rowOf(ui, "0-1");
  assert.equal(unfollowedRow.dataset.supplementRowState, "unwatched");
  assert.equal(unfollowedRow.querySelector("#supplementRowSelect-0-1").disabled, true);
  const watchBtn = unfollowedRow.querySelector("#supplementWatchAdd-0-1");
  assert.ok(watchBtn);
  await click(watchBtn);
  const watchRequests = ui.requests.filter((request) => (
    request.endpoint === "/api/watched" && request.method === "POST"
  ));
  assert.equal(watchRequests.length, 1);
  assert.deepEqual(watchRequests[0].body, { action: "add", shop: "测试店", item_id: "3003" });
  assert.equal(ui.requests.some((request) => request.body?.item_id === "1001" && request.endpoint !== "/api/supplements/lookup"), false,
    "title must never be used as item ID");
  assert.equal(rowOf(ui, "0-1").dataset.supplementRowState, "ready");
  assert.equal(preview(ui).querySelector("#supplementRowSelect-0-1").disabled, false);
  assert.equal(rowOf(ui, "0-0").dataset.supplementRowState, "missing");
  assert.equal(ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST"
  )).length, 0);
});

test("thumbnails come from watched and candidate pict_url values, show placeholders, and open a sanitized zoom dialog", async () => {
  const ui = app({
    watched: [
      { item_id: "1001", title: "有图商品", pict_url: "https://img.example/a.jpg" },
      { item_id: "4004", title: "坏图商品", pict_url: "javascript:alert(1)" },
    ],
    candidates: [
      { item_id: "2002", title: "候选图商品", pict_url: "//img.example/b.jpg" },
    ],
    fetchOverride: async ({ endpoint }) => (
      endpoint === "/api/supplements/lookup"
        ? jsonResponse({
          shop: "测试店",
          order_id: "ORD-IMG-1",
          items: [
            { item_id: "1001", title: "有图商品", sku: "SKU-1", paid_at: "2026-12-17T09:00", amount: 10, units: 1 },
            { item_id: "2002", title: "候选图商品", sku: "SKU-2", paid_at: "2026-12-17T09:01", amount: 20, units: 1 },
            { item_id: "3003", title: "无图商品", sku: "SKU-3", paid_at: "2026-12-17T09:02", amount: 30, units: 1 },
            { item_id: "4004", title: "坏图商品", sku: "SKU-4", paid_at: "2026-12-17T09:03", amount: 40, units: 1 },
          ],
        })
        : null
    ),
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-IMG-1");

  const previewHtml = ui.previewHtml();
  assert.match(previewHtml, /<button type="button" class="supplement-thumb-btn" data-supplement-image-zoom="https:\/\/img\.example\/a\.jpg" data-supplement-image-title="有图商品"/);
  assert.match(previewHtml, /<img class="supplement-thumb" src="https:\/\/img\.example\/a\.jpg"/);
  assert.match(previewHtml, /data-supplement-image-zoom="\/\/img\.example\/b\.jpg" data-supplement-image-title="候选图商品"/);
  assert.match(previewHtml, /<img class="supplement-thumb" src="\/\/img\.example\/b\.jpg"/);
  assert.equal((previewHtml.match(/class="supplement-thumb-placeholder"/g) || []).length, 2);
  assert.doesNotMatch(previewHtml, /javascript:/i);
  assert.match(ui.html(), /id="supplementImageDialog"[^>]*class="supplement-image-dialog hidden"/);

  const zoomBtn = preview(ui).querySelector('[data-supplement-image-zoom="https://img.example/a.jpg"]');
  assert.ok(zoomBtn);
  click(zoomBtn);
  const dialog = ui.node("supplementImageDialog");
  const dialogImg = ui.node("supplementImageDialogImg");
  assert.equal(dialog.classList.contains("hidden"), false);
  assert.equal(dialogImg.src, "https://img.example/a.jpg");
  assert.equal(ui.node("supplementImageDialogTitle").textContent, "有图商品");

  ui.node("supplementImageDialogClose").handlers.click();
  assert.equal(dialog.classList.contains("hidden"), true);
  assert.equal(dialogImg.src, "");

  click(preview(ui).querySelector('[data-supplement-image-zoom="//img.example/b.jpg"]'));
  assert.equal(dialog.classList.contains("hidden"), false);
  assert.equal(dialogImg.src, "//img.example/b.jpg");
  ui.node("supplementImageDialog").handlers.click();
  assert.equal(dialog.classList.contains("hidden"), true);
  assert.equal(dialogImg.src, "");
});

test("same buyer_tag across different orders shows a privacy-safe hint without auto-changing buyers or uv", async () => {
  const payloads = {
    "ORD-TAG-1": {
      shop: "测试店", order_id: "ORD-TAG-1", buyer_tag: "SECRET-TAG-AAA",
      items: [{ item_id: "1001", title: "同买家商品一", sku: "SKU-T1", paid_at: "2026-12-17T09:00", amount: 10, units: 1 }],
    },
    "ORD-TAG-2": {
      shop: "测试店", order_id: "ORD-TAG-2", buyer_tag: "  SECRET-TAG-AAA  ",
      items: [{ item_id: "2002", title: "同买家商品二", sku: "SKU-T2", paid_at: "2026-12-17T09:05", amount: 20, units: 2 }],
    },
    "ORD-TAG-3": {
      shop: "测试店", order_id: "ORD-TAG-3", buyer_tag: "SECRET-TAG-BBB",
      items: [{ item_id: "3003", title: "不同买家商品", sku: "SKU-T3", paid_at: "2026-12-17T09:10", amount: 30, units: 1 }],
    },
    "ORD-TAG-4": {
      shop: "测试店", order_id: "ORD-TAG-4",
      items: [{ item_id: "4004", title: "无标记商品", sku: "SKU-T4", paid_at: "2026-12-17T09:15", amount: 40, units: 1 }],
    },
    "ORD-TAG-5": {
      shop: "测试店", order_id: "ORD-TAG-5", buyer_tag: "",
      items: [{ item_id: "5005", title: "空标记商品", sku: "SKU-T5", paid_at: "2026-12-17T09:20", amount: 50, units: 1 }],
    },
  };
  const ui = app({
    watched: [
      { item_id: "1001", title: "同买家商品一" },
      { item_id: "2002", title: "同买家商品二" },
      { item_id: "3003", title: "不同买家商品" },
      { item_id: "4004", title: "无标记商品" },
      { item_id: "5005", title: "空标记商品" },
    ],
    fetchOverride: async ({ endpoint, body }) => (
      endpoint === "/api/supplements/lookup" ? lookupFixtureResponse(body, payloads) : null
    ),
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-TAG-1\nORD-TAG-2\nORD-TAG-3\nORD-TAG-4\nORD-TAG-5");
  const tagLookupRequests = ui.requests.filter((request) => request.endpoint === "/api/supplements/lookup");
  assert.equal(tagLookupRequests.length, 1);
  assert.deepEqual(tagLookupRequests[0].body, {
    shop: "测试店",
    order_ids: ["ORD-TAG-1", "ORD-TAG-2", "ORD-TAG-3", "ORD-TAG-4", "ORD-TAG-5"],
  });

  const previewHtml = ui.previewHtml();
  assert.match(previewHtml, /id="supplementSameBuyerNotice"/);
  assert.match(previewHtml, /疑似同一买家/);
  const noticeStart = previewHtml.indexOf('id="supplementSameBuyerNotice"');
  const noticeEnd = previewHtml.indexOf('supplement-results-table-wrap', noticeStart);
  assert.ok(noticeStart > 0 && noticeEnd > noticeStart);
  const noticeHtml = previewHtml.slice(noticeStart, noticeEnd);
  assert.match(noticeHtml, /ORD-TAG-1、ORD-TAG-2/);
  assert.doesNotMatch(noticeHtml, /ORD-TAG-3|ORD-TAG-4|ORD-TAG-5/);
  assert.match(noticeHtml, /不会自动扣减或修改默认人数/);
  const sameOne = rowByOrder(ui, "ORD-TAG-1");
  const sameTwo = rowByOrder(ui, "ORD-TAG-2");
  assert.equal(sameOne.dataset.supplementSameBuyer, "1");
  assert.equal(sameTwo.dataset.supplementSameBuyer, "1");
  assert.match(sameOne.attrs.class, /is-same-buyer/);
  assert.match(previewHtml, /supplement-same-buyer-badge/);
  assert.equal(rowByOrder(ui, "ORD-TAG-3").dataset.supplementSameBuyer, undefined);
  assert.equal(rowByOrder(ui, "ORD-TAG-4").dataset.supplementSameBuyer, undefined);
  assert.equal(rowByOrder(ui, "ORD-TAG-5").dataset.supplementSameBuyer, undefined);

  const tags = ["SECRET-TAG-AAA", "SECRET-TAG-BBB"];
  const surfaces = [
    ui.html(),
    previewHtml,
    JSON.stringify(ui.toasts),
    ui.consoleLogs.join("\n"),
    ui.storageDump(),
    JSON.stringify(ui.requests),
  ];
  tags.forEach((tag) => {
    surfaces.forEach((surface) => assert.equal(String(surface).includes(tag), false, `tag leaked: ${tag}`));
  });
  assert.equal(JSON.stringify(ui.state.supplementsBatch.entries.map((entry) => entry.buyerTag)),
    JSON.stringify(["SECRET-TAG-AAA", "SECRET-TAG-AAA", "SECRET-TAG-BBB", "", ""]));
  assert.equal(ui.normalizeSupplementBuyerTag({ buyer_tag: "  ABC  " }), "ABC");
  assert.equal(ui.normalizeSupplementBuyerTag({ buyer_tag: ["x"] }), "");
  assert.equal(ui.normalizeSupplementBuyerTag(null), "");
  assert.equal(JSON.stringify(ui.supplementSameBuyerGroups({
    entries: [
      { orderId: "A", buyerTag: "x" },
      { orderId: "B", buyerTag: "x" },
      { orderId: "C", buyerTag: "x" },
    ],
  }).groups.map((group) => group.orderIds)), JSON.stringify([["A", "B", "C"]]));

  toggle(preview(ui).querySelector("#supplementRowSelect-0-0"), true);
  toggle(preview(ui).querySelector("#supplementRowSelect-1-0"), true);
  assert.equal(preview(ui).querySelector("#supplementSelectedSummary").textContent, "已选 1 个买家下单 / 2 个原单 / 2 个商品明细 / 3 件");
  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  const addRequests = ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST" && request.body?.action === "add"
  ));
  assert.equal(addRequests.length, 2);
  assert.deepEqual(addRequests.map((request) => [request.body.item_id, request.body.buyers, request.body.uv]), [
    ["1001", 1, 1],
    ["2002", 1, 1],
  ]);
  assert.equal(JSON.stringify(ui.requests).includes("SECRET-TAG"), false);
  assert.equal(JSON.stringify(ui.storageDump()).includes("SECRET-TAG"), false);

  const oldBatch = ui.state.supplementsBatch;
  const input = ui.node("supplementLookupOrderId");
  input.value = "ORD-NEW-1";
  input.handlers.input();
  assert.equal(oldBatch.entries.every((entry) => entry.buyerTag === ""), true, "new batch clears in-memory tags");
  assert.doesNotMatch(ui.previewHtml(), /supplementSameBuyerNotice|疑似同一买家/);
});

test("Qianniu page import fallback explains the bookmarklet and copies it without executing on this page", async () => {
  const copied = [];
  const bookmarklet = "javascript:(()=>{alert('千牛订单快照');})();";
  const ui = app({
    watched: [{ item_id: "1001", title: "测试商品" }],
    clipboard: copied,
    bookmarklet,
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();

  const page = ui.html();
  assert.match(page, /<details id="supplementImportFallback"/);
  assert.match(page, /JSON 快照 · 非实时/);
  assert.match(page, /近三个月/);
  assert.match(page, /无需移动、改名或放入特定目录/);
  assert.match(page, /本页不会执行该脚本/);
  assert.doesNotMatch(page, /href="javascript:/i);
  assert.equal(ui.requests.filter((request) => request.endpoint === "/api/supplements/bookmarklet").length, 0);

  const fallback = ui.node("supplementImportFallback");
  fallback.open = true;
  await fallback.handlers.toggle();
  const bookmarkletRequests = ui.requests.filter((request) => request.endpoint === "/api/supplements/bookmarklet");
  assert.equal(bookmarkletRequests.length, 1);
  assert.equal(bookmarkletRequests[0].method, "GET");

  const box = ui.node("supplementBookmarkletBox");
  const boxHtml = box.innerHTML;
  assert.match(boxHtml, /<textarea[^>]*id="supplementBookmarkletText"[^>]*readonly/);
  assert.ok(decodeHtml(boxHtml).includes(bookmarklet));
  assert.doesNotMatch(boxHtml, /href="javascript:/i);
  assert.doesNotMatch(boxHtml, /<script/i);

  await fallback.handlers.toggle();
  assert.equal(ui.requests.filter((request) => request.endpoint === "/api/supplements/bookmarklet").length, 1);
  const copyBtn = box.querySelector("#supplementBookmarkletCopyBtn");
  assert.ok(copyBtn);
  await copyBtn.handlers.click();
  assert.deepEqual(copied, [bookmarklet]);
  assert.match(ui.toasts.at(-1).html, /已复制/);
});

test("JSON snapshot import reuses the flat preview, stays independent from batch input, and writes only after confirmation with channel", async () => {
  const snapshot = {
    schema: "miao.qianniu_order_page.v1",
    captured_at: "2026-12-17T10:00:00.000Z",
    order_id: "ORD-SNAP-1",
    shop: "测试店",
    order: { id: "ORD-SNAP-1" },
    detail: { mainOrder: {} },
    snapshots: {},
  };
  const previewItems = [
    {
      item_id: "1001", title: "快照商品", sku: "SKU-S",
      paid_at: "2026-12-17T09:30", amount: 66.5, units: 2,
    },
    {
      item_id: "2002", title: "未关注快照商品", sku: "SKU-U",
      paid_at: "2026-12-17T09:31", amount: 10, units: 1,
    },
  ];
  const ui = app({
    watched: [{ item_id: "1001", title: "关注商品" }],
    fetchOverride: async ({ endpoint, method, body }) => (
      endpoint === "/api/supplements/preview" && method === "POST"
        ? jsonResponse({ shop: body.shop, order_id: body.order_id, items: previewItems })
        : null
    ),
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  const mainInput = ui.node("supplementLookupOrderId");
  mainInput.value = "ORD-MULTI-A\nORD-MULTI-B";
  mainInput.handlers.input();

  const snapshotOpen = ui.node("supplementSnapshotOpenBtn");
  await snapshotOpen.handlers.click();
  assert.equal(ui.node("supplementImportFallback").open, true);
  const fallback = ui.node("supplementImportFallback");
  await fallback.handlers.toggle();

  const orderInput = ui.node("supplementImportOrderId");
  orderInput.value = "ORD-SNAP-1";
  orderInput.handlers.input?.();
  assert.equal(mainInput.value, "ORD-MULTI-A\nORD-MULTI-B", "snapshot order must stay independent from multi-line batch input");
  const fileInput = ui.node("supplementImportFile");
  fileInput.files = [{
    name: "qianniu-order-ORD-SNAP-1.json",
    size: 512,
    text: async () => JSON.stringify(snapshot),
  }];
  fileInput.handlers.change?.();
  assert.match(ui.node("supplementImportFileHint").textContent, /qianniu-order-ORD-SNAP-1\.json/);
  await ui.node("supplementImportForm").handlers.submit({ preventDefault() {} });

  const previewRequest = ui.requests.find((request) => request.endpoint === "/api/supplements/preview");
  assert.ok(previewRequest);
  assert.equal(previewRequest.method, "POST");
  assert.deepEqual(previewRequest.body, {
    shop: "测试店",
    order_id: "ORD-SNAP-1",
    snapshot,
  });
  assert.equal(ui.requests.filter((request) => request.endpoint === "/api/supplements/lookup").length, 0);
  assert.equal(ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST"
  )).length, 0);

  const previewHtml = ui.previewHtml();
  assert.match(previewHtml, /<table class="supplement-results-table">/);
  assert.match(previewHtml, /supplement-snapshot-note/);
  assert.match(previewHtml, /快照非实时/);
  assert.match(previewHtml, /qianniu-order-ORD-SNAP-1\.json/);
  assert.match(previewHtml, /supplement-snapshot-badge/);
  assert.match(previewHtml, /快照商品/);
  assert.match(previewHtml, /SKU-S/);
  assert.match(previewHtml, /未关注快照商品/);
  assert.doesNotMatch(previewHtml, /supplement-batch-tab/);
  assert.equal(mainInput.value, "ORD-MULTI-A\nORD-MULTI-B");
  assert.equal(orderInput.value, "ORD-SNAP-1");

  assert.equal(rowOf(ui, "0-0").dataset.supplementRowState, "ready");
  assert.equal(rowOf(ui, "0-1").dataset.supplementRowState, "unwatched");
  assert.equal(preview(ui).querySelector("#supplementRowSelect-0-0").disabled, false);
  toggle(preview(ui).querySelector("#supplementRowSelect-0-0"), true);
  click(channelButtonOf(ui, "0-0", "search"));
  assert.equal(activeChannelOf(ui, "0-0"), "search");
  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  assert.equal(ui.supplements.length, 1);
  const addRequest = ui.requests.find((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST" && request.body?.action === "add"
  ));
  assert.deepEqual(addRequest.body, {
    action: "add",
    shop: "测试店",
    item_id: "1001",
    order_id: "ORD-SNAP-1",
    paid_at: "2026-12-17T09:30",
    amount: 66.5,
    units: 2,
    buyers: 1,
    uv: 1,
    channel: "search",
  });
});

test("snapshot file picker enforces the 1MB limit and rejects invalid JSON without previewing", async () => {
  const ui = app({
    watched: [{ item_id: "1001", title: "测试商品" }],
    fetchOverride: async ({ endpoint }) => {
      if (endpoint === "/api/supplements/preview") throw new Error("preview must not be called");
      return null;
    },
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  const orderInput = ui.node("supplementImportOrderId");
  orderInput.value = "ORD-BIG-1";
  orderInput.handlers.input?.();
  const fileInput = ui.node("supplementImportFile");
  const form = ui.node("supplementImportForm");

  fileInput.files = [{
    name: "too-big.json",
    size: 1024 * 1024 + 1,
    text: async () => "{}",
  }];
  fileInput.handlers.change?.();
  assert.match(ui.node("supplementImportError").textContent, /不能超过 1MB/);
  await form.handlers.submit({ preventDefault() {} });
  assert.match(ui.node("supplementImportError").textContent, /不能超过 1MB/);
  assert.equal(ui.requests.filter((request) => request.endpoint === "/api/supplements/preview").length, 0);

  fileInput.files = [{
    name: "bad.json",
    size: 10,
    text: async () => "{bad",
  }];
  fileInput.handlers.change?.();
  assert.match(ui.node("supplementImportFileHint").textContent, /bad\.json/);
  await form.handlers.submit({ preventDefault() {} });
  assert.match(ui.node("supplementImportError").textContent, /格式无法识别/);
  assert.equal(ui.requests.filter((request) => request.endpoint === "/api/supplements/preview").length, 0);
});

test("snapshot import rejects mismatched order or shop locally and validates preview responses", async () => {
  let response = {
    shop: "测试店",
    order_id: "ORD-SNAP-2",
    items: [{
      item_id: "1001", title: "快照商品", sku: "SKU-S",
      paid_at: "2026-12-17T09:30", amount: 20, units: 1,
    }],
  };
  const ui = app({
    watched: [{ item_id: "1001", title: "测试商品" }],
    fetchOverride: async ({ endpoint }) => (
      endpoint === "/api/supplements/preview" ? jsonResponse(response) : null
    ),
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  const orderInput = ui.node("supplementImportOrderId");
  orderInput.value = "ORD-SNAP-2";
  orderInput.handlers.input?.();
  const fileInput = ui.node("supplementImportFile");
  const form = ui.node("supplementImportForm");

  fileInput.files = [{
    name: "wrong-order.json",
    size: 20,
    text: async () => JSON.stringify({ order_id: "ORD-OTHER", shop: "测试店" }),
  }];
  fileInput.handlers.change?.();
  await form.handlers.submit({ preventDefault() {} });
  assert.match(ui.node("supplementImportError").textContent, /订单号与输入不一致/);
  assert.equal(ui.requests.filter((request) => request.endpoint === "/api/supplements/preview").length, 0);

  fileInput.files = [{
    name: "wrong-shop.json",
    size: 20,
    text: async () => JSON.stringify({ order_id: "ORD-SNAP-2", shop: "其他店" }),
  }];
  fileInput.handlers.change?.();
  await form.handlers.submit({ preventDefault() {} });
  assert.match(ui.node("supplementImportError").textContent, /其他店铺/);
  assert.equal(ui.requests.filter((request) => request.endpoint === "/api/supplements/preview").length, 0);

  fileInput.files = [{
    name: "good.json",
    size: 20,
    text: async () => JSON.stringify({ order_id: "ORD-SNAP-2", shop: "测试店" }),
  }];
  fileInput.handlers.change?.();
  response = {
    shop: "测试店",
    order_id: "ORD-OTHER",
    items: [{
      item_id: "1001", title: "串单快照商品", sku: "SKU-X",
      paid_at: "2026-12-17T09:30", amount: 20, units: 1,
    }],
  };
  await form.handlers.submit({ preventDefault() {} });
  assert.match(ui.previewHtml(), /订单号与查询不一致/);
  assert.doesNotMatch(ui.previewHtml(), /串单快照商品/);
  assert.equal(ui.requests.filter((request) => request.endpoint === "/api/supplements/preview").length, 1);

  response = {
    shop: "其他店",
    order_id: "ORD-SNAP-2",
    items: [{
      item_id: "1001", title: "串店快照商品", sku: "SKU-Y",
      paid_at: "2026-12-17T09:30", amount: 20, units: 1,
    }],
  };
  await form.handlers.submit({ preventDefault() {} });
  assert.match(ui.previewHtml(), /店铺与当前店铺不一致/);
  assert.doesNotMatch(ui.previewHtml(), /串店快照商品/);
  assert.equal(ui.requests.filter((request) => request.endpoint === "/api/supplements/preview").length, 2);
  assert.equal(ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST"
  )).length, 0);
});

test("stale snapshot preview responses are ignored after the order input changes", async () => {
  const pending = [];
  const ui = app({
    watched: [
      { item_id: "1001", title: "A 商品" },
      { item_id: "2002", title: "B 商品" },
    ],
    fetchOverride: ({ endpoint, body }) => {
      if (endpoint !== "/api/supplements/preview") return null;
      return new Promise((resolve) => {
        pending.push({ order: body.order_id, resolve: (data) => resolve(jsonResponse(data)) });
      });
    },
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  const orderInput = ui.node("supplementImportOrderId");
  const mainInput = ui.node("supplementLookupOrderId");
  const fileInput = ui.node("supplementImportFile");
  const form = ui.node("supplementImportForm");

  orderInput.value = "ORD-A";
  orderInput.handlers.input?.();
  fileInput.files = [{
    name: "a.json",
    size: 20,
    text: async () => JSON.stringify({ order_id: "ORD-A", shop: "测试店" }),
  }];
  fileInput.handlers.change?.();
  const lookupA = form.handlers.submit({ preventDefault() {} });
  await settle(2);
  assert.equal(pending.length, 1);

  mainInput.value = "ORD-B";
  mainInput.handlers.input?.();
  assert.equal(orderInput.value, "ORD-B");
  assert.doesNotMatch(ui.previewHtml(), /ORD-A/);

  fileInput.files = [{
    name: "b.json",
    size: 20,
    text: async () => JSON.stringify({ order_id: "ORD-B", shop: "测试店" }),
  }];
  fileInput.handlers.change?.();
  const lookupB = form.handlers.submit({ preventDefault() {} });
  await settle(2);
  assert.equal(pending.length, 2);
  pending[1].resolve({
    shop: "测试店",
    order_id: "ORD-B",
    items: [{
      item_id: "2002", title: "B 快照商品", sku: "SKU-B",
      paid_at: "2026-12-17T11:00", amount: 5, units: 1,
    }],
  });
  await lookupB;
  assert.match(ui.previewHtml(), /ORD-B/);
  assert.match(ui.previewHtml(), /B 快照商品/);

  pending[0].resolve({
    shop: "测试店",
    order_id: "ORD-A",
    items: [{
      item_id: "1001", title: "A 快照商品", sku: "SKU-A",
      paid_at: "2026-12-17T09:00", amount: 10, units: 1,
    }],
  });
  await lookupA;
  assert.match(ui.previewHtml(), /ORD-B/);
  assert.doesNotMatch(ui.previewHtml(), /A 快照商品/);
});

test("manual registration and deletion repaints preserve lookup input, channel and detail drafts", async () => {
  const lookupData = {
    shop: "测试店",
    order_id: "ORD-KEEP-1",
    items: [
      {
        item_id: "1001", title: "商品一", sku: "SKU-A",
        paid_at: "2026-12-17T10:00", amount: 10, units: 1,
      },
      {
        item_id: "2002", title: "商品二", sku: "SKU-B",
        paid_at: "2026-12-17T10:01", amount: 20, units: 2,
      },
    ],
  };
  const ui = app({
    watched: [
      { item_id: "1001", title: "商品一" },
      { item_id: "2002", title: "商品二" },
    ],
    supplements: [{
      shop: "测试店", item_id: "1001", order_id: "ORD-DELETE-OLD",
      paid_at: "2026-12-16T09:00", amount: 5, units: 1, buyers: 1, uv: 1,
    }],
    fetchOverride: async ({ endpoint }) => (
      endpoint === "/api/supplements/lookup" ? jsonResponse(lookupData) : null
    ),
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-KEEP-1");

  click(preview(ui).querySelector('[data-supplement-row-edit-toggle="0-1"]'));
  const setDetail = (field, value) => {
    const input = preview(ui).querySelector(`#supplementDetail-0-1-${field}`);
    input.value = value;
    input.handlers.input();
  };
  setDetail("amount", "77.7");
  setDetail("units", "4");
  setDetail("paid_at", "2026-12-17T13:45");
  click(channelButtonOf(ui, "0-1", "ztc"));

  click(ui.node("supplementManualOpenBtn"));
  assert.equal(ui.node("supplementManualFallback").open, true);
  const manualButtons = ui.node("viewRoot").querySelectorAll("[data-supplement-channel-option]")
    .filter((btn) => btn.dataset.supplementChannelTarget === "manual");
  click(manualButtons.find((btn) => btn.dataset.supplementChannelOption === "search"));
  assert.equal(ui.node("supplementChannel").value, "search");

  await addManualRecord(ui, {
    supplementItemId: "1001",
    supplementOrderId: "ORD-MANUAL-2",
    supplementPaidAt: "2026-12-17T14:00",
    supplementAmount: "15",
    supplementUnits: "1",
    supplementBuyers: "1",
    supplementUv: "1",
  });
  assert.equal(ui.supplements.length, 2);
  const manualAdd = ui.requests.find((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST" && request.body?.action === "add"
    && request.body?.order_id === "ORD-MANUAL-2"
  ));
  assert.equal(manualAdd.body.channel, "search");
  assert.match(ui.html(), /<textarea[^>]*id="supplementLookupOrderId"[^>]*>ORD-KEEP-1<\/textarea>/);
  assert.match(ui.previewHtml(), /ORD-KEEP-1/);
  assert.equal(ui.node("supplementLookupOrderId").value, "ORD-KEEP-1");
  assert.ok(preview(ui).querySelector('[data-supplement-detail="0-1"]'));
  assert.equal(preview(ui).querySelector("#supplementDetail-0-1-amount").value, "77.7");
  assert.equal(preview(ui).querySelector("#supplementDetail-0-1-units").value, "4");
  assert.equal(preview(ui).querySelector("#supplementDetail-0-1-paid_at").value, "2026-12-17T13:45");
  assert.equal(activeChannelOf(ui, "0-1"), "ztc");

  const removeBtn = ui.node("viewRoot").querySelectorAll("[data-supplement-remove]")
    .find((btn) => btn.dataset.supplementOrder === "ORD-DELETE-OLD");
  assert.ok(removeBtn);
  await click(removeBtn);
  assert.equal(ui.supplements.length, 1);
  assert.match(ui.html(), /<textarea[^>]*id="supplementLookupOrderId"[^>]*>ORD-KEEP-1<\/textarea>/);
  assert.match(ui.previewHtml(), /ORD-KEEP-1/);
  assert.equal(preview(ui).querySelector("#supplementDetail-0-1-amount").value, "77.7");
  assert.equal(preview(ui).querySelector("#supplementDetail-0-1-units").value, "4");
  assert.equal(preview(ui).querySelector("#supplementDetail-0-1-paid_at").value, "2026-12-17T13:45");
  assert.equal(activeChannelOf(ui, "0-1"), "ztc");
});

test("lookup failure is shown once and its order number survives manual registration", async () => {
  const message = "千牛订单查询暂不可用，请稍后重试";
  const ui = app({
    watched: [{ item_id: "1001", title: "测试商品" }],
    fetchOverride: async ({ endpoint }) => (
      endpoint === "/api/supplements/lookup"
        ? jsonResponse({ error: message, code: "lookup_unavailable" }, 503)
        : null
    ),
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-FAIL-KEEP");

  assert.match(ui.previewHtml(), new RegExp(message));
  assert.equal(ui.node("supplementLookupError").textContent, "");
  assert.equal((ui.html() + ui.previewHtml()).split(message).length - 1, 1);

  await addManualRecord(ui, {
    supplementItemId: "1001",
    supplementOrderId: "ORD-MANUAL-FAIL",
    supplementPaidAt: "2026-12-17T14:00",
    supplementAmount: "15",
    supplementUnits: "1",
    supplementBuyers: "1",
    supplementUv: "1",
  });
  assert.equal(ui.supplements.length, 1);
  assert.match(ui.html(), /<textarea[^>]*id="supplementLookupOrderId"[^>]*>ORD-FAIL-KEEP<\/textarea>/);
  assert.match(ui.previewHtml(), new RegExp(message));
  assert.equal(ui.node("supplementLookupError").textContent, "");
  assert.equal((ui.html() + ui.previewHtml()).split(message).length - 1, 1);
});

test("editing multi-line input stops the old batch and late responses cannot contaminate new orders", async () => {
  const pending = new Map();
  const ui = app({
    watched: [{ item_id: "1001", title: "商品一" }],
    fetchOverride: async ({ endpoint, body }) => {
      if (endpoint !== "/api/supplements/lookup") return null;
      return new Promise((resolve) => pending.set(body, { resolve }));
    },
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  const input = ui.node("supplementLookupOrderId");
  input.value = "ORD-OLD-A\nORD-OLD-B";
  const first = ui.node("supplementLookupForm").handlers.submit({ preventDefault() {} });
  await settle(2);
  assert.equal(ui.requests.filter((request) => request.endpoint === "/api/supplements/lookup").length, 1);
  const oldRequest = [...pending.keys()].find((body) => Array.isArray(body.order_ids));
  assert.ok(oldRequest);
  assert.deepEqual(oldRequest.order_ids, ["ORD-OLD-A", "ORD-OLD-B"]);

  input.value = "ORD-NEW-C";
  input.handlers.input();
  assert.doesNotMatch(ui.previewHtml(), /ORD-OLD-A/);
  assert.equal(ui.node("supplementLookupOrderId").value, "ORD-NEW-C");
  assert.equal(ui.state.supplementsLookupInput, "ORD-NEW-C");

  pending.get(oldRequest).resolve(jsonResponse({
    shop: "测试店",
    results: [{
      shop: "测试店",
      order_id: "ORD-OLD-A",
      items: [{ item_id: "1001", title: "旧商品", sku: "SKU-OLD", paid_at: "2026-12-17T09:00", amount: 1, units: 1 }],
    }],
    halted: false,
  }));
  await first;
  assert.doesNotMatch(ui.previewHtml(), /旧商品/);
  assert.equal(ui.requests.filter((request) => request.endpoint === "/api/supplements/lookup").length, 1);

  const second = ui.node("supplementLookupForm").handlers.submit({ preventDefault() {} });
  await settle(2);
  const newRequest = [...pending.keys()].find((body) => body.order_id === "ORD-NEW-C");
  assert.ok(newRequest);
  pending.get(newRequest).resolve(jsonResponse({
    shop: "测试店",
    order_id: "ORD-NEW-C",
    items: [{ item_id: "1001", title: "新商品", sku: "SKU-NEW", paid_at: "2026-12-17T10:00", amount: 2, units: 1 }],
  }));
  await second;
  assert.match(ui.previewHtml(), /新商品/);
  assert.doesNotMatch(ui.previewHtml(), /旧商品/);
});

test("switching shop stops the running batch and rejects stale confirmation", async () => {
  const pending = [];
  const ui = app({
    watched: [{ item_id: "1001", title: "商品一" }],
    fetchOverride: async ({ endpoint, body }) => {
      if (endpoint !== "/api/supplements/lookup") return null;
      return new Promise((resolve) => pending.push({ body, resolve }));
    },
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  ui.node("supplementLookupOrderId").value = "ORD-SHOP-1\nORD-SHOP-2";
  const submit = ui.node("supplementLookupForm").handlers.submit({ preventDefault() {} });
  await settle(2);
  assert.equal(pending.length, 1);
  assert.deepEqual(pending[0].body, { shop: "测试店", order_ids: ["ORD-SHOP-1", "ORD-SHOP-2"] });

  ui.state.shop = "另一家店";
  pending[0].resolve(jsonResponse({
    shop: "测试店",
    results: [{
      shop: "测试店",
      order_id: "ORD-SHOP-1",
      items: [{ item_id: "1001", title: "旧店商品", sku: "SKU-OLD", paid_at: "2026-12-17T09:00", amount: 10, units: 1 }],
    }],
    halted: false,
  }));
  await submit;
  assert.equal(pending.length, 1, "switching shop must stop before the next order");
  assert.doesNotMatch(ui.previewHtml(), /旧店商品/);
  assert.equal(ui.requests.filter((request) => request.endpoint === "/api/supplements/lookup").length, 1);
  assert.equal(ui.requests.filter((request) => request.endpoint === "/api/supplements" && request.method === "POST").length, 0);

  const ui2 = app({
    watched: [{ item_id: "1001", title: "商品一" }],
    fetchOverride: async ({ endpoint }) => (
      endpoint === "/api/supplements/lookup"
        ? jsonResponse({
          shop: "测试店",
          order_id: "ORD-SHOP-DONE",
          items: [{ item_id: "1001", title: "已完成商品", sku: "SKU-D", paid_at: "2026-12-17T09:00", amount: 10, units: 1 }],
        })
        : null
    ),
  });
  ui2.state.shop = "测试店";
  await ui2.renderWatchedSupplements();
  await submitLookup(ui2, "ORD-SHOP-DONE");
  toggle(preview(ui2).querySelector("#supplementRowSelect-0-0"), true);
  ui2.state.shop = "另一家店";
  await click(preview(ui2).querySelector("#supplementBatchConfirmBtn"));
  assert.equal(ui2.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST"
  )).length, 0);
  assert.match(preview(ui2).querySelector("#supplementBatchConfirmError").textContent, /店铺已切换/);
});

test("re-entering or leaving the supplement page stops the old batch and ignores late responses", async () => {
  const pending = [];
  const ui = app({
    watched: [{ item_id: "1001", title: "商品一" }],
    fetchOverride: async ({ endpoint, body }) => {
      if (endpoint !== "/api/supplements/lookup") return null;
      return new Promise((resolve) => pending.push({ body, resolve }));
    },
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  ui.node("supplementLookupOrderId").value = "ORD-LEAVE-1\nORD-LEAVE-2";
  const submit = ui.node("supplementLookupForm").handlers.submit({ preventDefault() {} });
  await settle(2);
  assert.equal(pending.length, 1);
  assert.deepEqual(pending[0].body, { shop: "测试店", order_ids: ["ORD-LEAVE-1", "ORD-LEAVE-2"] });

  await ui.renderWatchedSupplements();
  pending[0].resolve(jsonResponse({
    shop: "测试店",
    results: [{
      shop: "测试店",
      order_id: "ORD-LEAVE-1",
      items: [{ item_id: "1001", title: "离页商品", sku: "SKU-L", paid_at: "2026-12-17T09:00", amount: 1, units: 1 }],
    }],
    halted: false,
  }));
  await submit;
  assert.equal(pending.length, 1, "old batch must not continue after leaving the page");
  assert.doesNotMatch(ui.previewHtml(), /离页商品/);
  assert.equal(ui.html().includes("ORD-LEAVE-1"), false);
  assert.match(source, /addEventListener\?\.\("pagehide", stopSupplementTasksOnPageLeave\)/);
  assert.match(source, /addEventListener\?\.\("beforeunload", stopSupplementTasksOnPageLeave\)/);
  assert.match(source, /if \(state\.tab !== "watched_supplements"\) stopSupplementLookupTasks\(\);/);
});

test("a mismatched order response in a batch fails only that order and never contaminates the others", async () => {
  const ui = app({
    watched: [{ item_id: "1001", title: "商品一" }, { item_id: "2002", title: "商品二" }],
    fetchOverride: async ({ endpoint, body }) => {
      if (endpoint !== "/api/supplements/lookup") return null;
      return jsonResponse({
        shop: "测试店",
        results: [
          {
            shop: "测试店",
            order_id: "ORD-OTHER",
            items: [{ item_id: "1001", title: "串单商品", sku: "SKU-X", paid_at: "2026-12-17T09:00", amount: 1, units: 1 }],
          },
          {
            shop: "测试店",
            order_id: "ORD-Y",
            items: [{ item_id: "2002", title: "正常商品", sku: "SKU-Y", paid_at: "2026-12-17T09:05", amount: 2, units: 1 }],
          },
        ],
        halted: false,
      });
    },
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-X\nORD-Y");
  const lookupRequests = ui.requests.filter((request) => request.endpoint === "/api/supplements/lookup");
  assert.equal(lookupRequests.length, 1);
  assert.deepEqual(lookupRequests[0].body, { shop: "测试店", order_ids: ["ORD-X", "ORD-Y"] });
  assert.match(ui.previewHtml(), /千牛未返回该订单的查询结果/);
  assert.doesNotMatch(ui.previewHtml(), /串单商品/);
  assert.match(ui.previewHtml(), /查询完成 2\/2 单：成功 1 · 无结果 0 · 失败 1/);
  assert.equal(rowByOrder(ui, "ORD-X").dataset.supplementRowState, "error");
  assert.equal(rowByOrder(ui, "ORD-Y").dataset.supplementRowState, "ready");
  assert.match(ui.previewHtml(), /正常商品/);
  assert.equal(ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST"
  )).length, 0);
});

test("editing input during add-watch ignores the stale watch response", async () => {
  const watchPending = [];
  const ui = app({
    watched: [],
    fetchOverride: async ({ endpoint, method }) => {
      if (endpoint === "/api/supplements/lookup") {
        return jsonResponse({
          shop: "测试店",
          order_id: "ORD-WATCH-1",
          items: [{
            item_id: "1001", title: "待关注商品", sku: "SKU-W",
            paid_at: "2026-12-17T09:00", amount: 10, units: 1,
          }],
        });
      }
      if (endpoint === "/api/watched" && method === "POST") {
        return new Promise((resolve) => watchPending.push(resolve));
      }
      return null;
    },
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-WATCH-1");
  const watchBtn = preview(ui).querySelector("#supplementWatchAdd-0-0");
  assert.ok(watchBtn);
  const watchClick = click(watchBtn);
  await settle(2);
  assert.equal(watchPending.length, 1);
  assert.ok(ui.pendingTimers.some(timer => timer.ms === 180000));
  assert.ok(!ui.pendingTimers.some(timer => timer.ms === 15000));
  assert.match(ui.previewHtml(), /校验中…/);
  assert.equal(preview(ui).querySelector("#supplementWatchAdd-0-0").disabled, true);

  const input = ui.node("supplementLookupOrderId");
  input.value = "ORD-WATCH-2";
  input.handlers.input();
  watchPending[0](jsonResponse({
    shop: "测试店",
    items: [{ item_id: "1001", title: "旧关注商品", alias: "" }],
    candidates: [],
  }));
  await watchClick;
  assert.equal(ui.watched.length, 0, "stale watch response must not mutate watched items");
  assert.doesNotMatch(ui.previewHtml(), /待关注商品|ORD-WATCH-1/);
});

test("editing input during confirmation stops remaining records and ignores stale completion", async () => {
  const addPending = [];
  const ui = app({
    watched: [
      { item_id: "1001", title: "商品一" },
      { item_id: "2002", title: "商品二" },
    ],
    fetchOverride: async ({ endpoint, method, body }) => {
      if (endpoint === "/api/supplements/lookup") {
        return jsonResponse({
          shop: "测试店",
          order_id: body.order_id,
          items: [
            { item_id: "1001", title: "商品一", sku: "SKU-1", paid_at: "2026-12-17T09:00", amount: 10, units: 1 },
            { item_id: "2002", title: "商品二", sku: "SKU-2", paid_at: "2026-12-17T09:01", amount: 20, units: 2 },
          ],
        });
      }
      if (endpoint === "/api/supplements" && method === "POST" && body?.action === "add") {
        return new Promise((resolve) => addPending.push({ body, resolve }));
      }
      return null;
    },
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-CONFIRM-1");
  for (const key of ["0-0", "0-1"]) {
    toggle(preview(ui).querySelector(`#supplementRowSelect-${key}`), true);
  }
  const confirmClick = click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  await settle(2);
  assert.equal(addPending.length, 1);

  const input = ui.node("supplementLookupOrderId");
  input.value = "ORD-OTHER";
  input.handlers.input();
  addPending[0].resolve(jsonResponse({
    items: [{
      shop: "测试店", item_id: "1001", order_id: "ORD-CONFIRM-1",
      paid_at: "2026-12-17T09:00", amount: 10, units: 1, buyers: 1, uv: 1,
    }],
  }));
  await confirmClick;
  assert.equal(addPending.length, 1, "must stop before registering the next record");
  assert.equal(ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST" && request.body?.action === "add"
  )).length, 1);
  assert.doesNotMatch(ui.previewHtml(), /商品一|商品二/);
});

test("partial confirm failure keeps the failed row selected for retry while registering the successful row", async () => {
  let allowConfirm = true;
  let confirmCalls = 0;
  let failFirst = true;
  const partPayloads = {
    "ORD-PART-1": {
      shop: "测试店",
      order_id: "ORD-PART-1",
      items: [{ item_id: "1001", title: "商品一", sku: "SKU", paid_at: "2026-12-17T09:00", amount: 10, units: 1 }],
    },
    "ORD-PART-2": {
      shop: "测试店",
      order_id: "ORD-PART-2",
      items: [{ item_id: "2002", title: "商品二", sku: "SKU", paid_at: "2026-12-17T09:00", amount: 20, units: 1 }],
    },
  };
  const ui = app({
    watched: [
      { item_id: "1001", title: "商品一" },
      { item_id: "2002", title: "商品二" },
    ],
    confirmHandler: () => { confirmCalls += 1; return allowConfirm; },
    fetchOverride: async ({ endpoint, method, body }) => {
      if (endpoint === "/api/supplements/lookup") {
        return lookupFixtureResponse(body, partPayloads);
      }
      if (endpoint === "/api/supplements" && method === "POST" && body?.action === "add"
        && body?.order_id === "ORD-PART-1" && failFirst) {
        return jsonResponse({ error: "模拟写入失败", code: "db_error" }, 500);
      }
      return null;
    },
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-PART-1\nORD-PART-2");
  toggle(preview(ui).querySelector("#supplementRowSelect-0-0"), true);
  toggle(preview(ui).querySelector("#supplementRowSelect-1-0"), true);
  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  assert.equal(confirmCalls, 1);
  assert.equal(ui.supplements.length, 1);
  assert.equal(ui.supplements[0].order_id, "ORD-PART-2");
  const addRequests = ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST" && request.body?.action === "add"
  ));
  assert.equal(addRequests.length, 2);
  assert.equal(rowOf(ui, "1-0").dataset.supplementRowState, "registered");
  const failedRow = rowOf(ui, "0-0");
  assert.equal(failedRow.dataset.supplementRowState, "ready");
  assert.equal(failedRow.querySelector("#supplementRowSelect-0-0").checked, true);
  assert.match(ui.previewHtml(), /模拟写入失败/);
  const confirmError = preview(ui).querySelector("#supplementBatchConfirmError").textContent;
  assert.match(confirmError, /已登记 0 个买家下单（另有 1 笔未识别） \/ 1 个原单 \/ 1 个商品明细，1 笔失败/);
  assert.match(confirmError, /ORD-PART-1/);
  assert.equal(preview(ui).querySelector("#supplementSelectedSummary").textContent, "已选 0 个买家下单（另有 1 笔未识别） / 1 个原单 / 1 个商品明细 / 1 件");
  assert.equal(preview(ui).querySelector("#supplementBatchConfirmBtn").textContent, "确认登记所选 0 个买家下单（另有 1 笔未识别）");
  assert.equal(preview(ui).querySelector("#supplementBatchConfirmBtn").disabled, false);
  assert.match(ui.toasts.map((toast) => toast.html).join("\n"), /部分补单登记失败/);

  failFirst = false;
  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  assert.equal(confirmCalls, 2);
  assert.equal(ui.supplements.length, 2);
  assert.equal(rowOf(ui, "0-0").dataset.supplementRowState, "registered");
  assert.equal(ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST" && request.body?.action === "add"
  )).length, 3);
  assert.equal(preview(ui).querySelector("#supplementSelectedSummary").textContent, "已选 0 个买家下单 / 0 个原单 / 0 个商品明细 / 0 件");
  assert.equal(preview(ui).querySelector("#supplementBatchConfirmError").textContent, "");
});

test("registered history rows save channel changes only for their own row and roll back on failure", async () => {
  let failSetChannel = false;
  const ui = app({
    watched: [{ item_id: "1001", title: "测试商品" }],
    supplements: [
      {
        shop: "测试店", item_id: "1001", order_id: "ORD-1", paid_at: "2026-12-16T09:00",
        amount: 10, units: 1, buyers: 1, uv: 1,
      },
      {
        shop: "测试店", item_id: "1001", order_id: "ORD-2", paid_at: "2026-12-16T10:00",
        amount: 20, units: 1, buyers: 1, uv: 1, channel: "ztc",
      },
    ],
    fetchOverride: async ({ endpoint, method, body }) => {
      if (endpoint === "/api/supplements" && method === "POST"
        && body?.action === "set_channel" && failSetChannel) {
        return jsonResponse({ error: "保存失败，请重试", code: "db_error" }, 500);
      }
      return null;
    },
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  const saveBtn = (orderId) => ui.node("viewRoot").querySelectorAll("[data-supplement-channel-save]")
    .find((el) => el.dataset.supplementOrder === orderId);
  const optionBtn = (orderId, option) => {
    const save = saveBtn(orderId);
    const key = save?.dataset.supplementChannelKey;
    return ui.node("viewRoot").querySelectorAll("[data-supplement-channel-option]")
      .find((el) => el.dataset.supplementChannelTarget === "registered"
        && el.dataset.supplementChannelKey === key
        && el.dataset.supplementChannelOption === option);
  };
  const activeOption = (orderId) => {
    const save = saveBtn(orderId);
    const key = save?.dataset.supplementChannelKey;
    const active = ui.node("viewRoot").querySelectorAll("[data-supplement-channel-option]")
      .find((el) => el.dataset.supplementChannelTarget === "registered"
        && el.dataset.supplementChannelKey === key
        && el.attrs?.["aria-pressed"] === "true");
    return active?.dataset.supplementChannelOption || "";
  };
  assert.equal(activeOption("ORD-1"), "none");
  assert.equal(activeOption("ORD-2"), "ztc");
  assert.match(ui.html(), /data-supplement-channel-group/);
  assert.doesNotMatch(ui.html(), /data-supplement-channel-select/);

  click(optionBtn("ORD-2", "search"));
  assert.equal(activeOption("ORD-2"), "search");
  assert.equal(activeOption("ORD-1"), "none");
  await click(saveBtn("ORD-2"));
  const firstSet = ui.requests.filter((request) => request.body?.action === "set_channel");
  assert.equal(firstSet.length, 1);
  assert.deepEqual(firstSet[0].body, {
    action: "set_channel",
    shop: "测试店",
    item_id: "1001",
    order_id: "ORD-2",
    channel: "search",
  });
  assert.equal(ui.supplements.find((record) => record.order_id === "ORD-2").channel, "search");
  assert.equal(ui.supplements.find((record) => record.order_id === "ORD-1").channel, undefined);
  assert.equal(activeOption("ORD-2"), "search");
  assert.equal(activeOption("ORD-1"), "none");

  failSetChannel = true;
  click(optionBtn("ORD-1", "ztc"));
  await click(saveBtn("ORD-1"));
  assert.equal(ui.supplements.find((record) => record.order_id === "ORD-1").channel, undefined);
  assert.equal(activeOption("ORD-1"), "none");
  assert.equal(ui.toasts.at(-1).html.includes("保存失败，请重试"), true);

  failSetChannel = false;
  click(optionBtn("ORD-1", "ztc"));
  await click(saveBtn("ORD-1"));
  assert.equal(ui.supplements.find((record) => record.order_id === "ORD-1").channel, "ztc");
  assert.equal(activeOption("ORD-1"), "ztc");
  assert.equal(activeOption("ORD-2"), "search");
});

test("stale registered channel save responses after a shop switch do not overwrite the active shop list", async () => {
  let resolveSet = null;
  const ui = app({
    watched: [{ item_id: "1001", title: "测试商品" }],
    supplements: [{
      shop: "测试店", item_id: "1001", order_id: "ORD-STALE", paid_at: "2026-12-16T09:00",
      amount: 10, units: 1, buyers: 1, uv: 1,
    }],
    fetchOverride: ({ endpoint, method, body }) => {
      if (endpoint === "/api/supplements" && method === "POST" && body?.action === "set_channel") {
        return new Promise((resolve) => { resolveSet = (data) => resolve(jsonResponse(data)); });
      }
      return null;
    },
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  const saveBtn = ui.node("viewRoot").querySelectorAll("[data-supplement-channel-save]")
    .find((el) => el.dataset.supplementOrder === "ORD-STALE");
  const key = saveBtn.dataset.supplementChannelKey;
  const optionBtn = ui.node("viewRoot").querySelectorAll("[data-supplement-channel-option]")
    .find((el) => el.dataset.supplementChannelTarget === "registered"
      && el.dataset.supplementChannelKey === key
      && el.dataset.supplementChannelOption === "ztc");
  click(optionBtn);
  const clickPromise = click(saveBtn);
  await settle(2);
  assert.ok(resolveSet);
  ui.state.shop = "另一家店";
  ui.state.supplementsShop = "另一家店";
  ui.state.supplementsItems = [];
  resolveSet({
    items: [{
      shop: "测试店", item_id: "1001", order_id: "ORD-STALE", paid_at: "2026-12-16T09:00",
      amount: 10, units: 1, buyers: 1, uv: 1, channel: "ztc",
    }],
  });
  await clickPromise;
  assert.equal(ui.state.supplementsItems.length, 0);
  assert.equal(ui.requests.filter((request) => request.body?.action === "set_channel").length, 1);
});

test("long order IDs wrap safely and the new flat results layout adapts to narrow screens", async () => {
  const block = (head) => {
    const at = styles.indexOf(head);
    assert.ok(at >= 0, head);
    let depth = 0;
    for (let i = styles.indexOf("{", at); i < styles.length; i += 1) {
      if (styles[i] === "{") depth += 1;
      else if (styles[i] === "}" && --depth === 0) return styles.slice(at, i + 1);
    }
    assert.fail("unbalanced block " + head);
  };
  const orderId = block(".supplement-order-id {");
  assert.match(orderId, /overflow-wrap:\s*anywhere/);
  assert.match(orderId, /word-break:\s*break-all/);
  assert.doesNotMatch(orderId, /text-overflow:\s*ellipsis|overflow:\s*hidden|white-space:\s*nowrap/);
  const productId = block(".supplement-product-id {");
  assert.match(productId, /overflow-wrap:\s*anywhere/);
  assert.match(productId, /word-break:\s*break-all/);
  const headBlock = block(".supplement-results-head {");
  assert.match(headBlock, /flex-wrap:\s*wrap/);
  assert.match(headBlock, /min-width:\s*0/);
  const countBlock = block(".supplement-order-count {");
  assert.match(countBlock, /white-space:\s*nowrap/);

  const narrowAt = styles.lastIndexOf("@media (max-width: 640px)", styles.lastIndexOf(".supplement-results-table"));
  assert.ok(narrowAt > 0);
  const narrow = styles.slice(narrowAt);
  assert.match(narrow, /\.supplement-results-table\s*\{\s*display:\s*block/);
  assert.match(narrow, /\.supplement-results-table thead\s*\{\s*display:\s*none/);
  assert.match(narrow, /\.supplement-results-table tbody tr\.supplement-result-row\s*\{[^}]*display:\s*grid/);
  assert.match(narrow, /\.supplement-results-table td\[data-label\]::before\s*\{[^}]*content:\s*attr\(data-label\)/);
  assert.match(narrow, /\.supplement-batch-footer\s*\{[^}]*flex-direction:\s*column/);
  assert.match(narrow, /\.supplement-results-table \.supplement-cell-select/);
  assert.match(narrow, /\.supplement-results-table tbody tr\.supplement-detail-row\s*\{\s*display:\s*block/);

  const ui = app({
    watched: [{ item_id: "1001", title: "长单号商品" }],
    fetchOverride: async ({ endpoint }) => (
      endpoint === "/api/supplements/lookup"
        ? jsonResponse({
          shop: "测试店",
          order_id: "123456789012345678901234567890",
          items: [{
            item_id: "1001", title: "长单号商品", sku: "SKU-LONG",
            paid_at: "2026-12-17T09:00", amount: 10, units: 1,
          }],
        })
        : null
    ),
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "123456789012345678901234567890");
  const previewHtml = ui.previewHtml();
  assert.match(previewHtml, /123456789012345678901234567890/);
  assert.match(previewHtml, /<div class="supplement-order-id">123456789012345678901234567890<\/div>/);
  assert.match(previewHtml, /data-label="订单号 \/ 付款时间"/);
  assert.match(previewHtml, /data-label="实付 \/ 件数"/);
  assert.match(previewHtml, /supplement-batch-footer/);
});

test("same buyer same item same Beijing date collapses into merged group rows with editable originals and privacy", async () => {
  const lookupPayloads = {
    "ORD-G1": {
      shop: "测试店", order_id: "ORD-G1", buyer_tag: "SECRET-TAG-ONE",
      items: [{ item_id: "1001", title: "合并商品", sku: "SKU-1", paid_at: "2026-12-17T09:00", amount: 164.27, units: 1 }],
    },
    "ORD-G2": {
      shop: "测试店", order_id: "ORD-G2", buyer_tag: "SECRET-TAG-ONE",
      items: [{ item_id: "1001", title: "合并商品", sku: "SKU-1", paid_at: "2026-12-17T10:00", amount: 164.27, units: 1 }],
    },
    "ORD-G3": {
      shop: "测试店", order_id: "ORD-G3", buyer_tag: "SECRET-TAG-TWO",
      items: [{ item_id: "1001", title: "合并商品", sku: "SKU-1", paid_at: "2026-12-17T11:00", amount: 164.27, units: 1 }],
    },
    "ORD-G4": {
      shop: "测试店", order_id: "ORD-G4", buyer_tag: "SECRET-TAG-TWO",
      items: [{ item_id: "1001", title: "合并商品", sku: "SKU-1", paid_at: "2026-12-17T12:00", amount: 164.27, units: 1 }],
    },
    "ORD-DIFF-ITEM": {
      shop: "测试店", order_id: "ORD-DIFF-ITEM", buyer_tag: "SECRET-TAG-ONE",
      items: [{ item_id: "2002", title: "另一个商品", sku: "SKU-2", paid_at: "2026-12-17T09:30", amount: 50, units: 1 }],
    },
    "ORD-DIFF-DAY": {
      shop: "测试店", order_id: "ORD-DIFF-DAY", buyer_tag: "SECRET-TAG-ONE",
      items: [{ item_id: "1001", title: "合并商品", sku: "SKU-1", paid_at: "2026-12-18T09:00", amount: 164.27, units: 1 }],
    },
    "ORD-NOTAG-1": {
      shop: "测试店", order_id: "ORD-NOTAG-1",
      items: [{ item_id: "1001", title: "合并商品", sku: "SKU-1", paid_at: "2026-12-17T09:10", amount: 10, units: 1 }],
    },
    "ORD-NOTAG-2": {
      shop: "测试店", order_id: "ORD-NOTAG-2",
      items: [{ item_id: "1001", title: "合并商品", sku: "SKU-1", paid_at: "2026-12-17T09:20", amount: 20, units: 1 }],
    },
  };
  const ui = app({
    watched: [
      { item_id: "1001", title: "合并商品" },
      { item_id: "2002", title: "另一个商品" },
    ],
    fetchOverride: async ({ endpoint, method, body }) => (
      endpoint === "/api/supplements/lookup" && method === "POST"
        ? lookupFixtureResponse(body, lookupPayloads)
        : null
    ),
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, Object.keys(lookupPayloads).join("\n"));

  assert.equal(preview(ui).querySelectorAll("tr.supplement-group-row").length, 2);
  assert.equal(rowsOf(ui).length, 6);
  const groupA = rowOf(ui, "0-0");
  const groupB = rowOf(ui, "2-0");
  assert.equal(groupA.dataset.supplementGroupRow, "1");
  assert.equal(groupA.dataset.supplementGroupCount, "2");
  assert.equal(groupA.dataset.supplementGroupOrders, "ORD-G1,ORD-G2");
  assert.equal(groupA.dataset.supplementGroupAmount, "328.54");
  assert.equal(groupA.dataset.supplementGroupUnits, "2");
  assert.match(ui.previewHtml(), /data-supplement-group-key="0-0"[\s\S]*?class="supplement-amount supplement-group-amount">¥328\.54</);
  assert.match(ui.previewHtml(), /data-supplement-group-key="0-0"[\s\S]*?class="supplement-units supplement-group-units">2 件</);
  assert.equal(groupB.dataset.supplementGroupOrders, "ORD-G3,ORD-G4");
  assert.match(ui.previewHtml(), /data-supplement-group-key="2-0"[\s\S]*?class="supplement-amount supplement-group-amount">¥328\.54</);
  assert.equal(channelButtonsOf(ui, "0-0").length, 3);
  assert.equal(channelButtonsOf(ui, "1-0").length, 0, "non-leader members must not render a second channel selector");
  for (const key of ["4-0", "5-0", "6-0", "7-0"]) {
    assert.equal(rowOf(ui, key).dataset.supplementGroupRow, undefined, `${key} must stay unmerged`);
  }
  assert.match(ui.previewHtml(), /不会自动扣减或修改默认人数/);
  assert.match(ui.previewHtml(), /已识别 2 组同人同日同商品订单/);

  click(preview(ui).querySelector('[data-supplement-row-edit-toggle="0-0"]'));
  assert.equal(preview(ui).querySelectorAll("[data-supplement-group-detail]").length, 1);
  assert.match(ui.previewHtml(), /ORD-G1/);
  assert.match(ui.previewHtml(), /ORD-G2/);
  assert.match(ui.previewHtml(), /12-17 09:00/);
  assert.match(ui.previewHtml(), /12-17 10:00/);
  assert.equal(preview(ui).querySelector("#supplementDetail-0-0-amount").value, "164.27");
  assert.equal(preview(ui).querySelector("#supplementDetail-1-0-amount").value, "164.27");
  assert.equal(preview(ui).querySelector("#supplementDetail-0-0-units").value, "1");
  assert.equal(preview(ui).querySelector("#supplementGroupBuyers-0-0").value, "1");
  assert.equal(preview(ui).querySelector("#supplementGroupUv-0-0").value, "1");

  let amountInput = preview(ui).querySelector("#supplementDetail-1-0-amount");
  amountInput.value = "200";
  amountInput.handlers.input();
  let unitsInput = preview(ui).querySelector("#supplementDetail-1-0-units");
  unitsInput.value = "2";
  unitsInput.handlers.input();
  assert.equal(rowOf(ui, "0-0").querySelector(".supplement-group-amount").textContent, "¥364.27");
  assert.equal(rowOf(ui, "0-0").querySelector(".supplement-group-units").textContent, "3 件");
  assert.equal(rowOf(ui, "0-0").dataset.supplementGroupAmount, "364.27");
  assert.equal(rowOf(ui, "0-0").dataset.supplementGroupUnits, "3");

  click(channelButtonOf(ui, "0-0", "ztc"));
  assert.equal(activeChannelOf(ui, "0-0"), "ztc");
  assert.equal(preview(ui).querySelector("#supplementDetail-1-0-amount").value, "200");
  assert.equal(preview(ui).querySelector("#supplementDetail-1-0-units").value, "2");
  assert.equal(preview(ui).querySelector('[data-supplement-row-edit-toggle="0-0"]').getAttribute("aria-expanded"), "true");

  amountInput = preview(ui).querySelector("#supplementDetail-1-0-amount");
  amountInput.value = "164.27";
  amountInput.handlers.input();
  unitsInput = preview(ui).querySelector("#supplementDetail-1-0-units");
  unitsInput.value = "1";
  unitsInput.handlers.input();
  assert.equal(rowOf(ui, "0-0").querySelector(".supplement-group-amount").textContent, "¥328.54");

  toggle(preview(ui).querySelector("#supplementRowSelect-0-0"), true);
  toggle(preview(ui).querySelector("#supplementRowSelect-2-0"), true);
  assert.equal(preview(ui).querySelector("#supplementSelectedSummary").textContent, "已选 2 个买家下单 / 4 个原单 / 2 个商品明细 / 4 件");
  assert.equal(preview(ui).querySelector("#supplementSelectedAmount").textContent, "¥657.08");
  assert.equal(preview(ui).querySelector("#supplementSelectedChannels").textContent, "直通车 1 个商品明细 · 未指定 1 个商品明细");
  assert.equal(preview(ui).querySelector("#supplementBatchConfirmBtn").textContent, "确认登记所选 2 个买家下单");
  assert.equal(preview(ui).querySelector("#supplementSelectAll").checked, false);
  assert.equal(preview(ui).querySelector("#supplementSelectAll").indeterminate, true);

  const surfaces = [
    ui.previewHtml(),
    ui.html(),
    JSON.stringify(ui.toasts),
    ui.consoleLogs.join("\n"),
    ui.storageDump(),
    JSON.stringify(ui.requests),
  ];
  for (const surface of surfaces) {
    assert.doesNotMatch(surface, /SECRET-TAG-ONE|SECRET-TAG-TWO|buyer_tag/);
  }
  assert.equal(ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST"
  )).length, 0, "selection must not write");
});

test("merged group confirm sends one add_group payload per group and history groups by group_id with whole-group edits", async () => {
  const lookupPayloads = {
    "ORD-G1": {
      shop: "测试店", order_id: "ORD-G1", buyer_tag: "SECRET-TAG-ONE",
      items: [{ item_id: "1001", title: "合并商品", sku: "SKU-1", paid_at: "2026-12-17T09:00", amount: 164.27, units: 1 }],
    },
    "ORD-G2": {
      shop: "测试店", order_id: "ORD-G2", buyer_tag: "SECRET-TAG-ONE",
      items: [{ item_id: "1001", title: "合并商品", sku: "SKU-1", paid_at: "2026-12-17T10:00", amount: 164.27, units: 1 }],
    },
    "ORD-G3": {
      shop: "测试店", order_id: "ORD-G3", buyer_tag: "SECRET-TAG-TWO",
      items: [{ item_id: "1001", title: "合并商品", sku: "SKU-1", paid_at: "2026-12-17T11:00", amount: 164.27, units: 1 }],
    },
    "ORD-G4": {
      shop: "测试店", order_id: "ORD-G4", buyer_tag: "SECRET-TAG-TWO",
      items: [{ item_id: "1001", title: "合并商品", sku: "SKU-1", paid_at: "2026-12-17T12:00", amount: 164.27, units: 1 }],
    },
  };
  const confirmMessages = [];
  const ui = app({
    watched: [{ item_id: "1001", title: "合并商品" }],
    confirmHandler: (message) => { confirmMessages.push(String(message)); return true; },
    fetchOverride: async ({ endpoint, method, body }) => (
      endpoint === "/api/supplements/lookup" && method === "POST"
        ? lookupFixtureResponse(body, lookupPayloads)
        : null
    ),
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, Object.keys(lookupPayloads).join("\n"));

  toggle(preview(ui).querySelector("#supplementSelectAll"), true);
  assert.equal(preview(ui).querySelector("#supplementSelectedSummary").textContent, "已选 2 个买家下单 / 4 个原单 / 2 个商品明细 / 4 件");
  assert.equal(preview(ui).querySelector("#supplementSelectedAmount").textContent, "¥657.08");
  assert.equal(preview(ui).querySelector("#supplementBatchConfirmBtn").textContent, "确认登记所选 2 个买家下单");
  assert.equal(ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST"
  )).length, 0);

  click(preview(ui).querySelector('[data-supplement-row-edit-toggle="0-0"]'));
  let buyersInput = preview(ui).querySelector("#supplementGroupBuyers-0-0");
  let uvInput = preview(ui).querySelector("#supplementGroupUv-0-0");
  assert.equal(buyersInput.value, "1");
  assert.equal(uvInput.value, "1");
  buyersInput.value = "0";
  buyersInput.handlers.input();
  assert.equal(preview(ui).querySelector("#supplementGroupBuyers-0-0").value, "0");
  buyersInput = preview(ui).querySelector("#supplementGroupBuyers-0-0");
  buyersInput.value = "1";
  buyersInput.handlers.input();
  uvInput = preview(ui).querySelector("#supplementGroupUv-0-0");
  uvInput.value = "0";
  uvInput.handlers.input();
  uvInput = preview(ui).querySelector("#supplementGroupUv-0-0");
  uvInput.value = "1";
  uvInput.handlers.input();

  click(channelButtonOf(ui, "0-0", "ztc"));
  click(channelButtonOf(ui, "2-0", "search"));
  assert.equal(preview(ui).querySelector("#supplementSelectedChannels").textContent, "直通车 1 个商品明细 · 搜索 1 个商品明细");

  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  await settle(20);
  assert.equal(confirmMessages.length, 1);
  assert.match(confirmMessages[0], /确认登记所选 2 个买家下单/);
  assert.match(confirmMessages[0], /合并订单 ORD-G1、ORD-G2/);
  assert.match(confirmMessages[0], /合并订单 ORD-G3、ORD-G4/);
  assert.match(confirmMessages[0], /328\.54/);
  assert.match(confirmMessages[0], /2 个原单/);

  const groupRequests = ui.requests.filter((request) => (
    request.endpoint === "/api/supplements"
    && request.method === "POST"
    && request.body?.action === "add_group"
  ));
  assert.equal(groupRequests.length, 2);
  const requestA = groupRequests.find((request) => (
    request.body.orders.some((order) => order.order_id === "ORD-G1")
  ));
  const requestB = groupRequests.find((request) => (
    request.body.orders.some((order) => order.order_id === "ORD-G3")
  ));
  assert.deepEqual(requestA.body, {
    action: "add_group",
    shop: "测试店",
    item_id: "1001",
    channel: "ztc",
    buyers: 1,
    uv: 1,
    orders: [
      { order_id: "ORD-G1", paid_at: "2026-12-17T09:00", amount: 164.27, units: 1 },
      { order_id: "ORD-G2", paid_at: "2026-12-17T10:00", amount: 164.27, units: 1 },
    ],
  });
  assert.deepEqual(requestB.body, {
    action: "add_group",
    shop: "测试店",
    item_id: "1001",
    channel: "search",
    buyers: 1,
    uv: 1,
    orders: [
      { order_id: "ORD-G3", paid_at: "2026-12-17T11:00", amount: 164.27, units: 1 },
      { order_id: "ORD-G4", paid_at: "2026-12-17T12:00", amount: 164.27, units: 1 },
    ],
  });
  assert.equal(JSON.stringify(ui.requests).includes("buyer_tag"), false);
  assert.equal(JSON.stringify(ui.requests).includes("SECRET-TAG"), false);

  assert.equal(ui.supplements.length, 4);
  const groupIds = new Set(ui.supplements.map((record) => record.group_id).filter(Boolean));
  assert.equal(groupIds.size, 2);
  assert.equal(ui.supplements.filter((record) => Number(record.buyers) > 0).length, 2);
  assert.equal(ui.supplements.filter((record) => Number(record.uv) > 0).length, 2);

  const historyHtml = ui.node("viewRoot").innerHTML;
  assert.match(historyHtml, /已登记 <strong>2<\/strong> 个商品明细（4 个原单）/);
  assert.equal(ui.node("viewRoot").querySelectorAll("tr[data-supplement-history-group]").length, 2);
  assert.match(historyHtml, /ORD-G1/);
  assert.match(historyHtml, /ORD-G2/);
  assert.match(historyHtml, /ORD-G3/);
  assert.match(historyHtml, /ORD-G4/);
  assert.match(historyHtml, /¥657\.08/);

  const historyGroupRow = (orderId) => ui.node("viewRoot").querySelectorAll("tr[data-supplement-history-group]")
    .find((row) => String(row.dataset.supplementGroupOrders).includes(orderId));
  let row = historyGroupRow("ORD-G1");
  const searchBtn = row.querySelectorAll("[data-supplement-channel-option]")
    .find((btn) => btn.dataset.supplementChannelOption === "search");
  click(searchBtn);
  const saveBtn = row.querySelector("[data-supplement-channel-save]");
  await click(saveBtn);
  await settle(20);
  assert.equal(confirmMessages.length, 2);
  assert.match(confirmMessages[1], /整组合并订单（含 2 个原单：ORD-G1、ORD-G2）/);
  const setRequest = ui.requests.find((request) => request.body?.action === "set_channel");
  assert.deepEqual(setRequest.body, {
    action: "set_channel",
    shop: "测试店",
    item_id: "1001",
    order_id: "ORD-G1",
    channel: "search",
  });
  assert.equal(ui.supplements.find((record) => record.order_id === "ORD-G1").channel, "search");
  assert.equal(ui.supplements.find((record) => record.order_id === "ORD-G2").channel, "search");
  assert.equal(ui.supplements.find((record) => record.order_id === "ORD-G3").channel, "search");
  assert.match(ui.toasts.at(-1).html, /整组合并渠道/);

  row = historyGroupRow("ORD-G1");
  const removeBtn = row.querySelector("[data-supplement-remove]");
  await click(removeBtn);
  await settle(20);
  assert.equal(confirmMessages.length, 3);
  assert.match(confirmMessages[2], /确认删除整组合并订单（含 2 个原单：ORD-G1、ORD-G2）/);
  const removeRequest = ui.requests.find((request) => request.body?.action === "remove");
  assert.deepEqual(removeRequest.body, {
    action: "remove",
    shop: "测试店",
    item_id: "1001",
    order_id: "ORD-G1",
  });
  assert.equal(ui.supplements.length, 2);
  assert.deepEqual(ui.supplements.map((record) => record.order_id).sort(), ["ORD-G3", "ORD-G4"]);
  assert.equal(ui.node("viewRoot").querySelectorAll("tr[data-supplement-history-group]").length, 1);
  assert.match(ui.toasts.at(-1).html, /已删除整组合并订单（2 个原单）/);
});

test("mixed registered and new originals in a merged group only submit unregistered orders", async () => {
  const oldRecord = {
    shop: "测试店", item_id: "1001", order_id: "ORD-OLD", paid_at: "2026-12-17T09:00",
    amount: 100, units: 1, buyers: 1, uv: 1, channel: "none",
  };
  const lookupPayloads = {
    "ORD-OLD": {
      shop: "测试店", order_id: "ORD-OLD", buyer_tag: "MIX-TAG",
      items: [{ item_id: "1001", title: "混合商品", sku: "SKU-M", paid_at: "2026-12-17T09:00", amount: 100, units: 1 }],
    },
    "ORD-NEW-1": {
      shop: "测试店", order_id: "ORD-NEW-1", buyer_tag: "MIX-TAG",
      items: [{ item_id: "1001", title: "混合商品", sku: "SKU-M", paid_at: "2026-12-17T10:00", amount: 50, units: 1 }],
    },
    "ORD-NEW-2": {
      shop: "测试店", order_id: "ORD-NEW-2", buyer_tag: "MIX-TAG",
      items: [{ item_id: "1001", title: "混合商品", sku: "SKU-M", paid_at: "2026-12-17T11:00", amount: 60, units: 2 }],
    },
  };
  const confirmMessages = [];
  const ui = app({
    watched: [{ item_id: "1001", title: "混合商品" }],
    supplements: [{ ...oldRecord }],
    confirmHandler: (message) => { confirmMessages.push(String(message)); return true; },
    fetchOverride: async ({ endpoint, method, body }) => (
      endpoint === "/api/supplements/lookup" && method === "POST"
        ? lookupFixtureResponse(body, lookupPayloads)
        : null
    ),
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-OLD\nORD-NEW-1\nORD-NEW-2");
  assert.equal(rowByOrder(ui, "ORD-OLD").dataset.supplementRowState, "skipped");
  assert.deepEqual(
    ui.requests.find((request) => request.endpoint === "/api/supplements/lookup").body,
    { shop: "测试店", order_ids: ["ORD-NEW-1", "ORD-NEW-2"] },
  );
  await click(rowByOrder(ui, "ORD-OLD").querySelector('[data-supplement-recheck="ORD-OLD"]'));
  await settle();

  assert.equal(preview(ui).querySelectorAll("tr.supplement-group-row").length, 1);
  const groupRow = rowOf(ui, "0-0");
  assert.equal(groupRow.dataset.supplementRowState, "mixed");
  assert.equal(groupRow.dataset.supplementGroupCount, "3");
  assert.match(ui.previewHtml(), /含已登记原单/);
  assert.match(ui.previewHtml(), /已登记 1 单、未登记 2 单，请核对后仅登记未登记原单/);
  assert.match(ui.previewHtml(), /将追加到已登记合并组/);
  assert.match(ui.previewHtml(), /不重复计买家/);

  click(preview(ui).querySelector('[data-supplement-row-edit-toggle="0-0"]'));
  const oldMember = preview(ui).querySelector('[data-supplement-group-member="0-0"]');
  const newMember1 = preview(ui).querySelector('[data-supplement-group-member="1-0"]');
  const newMember2 = preview(ui).querySelector('[data-supplement-group-member="2-0"]');
  assert.equal(oldMember.dataset.supplementGroupMemberState, "registered");
  assert.equal(newMember1.dataset.supplementGroupMemberState, "new");
  assert.equal(newMember2.dataset.supplementGroupMemberState, "new");
  assert.equal(preview(ui).querySelector("#supplementDetail-0-0-amount").disabled, true);
  assert.equal(preview(ui).querySelector("#supplementDetail-1-0-amount").disabled, false);

  toggle(preview(ui).querySelector("#supplementRowSelect-0-0"), true);
  assert.equal(preview(ui).querySelector("#supplementSelectedSummary").textContent, "已选 1 个买家下单 / 2 个原单 / 1 个商品明细 / 3 件");
  assert.equal(preview(ui).querySelector("#supplementSelectedAmount").textContent, "¥110.00");
  assert.equal(preview(ui).querySelector("#supplementBatchConfirmBtn").textContent, "确认登记所选 1 个买家下单");

  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  await settle(20);
  assert.equal(confirmMessages.length, 1);
  assert.match(confirmMessages[0], /含已登记原单 1 个/);
  assert.match(confirmMessages[0], /仅登记未登记原单 2 个/);
  assert.match(confirmMessages[0], /请核对/);
  const postRequests = ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST"
  ));
  assert.equal(postRequests.length, 1);
  assert.equal(postRequests[0].body.action, "append_group");
  assert.equal(postRequests[0].body.anchor_order_id, "ORD-OLD");
  assert.equal(postRequests[0].body.buyers, undefined);
  assert.equal(postRequests[0].body.uv, undefined);
  assert.equal(postRequests[0].body.channel, undefined);
  assert.equal(JSON.stringify(postRequests[0].body).includes("buyer_tag"), false);
  assert.deepEqual(postRequests[0].body.orders.map((order) => order.order_id), ["ORD-NEW-1", "ORD-NEW-2"]);
  assert.equal(postRequests[0].body.orders.some((order) => order.order_id === "ORD-OLD"), false);
  assert.equal(ui.supplements.length, 3);
  const oldAfter = ui.supplements.find((record) => record.order_id === "ORD-OLD");
  assert.ok(oldAfter.group_id);
  assert.equal(new Set(ui.supplements.map((record) => record.group_id)).size, 1);
  assert.equal(new Set(ui.supplements.map((record) => record.order_id)).size, 3);

  const oneNewPayloads = {
    "ORD-OLD-A": {
      shop: "测试店", order_id: "ORD-OLD-A", buyer_tag: "ONE-NEW-TAG",
      items: [{ item_id: "1001", title: "混合商品", sku: "SKU-M", paid_at: "2026-12-17T09:00", amount: 10, units: 1 }],
    },
    "ORD-OLD-B": {
      shop: "测试店", order_id: "ORD-OLD-B", buyer_tag: "ONE-NEW-TAG",
      items: [{ item_id: "1001", title: "混合商品", sku: "SKU-M", paid_at: "2026-12-17T10:00", amount: 10, units: 1 }],
    },
    "ORD-NEW-ONLY": {
      shop: "测试店", order_id: "ORD-NEW-ONLY", buyer_tag: "ONE-NEW-TAG",
      items: [{ item_id: "1001", title: "混合商品", sku: "SKU-M", paid_at: "2026-12-17T11:00", amount: 20, units: 1 }],
    },
  };
  const confirmMessages2 = [];
  const ui2 = app({
    watched: [{ item_id: "1001", title: "混合商品" }],
    supplements: [
      { ...oldRecord, order_id: "ORD-OLD-A", paid_at: "2026-12-17T09:00", group_id: "EXISTING-GROUP" },
      { ...oldRecord, order_id: "ORD-OLD-B", paid_at: "2026-12-17T10:00", buyers: 0, uv: 0, group_id: "EXISTING-GROUP" },
    ],
    confirmHandler: (message) => { confirmMessages2.push(String(message)); return true; },
    fetchOverride: async ({ endpoint, method, body }) => (
      endpoint === "/api/supplements/lookup" && method === "POST"
        ? lookupFixtureResponse(body, oneNewPayloads)
        : null
    ),
  });
  ui2.state.shop = "测试店";
  await ui2.renderWatchedSupplements();
  await submitLookup(ui2, "ORD-OLD-A\nORD-OLD-B\nORD-NEW-ONLY");
  assert.equal(rowByOrder(ui2, "ORD-OLD-A").dataset.supplementRowState, "skipped");
  assert.equal(rowByOrder(ui2, "ORD-OLD-B").dataset.supplementRowState, "skipped");
  assert.deepEqual(
    ui2.requests.find((request) => request.endpoint === "/api/supplements/lookup").body,
    { shop: "测试店", order_ids: ["ORD-NEW-ONLY"] },
  );
  await click(rowByOrder(ui2, "ORD-OLD-A").querySelector('[data-supplement-recheck="ORD-OLD-A"]'));
  await settle();
  await click(rowByOrder(ui2, "ORD-OLD-B").querySelector('[data-supplement-recheck="ORD-OLD-B"]'));
  await settle();
  assert.equal(rowOf(ui2, "0-0").dataset.supplementRowState, "mixed");
  toggle(preview(ui2).querySelector("#supplementRowSelect-0-0"), true);
  assert.equal(preview(ui2).querySelector("#supplementSelectedSummary").textContent, "已选 1 个买家下单 / 1 个原单 / 1 个商品明细 / 1 件");
  assert.equal(preview(ui2).querySelector("#supplementSelectedAmount").textContent, "¥20.00");
  await click(preview(ui2).querySelector("#supplementBatchConfirmBtn"));
  await settle(20);
  assert.match(confirmMessages2[0], /仅登记未登记原单 1 个/);
  const postRequests2 = ui2.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST"
  ));
  assert.equal(postRequests2.length, 1);
  assert.equal(postRequests2[0].body.action, "append_group");
  assert.equal(postRequests2[0].body.anchor_order_id, "ORD-OLD-A");
  assert.deepEqual(postRequests2[0].body.orders.map((order) => order.order_id), ["ORD-NEW-ONLY"]);
  assert.equal(ui2.supplements.length, 3);
  assert.equal(new Set(ui2.supplements.map((record) => record.group_id)).size, 1);
  assert.equal(new Set(ui2.supplements.map((record) => record.order_id)).size, 3);
});

test("group merge preserves expanded drafts through retry, counts multi-item orders once, and keeps failed group drafts for retry", async () => {
  const lookupPayloads = {
    "ORD-GRP-1": {
      shop: "测试店", order_id: "ORD-GRP-1", buyer_tag: "RETRY-TAG",
      items: [{ item_id: "1001", title: "合并商品", sku: "SKU-1", paid_at: "2026-12-17T09:00", amount: 164.27, units: 1 }],
    },
    "ORD-GRP-2": {
      shop: "测试店", order_id: "ORD-GRP-2", buyer_tag: "RETRY-TAG",
      items: [{ item_id: "1001", title: "合并商品", sku: "SKU-1", paid_at: "2026-12-17T10:00", amount: 164.27, units: 1 }],
    },
    "ORD-MULTI": {
      shop: "测试店", order_id: "ORD-MULTI",
      items: [
        { item_id: "1001", title: "合并商品", sku: "SKU-1", paid_at: "2026-12-17T13:00", amount: 12.34, units: 1 },
        { item_id: "2002", title: "多品商品", sku: "SKU-2", paid_at: "2026-12-17T13:00", amount: 20, units: 2 },
      ],
    },
    "ORD-FAIL": { error: "查询失败，请重试" },
  };
  let failLookup = true;
  let failAddGroup = true;
  const confirmMessages = [];
  const ui = app({
    watched: [
      { item_id: "1001", title: "合并商品" },
      { item_id: "2002", title: "多品商品" },
    ],
    confirmHandler: (message) => { confirmMessages.push(String(message)); return true; },
    fetchOverride: async ({ endpoint, method, body }) => {
      if (endpoint === "/api/supplements/lookup" && method === "POST") {
        const failPayload = {
          shop: "测试店", order_id: "ORD-FAIL",
          items: [{ item_id: "1001", title: "合并商品", sku: "SKU-1", paid_at: "2026-12-17T14:00", amount: 30, units: 1 }],
        };
        if (Array.isArray(body.order_ids)) {
          return lookupFixtureResponse(body, {
            ...lookupPayloads,
            "ORD-FAIL": failLookup ? { error: "查询失败，请重试" } : failPayload,
          });
        }
        if (body.order_id === "ORD-FAIL") return jsonResponse(failPayload);
        return lookupFixtureResponse(body, lookupPayloads);
      }
      if (endpoint === "/api/supplements" && method === "POST" && body?.action === "add_group" && failAddGroup) {
        return jsonResponse({ error: "合并登记失败", code: "db_error" }, 500);
      }
      return null;
    },
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-GRP-1\nORD-GRP-2\nORD-MULTI\nORD-FAIL");
  assert.equal(ui.requests.filter((request) => request.endpoint === "/api/supplements/lookup").length, 1);
  assert.equal(preview(ui).querySelectorAll("tr.supplement-group-row").length, 1);
  assert.equal(rowByOrder(ui, "ORD-FAIL").dataset.supplementRowState, "error");

  click(preview(ui).querySelector('[data-supplement-row-edit-toggle="0-0"]'));
  click(preview(ui).querySelector('[data-supplement-row-edit-toggle="2-0"]'));
  let groupMemberAmount = preview(ui).querySelector("#supplementDetail-1-0-amount");
  groupMemberAmount.value = "999";
  groupMemberAmount.handlers.input();
  let groupMemberUnits = preview(ui).querySelector("#supplementDetail-1-0-units");
  groupMemberUnits.value = "5";
  groupMemberUnits.handlers.input();
  let multiAmount = preview(ui).querySelector("#supplementDetail-2-0-amount");
  multiAmount.value = "12.34";
  multiAmount.handlers.input();

  failLookup = false;
  click(preview(ui).querySelector('[data-supplement-retry="ORD-FAIL"]'));
  await settle(20);
  assert.equal(rowByOrder(ui, "ORD-FAIL").dataset.supplementRowState, "ready");
  assert.equal(preview(ui).querySelectorAll("tr.supplement-group-row").length, 1);
  assert.equal(rowOf(ui, "0-0").dataset.supplementGroupCount, "2");
  assert.equal(preview(ui).querySelector("#supplementDetail-1-0-amount").value, "999");
  assert.equal(preview(ui).querySelector("#supplementDetail-1-0-units").value, "5");
  assert.equal(preview(ui).querySelector("#supplementDetail-2-0-amount").value, "12.34");

  toggle(preview(ui).querySelector("#supplementRowSelect-2-0"), true);
  toggle(preview(ui).querySelector("#supplementRowSelect-2-1"), true);
  assert.equal(preview(ui).querySelector("#supplementSelectedSummary").textContent, "已选 0 个买家下单（另有 1 笔未识别） / 1 个原单 / 2 个商品明细 / 3 件");
  toggle(preview(ui).querySelector("#supplementRowSelect-2-0"), false);
  toggle(preview(ui).querySelector("#supplementRowSelect-2-1"), false);
  toggle(preview(ui).querySelector("#supplementRowSelect-0-0"), true);
  assert.equal(preview(ui).querySelector("#supplementSelectedSummary").textContent, "已选 1 个买家下单 / 2 个原单 / 1 个商品明细 / 6 件");
  assert.equal(preview(ui).querySelector("#supplementSelectedAmount").textContent, "¥1,163.27");

  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  await settle(20);
  assert.equal(ui.supplements.length, 0);
  assert.match(preview(ui).querySelector("#supplementBatchConfirmError").textContent, /合并订单 ORD-GRP-1、ORD-GRP-2/);
  assert.match(preview(ui).querySelector("#supplementBatchConfirmError").textContent, /合并登记失败/);
  assert.equal(preview(ui).querySelector("#supplementRowSelect-0-0").checked, true);
  assert.equal(preview(ui).querySelector("#supplementDetail-1-0-amount").value, "999");
  assert.equal(preview(ui).querySelector("#supplementDetail-1-0-units").value, "5");

  failAddGroup = false;
  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  await settle(20);
  assert.equal(ui.supplements.length, 2);
  assert.equal(new Set(ui.supplements.map((record) => record.order_id)).size, 2);
  assert.equal(new Set(ui.supplements.map((record) => record.group_id)).size, 1);
  const addGroupRequest = ui.requests.find((request) => request.body?.action === "add_group" && !failAddGroup);
  assert.ok(addGroupRequest);
  assert.deepEqual(addGroupRequest.body.orders, [
    { order_id: "ORD-GRP-1", paid_at: "2026-12-17T09:00", amount: 164.27, units: 1 },
    { order_id: "ORD-GRP-2", paid_at: "2026-12-17T10:00", amount: 999, units: 5 },
  ]);
  assert.match(ui.toasts.at(-1).html, /已登记 1 个买家下单补单（2 个原单 \/ 1 个商品明细，合并 2 个原单）/);
});

test("buyer-centric summary dedupes same buyer across items, separates original orders/details, and flags unidentified orders", async () => {
  const payloads = {
    "ORD-B1": {
      shop: "测试店", order_id: "ORD-B1", buyer_tag: "BUYER-X",
      items: [{ item_id: "1001", title: "商品一", sku: "SKU-1", paid_at: "2026-12-17T09:00", amount: 10, units: 1 }],
    },
    "ORD-B2": {
      shop: "测试店", order_id: "ORD-B2", buyer_tag: "BUYER-X",
      items: [{ item_id: "1001", title: "商品一", sku: "SKU-1", paid_at: "2026-12-17T10:00", amount: 20, units: 2 }],
    },
    "ORD-B3": {
      shop: "测试店", order_id: "ORD-B3", buyer_tag: "BUYER-X",
      items: [{ item_id: "2002", title: "商品二", sku: "SKU-2", paid_at: "2026-12-17T10:10", amount: 30, units: 1 }],
    },
    "ORD-B4": {
      shop: "测试店", order_id: "ORD-B4", buyer_tag: "BUYER-Y",
      items: [{ item_id: "1001", title: "商品一", sku: "SKU-1", paid_at: "2026-12-17T10:20", amount: 40, units: 1 }],
    },
    "ORD-B5": {
      shop: "测试店", order_id: "ORD-B5",
      items: [{ item_id: "1001", title: "商品一", sku: "SKU-1", paid_at: "2026-12-17T10:30", amount: 50, units: 1 }],
    },
  };
  const confirmMessages = [];
  const ui = app({
    watched: [
      { item_id: "1001", title: "商品一" },
      { item_id: "2002", title: "商品二" },
    ],
    confirmHandler: (message) => { confirmMessages.push(String(message)); return true; },
    fetchOverride: async ({ endpoint, method, body }) => (
      endpoint === "/api/supplements/lookup" && method === "POST"
        ? lookupFixtureResponse(body, payloads)
        : null
    ),
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-B1\nORD-B2\nORD-B3\nORD-B4\nORD-B5");

  assert.equal(preview(ui).querySelector("#supplementBatchTotal").textContent, "5");
  assert.equal(preview(ui).querySelector("#supplementBuyerTotal").textContent, "2");
  assert.equal(preview(ui).querySelector("#supplementDetailTotal").textContent, "4");
  const batchStats = ui.supplementBatchBuyerStats(ui.state.supplementsBatch);
  assert.equal(batchStats.buyerCount, 2);
  assert.equal(batchStats.unidentifiedCount, 1);
  assert.equal(batchStats.originalCount, 5);
  assert.equal(batchStats.detailCount, 4);
  assert.match(ui.previewHtml(), /另有 1 笔未识别/);
  assert.match(ui.previewHtml(), /未识别买家标识/);

  const noTagRow = rowByOrder(ui, "ORD-B5");
  assert.ok(noTagRow);
  assert.equal(noTagRow.dataset.supplementUnidentified, "1");
  assert.match(noTagRow.attrs.class, /is-unidentified-buyer/);
  assert.match(ui.previewHtml(), /按原单独立登记，不猜测合并/);

  toggle(preview(ui).querySelector("#supplementSelectAll"), true);
  assert.equal(preview(ui).querySelector("#supplementSelectedSummary").textContent,
    "已选 2 个买家下单（另有 1 笔未识别） / 5 个原单 / 4 个商品明细 / 6 件");
  assert.equal(preview(ui).querySelector("#supplementSelectedChannels").textContent, "未指定 4 个商品明细");
  assert.equal(preview(ui).querySelector("#supplementBatchConfirmBtn").textContent,
    "确认登记所选 2 个买家下单（另有 1 笔未识别）");

  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  await settle(20);
  assert.equal(confirmMessages.length, 1);
  assert.match(confirmMessages[0], /确认登记所选 2 个买家下单（另有 1 笔未识别）（5 个原单 \/ 4 个商品明细）？/);
  assert.equal(ui.supplements.length, 5);
  const addGroupRequest = ui.requests.find((request) => request.body?.action === "add_group");
  assert.ok(addGroupRequest);
  assert.deepEqual(addGroupRequest.body.orders.map((order) => order.order_id), ["ORD-B1", "ORD-B2"]);
  assert.deepEqual(ui.requests
    .filter((request) => request.body?.action === "add")
    .map((request) => request.body.order_id)
    .sort(), ["ORD-B3", "ORD-B4", "ORD-B5"]);
  assert.match(ui.toasts.at(-1).html,
    /已登记 2 个买家下单（另有 1 笔未识别）补单（5 个原单 \/ 4 个商品明细，合并 2 个原单）/);
  const surfaces = [ui.html(), ui.previewHtml(), JSON.stringify(ui.toasts), ui.consoleLogs.join("\n"),
    ui.storageDump(), JSON.stringify(ui.requests)];
  ["BUYER-X", "BUYER-Y"].forEach((tag) => {
    surfaces.forEach((surface) => assert.equal(String(surface).includes(tag), false, `tag leaked: ${tag}`));
  });
});

test("mixed registered group appends only new originals with inherited channel and buyer/visitor values", async () => {
  const oldRecord = {
    shop: "测试店", item_id: "1001", order_id: "ORD-OLD", paid_at: "2026-12-17T09:00",
    amount: 100, units: 1, buyers: 1, uv: 1, channel: "ztc",
  };
  const payloads = {
    "ORD-OLD": {
      shop: "测试店", order_id: "ORD-OLD", buyer_tag: "MIX-TAG",
      items: [{ item_id: "1001", title: "混合商品", sku: "SKU-M", paid_at: "2026-12-17T09:00", amount: 100, units: 1 }],
    },
    "ORD-NEW": {
      shop: "测试店", order_id: "ORD-NEW", buyer_tag: "MIX-TAG",
      items: [{ item_id: "1001", title: "混合商品", sku: "SKU-M", paid_at: "2026-12-17T10:00", amount: 50, units: 1 }],
    },
  };
  const ui = app({
    watched: [{ item_id: "1001", title: "混合商品" }],
    supplements: [{ ...oldRecord }],
    fetchOverride: async ({ endpoint, method, body }) => (
      endpoint === "/api/supplements/lookup" && method === "POST"
        ? lookupFixtureResponse(body, payloads)
        : null
    ),
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-OLD\nORD-NEW");
  assert.equal(rowByOrder(ui, "ORD-OLD").dataset.supplementRowState, "skipped");
  assert.deepEqual(
    ui.requests.find((request) => request.endpoint === "/api/supplements/lookup").body,
    { shop: "测试店", order_ids: ["ORD-NEW"] },
  );
  await click(rowByOrder(ui, "ORD-OLD").querySelector('[data-supplement-recheck="ORD-OLD"]'));
  await settle();

  const groupRow = rowOf(ui, "0-0");
  assert.equal(groupRow.dataset.supplementRowState, "mixed");
  assert.equal(groupRow.dataset.supplementGroupAnchor, "ORD-OLD");
  assert.match(ui.previewHtml(), /class="supplement-amount supplement-group-amount">¥50\.00</);
  assert.match(ui.previewHtml(), /待追加 1 个原单合计 ¥50\.00；含已登记 1 个原单合计 ¥150\.00/);
  const inherited = preview(ui).querySelector('[data-supplement-group-inherited-channel="ztc"]');
  assert.ok(inherited);
  assert.match(ui.previewHtml(), /data-supplement-group-inherited-channel="ztc"[\s\S]*?直通车[\s\S]*?追加继承已登记原单渠道/);

  click(preview(ui).querySelector('[data-supplement-row-edit-toggle="0-0"]'));
  assert.equal(preview(ui).querySelector("#supplementGroupBuyers-0-0").disabled, true);
  assert.equal(preview(ui).querySelector("#supplementGroupBuyers-0-0").value, "1");
  assert.equal(preview(ui).querySelector("#supplementGroupUv-0-0").disabled, true);
  assert.equal(preview(ui).querySelector("#supplementGroupUv-0-0").value, "1");
  assert.match(ui.previewHtml(), /未登记，将追加到已登记组（不重复计人）/);

  toggle(preview(ui).querySelector("#supplementRowSelect-0-0"), true);
  assert.equal(preview(ui).querySelector("#supplementSelectedSummary").textContent,
    "已选 1 个买家下单 / 1 个原单 / 1 个商品明细 / 1 件");
  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  await settle(20);

  const posts = ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST"
  ));
  assert.equal(posts.length, 1);
  const body = posts[0].body;
  assert.deepEqual(Object.keys(body).sort(), ["action", "anchor_order_id", "item_id", "orders", "shop"]);
  assert.equal(body.action, "append_group");
  assert.equal(body.anchor_order_id, "ORD-OLD");
  assert.deepEqual(body.orders, [{
    order_id: "ORD-NEW", paid_at: "2026-12-17T10:00", amount: 50, units: 1,
  }]);
  assert.equal(JSON.stringify(body).includes("buyer_tag"), false);

  const oldAfter = ui.supplements.find((record) => record.order_id === "ORD-OLD");
  const newAfter = ui.supplements.find((record) => record.order_id === "ORD-NEW");
  assert.ok(oldAfter.group_id);
  assert.equal(newAfter.group_id, oldAfter.group_id);
  assert.equal(newAfter.buyers, 0);
  assert.equal(newAfter.uv, 0);
  assert.equal(newAfter.channel, "ztc");
  assert.match(ui.toasts.at(-1).html, /已登记 1 个买家下单补单（1 个原单 \/ 1 个商品明细，追加 1 个原单）/);
  assert.doesNotMatch(ui.toasts.at(-1).html, /2 个买家下单/);
});

test("multiple independent existing groups for the same buyer/date/item conflict and block automatic merging", async () => {
  const existing = [
    {
      shop: "测试店", item_id: "1001", order_id: "ORD-A1", paid_at: "2026-12-17T09:00",
      amount: 10, units: 1, buyers: 1, uv: 1, channel: "ztc", group_id: "GROUP-A",
    },
    {
      shop: "测试店", item_id: "1001", order_id: "ORD-A2", paid_at: "2026-12-17T09:10",
      amount: 10, units: 1, buyers: 0, uv: 0, channel: "ztc", group_id: "GROUP-A",
    },
    {
      shop: "测试店", item_id: "1001", order_id: "ORD-B1", paid_at: "2026-12-17T09:20",
      amount: 20, units: 1, buyers: 1, uv: 1, channel: "search", group_id: "GROUP-B",
    },
    {
      shop: "测试店", item_id: "1001", order_id: "ORD-B2", paid_at: "2026-12-17T09:30",
      amount: 20, units: 1, buyers: 0, uv: 0, channel: "search", group_id: "GROUP-B",
    },
  ];
  const lookupIds = ["ORD-A1", "ORD-A2", "ORD-B1", "ORD-B2", "ORD-NEW"];
  const payloads = Object.fromEntries(lookupIds.map((orderId, index) => [orderId, {
    shop: "测试店", order_id: orderId, buyer_tag: "SAME-BUYER",
    items: [{
      item_id: "1001", title: "冲突商品", sku: "SKU-C",
      paid_at: `2026-12-17T${String(9 + index).padStart(2, "0")}:00`,
      amount: 30, units: 1,
    }],
  }]));
  const ui = app({
    watched: [{ item_id: "1001", title: "冲突商品" }],
    supplements: existing,
    fetchOverride: async ({ endpoint, method, body }) => (
      endpoint === "/api/supplements/lookup" && method === "POST"
        ? lookupFixtureResponse(body, payloads)
        : null
    ),
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, lookupIds.join("\n"));
  assert.equal(rowByOrder(ui, "ORD-A1").dataset.supplementRowState, "skipped");
  for (const oldId of ["ORD-A1", "ORD-A2", "ORD-B1", "ORD-B2"]) {
    await click(rowByOrder(ui, oldId).querySelector(`[data-supplement-recheck="${oldId}"]`));
    await settle();
  }

  const conflictRow = preview(ui).querySelector('tr[data-supplement-group-conflict="1"]');
  assert.ok(conflictRow);
  assert.equal(conflictRow.dataset.supplementRowState, "conflict");
  assert.equal(conflictRow.querySelector("#supplementRowSelect-0-0").disabled, true);
  assert.match(ui.previewHtml(), /多组冲突，禁止自动合并/);
  assert.match(ui.previewHtml(), /2 个独立合并组/);
  assert.match(ui.previewHtml(), /多组冲突，请核对/);
  assert.equal(preview(ui).querySelector("#supplementCountReady").textContent, "可登记 0");

  toggle(preview(ui).querySelector("#supplementSelectAll"), true);
  assert.equal(conflictRow.querySelector("#supplementRowSelect-0-0").checked, false);
  assert.equal(preview(ui).querySelector("#supplementSelectedSummary").textContent,
    "已选 0 个买家下单 / 0 个原单 / 0 个商品明细 / 0 件");
  assert.equal(preview(ui).querySelector("#supplementBatchConfirmBtn").disabled, true);

  await ui.confirmSupplementLookup();
  assert.match(preview(ui).querySelector("#supplementBatchConfirmError").textContent,
    /2 个独立合并组，禁止自动合并，请核对已登记记录/);
  const box = conflictRow.querySelector("#supplementRowSelect-0-0");
  box.disabled = false;
  box.checked = true;
  await ui.confirmSupplementLookup();
  assert.match(preview(ui).querySelector("#supplementBatchConfirmError").textContent,
    /2 个独立合并组，禁止自动合并/);
  assert.equal(ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST"
  )).length, 0);
  assert.equal(ui.supplements.length, 4);
});

test("registered group history uses compact full-width details and keeps order IDs intact", async () => {
  const ui = app({
    watched: [{ item_id: "1001", title: "历史商品" }],
    supplements: [
      {
        shop: "测试店", item_id: "1001", order_id: "ORD-B1", paid_at: "2026-12-17T09:00",
        amount: 100, units: 1, buyers: 1, uv: 1, channel: "ztc", group_id: "HIST-G",
      },
      {
        shop: "测试店", item_id: "1001", order_id: "ORD-B2", paid_at: "2026-12-17T10:00",
        amount: 50, units: 2, buyers: 0, uv: 0, channel: "ztc", group_id: "HIST-G",
      },
    ],
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();

  const root = ui.node("viewRoot");
  const mainRows = root.querySelectorAll("tr[data-supplement-history-group]");
  assert.equal(mainRows.length, 1);
  assert.equal(mainRows[0].dataset.supplementHistoryGroup, "HIST-G");
  const detailRows = root.querySelectorAll("tr.supplement-group-history-detail-row");
  assert.equal(detailRows.length, 1);
  assert.equal(String(detailRows[0].attrs.colspan ?? detailRows[0].children?.[0]?.attrs?.colspan), "9");
  const detail = detailRows[0].querySelector('details[data-supplement-group-history="HIST-G"]');
  assert.ok(detail);
  assert.match(ui.html(), /查看 2 个原单号与时间/);
  assert.match(ui.html(), /data-supplement-group-member-order="ORD-B1"/);
  assert.match(ui.html(), /data-supplement-group-member-order="ORD-B2"/);
  assert.match(ui.html(), /12-17 09:00/);
  const chips = mainRows[0].querySelectorAll(".supplement-group-history-order-chip");
  assert.equal(chips.length, 2);
  assert.match(ui.html(), /class="supplement-group-history-order-chip">ORD-B1<\/span>/);
  assert.match(ui.html(), /class="supplement-group-history-order-chip">ORD-B2<\/span>/);
  assert.match(ui.html(), /已登记 <strong>1<\/strong> 个商品明细（2 个原单）/);

  assert.match(styles, /\.supplement-table-wrap\s*\{[^}]*max-height:\s*none/);
  assert.match(styles, /\.supplement-group-history-order-chip\s*\{[^}]*white-space:\s*nowrap/);
  assert.match(styles, /\.supplement-group-history-order\s*\{[^}]*white-space:\s*nowrap/);
  assert.match(styles, /\.supplement-group-history-detail-row td\s*\{[^}]*padding:/);
});

test("hourly report renders supplement_followup_count without increasing order count", async () => {
  const ui = app({
    hourly: [link("1001", [{
      hour: "10:00",
      cumulative: {
        pay_amt: 100, uv: 10, pay_units: 1, pay_buyers: 1,
        supplement_count: 0, supplement_followup_count: 2,
      },
      delta: {
        pay_amt: 100, uv: 10, pay_units: 1, pay_buyers: 1,
        supplement_count: 0, supplement_followup_count: 1,
      },
    }])],
  });
  ui.state.shop = "测试店";
  await ui.renderWatched();
  let html = ui.html();
  assert.match(html, /同买家追加购买已扣金额\/件数 2 笔，不额外增加下单数/);
  assert.match(html, /title="同买家追加购买：已扣金额\/件数，不额外增加下单数（2 笔追加原单）"/);
  assert.doesNotMatch(html, /已扣补单/);
  assert.match(html, /含补单扣除/);
  assert.match(html, /同日同品同买家合并后按组只扣 1 笔/);
  assert.doesNotMatch(html, /每单 ?1|每单扣/);

  ui.state.hourlyMode = "delta";
  ui.state.hourlyPaidHour = "10:00";
  await ui.renderWatched();
  html = ui.html();
  assert.match(html, /同买家追加购买已扣金额\/件数 1 笔，不额外增加下单数/);
  assert.doesNotMatch(html, /已扣补单/);

  const both = ui.renderSupplementDeductHint(1, 2);
  assert.match(both, /已扣补单 1 笔/);
  assert.match(both, /同买家追加购买已扣金额\/件数 2 笔，不额外增加下单数/);
  assert.equal(ui.renderSupplementDeductHint(0, 0), "");
});

test("supplement page shop login entry reuses role=shop flow and preserves input and drafts", async () => {
  const ui = app({
    watched: [{ item_id: "1001", title: "登录测试商品" }],
    fetchOverride: async ({ endpoint, body }) => {
      if (endpoint !== "/api/supplements/lookup") return null;
      return jsonResponse({
        shop: "测试店",
        order_id: body.order_id,
        items: [{
          item_id: "1001", title: "登录测试商品", sku: "SKU-LOGIN",
          paid_at: "2026-12-17T09:00", amount: 10, units: 1,
        }],
      });
    },
  });
  ui.state.shop = "测试店";
  ui.state.tab = "watched_supplements";
  await ui.renderWatchedSupplements();

  const page = ui.html();
  assert.match(page, /id="supplementLookupBtn"[^>]*>查询千牛订单<\/button>\s*<div class="supplement-shop-login-box"[\s\S]*?id="supplementShopLoginBtn"[^>]*>打开店铺登录窗<\/button>/);
  assert.match(page, /id="supplementShopLoginHint"/);
  assert.equal(ui.node("supplementShopLoginBtn").disabled, false);
  assert.equal(ui.requests.filter((request) => request.url.includes("role=buyer")).length, 0);

  const rawInput = "ORD-LOGIN-1\n\nORD-LOGIN-1";
  await submitLookup(ui, rawInput);
  click(preview(ui).querySelector('[data-supplement-row-edit-toggle="0-0"]'));
  const amount = preview(ui).querySelector("#supplementDetail-0-0-amount");
  amount.value = "88.8";
  amount.handlers.input();
  click(channelButtonOf(ui, "0-0", "search"));
  assert.equal(activeChannelOf(ui, "0-0"), "search");

  const postsBefore = ui.requests.filter((request) => (
    request.method === "POST" && ["/api/supplements", "/api/watched"].includes(request.endpoint)
  )).length;
  await click(ui.node("supplementShopLoginBtn"));

  const actionRequest = ui.requests.find((request) => request.endpoint === "/api/browser/action");
  assert.ok(actionRequest);
  assert.deepEqual(actionRequest.body, { role: "shop", action: "login", purpose: "supplement" });
  assert.equal(ui.requests.filter((request) => (
    request.url.includes("role=buyer")
    || request.endpoint === "/api/auth/competitor-buyer"
    || request.body?.role === "buyer"
  )).length, 0, "supplement login must never touch the buyer browser");
  assert.equal(ui.requests.filter((request) => (
    request.method === "POST" && ["/api/supplements", "/api/watched"].includes(request.endpoint)
  )).length, postsBefore, "opening shop login must not register or rewrite anything");
  assert.equal(ui.node("supplementLookupOrderId").value, rawInput);
  assert.match(ui.previewHtml(), /ORD-LOGIN-1/);
  assert.equal(preview(ui).querySelector("#supplementDetail-0-0-amount").value, "88.8");
  assert.equal(activeChannelOf(ui, "0-0"), "search");
  assert.match(ui.node("supplementShopLoginFeedback").textContent, /已打开店铺登录窗/);
  assert.equal(ui.node("supplementShopLoginBtn").disabled, false);
});

test("batch auth error shows shop auth notice and halted notice, keeps drafts, and retries after shop login", async () => {
  const needAuth = "千牛订单查询需要重新授权，请先在 Chrome 打开千牛卖家中心 → 已卖出宝贝确认登录或完成授权后重试";
  let authFailure = true;
  const okPayload = (orderId) => ({
    shop: "测试店",
    order_id: orderId,
    items: [{
      item_id: "1001", title: "授权测试商品", sku: "SKU-AUTH",
      paid_at: "2026-12-17T10:00", amount: 20, units: 1,
    }],
  });
  const ui = app({
    watched: [{ item_id: "1001", title: "授权测试商品" }],
    fetchOverride: async ({ endpoint, body }) => {
      if (endpoint !== "/api/supplements/lookup") return null;
      if (Array.isArray(body.order_ids)) {
        const results = body.order_ids.map((orderId) => (
          orderId === "ORD-AUTH-FAIL" && authFailure
            ? { shop: "测试店", order_id: orderId, error: needAuth }
            : okPayload(orderId)
        ));
        return jsonResponse({ shop: "测试店", results, halted: authFailure });
      }
      if (body.order_id === "ORD-AUTH-FAIL" && authFailure) {
        return jsonResponse({ error: needAuth, code: "lookup_unavailable" }, 503);
      }
      return jsonResponse(okPayload(body.order_id));
    },
  });
  ui.state.shop = "测试店";
  ui.state.tab = "watched_supplements";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-OK-1\nORD-AUTH-FAIL");

  const failRow = rowByOrder(ui, "ORD-AUTH-FAIL");
  assert.ok(failRow);
  assert.equal(failRow.dataset.supplementNeedsAuth, "1");
  assert.equal(failRow.dataset.supplementRowState, "error");
  let previewHtml = ui.previewHtml();
  assert.match(previewHtml, /id="supplementBatchHaltedNotice"/);
  assert.match(previewHtml, /查询已中止/);
  assert.match(previewHtml, /id="supplementAuthNotice"/);
  assert.match(previewHtml, /data-supplement-auth-shop="测试店"/);
  assert.match(previewHtml, /店铺授权异常 · 请登录对应店铺后重试/);
  assert.match(previewHtml, /data-supplement-auth-login="1"[^>]*>打开店铺登录窗<\/button>/);
  assert.match(previewHtml, /重新查询/);
  assert.match(previewHtml, /不会自动登记/);
  assert.equal(previewHtml.split(needAuth).length - 1, 1, "backend 503 message stays visible once");

  click(preview(ui).querySelector('[data-supplement-row-edit-toggle="0-0"]'));
  const amount = preview(ui).querySelector("#supplementDetail-0-0-amount");
  amount.value = "77.7";
  amount.handlers.input();
  const units = preview(ui).querySelector("#supplementDetail-0-0-units");
  units.value = "2";
  units.handlers.input();
  click(channelButtonOf(ui, "0-0", "ztc"));
  assert.equal(activeChannelOf(ui, "0-0"), "ztc");

  const authLoginBtn = preview(ui).querySelector("[data-supplement-auth-login]");
  assert.ok(authLoginBtn);
  await click(authLoginBtn);
  const actionRequest = ui.requests.find((request) => request.endpoint === "/api/browser/action");
  assert.deepEqual(actionRequest.body, { role: "shop", action: "login", purpose: "supplement" });
  assert.equal(ui.requests.filter((request) => (
    request.url.includes("role=buyer") || request.body?.role === "buyer"
  )).length, 0);
  assert.equal(ui.requests.filter((request) => (
    request.method === "POST" && request.endpoint === "/api/supplements"
  )).length, 0);
  assert.equal(ui.node("supplementLookupOrderId").value, "ORD-OK-1\nORD-AUTH-FAIL");
  assert.match(ui.previewHtml(), /id="supplementAuthNotice"/);
  assert.equal(preview(ui).querySelector("#supplementDetail-0-0-amount").value, "77.7");
  assert.equal(activeChannelOf(ui, "0-0"), "ztc");

  authFailure = false;
  const retryBtn = rowByOrder(ui, "ORD-AUTH-FAIL").querySelector('[data-supplement-retry="ORD-AUTH-FAIL"]');
  assert.ok(retryBtn);
  await click(retryBtn);
  await settle();

  previewHtml = ui.previewHtml();
  assert.doesNotMatch(previewHtml, /id="supplementAuthNotice"/);
  assert.equal(previewHtml.split(needAuth).length - 1, 0);
  const retriedRow = preview(ui).querySelectorAll("tr[data-supplement-row]")
    .find((row) => row.dataset.supplementOrder === "ORD-AUTH-FAIL");
  assert.ok(retriedRow);
  assert.equal(retriedRow.dataset.supplementRowState, "ready");
  assert.equal(ui.node("supplementLookupOrderId").value, "ORD-OK-1\nORD-AUTH-FAIL");
  assert.equal(preview(ui).querySelector("#supplementDetail-0-0-amount").value, "77.7");
  assert.equal(activeChannelOf(ui, "0-0"), "ztc");
  assert.equal(ui.requests.filter((request) => (
    request.method === "POST" && request.endpoint === "/api/supplements"
  )).length, 0);
});

test("single-order lookup keeps the single-order request and 503 auth notice behavior", async () => {
  const needAuth = "千牛订单查询需要重新授权，请先完成授权后重试";
  let authFailure = true;
  const ui = app({
    watched: [{ item_id: "1001", title: "单笔授权商品" }],
    fetchOverride: async ({ endpoint, body }) => {
      if (endpoint !== "/api/supplements/lookup") return null;
      if (authFailure) return jsonResponse({ error: needAuth, code: "lookup_unavailable" }, 503);
      return jsonResponse({
        shop: "测试店",
        order_id: body.order_id,
        items: [{
          item_id: "1001", title: "单笔授权商品", sku: "SKU-1",
          paid_at: "2026-12-17T10:00", amount: 20, units: 1,
        }],
      });
    },
  });
  ui.state.shop = "测试店";
  ui.state.tab = "watched_supplements";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-SINGLE-AUTH");

  const lookupRequests = ui.requests.filter((request) => request.endpoint === "/api/supplements/lookup");
  assert.equal(lookupRequests.length, 1);
  assert.deepEqual(lookupRequests[0].body, { shop: "测试店", order_id: "ORD-SINGLE-AUTH" });
  assert.equal(rowByOrder(ui, "ORD-SINGLE-AUTH").dataset.supplementNeedsAuth, "1");
  let previewHtml = ui.previewHtml();
  assert.match(previewHtml, /id="supplementAuthNotice"/);
  assert.doesNotMatch(previewHtml, /id="supplementBatchHaltedNotice"/);
  assert.match(previewHtml, /重新查询/);

  authFailure = false;
  await click(rowByOrder(ui, "ORD-SINGLE-AUTH").querySelector('[data-supplement-retry="ORD-SINGLE-AUTH"]'));
  await settle();
  const retryRequests = ui.requests.filter((request) => request.endpoint === "/api/supplements/lookup");
  assert.equal(retryRequests.length, 2);
  assert.deepEqual(retryRequests[1].body, { shop: "测试店", order_id: "ORD-SINGLE-AUTH" });
  previewHtml = ui.previewHtml();
  assert.doesNotMatch(previewHtml, /id="supplementAuthNotice"/);
  const retriedRow = preview(ui).querySelectorAll("tr[data-supplement-row]")
    .find((row) => row.dataset.supplementOrder === "ORD-SINGLE-AUTH");
  assert.ok(retriedRow);
  assert.equal(retriedRow.dataset.supplementRowState, "ready");
});

test("supplement shop login prepares the built-in browser and then auto-opens role=shop login", async () => {
  const baseCft = {
    installed: false, installing: false, stage: "idle", percent: 0,
    downloaded_mb: 0, total_mb: 152, error: "", version: "",
  };
  let status = shopBrowserStatusFixture({ cft: { ...baseCft } });
  const actions = [];
  const actionBodies = [];
  const ui = app({
    watched: [{ item_id: "1001", title: "安装测试商品" }],
    shopBrowserStatus: () => status,
    onBrowserAction: async (body) => {
      actions.push(body.action);
      actionBodies.push(body);
      if (body.action === "install_cft") {
        status = shopBrowserStatusFixture({
          cft: { ...baseCft, installing: true, stage: "download", percent: 40, downloaded_mb: 60.8 },
        });
        return jsonResponse({ ok: true, message: "正在准备内置浏览器", status });
      }
      status = shopBrowserStatusFixture({
        cft: { ...baseCft, installed: true, stage: "done", percent: 100, downloaded_mb: 152 },
      });
      return jsonResponse({ ok: true, message: "已打开店铺登录窗", status });
    },
  });
  ui.state.shop = "测试店";
  ui.state.tab = "watched_supplements";
  await ui.renderWatchedSupplements();

  await click(ui.node("supplementShopLoginBtn"));
  assert.deepEqual(actions, ["install_cft"]);
  assert.equal(ui.node("supplementShopLoginHint").textContent, "");
  assert.equal(ui.node("supplementShopLoginHint").hidden, true);
  assert.match(ui.node("supplementShopLoginFeedback").textContent, /正在准备内置浏览器 40%/);
  assert.equal(ui.node("supplementShopLoginBtn").disabled, true);
  assert.ok(ui.pendingTimers.some((timer) => timer.ms === 1500));

  status = shopBrowserStatusFixture({
    cft: { ...baseCft, installed: true, stage: "done", percent: 100, downloaded_mb: 152 },
  });
  const timer = ui.pendingTimers.find((entry) => entry.ms === 1500);
  ui.pendingTimers.splice(ui.pendingTimers.indexOf(timer), 1);
  await timer.fn();
  await settle();

  assert.deepEqual(actions, ["install_cft", "login"]);
  assert.deepEqual(actionBodies[1], { role: "shop", action: "login", purpose: "supplement" });
  assert.match(ui.node("supplementShopLoginFeedback").textContent, /已打开店铺登录窗/);
  assert.match(ui.node("supplementShopLoginHint").textContent, /登录店铺「测试店」后回到本页重新查询/);
  assert.equal(ui.node("supplementShopLoginBtn").disabled, false);
  assert.equal(ui.requests.filter((request) => (
    request.endpoint === "/api/browser/status" && !request.url.includes("role=shop")
  )).length, 0);
  assert.equal(ui.requests.filter((request) => (
    request.url.includes("role=buyer") || request.body?.role === "buyer"
  )).length, 0);
});

test("supplement page degrades cleanly when the shop browser is unsupported or status fails", async () => {
  const lookup = async ({ endpoint, body }) => {
    if (endpoint !== "/api/supplements/lookup") return null;
    return jsonResponse({
      shop: "测试店",
      order_id: body.order_id,
      items: [{
        item_id: "1001", title: "降级测试商品", sku: "SKU-FALLBACK",
        paid_at: "2026-12-17T11:00", amount: 15, units: 1,
      }],
    });
  };

  const unsupported = app({
    watched: [{ item_id: "1001", title: "降级测试商品" }],
    shopBrowserStatus: shopBrowserStatusFixture({ supported: false, cft: null }),
    fetchOverride: lookup,
  });
  unsupported.state.shop = "测试店";
  unsupported.state.tab = "watched_supplements";
  await unsupported.renderWatchedSupplements();
  assert.match(unsupported.html(), /id="supplementShopLoginBtn"[^>]*>打开店铺登录窗<\/button>/);
  assert.match(unsupported.node("supplementShopLoginHint").textContent, /当前环境未启用内置店铺浏览器/);
  await submitLookup(unsupported, "ORD-UNSUPPORTED");
  assert.ok(rowOf(unsupported, "0-0"));
  await click(unsupported.node("supplementShopLoginBtn"));
  assert.match(unsupported.node("supplementShopLoginFeedback").textContent, /当前环境未启用内置店铺浏览器/);
  assert.equal(unsupported.requests.filter((request) => request.endpoint === "/api/browser/action").length, 0);
  assert.equal(unsupported.requests.filter((request) => (
    request.url.includes("role=buyer") || request.body?.role === "buyer"
  )).length, 0);
  assert.equal(unsupported.node("supplementLookupOrderId").value, "ORD-UNSUPPORTED");

  const failed = app({
    watched: [{ item_id: "1001", title: "降级测试商品" }],
    fetchOverride: async (request) => {
      if (request.endpoint === "/api/browser/status") {
        return jsonResponse({ error: "浏览器状态接口不可用" }, 500);
      }
      return lookup(request);
    },
  });
  failed.state.shop = "测试店";
  failed.state.tab = "watched_supplements";
  await failed.renderWatchedSupplements();
  assert.match(failed.html(), /id="supplementShopLoginBtn"[^>]*>打开店铺登录窗<\/button>/);
  await submitLookup(failed, "ORD-STATUS-FAIL");
  assert.ok(rowOf(failed, "0-0"));
  await click(failed.node("supplementShopLoginBtn"));
  assert.match(failed.node("supplementShopLoginFeedback").textContent, /当前环境未启用内置店铺浏览器/);
  assert.equal(failed.requests.filter((request) => request.endpoint === "/api/browser/action").length, 0);
  assert.equal(failed.requests.filter((request) => (
    request.url.includes("role=buyer") || request.body?.role === "buyer"
  )).length, 0);
  assert.equal(failed.node("supplementLookupOrderId").value, "ORD-STATUS-FAIL");
});

test("pending shop browser status settles on the supplement page via role=shop polling", async () => {
  let polls = 0;
  const ui = app({
    watched: [{ item_id: "1001", title: "探测测试商品" }],
    shopBrowserStatus: () => {
      polls += 1;
      if (polls === 1) {
        return shopBrowserStatusFixture({ pending: true, supported: null, cft: null });
      }
      return shopBrowserStatusFixture();
    },
  });
  ui.state.shop = "测试店";
  ui.state.tab = "watched_supplements";
  await ui.renderWatchedSupplements();
  assert.match(ui.node("supplementShopLoginHint").textContent, /正在检测本机店铺浏览器能力/);
  const timer = ui.pendingTimers.find((entry) => entry.ms === 500);
  assert.ok(timer, "pending status should schedule short polling");
  ui.pendingTimers.splice(ui.pendingTimers.indexOf(timer), 1);
  await timer.fn();
  await settle();

  assert.match(ui.node("supplementShopLoginHint").textContent, /登录店铺「测试店」后回到本页重新查询/);
  assert.equal(ui.requests.filter((request) => (
    request.endpoint === "/api/browser/status" && !request.url.includes("role=shop")
  )).length, 0);
  assert.equal(ui.requests.filter((request) => (
    request.url.includes("role=buyer") || request.body?.role === "buyer"
  )).length, 0);
});

test("supplement lookup uses a longer finite timeout and shows clear retry guidance", async () => {
  let mode = "hang";
  const ui = app({
    watched: [{ item_id: "1001", title: "超时测试商品" }],
    fetchOverride: async ({ endpoint, body }) => {
      if (endpoint !== "/api/supplements/lookup") return null;
      if (mode === "hang") return new Promise(() => {});
      return jsonResponse({
        shop: "测试店",
        order_id: body.order_id,
        items: [{
          item_id: "1001", title: "超时测试商品", sku: "SKU-TIMEOUT",
          paid_at: "2026-12-17T12:00", amount: 30, units: 1,
        }],
      });
    },
  });
  ui.state.shop = "测试店";
  ui.state.tab = "watched_supplements";
  await ui.renderWatchedSupplements();

  const pending = submitLookup(ui, "ORD-TIMEOUT-1");
  await settle();
  assert.equal(ui.pendingTimers.filter((timer) => timer.ms <= 15000).length, 0);
  const timeoutTimer = ui.pendingTimers.find((timer) => timer.ms > 15000 && timer.ms <= 120000);
  assert.ok(timeoutTimer, "lookup should use a dedicated finite timeout above the 15s default");
  assert.equal(timeoutTimer.ms, 60000);
  ui.pendingTimers.splice(ui.pendingTimers.indexOf(timeoutTimer), 1);
  timeoutTimer.fn();
  await pending;
  await settle();

  const failRow = rowByOrder(ui, "ORD-TIMEOUT-1");
  assert.ok(failRow);
  assert.equal(failRow.dataset.supplementRowState, "error");
  assert.equal(failRow.dataset.supplementNeedsAuth, undefined);
  const previewHtml = ui.previewHtml();
  assert.match(previewHtml, /查询千牛订单超时（60 秒）/);
  assert.match(previewHtml, /请确认对应店铺已登录并完成授权后点击「重新查询」重试/);
  assert.match(previewHtml, /已输入订单号与当前批量结果草稿会保留/);
  assert.doesNotMatch(previewHtml, /id="supplementAuthNotice"/);
  assert.equal(ui.node("supplementLookupOrderId").value, "ORD-TIMEOUT-1");
  assert.ok(failRow.querySelector('[data-supplement-retry="ORD-TIMEOUT-1"]'));

  mode = "ok";
  await click(rowByOrder(ui, "ORD-TIMEOUT-1").querySelector('[data-supplement-retry="ORD-TIMEOUT-1"]'));
  await settle();
  assert.doesNotMatch(ui.previewHtml(), /查询千牛订单超时/);
  const readyRow = preview(ui).querySelectorAll("tr[data-supplement-row]")
    .find((row) => row.dataset.supplementOrder === "ORD-TIMEOUT-1");
  assert.ok(readyRow);
  assert.equal(readyRow.dataset.supplementRowState, "ready");
});

test("supplement lookup timeout still drops stale batches after the input changes", async () => {
  const ui = app({
    watched: [{ item_id: "1001", title: "失效保护测试商品" }],
    fetchOverride: async ({ endpoint, body }) => {
      if (endpoint !== "/api/supplements/lookup") return null;
      if (body.order_id === "ORD-STALE-TIMEOUT") return new Promise(() => {});
      return jsonResponse({
        shop: "测试店",
        order_id: body.order_id,
        items: [{
          item_id: "1001", title: "失效保护测试商品", sku: "SKU-NEW",
          paid_at: "2026-12-17T12:30", amount: 40, units: 1,
        }],
      });
    },
  });
  ui.state.shop = "测试店";
  ui.state.tab = "watched_supplements";
  await ui.renderWatchedSupplements();

  const staleLookup = submitLookup(ui, "ORD-STALE-TIMEOUT");
  await settle();
  const oldTimer = ui.pendingTimers.find((timer) => timer.ms === 60000);
  assert.ok(oldTimer);

  await submitLookup(ui, "ORD-NEW-OK");
  const newRow = preview(ui).querySelectorAll("tr[data-supplement-row]")
    .find((row) => row.dataset.supplementOrder === "ORD-NEW-OK");
  assert.ok(newRow);
  assert.equal(newRow.dataset.supplementRowState, "ready");

  ui.pendingTimers.splice(ui.pendingTimers.indexOf(oldTimer), 1);
  oldTimer.fn();
  await staleLookup;
  await settle();

  const previewHtml = ui.previewHtml();
  assert.doesNotMatch(previewHtml, /查询千牛订单超时/);
  assert.doesNotMatch(previewHtml, /ORD-STALE-TIMEOUT/);
  assert.match(previewHtml, /ORD-NEW-OK/);
  assert.equal(ui.node("supplementLookupOrderId").value, "ORD-NEW-OK");
});

test("supplement shop login feedback tone classes switch mutually exclusively", async () => {
  const assertTone = (ui, expectedTone) => {
    const nodes = [
      ui.node("supplementShopLoginFeedback"),
      ui.node("viewRoot").querySelector("#supplementShopLoginFeedback"),
    ];
    assert.ok(nodes[0]);
    assert.ok(nodes[1]);
    nodes.forEach((el) => {
      assert.equal(el.classList.contains("supplement-shop-login-feedback"), true);
      ["is-error", "is-success", "is-info"].forEach((cls) => {
        assert.equal(
          el.classList.contains(cls),
          cls === expectedTone,
          `${cls} should ${cls === expectedTone ? "be present" : "be absent"} for tone "${expectedTone}"`,
        );
      });
      assert.equal(
        String(el.attrs?.class || ""),
        `supplement-shop-login-feedback${expectedTone ? ` ${expectedTone}` : ""}`,
      );
    });
  };

  let actionMode = "success";
  const ui = app({
    watched: [{ item_id: "1001", title: "状态测试商品" }],
    onBrowserAction: async () => {
      if (actionMode === "error") {
        return jsonResponse({
          ok: false, error: "打开登录窗失败", message: "打开登录窗失败", code: "browser_error",
        }, 400);
      }
      return jsonResponse({
        ok: true, message: "已打开店铺登录窗", status: shopBrowserStatusFixture(),
      });
    },
  });
  ui.state.shop = "测试店";
  ui.state.tab = "watched_supplements";
  await ui.renderWatchedSupplements();
  assertTone(ui, "");

  await click(ui.node("supplementShopLoginBtn"));
  assertTone(ui, "is-success");

  actionMode = "error";
  await click(ui.node("supplementShopLoginBtn"));
  assertTone(ui, "is-error");
  assert.match(ui.node("supplementShopLoginFeedback").textContent, /打开登录窗失败/);

  const baseCft = {
    installed: false, installing: false, stage: "idle", percent: 0,
    downloaded_mb: 0, total_mb: 152, error: "", version: "",
  };
  const infoUi = app({
    watched: [{ item_id: "1001", title: "状态测试商品" }],
    shopBrowserStatus: shopBrowserStatusFixture({ cft: { ...baseCft } }),
    onBrowserAction: async (body) => {
      if (body.action === "install_cft") {
        const status = shopBrowserStatusFixture({
          cft: { ...baseCft, installing: true, stage: "download", percent: 20, downloaded_mb: 30 },
        });
        return jsonResponse({ ok: true, message: "正在准备内置浏览器", status });
      }
      return jsonResponse({ ok: true, message: "已打开店铺登录窗" });
    },
  });
  infoUi.state.shop = "测试店";
  infoUi.state.tab = "watched_supplements";
  await infoUi.renderWatchedSupplements();
  await click(infoUi.node("supplementShopLoginBtn"));
  assertTone(infoUi, "is-info");
  assert.match(infoUi.node("supplementShopLoginFeedback").textContent, /正在准备内置浏览器 20%/);
  assert.equal(infoUi.node("supplementShopLoginHint").textContent, "");
  assert.equal(infoUi.node("supplementShopLoginHint").hidden, true);
});

test("supplement shop login shows CfT install progress only once", async () => {
  const baseCft = {
    installed: false, installing: false, stage: "idle", percent: 0,
    downloaded_mb: 0, total_mb: 152, error: "", version: "",
  };
  let status = shopBrowserStatusFixture({ cft: { ...baseCft } });
  const ui = app({
    watched: [{ item_id: "1001", title: "安装去重测试商品" }],
    shopBrowserStatus: () => status,
    onBrowserAction: async (body) => {
      if (body.action === "install_cft") {
        status = shopBrowserStatusFixture({
          cft: { ...baseCft, installing: true, stage: "download", percent: 20, downloaded_mb: 30 },
        });
        return jsonResponse({ ok: true, message: "正在准备内置浏览器", status });
      }
      return jsonResponse({ ok: true, message: "已打开店铺登录窗" });
    },
  });
  ui.state.shop = "测试店";
  ui.state.tab = "watched_supplements";
  await ui.renderWatchedSupplements();
  await click(ui.node("supplementShopLoginBtn"));

  const assertInstallProgressOnce = (percentText) => {
    const hintNodes = [
      ui.node("supplementShopLoginHint"),
      ui.node("viewRoot").querySelector("#supplementShopLoginHint"),
    ];
    const feedbackNodes = [
      ui.node("supplementShopLoginFeedback"),
      ui.node("viewRoot").querySelector("#supplementShopLoginFeedback"),
    ];
    hintNodes.forEach((el) => {
      assert.equal(el.textContent, "");
      assert.equal(el.hidden, true);
    });
    feedbackNodes.forEach((el) => {
      assert.equal(el.hidden, false);
      assert.match(el.textContent, new RegExp(`正在准备内置浏览器 ${percentText}%`));
      assert.equal(el.classList.contains("is-info"), true);
    });
    const combined = hintNodes[0].textContent + feedbackNodes[0].textContent;
    assert.equal(combined.split("正在准备内置浏览器").length - 1, 1);
    assert.equal(combined.split("完成后将自动打开店铺登录窗").length - 1, 1);
  };
  assertInstallProgressOnce("20");

  status = shopBrowserStatusFixture({
    cft: { ...baseCft, installing: true, stage: "download", percent: 55, downloaded_mb: 80 },
  });
  const timer = ui.pendingTimers.find((entry) => entry.ms === 1500);
  assert.ok(timer, "CfT polling timer is scheduled");
  ui.pendingTimers.splice(ui.pendingTimers.indexOf(timer), 1);
  await timer.fn();
  await settle();
  assertInstallProgressOnce("55");

  await ui.renderWatchedSupplements();
  const renderedHtml = ui.html();
  assert.match(renderedHtml, /id="supplementShopLoginHint"[^>]*hidden/);
  assert.match(
    renderedHtml,
    /class="supplement-shop-login-feedback is-info"[^>]*id="supplementShopLoginFeedback"[^>]*>正在准备内置浏览器 55%/,
  );
  assert.equal(renderedHtml.split("正在准备内置浏览器").length - 1, 1);
});

test("multi-order lookup splits into sequential batches of at most 30 and matches out-of-order results by order id", async () => {
  const orderIds = Array.from({ length: 65 }, (_, i) => `ORD-B-${String(i + 1).padStart(2, "0")}`);
  const pending = [];
  const ui = app({
    watched: [{ item_id: "1001", title: "批量商品" }],
    fetchOverride: async ({ endpoint, body }) => {
      if (endpoint !== "/api/supplements/lookup") return null;
      return new Promise((resolve) => pending.push({ body, resolve }));
    },
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  const submit = submitLookup(ui, orderIds.join("\n"));
  await settle(2);
  assert.equal(pending.length, 1, "only the first batch may be sent before it returns");
  assert.deepEqual(pending[0].body, { shop: "测试店", order_ids: orderIds.slice(0, 30) });
  const firstTimers = ui.pendingTimers.filter((timer) => timer.ms > 15000);
  assert.equal(firstTimers.length, 1);
  assert.ok(firstTimers[0].ms > 60000 && firstTimers[0].ms <= 120000, "batch timeout must be finite and bounded");
  assert.match(ui.previewHtml(), /正在批量查询第 1-30 单（第 1\/3 批）/);

  const okResult = (id) => ({
    shop: "测试店",
    order_id: id,
    items: [{
      item_id: "1001", title: `商品-${id}`, sku: "SKU-B",
      paid_at: "2026-12-17T09:00", amount: 10, units: 1,
    }],
  });
  const batchResponse = (ids, overrides = {}) => jsonResponse({
    shop: "测试店",
    results: ids.slice().reverse().map((id) => {
      if (overrides[id]) return { shop: "测试店", order_id: id, ...overrides[id] };
      return okResult(id);
    }),
    halted: false,
  });

  pending[0].resolve(batchResponse(pending[0].body.order_ids));
  await settle(3);
  assert.equal(pending.length, 2, "second batch is sent only after the first resolves");
  assert.deepEqual(pending[1].body, { shop: "测试店", order_ids: orderIds.slice(30, 60) });
  assert.equal(activeChannelOf(ui, "0-0"), "none");
  click(channelButtonOf(ui, "0-0", "ztc"));
  assert.equal(activeChannelOf(ui, "0-0"), "ztc");
  const secondTimers = ui.pendingTimers.filter((timer) => timer.ms > 15000);
  assert.equal(secondTimers.length, 1);
  assert.ok(secondTimers[0].ms > 15000 && secondTimers[0].ms <= 120000);

  pending[1].resolve(batchResponse(pending[1].body.order_ids, {
    "ORD-B-31": { error: "千牛未找到该订单，请核对订单号" },
    "ORD-B-32": { items: [] },
  }));
  await settle(3);
  assert.equal(pending.length, 3, "per-order errors and empty results must not stop later batches");
  assert.deepEqual(pending[2].body, { shop: "测试店", order_ids: orderIds.slice(60) });
  pending[2].resolve(batchResponse(pending[2].body.order_ids));
  await submit;
  await settle();

  const lookupRequests = ui.requests.filter((request) => request.endpoint === "/api/supplements/lookup");
  assert.equal(lookupRequests.length, 3);
  assert.deepEqual(lookupRequests.map((request) => request.body.order_ids.length), [30, 30, 5]);
  assert.equal(lookupRequests.every((request) => (
    Object.keys(request.body).sort().join(",") === "order_ids,shop"
  )), true);
  assert.equal(ui.state.supplementsBatch.entries.length, 65);
  assert.equal(ui.state.supplementsBatch.entries.every((entry, index) => (
    entry.orderId === orderIds[index]
  )), true, "entries must stay in input order regardless of response order");
  assert.equal(ui.state.supplementsBatch.entries[0].items[0].title, "商品-ORD-B-01");
  assert.equal(ui.state.supplementsBatch.entries[64].items[0].title, "商品-ORD-B-65");
  assert.equal(rowByOrder(ui, "ORD-B-31").dataset.supplementRowState, "error");
  assert.equal(rowByOrder(ui, "ORD-B-32").dataset.supplementRowState, "empty");
  assert.equal(activeChannelOf(ui, "0-0"), "ztc", "channel draft survives later batch repaints");
  assert.equal(preview(ui).querySelector("#supplementCountReady").textContent, "可登记 63");
  assert.equal(preview(ui).querySelector("#supplementCountFailed").textContent, "查询失败 1");
  assert.equal(preview(ui).querySelector("#supplementCountEmpty").textContent, "无结果 1");
  assert.match(ui.previewHtml(), /查询完成 65\/65 单：成功 63 · 无结果 1 · 失败 1/);
  assert.equal(ui.requests.filter((request) => (
    request.method === "POST" && ["/api/supplements", "/api/watched"].includes(request.endpoint)
  )).length, 0);
});

test("batch lookup validates shop, matches strictly by order id, and rejects malformed responses", async () => {
  let mode = "mixed";
  const item = (title) => [{
    item_id: "1001", title, sku: "SKU-V",
    paid_at: "2026-12-17T09:00", amount: 10, units: 1,
  }];
  const ui = app({
    watched: [{ item_id: "1001", title: "校验商品" }],
    fetchOverride: async ({ endpoint }) => {
      if (endpoint !== "/api/supplements/lookup") return null;
      if (mode === "mixed") {
        return jsonResponse({
          shop: "测试店",
          results: [
            { shop: "测试店", order_id: "ORD-V1", items: item("正常一") },
            { shop: "另一家店", order_id: "ORD-V2", items: item("串店商品") },
            { shop: "测试店", order_id: "ORD-V3", items: item("重复一") },
            { shop: "测试店", order_id: "ORD-V3", items: item("重复二") },
            { shop: "测试店", order_id: "ORD-EXTRA", items: item("多余商品") },
          ],
          halted: false,
        });
      }
      if (mode === "shop") {
        return jsonResponse({
          shop: "另一家店",
          results: [{ shop: "另一家店", order_id: "ORD-V1", items: item("整批串店商品") }],
          halted: false,
        });
      }
      return jsonResponse({ shop: "测试店", results: [] });
    },
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-V1\nORD-V2\nORD-V3\nORD-V4");

  assert.equal(rowByOrder(ui, "ORD-V1").dataset.supplementRowState, "ready");
  assert.equal(rowByOrder(ui, "ORD-V2").dataset.supplementRowState, "error");
  assert.equal(rowByOrder(ui, "ORD-V3").dataset.supplementRowState, "error");
  assert.equal(rowByOrder(ui, "ORD-V4").dataset.supplementRowState, "error");
  let previewHtml = ui.previewHtml();
  assert.match(previewHtml, /正常一/);
  assert.doesNotMatch(previewHtml, /串店商品|重复一|重复二|多余商品/);
  assert.match(previewHtml, /千牛返回的店铺与当前店铺不一致，已忽略本次结果/);
  assert.match(previewHtml, /千牛返回的订单结果重复，已忽略本次结果/);
  assert.match(previewHtml, /千牛未返回该订单的查询结果/);
  assert.equal(preview(ui).querySelector("#supplementCountReady").textContent, "可登记 1");
  assert.equal(preview(ui).querySelector("#supplementCountFailed").textContent, "查询失败 3");
  assert.match(previewHtml, /查询完成 4\/4 单：成功 1 · 无结果 0 · 失败 3/);

  mode = "shop";
  await submitLookup(ui, "ORD-V1\nORD-V2");
  previewHtml = ui.previewHtml();
  assert.doesNotMatch(previewHtml, /整批串店商品/);
  assert.match(previewHtml, /id="supplementBatchErrorNotice"/);
  assert.match(previewHtml, /店铺与当前店铺不一致/);
  assert.match(previewHtml, /已停止后续批次/);
  assert.match(previewHtml, /查询已停止/);
  assert.equal(rowByOrder(ui, "ORD-V1").dataset.supplementRowState, "error");
  assert.equal(rowByOrder(ui, "ORD-V2").dataset.supplementRowState, "error");
  assert.equal(preview(ui).querySelector("#supplementCountFailed").textContent, "查询失败 2");

  mode = "malformed";
  await submitLookup(ui, "ORD-V1\nORD-V2");
  previewHtml = ui.previewHtml();
  assert.match(previewHtml, /id="supplementBatchErrorNotice"/);
  assert.match(previewHtml, /千牛批量查询返回格式异常/);
  assert.equal(preview(ui).querySelector("#supplementCountFailed").textContent, "查询失败 2");
  const lookupRequests = ui.requests.filter((request) => request.endpoint === "/api/supplements/lookup");
  assert.equal(lookupRequests.length, 3);
  assert.equal(lookupRequests.every((request) => Array.isArray(request.body.order_ids)), true);
  assert.equal(ui.requests.filter((request) => (
    request.method === "POST" && ["/api/supplements", "/api/watched"].includes(request.endpoint)
  )).length, 0);
});

test("halted batch stops later batches, keeps a clear notice, and allows explicit single-order retry", async () => {
  const orderIds = Array.from({ length: 35 }, (_, i) => `ORD-H-${String(i + 1).padStart(2, "0")}`);
  const okPayload = (id) => ({
    shop: "测试店",
    order_id: id,
    items: [{
      item_id: "1001", title: `商品-${id}`, sku: "SKU-H",
      paid_at: "2026-12-17T10:00", amount: 20, units: 1,
    }],
  });
  const needAuth = "千牛订单查询需要重新授权，请先完成授权后重试";
  const ui = app({
    watched: [{ item_id: "1001", title: "中止商品" }],
    fetchOverride: async ({ endpoint, body }) => {
      if (endpoint !== "/api/supplements/lookup") return null;
      if (Array.isArray(body.order_ids)) {
        return jsonResponse({
          shop: "测试店",
          results: [
            okPayload("ORD-H-01"),
            okPayload("ORD-H-02"),
            { shop: "测试店", order_id: "ORD-H-03", error: needAuth },
          ],
          halted: true,
        });
      }
      return jsonResponse(okPayload(body.order_id));
    },
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, orderIds.join("\n"));

  let lookupRequests = ui.requests.filter((request) => request.endpoint === "/api/supplements/lookup");
  assert.equal(lookupRequests.length, 1, "halted must stop before the second batch");
  assert.deepEqual(lookupRequests[0].body, { shop: "测试店", order_ids: orderIds.slice(0, 30) });
  const entries = ui.state.supplementsBatch.entries;
  assert.equal(entries[0].status, "ready");
  assert.equal(entries[1].status, "ready");
  assert.equal(entries[2].status, "error");
  assert.equal(entries[2].needsAuth, true);
  assert.equal(entries.slice(3).every((entry) => entry.status === "error" && entry.halted === true), true);
  assert.equal(entries[3].error, "查询已因风控或授权校验中止，后续订单未继续查询；请处理后点击「重新查询」重试");

  let previewHtml = ui.previewHtml();
  assert.match(previewHtml, /id="supplementBatchHaltedNotice"/);
  assert.match(previewHtml, /查询已中止/);
  assert.match(previewHtml, /风控或授权校验/);
  assert.match(previewHtml, /已停止后续批次/);
  assert.match(previewHtml, /id="supplementAuthNotice"/);
  assert.match(previewHtml, /已输入的订单号与当前草稿都会保留/);
  assert.match(previewHtml, /查询已中止：已查询 3\/35 单：成功 2 · 无结果 0 · 失败 1；剩余 32 单未继续查询/);
  assert.equal(rowByOrder(ui, "ORD-H-03").dataset.supplementNeedsAuth, "1");
  assert.equal(rowByOrder(ui, "ORD-H-04").dataset.supplementHalted, "1");
  assert.equal(rowByOrder(ui, "ORD-H-04").dataset.supplementRowState, "error");
  assert.match(ui.previewHtml(), /已中止/);
  assert.equal(preview(ui).querySelector("#supplementCountFailed").textContent, "查询失败 1");
  assert.equal(preview(ui).querySelector("#supplementCountHalted").textContent, "已中止 32");
  assert.equal(ui.requests.filter((request) => (
    request.method === "POST" && ["/api/supplements", "/api/watched"].includes(request.endpoint)
  )).length, 0);

  click(channelButtonOf(ui, "0-0", "ztc"));
  assert.equal(activeChannelOf(ui, "0-0"), "ztc");
  await click(rowByOrder(ui, "ORD-H-03").querySelector('[data-supplement-retry="ORD-H-03"]'));
  await settle();
  lookupRequests = ui.requests.filter((request) => request.endpoint === "/api/supplements/lookup");
  assert.equal(lookupRequests.length, 2, "manual retry is an explicit single-order request");
  assert.deepEqual(lookupRequests[1].body, { shop: "测试店", order_id: "ORD-H-03" });
  previewHtml = ui.previewHtml();
  assert.doesNotMatch(previewHtml, /id="supplementAuthNotice"/);
  assert.match(previewHtml, /id="supplementBatchHaltedNotice"/);
  assert.match(previewHtml, /查询已中止：已查询 3\/35 单：成功 3 · 无结果 0 · 失败 0；剩余 32 单未继续查询/);
  assert.equal(rowByOrder(ui, "ORD-H-03").dataset.supplementRowState, "ready");
  assert.equal(activeChannelOf(ui, "0-0"), "ztc", "draft survives halted retry repaint");
  assert.equal(ui.node("supplementLookupOrderId").value, orderIds.join("\n"));
});

test("batch HTTP failure stops later batches and shows auth guidance without auto-writing", async () => {
  const orderIds = Array.from({ length: 35 }, (_, i) => `ORD-E-${String(i + 1).padStart(2, "0")}`);
  const needAuth = "千牛订单查询需要重新授权，请先完成授权后重试";
  let fail = true;
  const ui = app({
    watched: [{ item_id: "1001", title: "失败批次商品" }],
    fetchOverride: async ({ endpoint, body }) => {
      if (endpoint !== "/api/supplements/lookup") return null;
      if (Array.isArray(body.order_ids) && fail) {
        return jsonResponse({ error: needAuth, code: "lookup_unavailable" }, 503);
      }
      return jsonResponse({
        shop: "测试店",
        order_id: body.order_id,
        items: [{
          item_id: "1001", title: "失败批次商品", sku: "SKU-E",
          paid_at: "2026-12-17T10:00", amount: 20, units: 1,
        }],
      });
    },
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, orderIds.join("\n"));

  const lookupRequests = ui.requests.filter((request) => request.endpoint === "/api/supplements/lookup");
  assert.equal(lookupRequests.length, 1, "a failed batch must not send later batches");
  assert.equal(ui.state.supplementsBatch.entries.length, 35);
  assert.equal(ui.state.supplementsBatch.entries.every((entry) => entry.status === "error"), true);
  assert.equal(ui.state.supplementsBatch.entries.slice(0, 30).every((entry) => entry.needsAuth === true), true);
  assert.equal(ui.state.supplementsBatch.entries.slice(30).every((entry) => entry.needsAuth === false), true);
  const previewHtml = ui.previewHtml();
  assert.match(previewHtml, /id="supplementBatchErrorNotice"/);
  assert.match(previewHtml, /第 1\/2 批查询失败/);
  assert.match(previewHtml, /已停止后续批次/);
  assert.match(previewHtml, /id="supplementAuthNotice"/);
  assert.match(previewHtml, /重新查询/);
  assert.equal(preview(ui).querySelector("#supplementCountFailed").textContent, "查询失败 35");
  assert.equal(ui.requests.filter((request) => (
    request.method === "POST" && ["/api/supplements", "/api/watched"].includes(request.endpoint)
  )).length, 0);

  fail = false;
  await click(rowByOrder(ui, "ORD-E-01").querySelector('[data-supplement-retry="ORD-E-01"]'));
  await settle();
  const retryRequests = ui.requests.filter((request) => request.endpoint === "/api/supplements/lookup");
  assert.equal(retryRequests.length, 2);
  assert.deepEqual(retryRequests[1].body, { shop: "测试店", order_id: "ORD-E-01" });
  assert.equal(rowByOrder(ui, "ORD-E-01").dataset.supplementRowState, "ready");
});

test("changing input during the first batch stops later batches and ignores late responses", async () => {
  const orderIds = Array.from({ length: 35 }, (_, i) => `ORD-S-${String(i + 1).padStart(2, "0")}`);
  const pending = [];
  const ui = app({
    watched: [{ item_id: "1001", title: "失效保护商品" }],
    fetchOverride: async ({ endpoint, body }) => {
      if (endpoint !== "/api/supplements/lookup") return null;
      return new Promise((resolve) => pending.push({ body, resolve }));
    },
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  const first = submitLookup(ui, orderIds.join("\n"));
  await settle(2);
  assert.equal(pending.length, 1);
  assert.equal(pending[0].body.order_ids.length, 30);

  const input = ui.node("supplementLookupOrderId");
  input.value = "ORD-NEW-ONLY";
  input.handlers.input();
  pending[0].resolve(jsonResponse({
    shop: "测试店",
    results: [{
      shop: "测试店",
      order_id: orderIds[0],
      items: [{
        item_id: "1001", title: "旧批次商品", sku: "SKU-OLD",
        paid_at: "2026-12-17T09:00", amount: 1, units: 1,
      }],
    }],
    halted: false,
  }));
  await first;
  await settle();
  assert.equal(pending.length, 1, "no later batch may be sent after the input changes");
  assert.doesNotMatch(ui.previewHtml(), /旧批次商品|ORD-S-01/);

  const second = submitLookup(ui, "ORD-NEW-ONLY");
  await settle(2);
  assert.equal(pending.length, 2);
  assert.deepEqual(pending[1].body, { shop: "测试店", order_id: "ORD-NEW-ONLY" });
  pending[1].resolve(jsonResponse({
    shop: "测试店",
    order_id: "ORD-NEW-ONLY",
    items: [{
      item_id: "1001", title: "新单商品", sku: "SKU-NEW",
      paid_at: "2026-12-17T11:00", amount: 2, units: 1,
    }],
  }));
  await second;
  await settle();
  assert.match(ui.previewHtml(), /新单商品/);
  assert.doesNotMatch(ui.previewHtml(), /旧批次商品/);
  assert.equal(ui.state.supplementsBatch.entries.length, 1);
  assert.equal(ui.node("supplementLookupOrderId").value, "ORD-NEW-ONLY");
});

test("halted batch with per-order error results still stops later batches and shows risk notice without auth prompt", async () => {
  const orderIds = Array.from({ length: 35 }, (_, i) => `ORD-R-${String(i + 1).padStart(2, "0")}`);
  const riskError = "触发千牛风控校验，已停止继续查询，请稍后重试";
  const ui = app({
    watched: [{ item_id: "1001", title: "风控商品" }],
    fetchOverride: async ({ endpoint, body }) => {
      if (endpoint !== "/api/supplements/lookup") return null;
      if (Array.isArray(body.order_ids)) {
        const results = body.order_ids.map((id, index) => (
          index === body.order_ids.length - 1
            ? { shop: "测试店", order_id: id, error: riskError }
            : {
              shop: "测试店",
              order_id: id,
              items: [{
                item_id: "1001", title: `风控商品-${id}`, sku: "SKU-R",
                paid_at: "2026-12-17T10:00", amount: 20, units: 1,
              }],
            }
        ));
        return jsonResponse({ shop: "测试店", results, halted: true });
      }
      return jsonResponse({ shop: "测试店", order_id: body.order_id, items: [] });
    },
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, orderIds.join("\n"));

  const lookupRequests = ui.requests.filter((request) => request.endpoint === "/api/supplements/lookup");
  assert.equal(lookupRequests.length, 1);
  assert.equal(ui.state.supplementsBatch.entries.slice(0, 29).every((entry) => entry.status === "ready"), true);
  assert.equal(ui.state.supplementsBatch.entries[29].status, "error");
  assert.equal(ui.state.supplementsBatch.entries[29].needsAuth, false);
  assert.equal(ui.state.supplementsBatch.entries.slice(30).every((entry) => entry.status === "error" && entry.halted === true), true);
  const previewHtml = ui.previewHtml();
  assert.match(previewHtml, /id="supplementBatchHaltedNotice"/);
  assert.doesNotMatch(previewHtml, /id="supplementAuthNotice"/);
  assert.match(previewHtml, /触发千牛风控校验/);
  assert.match(previewHtml, /查询已中止：已查询 30\/35 单：成功 29 · 无结果 0 · 失败 1；剩余 5 单未继续查询/);
  assert.equal(preview(ui).querySelector("#supplementCountHalted").textContent, "已中止 5");
  assert.equal(preview(ui).querySelector("#supplementCountFailed").textContent, "查询失败 1");
  assert.equal(ui.requests.filter((request) => (
    request.method === "POST" && ["/api/supplements", "/api/watched"].includes(request.endpoint)
  )).length, 0);
});

test("multi-sku supplement items merge into one flat row showing each spec times units without false missing hints", async () => {
  const orderId = "5127978385018000637";
  const itemId = "1103152902343";
  const lookupData = {
    shop: "测试店",
    order_id: orderId,
    buyer_tag: "BUYER-MULTI-SKU",
    items: [{
      item_id: itemId,
      title: "模拟商品 1103152902343",
      sku: null,
      sku_details: [
        { sku: "皓月白", units: 1 },
        { sku: "介绍", units: 1 },
      ],
      paid_at: "2026-12-17T09:00",
      amount: 328.54,
      units: 2,
    }],
  };
  const ui = app({
    watched: [{ item_id: itemId, title: "模拟商品 1103152902343" }],
    fetchOverride: async ({ endpoint }) => (
      endpoint === "/api/supplements/lookup" ? jsonResponse(lookupData) : null
    ),
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, orderId);

  assert.equal(rowsOf(ui).length, 1, "same item multi-sku must stay one product row");
  const row = rowOf(ui, "0-0");
  const lines = row.querySelectorAll(".supplement-sku-line");
  assert.equal(lines.length, 2);
  assert.equal(lines[0].dataset.supplementSku, "皓月白");
  assert.equal(lines[0].dataset.supplementUnits, "1");
  assert.equal(lines[0].dataset.supplementSkuMissing, "0");
  assert.equal(lines[0].dataset.supplementUnitsMissing, "0");
  assert.equal(lines[1].dataset.supplementSku, "介绍");
  assert.equal(lines[1].dataset.supplementUnits, "1");
  assert.equal(lines[1].dataset.supplementSkuMissing, "0");
  assert.equal(lines[1].dataset.supplementUnitsMissing, "0");

  const previewHtml = ui.previewHtml();
  assert.match(previewHtml, /data-supplement-sku="皓月白"[\s\S]*?<span class="supplement-sku-name">皓月白<\/span><span class="supplement-sku-sep" aria-hidden="true">×<\/span><span class="supplement-sku-units">1 件<\/span>/);
  assert.match(previewHtml, /data-supplement-sku="介绍"[\s\S]*?<span class="supplement-sku-name">介绍<\/span><span class="supplement-sku-sep" aria-hidden="true">×<\/span><span class="supplement-sku-units">1 件<\/span>/);
  assert.match(previewHtml, /class="supplement-amount">¥328\.54</);
  assert.match(previewHtml, /class="supplement-units">2 件</);
  assert.doesNotMatch(previewHtml, /SKU 缺失|规格缺失|件数缺失/);
  assert.equal(row.querySelector(".supplement-row-missing-hint"), null);

  toggle(preview(ui).querySelector("#supplementRowSelect-0-0"), true);
  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  const addRequest = ui.requests.find((request) => (
    request.method === "POST" && request.body?.action === "add" && request.body?.order_id === orderId
  ));
  assert.ok(addRequest);
  assert.equal(addRequest.body.item_id, itemId);
  assert.equal(addRequest.body.amount, 328.54);
  assert.equal(addRequest.body.units, 2);
  assert.equal(addRequest.body.buyers, 1);
  assert.equal(addRequest.body.uv, 1);
  assert.equal(addRequest.body.channel, "none");
  assert.equal(Object.hasOwn(addRequest.body, "sku_details"), false);
  assert.equal(Object.hasOwn(addRequest.body, "skuDetails"), false);
});

test("partial sku details mark only the affected spec lines, aggregate duplicate specs, and never guess missing values", async () => {
  const lookupData = {
    shop: "测试店",
    order_id: "ORD-SKU-PARTIAL",
    items: [{
      item_id: "1001",
      title: "部分缺失规格商品",
      sku: "不应回填的旧SKU",
      sku_details: [
        { sku: "皓月白", units: 1 },
        { sku: "皓月白", units: 2 },
        { sku: null, units: 1 },
        { sku: "介绍", units: null },
      ],
      paid_at: "2026-12-17T09:00",
      amount: 328.54,
      units: 4,
    }],
  };
  const ui = app({
    watched: [{ item_id: "1001", title: "部分缺失规格商品" }],
    fetchOverride: async ({ endpoint }) => (
      endpoint === "/api/supplements/lookup" ? jsonResponse(lookupData) : null
    ),
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-SKU-PARTIAL");

  const row = rowOf(ui, "0-0");
  const lines = row.querySelectorAll(".supplement-sku-line");
  assert.equal(lines.length, 3, "same spec units are summed into one line");
  assert.equal(lines[0].dataset.supplementSku, "皓月白");
  assert.equal(lines[0].dataset.supplementUnits, "3");
  assert.equal(lines[0].dataset.supplementSkuMissing, "0");
  assert.equal(lines[0].dataset.supplementUnitsMissing, "0");
  assert.equal(lines[1].dataset.supplementSku, undefined);
  assert.equal(lines[1].dataset.supplementUnits, "1");
  assert.equal(lines[1].dataset.supplementSkuMissing, "1");
  assert.equal(lines[1].dataset.supplementUnitsMissing, "0");
  assert.equal(lines[2].dataset.supplementSku, "介绍");
  assert.equal(lines[2].dataset.supplementUnits, undefined);
  assert.equal(lines[2].dataset.supplementSkuMissing, "0");
  assert.equal(lines[2].dataset.supplementUnitsMissing, "1");

  const previewHtml = ui.previewHtml();
  assert.doesNotMatch(previewHtml, /不应回填的旧SKU/);
  assert.doesNotMatch(previewHtml, /SKU 缺失/);
  assert.equal(row.querySelector(".supplement-row-missing-hint"), null);
  assert.match(previewHtml, /data-supplement-sku="皓月白"[\s\S]*?<span class="supplement-sku-name">皓月白<\/span>[\s\S]*?<span class="supplement-sku-units">3 件<\/span>/);
  assert.match(previewHtml, /data-supplement-sku-missing="1" data-supplement-units-missing="0"[^>]*><span class="supplement-sku-name">（规格缺失）<\/span><span class="supplement-sku-sep" aria-hidden="true">×<\/span><span class="supplement-sku-units">1 件<\/span>/);
  assert.match(previewHtml, /data-supplement-sku-missing="0" data-supplement-units-missing="1" data-supplement-sku="介绍"><span class="supplement-sku-name">介绍<\/span><span class="supplement-sku-sep" aria-hidden="true">×<\/span><span class="supplement-sku-units">（件数缺失）<\/span>/);
});

test("legacy single-spec items without sku_details keep the original sku display and missing hint", async () => {
  const lookupData = {
    shop: "测试店",
    order_id: "ORD-LEGACY-SKU",
    items: [
      {
        item_id: "1001",
        title: "旧数据单规格商品",
        sku: "SKU-OLD",
        paid_at: "2026-12-17T09:00",
        amount: 10,
        units: 2,
      },
      {
        item_id: "2002",
        title: "旧数据缺规格商品",
        sku: null,
        paid_at: "2026-12-17T09:01",
        amount: 20,
        units: 1,
      },
      {
        item_id: "3003",
        title: "旧数据坏 sku_details 商品",
        sku: "SKU-BAD-DETAILS",
        sku_details: "not-an-array",
        paid_at: "2026-12-17T09:02",
        amount: 30,
        units: 1,
      },
    ],
  };
  const ui = app({
    watched: [{ item_id: "1001", title: "旧数据单规格商品" }],
    fetchOverride: async ({ endpoint }) => (
      endpoint === "/api/supplements/lookup" ? jsonResponse(lookupData) : null
    ),
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-LEGACY-SKU");

  assert.equal(rowsOf(ui).length, 3);
  assert.equal(rowOf(ui, "0-0").querySelectorAll(".supplement-sku-line").length, 0);
  assert.equal(rowOf(ui, "0-1").querySelectorAll(".supplement-sku-line").length, 0);
  assert.equal(rowOf(ui, "0-2").querySelectorAll(".supplement-sku-line").length, 0);
  const previewHtml = ui.previewHtml();
  assert.match(previewHtml, /<div class="supplement-product-sku">SKU-OLD<\/div>/);
  assert.match(previewHtml, /<div class="supplement-product-sku">（SKU 缺失）<\/div>/);
  assert.match(previewHtml, /<div class="supplement-product-sku">SKU-BAD-DETAILS<\/div>/);
  assert.match(previewHtml, /<div class="supplement-row-missing-hint">SKU 缺失<\/div>/);
  assert.doesNotMatch(previewHtml, /×/);
});

test("same buyer multi-order groups aggregate sku details and keep each original order's specs expandable", async () => {
  const itemId = "1103152902343";
  const lookupPayloads = {
    "ORD-SKU-A": {
      shop: "测试店", order_id: "ORD-SKU-A", buyer_tag: "BUYER-GROUP-SKU",
      items: [{
        item_id: itemId, title: "合并多规格商品", sku: null,
        sku_details: [
          { sku: "皓月白", units: 1 },
          { sku: "介绍", units: 1 },
        ],
        paid_at: "2026-12-17T09:00", amount: 164.27, units: 2,
      }],
    },
    "ORD-SKU-B": {
      shop: "测试店", order_id: "ORD-SKU-B", buyer_tag: "BUYER-GROUP-SKU",
      items: [{
        item_id: itemId, title: "合并多规格商品", sku: null,
        sku_details: [
          { sku: "皓月白", units: 2 },
          { sku: "介绍", units: 1 },
        ],
        paid_at: "2026-12-17T10:00", amount: 164.27, units: 3,
      }],
    },
  };
  const ui = app({
    watched: [{ item_id: itemId, title: "合并多规格商品" }],
    fetchOverride: async ({ endpoint, method, body }) => (
      endpoint === "/api/supplements/lookup" && method === "POST"
        ? lookupFixtureResponse(body, lookupPayloads)
        : null
    ),
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-SKU-A\nORD-SKU-B");

  assert.equal(rowsOf(ui).length, 1);
  const groupRow = rowOf(ui, "0-0");
  assert.equal(groupRow.dataset.supplementGroupRow, "1");
  assert.equal(groupRow.dataset.supplementGroupAmount, "328.54");
  assert.equal(groupRow.dataset.supplementGroupUnits, "5");
  const summary = groupRow.querySelector(".supplement-group-sku-summary");
  assert.ok(summary);
  assert.equal(summary.dataset.supplementGroupSkuSummary, "1");
  const summaryLines = summary.querySelectorAll(".supplement-sku-line");
  assert.equal(summaryLines.length, 2);
  assert.equal(summaryLines[0].dataset.supplementSku, "皓月白");
  assert.equal(summaryLines[0].dataset.supplementUnits, "3");
  assert.equal(summaryLines[0].dataset.supplementSkuOrders, "ORD-SKU-A,ORD-SKU-B");
  assert.equal(summaryLines[1].dataset.supplementSku, "介绍");
  assert.equal(summaryLines[1].dataset.supplementUnits, "2");
  assert.equal(summaryLines[1].dataset.supplementSkuOrders, "ORD-SKU-A,ORD-SKU-B");
  assert.match(ui.previewHtml(), /规格合计/);
  assert.doesNotMatch(ui.previewHtml(), /SKU 缺失|规格缺失|件数缺失/);

  click(preview(ui).querySelector('[data-supplement-row-edit-toggle="0-0"]'));
  const memberA = preview(ui).querySelector('[data-supplement-group-member="0-0"]');
  const memberB = preview(ui).querySelector('[data-supplement-group-member="1-0"]');
  assert.ok(memberA);
  assert.ok(memberB);
  assert.equal(memberA.dataset.supplementGroupMemberOrder, "ORD-SKU-A");
  assert.equal(memberB.dataset.supplementGroupMemberOrder, "ORD-SKU-B");
  const linesA = memberA.querySelectorAll(".supplement-sku-line");
  const linesB = memberB.querySelectorAll(".supplement-sku-line");
  assert.equal(linesA.length, 2);
  assert.equal(linesB.length, 2);
  assert.equal(linesA[0].dataset.supplementSku, "皓月白");
  assert.equal(linesA[0].dataset.supplementUnits, "1");
  assert.equal(linesA[0].dataset.supplementSkuOrders, "ORD-SKU-A");
  assert.equal(linesA[1].dataset.supplementSku, "介绍");
  assert.equal(linesA[1].dataset.supplementUnits, "1");
  assert.equal(linesB[0].dataset.supplementSku, "皓月白");
  assert.equal(linesB[0].dataset.supplementUnits, "2");
  assert.equal(linesB[0].dataset.supplementSkuOrders, "ORD-SKU-B");
  assert.equal(linesB[1].dataset.supplementSku, "介绍");
  assert.equal(linesB[1].dataset.supplementUnits, "1");
});

test("group sku aggregation keeps missing units or specs missing instead of guessing across original orders", async () => {
  const itemId = "1001";
  const lookupPayloads = {
    "ORD-SKU-MISS-1": {
      shop: "测试店", order_id: "ORD-SKU-MISS-1", buyer_tag: "BUYER-GROUP-MISS",
      items: [{
        item_id: itemId, title: "跨原单缺规格商品", sku: null,
        sku_details: [{ sku: "皓月白", units: 1 }],
        paid_at: "2026-12-17T09:00", amount: 10, units: 1,
      }],
    },
    "ORD-SKU-MISS-2": {
      shop: "测试店", order_id: "ORD-SKU-MISS-2", buyer_tag: "BUYER-GROUP-MISS",
      items: [{
        item_id: itemId, title: "跨原单缺规格商品", sku: null,
        sku_details: [
          { sku: "皓月白", units: null },
          { sku: null, units: 1 },
        ],
        paid_at: "2026-12-17T10:00", amount: 10, units: 1,
      }],
    },
  };
  const ui = app({
    watched: [{ item_id: itemId, title: "跨原单缺规格商品" }],
    fetchOverride: async ({ endpoint, method, body }) => (
      endpoint === "/api/supplements/lookup" && method === "POST"
        ? lookupFixtureResponse(body, lookupPayloads)
        : null
    ),
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-SKU-MISS-1\nORD-SKU-MISS-2");

  const groupRow = rowOf(ui, "0-0");
  const summaryLines = groupRow.querySelectorAll(".supplement-group-sku-summary .supplement-sku-line");
  assert.equal(summaryLines.length, 2, "unknown specs must not be merged with a real spec");
  assert.equal(summaryLines[0].dataset.supplementSku, "皓月白");
  assert.equal(summaryLines[0].dataset.supplementUnits, undefined);
  assert.equal(summaryLines[0].dataset.supplementUnitsMissing, "1");
  assert.equal(summaryLines[1].dataset.supplementSku, undefined);
  assert.equal(summaryLines[1].dataset.supplementSkuMissing, "1");
  assert.equal(summaryLines[1].dataset.supplementUnits, "1");
  const previewHtml = ui.previewHtml();
  assert.match(previewHtml, /<span class="supplement-sku-name">皓月白<\/span>[\s\S]*?<span class="supplement-sku-units">（件数缺失）<\/span>/);
  assert.match(previewHtml, /<span class="supplement-sku-name">（规格缺失）<\/span>[\s\S]*?<span class="supplement-sku-units">1 件<\/span>/);
  assert.doesNotMatch(previewHtml, /data-supplement-sku="皓月白" data-supplement-units="2"/);
  assert.doesNotMatch(previewHtml, /<span class="supplement-sku-name">皓月白<\/span>[\s\S]*?<span class="supplement-sku-units">2 件<\/span>/);

  click(preview(ui).querySelector('[data-supplement-row-edit-toggle="0-0"]'));
  const memberA = preview(ui).querySelector('[data-supplement-group-member="0-0"]');
  const memberB = preview(ui).querySelector('[data-supplement-group-member="1-0"]');
  const linesA = memberA.querySelectorAll(".supplement-sku-line");
  const linesB = memberB.querySelectorAll(".supplement-sku-line");
  assert.equal(linesA.length, 1);
  assert.equal(linesA[0].dataset.supplementUnits, "1");
  assert.equal(linesA[0].dataset.supplementUnitsMissing, "0");
  assert.equal(linesB.length, 2);
  assert.equal(linesB[0].dataset.supplementUnitsMissing, "1");
  assert.equal(linesB[1].dataset.supplementSkuMissing, "1");
});

test("sku detail text is escaped and long specs wrap safely at narrow widths including 390px", async () => {
  const block = (head) => {
    const at = styles.indexOf(head);
    assert.ok(at >= 0, head);
    let depth = 0;
    for (let i = styles.indexOf("{", at); i < styles.length; i += 1) {
      if (styles[i] === "{") depth += 1;
      else if (styles[i] === "}" && --depth === 0) return styles.slice(at, i + 1);
    }
    assert.fail("unbalanced block " + head);
  };
  const lineBlock = block(".supplement-sku-line {");
  assert.match(lineBlock, /display:\s*flex/);
  assert.match(lineBlock, /flex-wrap:\s*wrap/);
  assert.match(lineBlock, /min-width:\s*0/);
  assert.match(lineBlock, /overflow-wrap:\s*anywhere/);
  assert.match(lineBlock, /word-break:\s*break-word/);
  assert.doesNotMatch(lineBlock, /text-overflow:\s*ellipsis|overflow:\s*hidden|white-space:\s*nowrap/);
  const nameBlock = block(".supplement-sku-name {");
  assert.match(nameBlock, /min-width:\s*0/);
  assert.match(nameBlock, /overflow-wrap:\s*anywhere/);
  assert.match(nameBlock, /word-break:\s*break-word/);
  const listBlock = block(".supplement-product-sku-list,\n.supplement-sku-lines {");
  assert.match(listBlock, /min-width:\s*0/);
  const narrowAt = styles.lastIndexOf("@media (max-width: 640px)", styles.lastIndexOf(".supplement-results-table"));
  assert.ok(narrowAt > 0);
  const narrow = styles.slice(narrowAt);
  assert.match(narrow, /\.supplement-results-table \.supplement-sku-line\s*\{[^}]*font-size:\s*11\.5px/);
  assert.match(narrow, /\.supplement-results-table \.supplement-group-sku-summary,\s*\.supplement-results-table \.supplement-group-member-skus/);

  const longSku = `${"超长规格名称".repeat(24)}<img src=x onerror="alert(1)"> & "quoted"`;
  const lookupData = {
    shop: "测试店",
    order_id: "ORD-SKU-ESC",
    items: [{
      item_id: "1001",
      title: "转义商品",
      sku: null,
      sku_details: [{ sku: longSku, units: 12 }],
      paid_at: "2026-12-17T09:00",
      amount: 10,
      units: 12,
    }],
  };
  const ui = app({
    watched: [{ item_id: "1001", title: "转义商品" }],
    fetchOverride: async ({ endpoint }) => (
      endpoint === "/api/supplements/lookup" ? jsonResponse(lookupData) : null
    ),
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-SKU-ESC");

  const previewHtml = ui.previewHtml();
  assert.doesNotMatch(previewHtml, /<img src=x/);
  assert.match(previewHtml, /&lt;img src=x onerror=&quot;alert\(1\)&quot;&gt; &amp; &quot;quoted&quot;/);
  assert.match(previewHtml, /超长规格名称超长规格名称/);
  assert.match(previewHtml, /<span class="supplement-sku-units">12 件<\/span>/);
  assert.equal(rowOf(ui, "0-0").querySelectorAll(".supplement-sku-line").length, 1);
});


test("merged groups keep footer selection and confirm payloads aligned when leaders are not first, across dates, after registered rows repaint", async () => {
  const lookupPayloads = {};
  const buyers = ["TAG-GROUP-A", "TAG-GROUP-B", "TAG-GROUP-C", "TAG-GROUP-D"];
  const dates = ["2026-12-17", "2026-12-17", "2026-12-18", "2026-12-18"];
  const inputOrders = [];
  buyers.forEach((tag, i) => {
    const firstOrder = `ORD-G${i + 1}-1`;
    const secondOrder = `ORD-G${i + 1}-2`;
    lookupPayloads[firstOrder] = {
      shop: "测试店",
      order_id: firstOrder,
      buyer_tag: tag,
      items: [{
        item_id: "1001",
        title: "合并商品",
        sku: "SKU-1",
        paid_at: `${dates[i]}T09:${String(10 + i * 2).padStart(2, "0")}`,
        amount: 164.27,
        units: 1,
      }],
    };
    lookupPayloads[secondOrder] = {
      shop: "测试店",
      order_id: secondOrder,
      buyer_tag: tag,
      items: [{
        item_id: "1001",
        title: "合并商品",
        sku: "SKU-1",
        paid_at: `${dates[i]}T10:${String(10 + i * 2).padStart(2, "0")}`,
        amount: 164.27,
        units: 1,
      }],
    };
    // 后付款的订单先出现，合并组 leader 不在 entries 的首个成员位置。
    inputOrders.push(secondOrder, firstOrder);
  });
  lookupPayloads["ORD-REG-1"] = {
    shop: "测试店",
    order_id: "ORD-REG-1",
    buyer_tag: "TAG-REGISTERED",
    items: [{ item_id: "2002", title: "待登记商品", sku: "SKU-R", paid_at: "2026-12-17T09:00", amount: 10, units: 1 }],
  };
  lookupPayloads["ORD-REG-2"] = {
    shop: "测试店",
    order_id: "ORD-REG-2",
    buyer_tag: "TAG-REGISTERED",
    items: [{ item_id: "2002", title: "待登记商品", sku: "SKU-R", paid_at: "2026-12-18T09:00", amount: 10, units: 1 }],
  };
  inputOrders.push("ORD-REG-2", "ORD-REG-1");

  const confirmMessages = [];
  const ui = app({
    watched: [
      { item_id: "1001", title: "合并商品" },
      { item_id: "2002", title: "待登记商品" },
    ],
    confirmHandler: (message) => { confirmMessages.push(String(message)); return true; },
    fetchOverride: async ({ endpoint, method, body }) => (
      endpoint === "/api/supplements/lookup" && method === "POST"
        ? lookupFixtureResponse(body, lookupPayloads)
        : null
    ),
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, inputOrders.join("\n"));

  assert.equal(preview(ui).querySelectorAll("tr.supplement-group-row").length, 4);
  const groupRows = preview(ui).querySelectorAll("tr.supplement-group-row");
  assert.deepEqual(groupRows.map((row) => row.dataset.supplementRow), ["1-0", "3-0", "5-0", "7-0"]);
  assert.deepEqual(groupRows.map((row) => row.dataset.supplementGroupOrders), [
    "ORD-G1-1,ORD-G1-2",
    "ORD-G2-1,ORD-G2-2",
    "ORD-G3-1,ORD-G3-2",
    "ORD-G4-1,ORD-G4-2",
  ]);
  assert.deepEqual(groupRows.map((row) => row.dataset.supplementGroupDate), [
    "2026-12-17", "2026-12-17", "2026-12-18", "2026-12-18",
  ]);

  // 先在真实 DOM 勾选并登记两个普通行，触发已有登记后的重绘。
  for (const orderId of ["ORD-REG-1", "ORD-REG-2"]) {
    const row = rowByOrder(ui, orderId);
    assert.ok(row, `missing registered-row fixture ${orderId}`);
    toggle(preview(ui).querySelector(`#supplementRowSelect-${row.dataset.supplementRow}`), true);
  }
  assert.equal(preview(ui).querySelector("#supplementSelectedSummary").textContent, "已选 1 个买家下单 / 2 个原单 / 2 个商品明细 / 2 件");
  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  await settle(20);
  assert.equal(ui.supplements.length, 2);
  assert.equal(confirmMessages.length, 1);
  assert.equal(rowByOrder(ui, "ORD-REG-1").dataset.supplementRowState, "registered");
  assert.equal(rowByOrder(ui, "ORD-REG-2").dataset.supplementRowState, "registered");
  assert.equal(preview(ui).querySelector("#supplementSelectedSummary").textContent, "已选 0 个买家下单 / 0 个原单 / 0 个商品明细 / 0 件");
  assert.equal(preview(ui).querySelectorAll("tr.supplement-group-row").length, 4);

  // 重绘后只选择合并组：全选只应选中 4 个可登记合并组，两个已登记行保持未选。
  toggle(preview(ui).querySelector("#supplementSelectAll"), true);
  assert.equal(preview(ui).querySelector("#supplementSelectedSummary").textContent, "已选 4 个买家下单 / 8 个原单 / 4 个商品明细 / 8 件");
  assert.equal(preview(ui).querySelector("#supplementSelectedAmount").textContent, "¥1,314.16");
  assert.equal(preview(ui).querySelector("#supplementSelectedChannels").textContent, "未指定 4 个商品明细");
  assert.equal(preview(ui).querySelector("#supplementBatchConfirmBtn").textContent, "确认登记所选 4 个买家下单");
  assert.equal(preview(ui).querySelector("#supplementBatchConfirmBtn").disabled, false);
  const groupBoxes = groupRows.map((row) => preview(ui).querySelector(`#supplementRowSelect-${row.dataset.supplementRow}`));
  assert.deepEqual(groupBoxes.map((box) => box.checked), [true, true, true, true]);
  for (const orderId of ["ORD-REG-1", "ORD-REG-2"]) {
    const box = preview(ui).querySelector(`#supplementRowSelect-${rowByOrder(ui, orderId).dataset.supplementRow}`);
    assert.equal(box.checked, false);
    assert.equal(box.disabled, true);
  }

  // 逐个取消再勾选一个合并组，确认真实 DOM change 后底部计数与提交数据一致。
  toggle(groupBoxes[0], false);
  assert.equal(preview(ui).querySelector("#supplementSelectedSummary").textContent, "已选 3 个买家下单 / 6 个原单 / 3 个商品明细 / 6 件");
  toggle(preview(ui).querySelector("#supplementRowSelect-1-0"), true);
  assert.equal(preview(ui).querySelector("#supplementSelectedSummary").textContent, "已选 4 个买家下单 / 8 个原单 / 4 个商品明细 / 8 件");
  assert.equal(preview(ui).querySelector("#supplementSelectedAmount").textContent, "¥1,314.16");

  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  await settle(30);
  assert.equal(confirmMessages.length, 2);
  assert.match(confirmMessages[1], /确认登记所选 4 个买家下单（8 个原单 \/ 4 个商品明细）/);
  for (let i = 1; i <= 4; i += 1) {
    assert.match(confirmMessages[1], new RegExp(`合并订单 ORD-G${i}-1、ORD-G${i}-2`));
  }
  const groupRequests = ui.requests.filter((request) => (
    request.endpoint === "/api/supplements"
    && request.method === "POST"
    && request.body?.action === "add_group"
  ));
  assert.equal(groupRequests.length, 4);
  assert.equal(groupRequests.reduce((sum, request) => (
    sum + request.body.orders.reduce((total, order) => total + order.amount, 0)
  ), 0).toFixed(2), "1314.16");
  assert.equal(groupRequests.reduce((sum, request) => (
    sum + request.body.orders.reduce((total, order) => total + order.units, 0)
  ), 0), 8);
  for (const request of groupRequests) {
    assert.equal(request.body.shop, "测试店");
    assert.equal(request.body.item_id, "1001");
    assert.equal(request.body.channel, "none");
    assert.equal(request.body.buyers, 1);
    assert.equal(request.body.uv, 1);
    assert.equal(request.body.orders.length, 2);
    assert.ok(request.body.orders[0].paid_at < request.body.orders[1].paid_at);
  }
  assert.equal(JSON.stringify(ui.requests).includes("buyer_tag"), false);
  assert.equal(JSON.stringify(ui.requests).includes("TAG-GROUP-"), false);

  assert.equal(ui.supplements.length, 10);
  assert.equal(preview(ui).querySelector("#supplementSelectedSummary").textContent, "已选 0 个买家下单 / 0 个原单 / 0 个商品明细 / 0 件");
  assert.equal(preview(ui).querySelector("#supplementBatchConfirmBtn").disabled, true);
  assert.equal(preview(ui).querySelectorAll("tr.supplement-group-row").length, 4);
  assert.deepEqual(preview(ui).querySelectorAll("tr.supplement-group-row").map((row) => row.dataset.supplementRowState), [
    "registered", "registered", "registered", "registered",
  ]);
});

test("merged group leader tie-break by order id and mixed partial selection submit only selected rows", async () => {
  const lookupPayloads = {
    // 同分钟：单号更大的 ORD-A2 先出现，leader 应为按单号升序的 ORD-A1。
    "ORD-A2": {
      shop: "测试店", order_id: "ORD-A2", buyer_tag: "TAG-A",
      items: [{ item_id: "1001", title: "合并商品", sku: "SKU-1", paid_at: "2026-12-17T09:00", amount: 10, units: 1 }],
    },
    "ORD-A1": {
      shop: "测试店", order_id: "ORD-A1", buyer_tag: "TAG-A",
      items: [{ item_id: "1001", title: "合并商品", sku: "SKU-1", paid_at: "2026-12-17T09:00", amount: 10, units: 1 }],
    },
    // 晚单先出现：leader 应为更早付款的 ORD-B1。
    "ORD-B2": {
      shop: "测试店", order_id: "ORD-B2", buyer_tag: "TAG-B",
      items: [{ item_id: "1001", title: "合并商品", sku: "SKU-1", paid_at: "2026-12-17T10:00", amount: 20, units: 1 }],
    },
    "ORD-B1": {
      shop: "测试店", order_id: "ORD-B1", buyer_tag: "TAG-B",
      items: [{ item_id: "1001", title: "合并商品", sku: "SKU-1", paid_at: "2026-12-17T09:30", amount: 20, units: 1 }],
    },
    "ORD-C2": {
      shop: "测试店", order_id: "ORD-C2", buyer_tag: "TAG-C",
      items: [{ item_id: "1001", title: "合并商品", sku: "SKU-1", paid_at: "2026-12-18T10:00", amount: 30, units: 1 }],
    },
    "ORD-C1": {
      shop: "测试店", order_id: "ORD-C1", buyer_tag: "TAG-C",
      items: [{ item_id: "1001", title: "合并商品", sku: "SKU-1", paid_at: "2026-12-18T09:00", amount: 30, units: 1 }],
    },
    "ORD-FLAT": {
      shop: "测试店", order_id: "ORD-FLAT", buyer_tag: "TAG-FLAT",
      items: [{ item_id: "2002", title: "普通商品", sku: "SKU-2", paid_at: "2026-12-17T11:00", amount: 5, units: 1 }],
    },
  };
  // 非 leader 与 leader 混排，且包含普通行；每组晚单/较大单号在前。
  const inputOrders = ["ORD-A2", "ORD-B2", "ORD-FLAT", "ORD-A1", "ORD-C2", "ORD-B1", "ORD-C1"];
  const confirmMessages = [];
  const ui = app({
    watched: [
      { item_id: "1001", title: "合并商品" },
      { item_id: "2002", title: "普通商品" },
    ],
    confirmHandler: (message) => { confirmMessages.push(String(message)); return true; },
    fetchOverride: async ({ endpoint, method, body }) => (
      endpoint === "/api/supplements/lookup" && method === "POST"
        ? lookupFixtureResponse(body, lookupPayloads)
        : null
    ),
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, inputOrders.join("\n"));

  assert.equal(preview(ui).querySelectorAll("tr.supplement-group-row").length, 3);
  assert.deepEqual(preview(ui).querySelectorAll("tr.supplement-group-row").map((row) => row.dataset.supplementRow), ["3-0", "5-0", "6-0"]);
  assert.deepEqual(preview(ui).querySelectorAll("tr.supplement-group-row").map((row) => row.dataset.supplementGroupOrders), [
    "ORD-A1,ORD-A2",
    "ORD-B1,ORD-B2",
    "ORD-C1,ORD-C2",
  ]);
  assert.equal(rowOf(ui, "2-0").dataset.supplementRowState, "ready");

  // 只选择 A、C 两组和普通行，B 组保持未选。
  toggle(preview(ui).querySelector("#supplementRowSelect-3-0"), true);
  toggle(preview(ui).querySelector("#supplementRowSelect-6-0"), true);
  toggle(preview(ui).querySelector("#supplementRowSelect-2-0"), true);
  assert.equal(preview(ui).querySelector("#supplementRowSelect-5-0").checked, false);
  assert.equal(preview(ui).querySelector("#supplementSelectedSummary").textContent, "已选 3 个买家下单 / 5 个原单 / 3 个商品明细 / 5 件");
  assert.equal(preview(ui).querySelector("#supplementSelectedAmount").textContent, "¥85.00");
  assert.equal(preview(ui).querySelector("#supplementSelectedChannels").textContent, "未指定 3 个商品明细");
  assert.equal(preview(ui).querySelector("#supplementBatchConfirmBtn").textContent, "确认登记所选 3 个买家下单");

  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  await settle(30);
  assert.equal(confirmMessages.length, 1);
  assert.match(confirmMessages[0], /确认登记所选 3 个买家下单（5 个原单 \/ 3 个商品明细）/);
  assert.match(confirmMessages[0], /合并订单 ORD-A1、ORD-A2/);
  assert.match(confirmMessages[0], /合并订单 ORD-C1、ORD-C2/);
  assert.doesNotMatch(confirmMessages[0], /ORD-B1|ORD-B2/);

  const addGroupRequests = ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST" && request.body?.action === "add_group"
  ));
  const addRequests = ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST" && request.body?.action === "add"
  ));
  assert.equal(addGroupRequests.length, 2);
  assert.equal(addRequests.length, 1);
  assert.equal(addRequests[0].body.order_id, "ORD-FLAT");
  const submittedOrderIds = addGroupRequests.flatMap((request) => request.body.orders.map((order) => order.order_id));
  assert.deepEqual([...submittedOrderIds].sort(), ["ORD-A1", "ORD-A2", "ORD-C1", "ORD-C2"]);
  assert.equal(submittedOrderIds.includes("ORD-B1") || submittedOrderIds.includes("ORD-B2"), false);
  assert.deepEqual(
    addGroupRequests.map((request) => request.body.orders.map((order) => order.order_id)).sort((a, b) => a[0].localeCompare(b[0])),
    [["ORD-A1", "ORD-A2"], ["ORD-C1", "ORD-C2"]],
  );
  assert.equal(rowOf(ui, "5-0").dataset.supplementRowState, "ready");
  assert.equal(rowOf(ui, "5-0").querySelector(".supplement-row-check").checked, false);
  assert.equal(preview(ui).querySelector("#supplementSelectedSummary").textContent, "已选 0 个买家下单 / 0 个原单 / 0 个商品明细 / 0 件");
});

test("pre-lookup skips registered originals including group members, isolates shops, and queries only new orders", async () => {
  const records = [
    {
      shop: "测试店", item_id: "1001", order_id: "ORD-REG", paid_at: "2026-12-17T09:00",
      amount: 10, units: 1, buyers: 1, uv: 1, channel: "none",
    },
    {
      shop: "测试店", item_id: "2002", order_id: "ORD-GRP2", paid_at: "2026-12-17T09:05",
      amount: 20, units: 1, buyers: 0, uv: 0, channel: "none", group_id: "GRP-1",
    },
    {
      shop: "其他店", item_id: "1001", order_id: "ORD-OTHER", paid_at: "2026-12-17T09:10",
      amount: 30, units: 1, buyers: 1, uv: 1, channel: "none",
    },
  ];
  const payloads = {
    "ORD-OTHER": {
      shop: "测试店", order_id: "ORD-OTHER",
      items: [{
        item_id: "1001", title: "跨店隔离商品", sku: "SKU-O",
        paid_at: "2026-12-17T10:00", amount: 30, units: 1,
      }],
      registered_items: [{
        shop: "其他店", item_id: "1001", order_id: "ORD-OTHER", paid_at: "2026-12-17T09:10",
        amount: 30, units: 1, buyers: 1, uv: 1, channel: "none",
      }],
    },
    "ORD-NEW": {
      shop: "测试店", order_id: "ORD-NEW",
      items: [{
        item_id: "3003", title: "新商品", sku: "SKU-N",
        paid_at: "2026-12-17T10:05", amount: 40, units: 2,
      }],
    },
  };
  const ui = app({
    watched: [
      { item_id: "1001", title: "商品一" },
      { item_id: "2002", title: "商品二" },
      { item_id: "3003", title: "商品三" },
    ],
    supplements: records.map((record) => ({ ...record })),
    fetchOverride: async ({ endpoint, method, body }) => (
      endpoint === "/api/supplements/lookup" && method === "POST"
        ? lookupFixtureResponse(body, payloads)
        : null
    ),
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-REG\nORD-GRP2\nORD-OTHER\nORD-NEW");

  const lookupRequests = ui.requests.filter((request) => (
    request.endpoint === "/api/supplements/lookup" && request.method === "POST"
  ));
  assert.equal(lookupRequests.length, 1);
  assert.deepEqual(lookupRequests[0].body, { shop: "测试店", order_ids: ["ORD-OTHER", "ORD-NEW"] });

  const skippedReg = rowByOrder(ui, "ORD-REG");
  const skippedGroup = rowByOrder(ui, "ORD-GRP2");
  assert.equal(skippedReg.dataset.supplementRowState, "skipped");
  assert.equal(skippedGroup.dataset.supplementRowState, "skipped");
  assert.equal(skippedGroup.dataset.supplementSkippedRegistered, "1");
  assert.equal(skippedReg.querySelector("input").disabled, true);
  assert.equal(skippedGroup.querySelector("input").disabled, true);
  assert.ok(skippedReg.querySelector('[data-supplement-recheck="ORD-REG"]'));
  assert.ok(skippedGroup.querySelector('[data-supplement-skipped-item="2002"]'));
  assert.match(ui.previewHtml(), /已跳过千牛查询（不访问千牛）/);
  assert.match(ui.previewHtml(), /核对其他商品/);

  const crossShopRow = rowByOrder(ui, "ORD-OTHER");
  assert.equal(crossShopRow.dataset.supplementRowState, "ready");
  assert.equal(rowByOrder(ui, "ORD-NEW").dataset.supplementRowState, "ready");
  assert.equal(preview(ui).querySelector("#supplementCountSkipped").textContent, "已跳过 2");
  assert.equal(preview(ui).querySelector("#supplementCountReady").textContent, "可登记 2");
  assert.equal(ui.state.supplementsItems.every((record) => record.shop === "测试店"), true);
  assert.equal(ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST"
  )).length, 0);
});

test("skipped rows stay compact with product info, aggregate total amount/units, and one top explanation", async () => {
  const records = [
    {
      shop: "测试店", item_id: "1001", order_id: "ORD-COMPACT", paid_at: "2026-12-17T09:00",
      amount: 10, units: 1, buyers: 1, uv: 1, channel: "ztc",
    },
    {
      shop: "测试店", item_id: "2002", order_id: "ORD-COMPACT", paid_at: "2026-12-17T09:05",
      amount: 20.5, units: 2, buyers: 0, uv: 0, channel: "search",
    },
  ];
  let lookupPosts = 0;
  const ui = app({
    watched: [
      { item_id: "1001", title: "商品一" },
      { item_id: "2002", title: "商品二" },
    ],
    supplements: records.map((record) => ({ ...record })),
    fetchOverride: async ({ endpoint, method }) => {
      if (endpoint === "/api/supplements/lookup" && method === "POST") lookupPosts += 1;
      return null;
    },
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-COMPACT");

  const row = rowByOrder(ui, "ORD-COMPACT");
  assert.equal(row.dataset.supplementRowState, "skipped");
  assert.equal(row.querySelector(".supplement-skipped-label").textContent, "已登记 · 已跳过查询");
  assert.equal(row.querySelector(".supplement-skipped-hint"), null);
  assert.equal(row.querySelector(".supplement-skipped-summary"), null);
  assert.equal(row.querySelector(".supplement-skipped-total-label").textContent, "合计金额");
  assert.equal(row.querySelector(".supplement-skipped-total .supplement-amount").textContent, "¥30.50");
  assert.equal(row.querySelector(".supplement-skipped-total .supplement-units").textContent, "3 件");
  assert.equal(row.querySelector(".supplement-recheck-btn").textContent, "核对其他商品");
  assert.ok(row.querySelector('[data-supplement-skipped-item="1001"]'));
  assert.ok(row.querySelector('[data-supplement-skipped-item="2002"]'));
  assert.equal(row.querySelector('[data-supplement-skipped-item="1001"] .supplement-skipped-item-name').textContent, "商品一");
  assert.equal(row.querySelector('[data-supplement-skipped-item="1001"] .supplement-skipped-item-channel').textContent, "直通车");
  assert.doesNotMatch(row.querySelector('[data-supplement-skipped-item="1001"] .supplement-skipped-item-name').textContent, /×/);
  assert.equal(lookupPosts, 0, "all-registered input must not hit Qianniu");

  const html = ui.previewHtml();
  assert.match(html, /data-supplement-skipped-item="1001"[\s\S]*?<strong[^>]*>商品一<\/strong>/);
  assert.match(html, /data-supplement-skipped-item="2002"[\s\S]*?<strong[^>]*>商品二<\/strong>/);
  assert.doesNotMatch(html, /×\s*\d+\s*件/);
  assert.equal((html.match(/该原单在本店已登记/g) || []).length, 0);
  assert.equal((html.match(/本单已有本地登记记录/g) || []).length, 0);
  assert.equal((html.match(/已跳过千牛查询（不访问千牛）/g) || []).length, 1);
  assert.equal((html.match(/默认不可登记；如需核对同一订单的其他商品/g) || []).length, 1);
});

test("recheck registered order sends explicit single lookup, preserves items, and submits only unregistered item", async () => {
  const record = {
    shop: "测试店", item_id: "1001", order_id: "ORD-R", paid_at: "2026-12-17T09:00",
    amount: 10, units: 1, buyers: 1, uv: 1, channel: "none",
  };
  const payloads = {
    "ORD-R": {
      shop: "测试店", order_id: "ORD-R",
      items: [
        { item_id: "1001", title: "已登记商品", sku: "SKU-1", paid_at: "2026-12-17T09:00", amount: 10, units: 1 },
        { item_id: "2002", title: "本单其他商品", sku: "SKU-2", paid_at: "2026-12-17T09:01", amount: 20, units: 1 },
      ],
      registered_items: [record],
    },
  };
  const confirmMessages = [];
  const ui = app({
    watched: [
      { item_id: "1001", title: "已登记商品" },
      { item_id: "2002", title: "本单其他商品" },
    ],
    supplements: [{ ...record }],
    confirmHandler: (message) => { confirmMessages.push(String(message)); return true; },
    fetchOverride: async ({ endpoint, method, body }) => (
      endpoint === "/api/supplements/lookup" && method === "POST"
        ? lookupFixtureResponse(body, payloads)
        : null
    ),
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-R");
  assert.equal(ui.requests.filter((request) => request.endpoint === "/api/supplements/lookup").length, 0);
  const skipped = rowByOrder(ui, "ORD-R");
  assert.equal(skipped.dataset.supplementRowState, "skipped");

  await click(skipped.querySelector('[data-supplement-recheck="ORD-R"]'));
  await settle();
  const lookupRequests = ui.requests.filter((request) => (
    request.endpoint === "/api/supplements/lookup" && request.method === "POST"
  ));
  assert.equal(lookupRequests.length, 1);
  assert.deepEqual(lookupRequests[0].body, { shop: "测试店", order_id: "ORD-R", recheck_registered: true });
  assert.equal(rowOf(ui, "0-0").dataset.supplementRowState, "registered");
  assert.equal(rowOf(ui, "0-1").dataset.supplementRowState, "ready");
  assert.equal(preview(ui).querySelector("#supplementRowSelect-0-0").disabled, true);

  toggle(preview(ui).querySelector("#supplementSelectAll"), true);
  assert.equal(preview(ui).querySelector("#supplementRowSelect-0-0").checked, false);
  assert.equal(preview(ui).querySelector("#supplementRowSelect-0-1").checked, true);
  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  await settle(20);
  assert.equal(confirmMessages.length, 1);
  const addRequests = ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST" && request.body?.action === "add"
  ));
  assert.equal(addRequests.length, 1);
  assert.equal(addRequests[0].body.item_id, "2002");
  assert.equal(addRequests[0].body.order_id, "ORD-R");
});

test("lookup post-marks newly registered items and converts skipped_registered responses to skipped rows", async () => {
  const record = {
    shop: "测试店", item_id: "1001", order_id: "ORD-RACE", paid_at: "2026-12-17T09:00",
    amount: 10, units: 1, buyers: 1, uv: 1, channel: "none",
  };
  const serverRecords = [];
  const payloads = {
    "ORD-RACE": {
      shop: "测试店", order_id: "ORD-RACE",
      items: [
        { item_id: "1001", title: "已登记商品", sku: "SKU-1", paid_at: "2026-12-17T09:00", amount: 10, units: 1 },
        { item_id: "2002", title: "新商品", sku: "SKU-2", paid_at: "2026-12-17T09:01", amount: 20, units: 1 },
      ],
      registered_items: [record],
    },
  };
  const ui = app({
    watched: [
      { item_id: "1001", title: "已登记商品" },
      { item_id: "2002", title: "新商品" },
    ],
    supplements: serverRecords,
    fetchOverride: async ({ endpoint, method, body }) => {
      if (endpoint === "/api/supplements/lookup" && method === "POST") {
        serverRecords.push({ ...record });
        return lookupFixtureResponse(body, payloads);
      }
      return null;
    },
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-RACE");
  assert.equal(rowOf(ui, "0-0").dataset.supplementRowState, "registered");
  assert.equal(rowOf(ui, "0-1").dataset.supplementRowState, "ready");
  toggle(preview(ui).querySelector("#supplementSelectAll"), true);
  assert.equal(preview(ui).querySelector("#supplementRowSelect-0-0").checked, false);
  assert.equal(preview(ui).querySelector("#supplementRowSelect-0-1").checked, true);
  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  await settle(20);
  const addRequests = ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST" && request.body?.action === "add"
  ));
  assert.equal(addRequests.length, 1);
  assert.equal(addRequests[0].body.item_id, "2002");

  const raceRecord = {
    shop: "测试店", item_id: "3003", order_id: "ORD-SKIPRACE", paid_at: "2026-12-17T09:30",
    amount: 30, units: 1, buyers: 1, uv: 1, channel: "none",
  };
  const ui2 = app({
    watched: [{ item_id: "3003", title: "竞争登记商品" }],
    supplements: [],
    fetchOverride: async ({ endpoint, method, body }) => {
      if (endpoint === "/api/supplements/lookup" && method === "POST") {
        return jsonResponse({
          shop: "测试店",
          order_id: body.order_id,
          items: [],
          skipped_registered: true,
          registered_items: [raceRecord],
        });
      }
      return null;
    },
  });
  ui2.state.shop = "测试店";
  await ui2.renderWatchedSupplements();
  await submitLookup(ui2, "ORD-SKIPRACE");
  const skipped = rowByOrder(ui2, "ORD-SKIPRACE");
  assert.equal(skipped.dataset.supplementRowState, "skipped");
  assert.equal(skipped.dataset.supplementSkippedRegistered, "1");
  assert.ok(skipped.querySelector('[data-supplement-recheck="ORD-SKIPRACE"]'));
  assert.equal(ui2.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST"
  )).length, 0);
});

test("registration while lookup is in flight marks the duplicate and preserves other selections and drafts", async () => {
  const serverRecords = [];
  let releaseLookup;
  const lookupGate = new Promise((resolve) => { releaseLookup = resolve; });
  let lookupStarted = false;
  const raceRecord = {
    shop: "测试店", item_id: "1001", order_id: "ORD-RACE-A", paid_at: "2026-12-17T09:00",
    amount: 10, units: 1, buyers: 1, uv: 1, channel: "none",
  };
  const ui = app({
    watched: [
      { item_id: "1001", title: "查询期间被登记商品" },
      { item_id: "2002", title: "同单新商品" },
      { item_id: "3003", title: "另一新商品" },
    ],
    supplements: serverRecords,
    confirmHandler: () => true,
    fetchOverride: async ({ endpoint, method }) => {
      if (endpoint === "/api/supplements/lookup" && method === "POST") {
        lookupStarted = true;
        await lookupGate;
        return jsonResponse({
          shop: "测试店",
          results: [
            {
              shop: "测试店", order_id: "ORD-RACE-A",
              items: [
                { item_id: "1001", title: "查询期间被登记商品", sku: "SKU-RA1", paid_at: "2026-12-17T09:00", amount: 10, units: 1 },
                { item_id: "2002", title: "同单新商品", sku: "SKU-RA2", paid_at: "2026-12-17T09:01", amount: 20, units: 2 },
              ],
              registered_items: [raceRecord],
            },
            {
              shop: "测试店", order_id: "ORD-RACE-B",
              items: [
                { item_id: "3003", title: "另一新商品", sku: "SKU-RB", paid_at: "2026-12-17T09:10", amount: 30, units: 1 },
              ],
            },
          ],
          halted: false,
        });
      }
      return null;
    },
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  const lookupPromise = submitLookup(ui, "ORD-RACE-A\nORD-RACE-B");
  await settle(2);
  assert.equal(lookupStarted, true);
  serverRecords.push({ ...raceRecord });
  releaseLookup();
  await lookupPromise;
  await settle(10);

  assert.equal(rowOf(ui, "0-0").dataset.supplementRowState, "registered");
  assert.equal(rowOf(ui, "0-1").dataset.supplementRowState, "ready");
  assert.equal(rowOf(ui, "1-0").dataset.supplementRowState, "ready");
  toggle(preview(ui).querySelector("#supplementSelectAll"), true);
  assert.equal(preview(ui).querySelector("#supplementRowSelect-0-0").checked, false);
  assert.equal(preview(ui).querySelector("#supplementRowSelect-0-1").checked, true);
  assert.equal(preview(ui).querySelector("#supplementRowSelect-1-0").checked, true);

  click(preview(ui).querySelector('[data-supplement-row-edit-toggle="0-1"]'));
  click(preview(ui).querySelector('[data-supplement-row-edit-toggle="1-0"]'));
  const setDetail = (key, field, value) => {
    const input = preview(ui).querySelector(`#supplementDetail-${key}-${field}`);
    assert.ok(input, `detail input ${key} ${field}`);
    input.value = value;
    input.handlers.input();
  };
  setDetail("0-1", "paid_at", "2026-12-17T12:10");
  setDetail("0-1", "amount", "55.5");
  setDetail("0-1", "units", "4");
  setDetail("0-1", "buyers", "0");
  setDetail("0-1", "uv", "0");
  click(channelButtonOf(ui, "0-1", "search"));
  setDetail("1-0", "amount", "66.6");
  setDetail("1-0", "units", "2");
  click(channelButtonOf(ui, "1-0", "ztc"));
  assert.equal(activeChannelOf(ui, "0-1"), "search");
  assert.equal(activeChannelOf(ui, "1-0"), "ztc");
  assert.equal(preview(ui).querySelector("#supplementDetail-0-1-amount").value, "55.5");
  assert.equal(preview(ui).querySelector("#supplementDetail-1-0-amount").value, "66.6");
  assert.match(ui.previewHtml(), /<div class="supplement-amount">¥55\.50<\/div>/);
  assert.match(ui.previewHtml(), /<div class="supplement-units">2 件<\/div>/);

  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  await settle(30);
  const adds = ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST" && request.body?.action === "add"
  ));
  assert.equal(adds.length, 2);
  assert.equal(adds.some((request) => request.body.item_id === "1001"), false);
  const addA = adds.find((request) => request.body.order_id === "ORD-RACE-A");
  assert.ok(addA);
  assert.equal(addA.body.item_id, "2002");
  assert.equal(addA.body.amount, 55.5);
  assert.equal(addA.body.units, 4);
  assert.equal(addA.body.paid_at, "2026-12-17T12:10");
  assert.equal(addA.body.buyers, 0);
  assert.equal(addA.body.uv, 0);
  assert.equal(addA.body.channel, "search");
  const addB = adds.find((request) => request.body.order_id === "ORD-RACE-B");
  assert.ok(addB);
  assert.equal(addB.body.item_id, "3003");
  assert.equal(addB.body.amount, 66.6);
  assert.equal(addB.body.units, 2);
  assert.equal(addB.body.channel, "ztc");
  assert.equal(rowOf(ui, "0-0").dataset.supplementRowState, "registered");
});

test("confirm pre-submit re-read unchecks newly registered duplicates, preserves other drafts, and blocks all-duplicate writes", async () => {
  const record = {
    shop: "测试店", item_id: "1001", order_id: "ORD-PRE", paid_at: "2026-12-17T09:00",
    amount: 10, units: 1, buyers: 1, uv: 1, channel: "none",
  };
  const serverRecords = [];
  const payloads = {
    "ORD-PRE": {
      shop: "测试店", order_id: "ORD-PRE",
      items: [
        { item_id: "1001", title: "即将登记商品", sku: "SKU-1", paid_at: "2026-12-17T09:00", amount: 10, units: 1 },
        { item_id: "2002", title: "仍可登记商品", sku: "SKU-2", paid_at: "2026-12-17T09:01", amount: 20, units: 1 },
      ],
    },
  };
  const confirmMessages = [];
  const ui = app({
    watched: [
      { item_id: "1001", title: "即将登记商品" },
      { item_id: "2002", title: "仍可登记商品" },
    ],
    supplements: serverRecords,
    confirmHandler: (message) => { confirmMessages.push(String(message)); return true; },
    fetchOverride: async ({ endpoint, method, body }) => (
      endpoint === "/api/supplements/lookup" && method === "POST"
        ? lookupFixtureResponse(body, payloads)
        : null
    ),
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-PRE");
  toggle(preview(ui).querySelector("#supplementSelectAll"), true);
  click(channelButtonOf(ui, "0-1", "search"));

  // 模拟提交前另一处已登记了 1001；提交前重新读取最新记录后只取消 1001 的勾选。
  serverRecords.push({ ...record });
  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  await settle(30);
  assert.equal(confirmMessages.length, 1);
  assert.doesNotMatch(confirmMessages[0], /商品 1001/);
  assert.match(confirmMessages[0], /商品 2002/);
  const addRequests = ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST" && request.body?.action === "add"
  ));
  assert.equal(addRequests.length, 1);
  assert.equal(addRequests[0].body.item_id, "2002");
  assert.equal(addRequests[0].body.channel, "search");
  assert.match(ui.previewHtml(), /检测到 1 项已登记，已自动取消勾选，不会重复提交/);
  assert.equal(rowOf(ui, "0-0").dataset.supplementRowState, "registered");

  const allRecord = {
    shop: "测试店", item_id: "1001", order_id: "ORD-ALL", paid_at: "2026-12-17T09:00",
    amount: 10, units: 1, buyers: 1, uv: 1, channel: "none",
  };
  const allServerRecords = [];
  const allConfirmMessages = [];
  const uiAll = app({
    watched: [{ item_id: "1001", title: "全部已登记商品" }],
    supplements: allServerRecords,
    confirmHandler: (message) => { allConfirmMessages.push(String(message)); return true; },
    fetchOverride: async ({ endpoint, method, body }) => (
      endpoint === "/api/supplements/lookup" && method === "POST"
        ? lookupFixtureResponse(body, {
          "ORD-ALL": {
            shop: "测试店", order_id: "ORD-ALL",
            items: [{ item_id: "1001", title: "全部已登记商品", sku: "SKU-A", paid_at: "2026-12-17T09:00", amount: 10, units: 1 }],
          },
        })
        : null
    ),
  });
  uiAll.state.shop = "测试店";
  await uiAll.renderWatchedSupplements();
  await submitLookup(uiAll, "ORD-ALL");
  toggle(preview(uiAll).querySelector("#supplementSelectAll"), true);
  allServerRecords.push({ ...allRecord });
  await uiAll.confirmSupplementLookup();
  await settle(20);
  assert.equal(allConfirmMessages.length, 0);
  assert.equal(uiAll.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST"
  )).length, 0);
  assert.match(preview(uiAll).querySelector("#supplementBatchConfirmError").textContent, /已登记.*请勿重复登记/);
  assert.equal(preview(uiAll).querySelector("#supplementBatchConfirmNotice").textContent, "");
  assert.equal((preview(uiAll).querySelector("#supplementBatchConfirmError").textContent.match(/请勿重复登记/g) || []).length, 1);
  await uiAll.confirmSupplementLookup();
  await settle(20);
  assert.equal(uiAll.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST"
  )).length, 0);
});

test("manual and confirm duplicate 409 responses show friendly messages, mark registered, and block resubmission", async () => {
  const serverRecords = [];
  let manualPosts = 0;
  const manualUi = app({
    watched: [{ item_id: "1001", title: "手工商品" }],
    supplements: serverRecords,
    fetchOverride: async ({ endpoint, method, body }) => {
      if (endpoint === "/api/supplements" && method === "POST" && body?.action === "add") {
        manualPosts += 1;
        serverRecords.push({
          shop: "测试店", item_id: "1001", order_id: "ORD-MANUAL-1",
          paid_at: "2026-12-17T12:00", amount: 10, units: 1, buyers: 1, uv: 1, channel: "none",
        });
        return jsonResponse({ error: "该商品订单已登记，请勿重复登记", code: "supplement_duplicate" }, 409);
      }
      return null;
    },
  });
  manualUi.state.shop = "测试店";
  await manualUi.renderWatchedSupplements();
  await addManualRecord(manualUi, { supplementOrderId: "ORD-MANUAL-1" });
  assert.equal(manualPosts, 1);
  assert.match(manualUi.node("supplementFormError").textContent, /该商品订单已登记，请勿重复登记/);
  assert.equal(manualUi.toasts.length, 0, "manual 409 inline error must not be duplicated as a toast");
  assert.match(manualUi.html(), /ORD-MANUAL-1/);
  await addManualRecord(manualUi, { supplementOrderId: "ORD-MANUAL-1" });
  assert.equal(manualPosts, 1, "second manual submit must be blocked by the pre-check");
  assert.match(manualUi.node("supplementFormError").textContent, /该商品订单已登记，请勿重复登记/);
  assert.equal(manualUi.toasts.length, 0, "manual pre-check duplicate must not add a toast");

  const confirmRecord = {
    shop: "测试店", item_id: "1001", order_id: "ORD-DUP409", paid_at: "2026-12-17T09:00",
    amount: 10, units: 1, buyers: 1, uv: 1, channel: "none",
  };
  const confirmServerRecords = [];
  let confirmConflict = false;
  let confirmPosts = 0;
  const confirmMessages = [];
  const confirmUi = app({
    watched: [{ item_id: "1001", title: "并发登记商品" }],
    supplements: confirmServerRecords,
    confirmHandler: (message) => { confirmMessages.push(String(message)); return true; },
    fetchOverride: async ({ endpoint, method, body }) => {
      if (endpoint === "/api/supplements" && method === "POST" && body?.action === "add") {
        confirmPosts += 1;
        confirmConflict = true;
        return jsonResponse({ error: "该商品订单已登记，请勿重复登记", code: "supplement_duplicate" }, 409);
      }
      if (endpoint === "/api/supplements" && method === "GET") {
        return jsonResponse({ items: confirmConflict ? [{ ...confirmRecord }] : [] });
      }
      if (endpoint === "/api/supplements/lookup" && method === "POST") {
        return lookupFixtureResponse(body, {
          "ORD-DUP409": {
            shop: "测试店", order_id: "ORD-DUP409",
            items: [{ item_id: "1001", title: "并发登记商品", sku: "SKU-D", paid_at: "2026-12-17T09:00", amount: 10, units: 1 }],
          },
        });
      }
      return null;
    },
  });
  confirmUi.state.shop = "测试店";
  await confirmUi.renderWatchedSupplements();
  await submitLookup(confirmUi, "ORD-DUP409");
  toggle(preview(confirmUi).querySelector("#supplementSelectAll"), true);
  await click(preview(confirmUi).querySelector("#supplementBatchConfirmBtn"));
  await settle(30);
  assert.equal(confirmMessages.length, 1);
  assert.equal(confirmPosts, 1);
  assert.equal(confirmUi.toasts.length, 0, "confirm 409 must not add a duplicate toast over the inline notice");
  const confirmPreview = confirmUi.previewHtml();
  assert.equal((confirmPreview.match(/该商品订单已登记，请勿重复登记/g) || []).length, 1);
  assert.match(confirmPreview, /检测到已登记重复项（1 笔），已自动取消勾选并跳过重复提交：订单 ORD-DUP409 商品 1001/);
  assert.equal(preview(confirmUi).querySelector("#supplementBatchConfirmNotice").textContent, "");
  assert.equal(rowOf(confirmUi, "0-0").dataset.supplementRowState, "registered");
  await confirmUi.confirmSupplementLookup();
  await settle(20);
  assert.equal(confirmPosts, 1, "second confirm must not resubmit the duplicate");
});

test("light mode footer duplicate notice has high contrast and 409 keeps one inline prompt without a toast overlay at 390px", async () => {
  const footerNotice = styles.match(/\.supplement-batch-footer #supplementBatchConfirmNotice\s*\{([^}]*)\}/);
  assert.ok(footerNotice, "footer duplicate notice rule must exist");
  assert.match(footerNotice[1], /color:\s*#fef3c7/i);
  assert.match(footerNotice[1], /background:\s*rgba\(251,\s*191,\s*36,\s*0\.18\)/);
  assert.match(footerNotice[1], /border-color:\s*rgba\(253,\s*224,\s*71,\s*0\.58\)/);
  assert.match(footerNotice[1], /flex:\s*1 0 100%/);
  assert.doesNotMatch(footerNotice[1], /var\(--text\)/);

  const serverRecords = [];
  const recordA = {
    shop: "测试店", item_id: "1001", order_id: "ORD-409", paid_at: "2026-12-17T09:00",
    amount: 10, units: 1, buyers: 1, uv: 1, channel: "none",
  };
  const ui = app({
    watched: [
      { item_id: "1001", title: "重复商品" },
      { item_id: "2002", title: "成功商品" },
    ],
    supplements: serverRecords,
    confirmHandler: () => true,
    fetchOverride: async ({ endpoint, method, body }) => {
      if (endpoint === "/api/supplements" && method === "POST" && body?.action === "add") {
        if (body.order_id === "ORD-409") {
          if (!serverRecords.some((rec) => rec.order_id === "ORD-409")) serverRecords.push({ ...recordA });
          return jsonResponse({ error: "该商品订单已登记，请勿重复登记", code: "supplement_duplicate" }, 409);
        }
        serverRecords.push({
          ...body,
          buyers: 1,
          uv: 1,
        });
        return jsonResponse({ items: serverRecords });
      }
      if (endpoint === "/api/supplements" && method === "GET") {
        return jsonResponse({ items: serverRecords });
      }
      if (endpoint === "/api/supplements/lookup" && method === "POST") {
        return lookupFixtureResponse(body, {
          "ORD-409": {
            shop: "测试店", order_id: "ORD-409", buyer_tag: "TAG-409",
            items: [{ item_id: "1001", title: "重复商品", sku: "SKU-409", paid_at: "2026-12-17T09:00", amount: 10, units: 1 }],
          },
          "ORD-OK": {
            shop: "测试店", order_id: "ORD-OK", buyer_tag: "TAG-OK",
            items: [{ item_id: "2002", title: "成功商品", sku: "SKU-OK", paid_at: "2026-12-17T09:00", amount: 20, units: 1 }],
          },
        });
      }
      return null;
    },
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-409\nORD-OK");
  toggle(preview(ui).querySelector("#supplementSelectAll"), true);
  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  await settle(30);
  const html = ui.previewHtml();
  assert.equal((html.match(/该商品订单已登记，请勿重复登记/g) || []).length, 1);
  assert.match(html, /检测到已登记重复项（1 笔），已自动取消勾选并跳过重复提交：订单 ORD-409 商品 1001/);
  const confirmError = preview(ui).querySelector("#supplementBatchConfirmError").textContent;
  assert.match(confirmError, /已登记 1 个买家下单 \/ 1 个原单 \/ 1 个商品明细，1 笔失败/);
  assert.equal(preview(ui).querySelector("#supplementBatchConfirmNotice").textContent, "");
  assert.equal(ui.toasts.length, 0, "409 duplicate path must not show a toast that covers the footer at 390px");
  assert.equal(rowOf(ui, "0-0").dataset.supplementRowState, "registered");
  assert.equal(rowOf(ui, "1-0").dataset.supplementRowState, "registered");
});

test("concurrent 409 during confirm submit clears only the duplicate and preserves other selections and drafts", async () => {
  const serverRecords = [];
  let postsA = 0;
  let postsB = 0;
  const recordA = {
    shop: "测试店", item_id: "1001", order_id: "ORD-CONCUR-A", paid_at: "2026-12-17T09:00",
    amount: 10, units: 1, buyers: 1, uv: 1, channel: "none",
  };
  const payloads = {
    "ORD-CONCUR-A": {
      shop: "测试店", order_id: "ORD-CONCUR-A",
      items: [{ item_id: "1001", title: "并发重复商品", sku: "SKU-CA", paid_at: "2026-12-17T09:00", amount: 10, units: 1 }],
    },
    "ORD-CONCUR-B": {
      shop: "测试店", order_id: "ORD-CONCUR-B",
      items: [{ item_id: "2002", title: "其他待登记商品", sku: "SKU-CB", paid_at: "2026-12-17T09:10", amount: 20, units: 1 }],
    },
  };
  const ui = app({
    watched: [
      { item_id: "1001", title: "并发重复商品" },
      { item_id: "2002", title: "其他待登记商品" },
    ],
    supplements: serverRecords,
    confirmHandler: () => true,
    fetchOverride: async ({ endpoint, method, body }) => {
      if (endpoint === "/api/supplements/lookup" && method === "POST") {
        return lookupFixtureResponse(body, payloads);
      }
      if (endpoint === "/api/supplements" && method === "POST" && body?.action === "add") {
        if (body.order_id === "ORD-CONCUR-A") {
          postsA += 1;
          serverRecords.push({ ...recordA });
          return jsonResponse({ error: "该商品订单已登记，请勿重复登记", code: "supplement_duplicate" }, 409);
        }
        if (body.order_id === "ORD-CONCUR-B") {
          postsB += 1;
          return jsonResponse({ error: "服务器暂时不可用" }, 500);
        }
      }
      return null;
    },
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-CONCUR-A\nORD-CONCUR-B");
  toggle(preview(ui).querySelector("#supplementSelectAll"), true);
  click(preview(ui).querySelector('[data-supplement-row-edit-toggle="1-0"]'));
  const setDetail = (key, field, value) => {
    const input = preview(ui).querySelector(`#supplementDetail-${key}-${field}`);
    assert.ok(input, `detail input ${key} ${field}`);
    input.value = value;
    input.handlers.input();
  };
  setDetail("1-0", "paid_at", "2026-12-17T12:45");
  setDetail("1-0", "amount", "88.8");
  setDetail("1-0", "units", "3");
  setDetail("1-0", "buyers", "0");
  setDetail("1-0", "uv", "0");
  click(channelButtonOf(ui, "1-0", "search"));

  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  await settle(30);
  assert.equal(postsA, 1);
  assert.equal(postsB, 1);
  const bPost = ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST"
    && request.body?.action === "add" && request.body?.order_id === "ORD-CONCUR-B"
  ))[0];
  assert.ok(bPost);
  assert.equal(bPost.body.amount, 88.8);
  assert.equal(bPost.body.units, 3);
  assert.equal(bPost.body.paid_at, "2026-12-17T12:45");
  assert.equal(bPost.body.buyers, 0);
  assert.equal(bPost.body.uv, 0);
  assert.equal(bPost.body.channel, "search");

  assert.equal(rowOf(ui, "0-0").dataset.supplementRowState, "registered");
  assert.equal(rowOf(ui, "0-0").querySelector(".supplement-row-check").checked, false);
  const rowB = rowOf(ui, "1-0");
  assert.equal(rowB.dataset.supplementRowState, "ready");
  assert.equal(rowB.querySelector(".supplement-row-check").checked, true);
  assert.match(ui.previewHtml(), /<div class="supplement-amount">¥88\.80<\/div>/);
  assert.match(ui.previewHtml(), /<div class="supplement-units">3 件<\/div>/);
  assert.equal(activeChannelOf(ui, "1-0"), "search");
  assert.equal(preview(ui).querySelector("#supplementDetail-1-0-amount").value, "88.8");
  assert.equal(preview(ui).querySelector("#supplementDetail-1-0-units").value, "3");
  assert.equal(preview(ui).querySelector("#supplementDetail-1-0-paid_at").value, "2026-12-17T12:45");
  assert.equal(preview(ui).querySelector("#supplementDetail-1-0-buyers").value, "0");
  assert.equal(preview(ui).querySelector("#supplementDetail-1-0-uv").value, "0");
  assert.match(ui.previewHtml(), /检测到已登记重复项/);
  assert.match(ui.previewHtml(), /该商品订单已登记，请勿重复登记/);

  await ui.confirmSupplementLookup();
  await settle(20);
  assert.equal(postsA, 1, "the 409 duplicate must never be resubmitted");
  assert.equal(postsB, 2, "the other selected row remains selected and can be retried");
});

test("partial merged group 409 keeps unregistered member selected and explains that only the duplicate was skipped", async () => {
  const serverRecords = [];
  let addGroupPosts = 0;
  const record = {
    shop: "测试店", item_id: "1001", order_id: "ORD-PG-1", paid_at: "2026-12-17T09:00",
    amount: 10, units: 1, buyers: 1, uv: 1, channel: "none", group_id: "PG-EXISTING",
  };
  const ui = app({
    watched: [{ item_id: "1001", title: "部分合并商品" }],
    supplements: serverRecords,
    confirmHandler: () => true,
    fetchOverride: async ({ endpoint, method, body }) => {
      if (endpoint === "/api/supplements" && method === "POST" && body?.action === "add_group") {
        addGroupPosts += 1;
        if (!serverRecords.some((rec) => rec.order_id === "ORD-PG-1")) serverRecords.push({ ...record });
        return jsonResponse({ error: "该商品订单已登记，请勿重复登记", code: "supplement_duplicate" }, 409);
      }
      if (endpoint === "/api/supplements" && method === "GET") {
        return jsonResponse({ items: serverRecords });
      }
      if (endpoint === "/api/supplements/lookup" && method === "POST") {
        return lookupFixtureResponse(body, {
          "ORD-PG-1": {
            shop: "测试店", order_id: "ORD-PG-1", buyer_tag: "PG-TAG",
            items: [{ item_id: "1001", title: "部分合并商品", sku: "SKU-PG", paid_at: "2026-12-17T09:00", amount: 10, units: 1 }],
          },
          "ORD-PG-2": {
            shop: "测试店", order_id: "ORD-PG-2", buyer_tag: "PG-TAG",
            items: [{ item_id: "1001", title: "部分合并商品", sku: "SKU-PG", paid_at: "2026-12-17T10:00", amount: 20, units: 2 }],
          },
        });
      }
      return null;
    },
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-PG-1\nORD-PG-2");
  assert.equal(preview(ui).querySelectorAll("tr.supplement-group-row").length, 1);
  toggle(preview(ui).querySelector("#supplementRowSelect-0-0"), true);
  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  await settle(30);
  assert.equal(addGroupPosts, 1);
  const error = preview(ui).querySelector("#supplementBatchConfirmError").textContent;
  assert.match(error, /已跳过重复项，未登记项保留勾选，请核对后再提交/);
  assert.doesNotMatch(error, /已自动取消勾选/);
  assert.equal(preview(ui).querySelector("#supplementBatchConfirmNotice").textContent, "");
  assert.equal(ui.toasts.length, 0);
  assert.equal(rowOf(ui, "0-0").dataset.supplementRowState, "mixed");
  assert.equal(preview(ui).querySelector("#supplementRowSelect-0-0").checked, true);
  assert.equal(preview(ui).querySelector("#supplementSelectedSummary").textContent, "已选 1 个买家下单 / 1 个原单 / 1 个商品明细 / 2 件");
});

test("retry pre-read skips orders that became registered instead of querying Qianniu again", async () => {
  const serverRecords = [];
  let lookupPosts = 0;
  const ui = app({
    watched: [{ item_id: "1001", title: "重试商品" }],
    supplements: serverRecords,
    fetchOverride: async ({ endpoint, method }) => {
      if (endpoint === "/api/supplements/lookup" && method === "POST") {
        lookupPosts += 1;
        throw new Error("查询失败");
      }
      return null;
    },
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-RETRY");
  assert.equal(rowByOrder(ui, "ORD-RETRY").dataset.supplementRowState, "error");
  serverRecords.push({
    shop: "测试店", item_id: "1001", order_id: "ORD-RETRY", paid_at: "2026-12-17T12:00",
    amount: 10, units: 1, buyers: 1, uv: 1, channel: "none",
  });
  const retryBtn = rowByOrder(ui, "ORD-RETRY").querySelector('[data-supplement-retry="ORD-RETRY"]');
  assert.ok(retryBtn);
  await click(retryBtn);
  await settle();
  assert.equal(lookupPosts, 1, "retry must not query Qianniu once the order is registered");
  const row = rowByOrder(ui, "ORD-RETRY");
  assert.equal(row.dataset.supplementRowState, "skipped");
  assert.ok(row.querySelector('[data-supplement-recheck="ORD-RETRY"]'));
});

test("snapshot preview post-marks registered_items, disables duplicates, and confirm submits only the new item", async () => {
  const snapshot = {
    schema: "miao.qianniu_order_page.v1",
    captured_at: "2026-12-17T10:00:00.000Z",
    order_id: "ORD-SNAP-DUP",
    shop: "测试店",
    order: { id: "ORD-SNAP-DUP" },
    detail: { mainOrder: {} },
    snapshots: {},
  };
  const record = {
    shop: "测试店", item_id: "1001", order_id: "ORD-SNAP-DUP", paid_at: "2026-12-17T09:30",
    amount: 66.5, units: 2, buyers: 1, uv: 1, channel: "none",
  };
  const serverRecords = [];
  const items = [
    { item_id: "1001", title: "已登记快照商品", sku: "SKU-D", paid_at: "2026-12-17T09:30", amount: 66.5, units: 2 },
    { item_id: "2002", title: "快照新商品", sku: "SKU-N", paid_at: "2026-12-17T09:31", amount: 10, units: 1 },
  ];
  const ui = app({
    watched: [
      { item_id: "1001", title: "已登记快照商品" },
      { item_id: "2002", title: "快照新商品" },
    ],
    supplements: serverRecords,
    fetchOverride: async ({ endpoint, method, body }) => {
      if (endpoint === "/api/supplements/preview" && method === "POST") {
        serverRecords.push({ ...record });
        return jsonResponse({
          shop: body.shop, order_id: body.order_id, items, registered_items: [record],
        });
      }
      return null;
    },
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  const orderInput = ui.node("supplementImportOrderId");
  orderInput.value = "ORD-SNAP-DUP";
  orderInput.handlers.input?.();
  const fileInput = ui.node("supplementImportFile");
  fileInput.files = [{
    name: "qianniu-order-ORD-SNAP-DUP.json",
    size: 512,
    text: async () => JSON.stringify(snapshot),
  }];
  fileInput.handlers.change?.();
  await ui.node("supplementImportForm").handlers.submit({ preventDefault() {} });

  assert.equal(rowOf(ui, "0-0").dataset.supplementRowState, "registered");
  assert.equal(rowOf(ui, "0-1").dataset.supplementRowState, "ready");
  assert.equal(preview(ui).querySelector("#supplementRowSelect-0-0").disabled, true);
  toggle(preview(ui).querySelector("#supplementRowSelect-0-1"), true);
  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  await settle(20);
  const addRequests = ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST" && request.body?.action === "add"
  ));
  assert.equal(addRequests.length, 1);
  assert.equal(addRequests[0].body.item_id, "2002");
  assert.equal(addRequests[0].body.order_id, "ORD-SNAP-DUP");
});

test("confirm pre-read converts a mixed group to append_group and blocks all-registered groups from becoming new groups", async () => {
  const payloads = {
    "ORD-M1": {
      shop: "测试店", order_id: "ORD-M1", buyer_tag: "MIX-TAG",
      items: [{ item_id: "1001", title: "合并商品", sku: "SKU-M", paid_at: "2026-12-17T09:00", amount: 10, units: 1 }],
    },
    "ORD-M2": {
      shop: "测试店", order_id: "ORD-M2", buyer_tag: "MIX-TAG",
      items: [{ item_id: "1001", title: "合并商品", sku: "SKU-M", paid_at: "2026-12-17T10:00", amount: 20, units: 1 }],
    },
  };
  const serverRecords = [];
  const confirmMessages = [];
  const ui = app({
    watched: [{ item_id: "1001", title: "合并商品" }],
    supplements: serverRecords,
    confirmHandler: (message) => { confirmMessages.push(String(message)); return true; },
    fetchOverride: async ({ endpoint, method, body }) => (
      endpoint === "/api/supplements/lookup" && method === "POST"
        ? lookupFixtureResponse(body, payloads)
        : null
    ),
  });
  ui.state.shop = "测试店";
  await ui.renderWatchedSupplements();
  await submitLookup(ui, "ORD-M1\nORD-M2");
  assert.equal(preview(ui).querySelectorAll("tr.supplement-group-row").length, 1);
  toggle(preview(ui).querySelector("#supplementRowSelect-0-0"), true);

  serverRecords.push({
    shop: "测试店", item_id: "1001", order_id: "ORD-M2", paid_at: "2026-12-17T10:00",
    amount: 20, units: 1, buyers: 1, uv: 1, channel: "none", group_id: "GRP-EXIST",
  });
  await click(preview(ui).querySelector("#supplementBatchConfirmBtn"));
  await settle(30);
  assert.equal(confirmMessages.length, 1);
  assert.match(confirmMessages[0], /仅登记未登记原单 1 个/);
  const postRequests = ui.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST"
  ));
  assert.equal(postRequests.length, 1);
  assert.equal(postRequests[0].body.action, "append_group");
  assert.equal(postRequests[0].body.anchor_order_id, "ORD-M2");
  assert.deepEqual(postRequests[0].body.orders.map((order) => order.order_id), ["ORD-M1"]);

  const allServerRecords = [];
  const allConfirmMessages = [];
  const uiAll = app({
    watched: [{ item_id: "1001", title: "合并商品" }],
    supplements: allServerRecords,
    confirmHandler: (message) => { allConfirmMessages.push(String(message)); return true; },
    fetchOverride: async ({ endpoint, method, body }) => (
      endpoint === "/api/supplements/lookup" && method === "POST"
        ? lookupFixtureResponse(body, {
          "ORD-N1": {
            shop: "测试店", order_id: "ORD-N1", buyer_tag: "ALL-TAG",
            items: [{ item_id: "1001", title: "合并商品", sku: "SKU-M", paid_at: "2026-12-17T09:00", amount: 10, units: 1 }],
          },
          "ORD-N2": {
            shop: "测试店", order_id: "ORD-N2", buyer_tag: "ALL-TAG",
            items: [{ item_id: "1001", title: "合并商品", sku: "SKU-M", paid_at: "2026-12-17T10:00", amount: 20, units: 1 }],
          },
        })
        : null
    ),
  });
  uiAll.state.shop = "测试店";
  await uiAll.renderWatchedSupplements();
  await submitLookup(uiAll, "ORD-N1\nORD-N2");
  toggle(preview(uiAll).querySelector("#supplementRowSelect-0-0"), true);
  allServerRecords.push(
    {
      shop: "测试店", item_id: "1001", order_id: "ORD-N1", paid_at: "2026-12-17T09:00",
      amount: 10, units: 1, buyers: 1, uv: 1, channel: "none", group_id: "GRP-ALL",
    },
    {
      shop: "测试店", item_id: "1001", order_id: "ORD-N2", paid_at: "2026-12-17T10:00",
      amount: 20, units: 1, buyers: 0, uv: 0, channel: "none", group_id: "GRP-ALL",
    },
  );
  await click(preview(uiAll).querySelector("#supplementBatchConfirmBtn"));
  await settle(30);
  assert.equal(allConfirmMessages.length, 0);
  assert.equal(uiAll.requests.filter((request) => (
    request.endpoint === "/api/supplements" && request.method === "POST"
  )).length, 0);
  assert.match(preview(uiAll).querySelector("#supplementBatchConfirmError").textContent, /已登记.*请勿重复登记|已自动取消勾选/);
});
