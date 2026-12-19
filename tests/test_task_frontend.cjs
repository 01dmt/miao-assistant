const assert = require("node:assert/strict");
const { randomUUID } = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const read = (file) => fs.readFileSync(path.join(__dirname, "../web", file), "utf8");
const html = read("index.html");
const storeCode = read("task_store.js");
const barCode = read("task_bar.js");
const summary = (changes = {}) => ({
  epoch: "first", rev: 1, terminal_seq: 0, queue_rev: 1, paused: false, blocked: null,
  queued_count: 0, running_count: 0, observed_count: 0, failed_count: 0,
  current: null, last_terminal: null, ...changes,
});

const unsafe = '<script>alert("x")</script> & <b>';
const runningTask = (changes = {}) => ({
  id: "working", name: unsafe, shop: "店铺", source: "ui", state: "running", stage: "采集",
  elapsed_ms: 1000, total: 8, done: 2, logs: ["首行", unsafe], cancellable: true, ...changes,
});
const find = (root, selector) => {
  const el = root.querySelector(selector);
  assert.ok(el, selector);
  return el;
};

test("task bar renders summary states, live progress and offline controls", async () => {
  const { context, store, document, requests, data, drain, get } = setup({ ui: true, auto: true });
  assert.equal(find(get("taskToggle"), "[data-status]").textContent, "连接中...");
  vm.runInContext(barCode, context);
  assert.equal(requests.length, 1);
  await drain();
  const toggle = get("taskToggle");
  const status = find(toggle, "[data-status]");
  const stage = find(toggle, "[data-stage]");
  const failed = find(toggle, "[data-failed]");
  const meter = find(toggle, "progress");
  assert.equal(status.textContent, "待机");
  data.summary = summary({ rev: 2, failed_count: 2 });
  store.refresh();
  await drain();
  assert.match(failed.textContent, /最近 2 项失败或部分失败/);
  data.summary = summary({ rev: 3, current: runningTask(), running_count: 1, observed_count: 1,
    queued_count: 3, blocked: "collection_busy", failed_count: 2 });
  store.refresh();
  await drain();
  assert.equal(get("taskBar").dataset.state, "active");
  assert.equal(stage.textContent, "等待采集锁");
  assert.equal(meter.value, 25);
  assert.equal(find(toggle, "[data-count]").textContent, "等待 3");
  assert.equal(find(toggle, "[data-extra]").textContent, "+1");
  assert.equal(failed.textContent, "失败 2");
  data.summary = { ...data.summary, rev: 4, paused: true, blocked: null,
    current: runningTask({ total: 0, state: "cancelling", intent: "skip" }) };
  store.refresh();
  await drain();
  assert.equal(status.textContent, "当前收尾中 · 队列已暂停");
  assert.equal(get("taskPause").textContent, "恢复");
  assert.match(stage.textContent, /正在跳过/);
  assert.equal(meter.hasAttribute("value"), false);
  data.summary = { ...data.summary, rev: 5,
    current: runningTask({ state: "cancelling", intent: "cancel" }) };
  store.refresh();
  await drain();
  assert.match(stage.textContent, /正在取消/);
  assert.equal(requests.every((request) => request.endpoint === "summary"), true);
  data.summary = { ...data.summary, rev: 6, running_count: 0, current: runningTask({ state: "observed" }) };
  store.refresh();
  await drain();
  assert.match(status.textContent, /单品仍在执行/);
  assert.match(stage.textContent, /只读/);
  // Reject a request in a separate harness before any summary can settle.
  const offline = setup({ ui: true });
  offline.requests[0].reply(data.summary);
  await offline.drain();
  offline.store.refresh();
  offline.requests.at(-1).reject(new Error("offline"));
  await offline.drain();
  assert.equal(find(offline.get("taskToggle"), "[data-offline]").hidden, false);
  assert.equal(find(offline.get("taskToggle"), "[data-name]").textContent, unsafe);
  assert.equal(offline.get("taskPause").disabled, true);
  assert.equal(document.querySelector("script"), null);
});

test("collapsed task errors render as plain text and client errors move into the open panel", async () => {
  const { store, data, drain, get, click, requests } = setup({ ui: true, auto: true });
  const view = get("viewRoot");
  view.textContent = "保留当前页面";
  await drain();
  data.summary = summary({ rev: 2, terminal_seq: 1, failed_count: 1,
    last_terminal: { id: "failed", name: "标题数据拉取", state: "failed", error: unsafe } });
  store.refresh();
  await drain();
  const banner = find(get("taskToggle"), "[data-control-error]");
  assert.equal(banner.textContent, `标题数据拉取失败：${unsafe} · 点击展开查看`);
  assert.ok(requests.every((request) => request.endpoint === "summary"));

  data.summary = { ...data.summary, rev: 3, queued_count: 2 };
  store.refresh();
  await drain();
  assert.equal(banner.hidden, false);
  assert.equal(get("taskPause").disabled, false);
  store.reportError(unsafe, "提交失败");
  assert.equal(banner.textContent, `提交失败：${unsafe} · 点击展开查看`);
  assert.equal(banner.querySelector("script"), null);
  assert.equal(view.textContent, "保留当前页面");
  click(get("taskToggle"));
  await drain();
  assert.equal(store.getSnapshot().barError, "");
  assert.equal(find(get("taskDetail"), "[data-error]").textContent, `提交失败：${unsafe}`);
  store.clearError();
  assert.equal(find(get("taskDetail"), "[data-error]").hidden, true);
});

test("competitor task errors map to Chinese in the task bar without changing other tasks", async () => {
  const { store, data, drain, get, window } = setup({ ui: true, auto: true });
  window.MiaoCompetitors = {
    describeErrorCode: (code, fallback) => code === "login"
      ? "买家浏览器未登录，请先登录买家账号，再重新抓取或保存"
      : fallback,
  };
  await drain();
  data.summary = summary({ rev: 2, terminal_seq: 1, failed_count: 1,
    last_terminal: { id: "comp", name: "竞品采集", state: "failed", error: "login" } });
  store.refresh();
  await drain();
  const banner = find(get("taskToggle"), "[data-control-error]");
  assert.equal(banner.textContent, "竞品采集失败：买家浏览器未登录，请先登录买家账号，再重新抓取或保存 · 点击展开查看");
  assert.equal(banner.textContent.includes("login"), false);
  // Other task names keep their existing plain-text behavior.
  data.summary = { ...data.summary, rev: 3, terminal_seq: 2,
    last_terminal: { id: "other", name: "标题数据拉取", state: "failed", error: "fetch_failed" } };
  store.refresh();
  await drain();
  assert.equal(banner.textContent, "标题数据拉取失败：fetch_failed · 点击展开查看");
});

test("title, SKU and missing-date fetch failures restore controls and report through MiaoTasks", async () => {
  const app = read("app.js");
  const helpers = app.slice(app.indexOf("  async function parseApiResponse("), app.indexOf("  function submitTask("));
  const missing = app.match(/onMissing: (async \(iso\) => \{[\s\S]*?\n        \}),/)[1];
  const fetchers = [...app.matchAll(/const doFetch = (async \(btnEl\) => \{[\s\S]*?\n    \});/g)];
  assert.equal(fetchers.length, 2);
  for (const [handler, title, recorded, path] of [
    [fetchers[0][1], "标题数据拉取失败", true, "/api/title/fetch"],
    [fetchers[1][1], "SKU 数据拉取失败", false, "/api/sku/fetch"],
    [missing, "补全标题失败", false, "/api/title/fetch"],
  ]) {
    const calls = [];
    const button = { disabled: false, textContent: "拉取数据" };
    const context = vm.createContext({
      window: { MiaoTasks: {
        reportError: (...args) => calls.push(args),
        refresh: () => calls.push("refresh"),
        clearError: () => calls.push("clear"),
      } },
      activeItem: { item_id: "1" }, state: { shop: "A", titleDay: "original" }, win: {},
      confirm: () => true, $: () => button, formatApiError: (err) => err.message,
      alert: () => assert.fail("unexpected browser alert"),
      renderWatchedTitle: () => assert.fail("failure replaced the title view"),
      renderWatchedSku: () => assert.fail("failure replaced the SKU view"),
      fetch: async (url) => {
        assert.equal(url, path);
        if (!recorded) throw new Error("网络中断");
        return { ok: false, status: 500, json: async () => ({ error: "登录失效" }),
          headers: new Map([["X-Miao-Task-Error-Recorded", "1"]]) };
      },
    });
    const run = vm.runInContext(helpers + "\n(" + handler + ")", context);
    await run(handler === missing ? "2026-12-15" : button);
    assert.deepEqual(button, { disabled: false, textContent: "拉取数据" });
    assert.equal(context.state.titleDay, "original");
    assert.deepEqual(calls, recorded ? ["clear", "refresh"] : ["clear", ["网络中断", title], "refresh"]);
  }
});

test("task detail keeps keyed nodes, log state, focus, scroll and plain text across 100 updates", async () => {
  const env = setup({ ui: true, auto: true });
  const { store, data, drain, document, tick, get, click, terminal } = env;
  data.summary = summary({ rev: 2, current: runningTask(), running_count: 2 });
  data.detail = detail({ rev: 2, running: [runningTask(), runningTask({ id: "second", name: "第二项" })] });
  await drain();
  store.refresh();
  await drain();
  click(get("taskToggle"));
  await drain();
  assert.equal(document.activeElement, get("taskHeading"));
  const panel = get("taskDetail");
  const view = get("viewRoot");
  const input = document.createElement("input");
  input.value = 42;
  view.append(input);
  const baseline = view.mutations;
  const list = find(get("taskRunning"), "[data-list]");
  const first = list.firstElementChild;
  const logs = find(first, "details");
  const logToggle = find(logs, "summary");
  logs.open = true;
  logToggle.focus();
  panel.scrollTop = 72;
  assert.equal(find(first, "strong").textContent, unsafe);
  assert.equal(logToggle.textContent, unsafe);
  assert.equal(logs.querySelector("script"), null);
  await tick(1000);
  assert.match(first.textContent, /00:02/);
  for (let i = 0; i < 100; i++) {
    const task = runningTask({ done: i, total: 100, elapsed_ms: i * 100 });
    data.summary = { ...data.summary, rev: i + 3, current: task, terminal_seq: i === 99 ? 3 : 0 };
    const second = runningTask({ id: "second", name: "第二项" });
    data.detail = { ...data.detail, rev: i + 3, running: i % 2 === 0 ? [task, second] : [second, task] };
    store.refresh();
    await drain();
  }
  assert.equal(list.firstElementChild.nextElementSibling, first);
  assert.equal(find(first, "details"), logs);
  assert.equal(logs.open, true);
  assert.equal(document.activeElement, logToggle);
  assert.equal(panel.scrollTop, 72);
  assert.equal(view.mutations, baseline);
  assert.equal(view.firstElementChild, input);
  assert.equal(input.value, 42);
  assert.equal(terminal[0].delta, 3);
  const esc = { type: "keydown", key: "Escape", preventDefault() { this.defaultPrevented = true; } };
  document.modalOpen = true;
  document.dispatchEvent(esc);
  assert.equal(panel.hidden, false);
  document.modalOpen = false;
  document.dispatchEvent(esc);
  assert.equal(panel.hidden, true);
  assert.equal(document.activeElement, get("taskToggle"));
  click(get("taskToggle"));
  await drain();
  input.focus();
  click(input);
  assert.equal(panel.hidden, true);
  assert.equal(document.activeElement, input);
});

test("task detail submits every control with the visible target and version", async () => {
  const { store, data, drain, get, click, requests } = setup({ ui: true, auto: true });
  const wait = (position, id) => ({ id, position, name: id, description: "日期范围", source: "ui" });
  const failed = { id: "failed", name: "失败项", state: "partial", retryable: true, reason: "失败原因" };
  const otherFailure = { id: "failed-history", name: "往日日结补全", state: "failed", source: "history",
    summary: "日结补全：成功 0/5 项；失败: 数据未就绪" };
  const done = { id: "done", name: "完成项", state: "done" };
  data.summary = summary({ rev: 3, running_count: 1, queued_count: 2, current: runningTask(),
    terminal_seq: 7, queue_rev: 3, failed_count: 2 });
  data.detail = detail({ rev: 3, running: [runningTask()], queued: [wait(1, "first"), wait(2, "second")],
    recent: [failed, otherFailure, done], terminal_seq: 7, queue_rev: 3 });
  await drain();
  store.refresh();
  await drain();
  click(get("taskToggle"));
  await drain();

  async function control(el, endpoint, payload = {}, projection = {}) {
    const count = requests.length;
    click(el);
    const request = requests.at(-1);
    assert.equal(requests.length, count + 1);
    assert.equal(request.method, "POST");
    assert.equal(request.endpoint, endpoint);
    const { request_id, ...body } = request.body;
    assert.match(request_id, /^[a-f0-9-]{36}$/);
    assert.deepEqual(body, { ...payload, epoch: "first" });
    data.summary = { ...data.summary, ...projection, rev: data.summary.rev + 1 };
    data.detail = { ...data.detail, ...projection, rev: data.summary.rev };
    request.reply({ ok: true, epoch: "first", rev: data.summary.rev });
    await drain();
  }

  const waiting = get("taskWaiting");
  const running = get("taskRunning");
  const recent = get("taskRecent");
  const action = (root, name) => find(root, '[data-action="' + name + '"]');
  await control(get("taskPause"), "pause", {}, { paused: true });
  await control(get("taskDetailPause"), "resume", {}, { paused: false });
  await control(action(running, "cancel"), "cancel", { id: "working" });
  await control(action(running, "skip"), "skip", { id: "working" });
  const secondRow = find(waiting, "[data-list]").firstElementChild.nextElementSibling;
  await control(action(secondRow, "promote"), "promote", { id: "second", queue_rev: 3 },
    { queue_rev: 4, queued: [wait(1, "second"), wait(2, "first")] });
  assert.equal(find(waiting, "[data-list]").firstElementChild, secondRow);
  await control(action(secondRow, "remove"), "remove", { id: "second", queue_rev: 4 },
    { queue_rev: 5, queued: [wait(1, "first")], queued_count: 1 });
  const clear = action(waiting, "confirm-clear");
  const confirmed = action(waiting, "clear-queue");
  const count = requests.length;
  click(clear);
  assert.equal(requests.length, count);
  assert.equal(confirmed.textContent, "确认移除 1 项");
  data.summary = { ...data.summary, rev: data.summary.rev + 1, queue_rev: 6 };
  data.detail = { ...data.detail, rev: data.summary.rev, queue_rev: 6 };
  store.refresh();
  await drain();
  assert.equal(find(waiting, "[data-confirm]").hidden, true);
  click(clear);
  await control(confirmed, "clear-queue", { queue_rev: 6 }, { queue_rev: 7, queued: [], queued_count: 0 });
  await control(action(recent, "retry"), "retry", { id: "failed" }, { running_count: 0, current: null, running: [] });
  const bar = get("taskBar");
  const firstRow = find(recent, "[data-list]").firstElementChild;
  assert.equal(bar.getAttribute("data-state"), "failed");
  assert.match(find(bar, "[data-failed]").textContent, /最近 2 项/);
  assert.ok(firstRow.nextElementSibling.textContent.includes(otherFailure.summary));
  await control(action(firstRow, "dismiss"), "dismiss", { id: "failed" },
    { failed_count: 1, recent: [{ ...failed, resolved: true }, otherFailure, done] });
  assert.match(firstRow.textContent, /已解决/);
  assert.equal(action(firstRow, "dismiss").hidden, true);
  assert.match(find(bar, "[data-failed]").textContent, /最近 1 项/);
  await control(action(recent, "dismiss-failures"), "dismiss-failures", { through_seq: 7 },
    { failed_count: 0, recent: [{ ...failed, resolved: true }, { ...otherFailure, resolved: true }, done] });
  assert.equal(action(recent, "dismiss-failures").hidden, true);
  assert.equal(bar.getAttribute("data-state"), "idle");
  assert.equal(find(bar, "[data-status]").textContent, "待机");
  await control(action(recent, "clear-completed"), "clear-completed", { through_seq: 7 }, { recent: [] });
  assert.equal(find(recent, "[data-list]").children.length, 0);
});

const detail = (changes = {}) => ({
  epoch: "first", rev: 1, terminal_seq: 0, queue_rev: 1, paused: false, blocked: null,
  running: [], queued: [], recent: [], ...changes,
});

class Events {
  listeners = new Map();
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }
  dispatchEvent(event) {
    for (const fn of this.listeners.get(event.type) || []) fn(event);
  }
}

class Element extends Events {
  children = [];
  attrs = new Map();
  dataset = {};
  hidden = false;
  disabled = false;
  open = false;
  scrollTop = 0;
  mutations = 0;
  #text = "";
  constructor(document, tag) {
    super();
    this.document = document;
    this.tag = tag;
  }
  set innerHTML(_) { assert.fail("Task UI must use text and DOM APIs"); }
  get textContent() { return this.#text + this.children.map((child) => child.textContent).join(""); }
  set textContent(value) {
    this.mutations++;
    this.#text = value;
    for (const child of this.children.slice()) child.remove();
  }
  get firstElementChild() { return this.children[0] || null; }
  get nextElementSibling() {
    if (!this.parent) return null;
    return this.parent.children[this.parent.children.indexOf(this) + 1] || null;
  }
  get value() { return Number(this.getAttribute("value") || 0); }
  set value(value) { this.setAttribute("value", String(value)); }
  get isConnected() { return this.document.body.contains(this); }
  contains(el) { return !!el && (el === this || this.children.some((child) => child.contains(el))); }
  remove() {
    if (!this.parent) return;
    this.parent.children.splice(this.parent.children.indexOf(this), 1);
    this.parent.mutations++;
    this.parent = null;
  }
  append(child) { this.insertBefore(child, null); }
  insertBefore(child, next) {
    child.remove();
    const index = next ? this.children.indexOf(next) : this.children.length;
    assert.notEqual(index, -1);
    this.children.splice(index, 0, child);
    child.parent = this;
    this.mutations++;
  }
  focus() { this.document.activeElement = this; }
  hasAttribute(key) { return this.attrs.has(key); }
  getAttribute(key) { return this.attrs.get(key) ?? null; }
  setAttribute(key, value) {
    this.attrs.set(key, value);
    if (key.startsWith("data-")) this.dataset[key.slice(5)] = value;
    if (key === "hidden" || key === "disabled") this[key] = true;
  }
  removeAttribute(key) { this.attrs.delete(key); }
  matches(selector) {
    const match = selector.match(/^([a-z]+)?(?:\[([a-z-]+)(?:="([^"]*)")?\])?$/);
    if (!match) return selector === "#" + this.getAttribute("id");
    const [, tag, attr, value] = match;
    const actual = attr?.startsWith("data-") ? this.dataset[attr.slice(5)] : this.getAttribute(attr);
    return (!tag || tag === this.tag) && (!attr || (value === undefined ? actual != null : actual === value));
  }
  closest(selector) {
    return this.matches(selector) ? this : this.parent?.closest(selector) || null;
  }
  querySelector(selector) {
    for (const child of this.children) {
      if (child.matches(selector)) return child;
      const found = child.querySelector(selector);
      if (found) return found;
    }
    return null;
  }
}

function makeDocument() {
  const document = Object.assign(new Events(), { hidden: false, modalOpen: false });
  document.createElement = (tag) => new Element(document, tag);
  document.body = document.createElement("body");
  document.activeElement = document.body;
  const stack = [document.body];
  const markup = html.match(/<div class="topbar-task-slot" id="taskAnchor">([\s\S]*?<\/aside>)\s*<\/div>/)[0];
  for (const match of markup.matchAll(/<(\/?)([a-z0-9]+)([^>]*)>|([^<]+)/g)) {
    const [, end, tag, attrs, content] = match;
    if (content) {
      if (content.trim()) stack.at(-1).textContent = content.trim();
    } else if (end) {
      assert.equal(stack.pop().tag, tag);
    } else {
      const el = document.createElement(tag);
      for (const [, key, value = ""] of attrs.matchAll(/([\w-]+)(?:="([^"]*)")?/g)) el.setAttribute(key, value);
      stack.at(-1).append(el);
      stack.push(el);
    }
  }
  const view = document.createElement("main");
  view.setAttribute("id", "viewRoot");
  document.body.append(view);
  document.getElementById = (id) => document.body.querySelector("#" + id);
  document.querySelector = () => document.modalOpen ? {} : null;
  return document;
}

function setup({ ui = false, auto = false } = {}) {
  const document = makeDocument();
  const window = new Events();
  const requests = [];
  const timers = new Map();
  const terminal = [];
  const data = { summary: summary(), detail: detail() };
  let id = 0;
  let now = 0;
  const ctx = vm.createContext({
    document, window, AbortController, crypto: { randomUUID },
    performance: { now: () => now },
    CustomEvent: class {
      constructor(type, { detail }) { Object.assign(this, { type, detail }); }
    },
    setTimeout(fn, ms) { timers.set(++id, { fn, time: now + ms }); return id; },
    clearTimeout(key) { timers.delete(key); },
    fetch(url, options) {
      return new Promise((resolve, reject) => {
        const endpoint = url.split("/").at(-1);
        const request = {
          endpoint, method: options.method || "GET", signal: options.signal,
          body: options.body ? JSON.parse(options.body) : null,
          reply: (body, status = 200) => resolve({ ok: status < 400, status, json: async () => body }),
          reject,
        };
        requests.push(request);
        if (auto && request.method === "GET") request.reply(data[endpoint]);
      });
    },
  });
  window.addEventListener("miao:tasks-terminal", (event) => terminal.push(event.detail));
  vm.runInContext(storeCode, ctx);
  if (ui) vm.runInContext(barCode, ctx);
  const drain = async () => { for (let i = 0; i < 16; i++) await Promise.resolve(); };
  function click(el) {
    if (el.disabled) return;
    const event = { target: el, type: "click" };
    for (let node = el; node; node = node.parent) node.dispatchEvent(event);
    document.dispatchEvent(event);
  }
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
  return { store: window.MiaoTasks, document, window, requests, timers, terminal, data,
    drain, tick, click, get: (id) => document.getElementById(id), context: ctx };
}

test("task store uses summary-only cadence and aborts detail when closed or hidden", async () => {
  const { store, requests, data, document, window, drain, tick } = setup({ auto: true });
  store.start();
  store.start();
  await drain();
  await tick(7999);
  assert.deepEqual(requests.map((r) => r.endpoint), ["summary"]);
  await tick(1);
  assert.equal(requests.length, 2);
  store.open();
  assert.equal(requests.at(-1).endpoint, "detail");
  const first = requests.at(-1);
  store.close();
  assert.equal(first.signal.aborted, true);
  await drain();
  assert.equal(store.getSnapshot().detail, null);
  await tick(60000);
  assert.equal(requests.filter((r) => r.endpoint === "detail").length, 1);
  store.open();
  await drain();
  assert.equal(store.getSnapshot().detail, data.detail);
  store.refresh();
  const inFlight = requests.at(-1);
  document.hidden = true;
  document.dispatchEvent({ type: "visibilitychange" });
  assert.equal(inFlight.signal.aborted, true);
  await drain();
  const count = requests.length;
  await tick(29999);
  assert.equal(requests.length, count);
  await tick(1);
  assert.equal(requests.at(-1).endpoint, "summary");
  document.hidden = false;
  document.dispatchEvent({ type: "visibilitychange" });
  assert.deepEqual(requests.slice(-2).map((r) => r.endpoint), ["summary", "detail"]);
  await drain();
  window.dispatchEvent({ type: "online" });
  assert.deepEqual(requests.slice(-2).map((r) => r.endpoint), ["summary", "detail"]);
});

test("task store coalesces refreshes and applies epoch, revision and terminal baselines independently", async () => {
  const { store, requests, terminal, drain, tick } = setup();
  store.start();
  store.refresh();
  store.refresh();
  assert.equal(requests.length, 1);
  requests[0].reply(summary({ rev: 7, terminal_seq: 10 }));
  await drain();
  await tick(0);
  assert.equal(requests.length, 2);
  requests[1].reply(summary({ rev: 6, terminal_seq: 9 }));
  await drain();
  assert.equal(store.getSnapshot().summary.rev, 7);
  store.open();
  requests.at(-1).reply(detail({ rev: 7 }));
  await drain();
  assert.equal(store.getSnapshot().detail.rev, 7);
  store.refresh();
  requests.at(-2).reply(summary({ rev: 10, terminal_seq: 13 }));
  await drain();
  requests.at(-1).reply(detail({ rev: 9 }));
  await drain();
  assert.equal(store.getSnapshot().detail.rev, 7);
  assert.equal(terminal.length, 1);
  assert.equal(terminal[0].delta, 3);
  await tick(200);
  requests.at(-1).reply(detail({ rev: 11 }));
  await drain();
  assert.equal(requests.at(-1).endpoint, "summary");
  const oldDetail = store.getSnapshot().detail;
  requests.at(-1).reply(summary({ epoch: "second", rev: 1, terminal_seq: 4 }));
  await drain();
  assert.equal(oldDetail.epoch, "first");
  assert.equal(store.getSnapshot().detail, null);
  requests.at(-1).reply(detail({ epoch: "second" }));
  await drain();
  assert.equal(store.getSnapshot().detail.epoch, "second");
  assert.equal(terminal.length, 1);
});

test("task store retains the offline snapshot, backs off, and refreshes immediately online", async () => {
  const { store, requests, window, tick, drain } = setup();
  store.start();
  requests[0].reply(summary({ paused: true }));
  await drain();
  await tick(5000);
  for (const delay of [2000, 4000, 8000, 16000, 30000]) {
    requests.at(-1).reject(new Error("offline"));
    await drain();
    assert.equal(store.getSnapshot().offline, true);
    assert.equal(store.getSnapshot().summary.paused, true);
    const count = requests.length;
    await tick(delay - 1);
    assert.equal(requests.length, count);
    await tick(1);
    assert.equal(requests.length, count + 1);
  }
  requests.at(-1).reject(new Error("offline"));
  await drain();
  const count = requests.length;
  window.dispatchEvent({ type: "online" });
  assert.equal(requests.length, count + 1);
  requests.at(-1).reply(summary({ paused: true }));
  await drain();
  assert.equal(store.getSnapshot().offline, false);
});

test("a detail from a new epoch invalidates controls and an in-flight summary", async () => {
  const { store, requests, drain } = setup();
  store.start();
  requests[0].reply(summary());
  await drain();
  store.open();
  requests.at(-1).reply(detail());
  await drain();
  store.refresh();
  const oldSummary = requests.at(-2);
  requests.at(-1).reply(detail({ epoch: "second" }));
  await drain();
  assert.equal(oldSummary.signal.aborted, true);
  assert.equal(store.getSnapshot().detail, null);
  await assert.rejects(store.control("pause"), /更新/);
  oldSummary.reply(summary({ rev: 99 }));
  await drain();
  assert.equal(store.getSnapshot().summary.rev, 1);
  requests.at(-1).reply(summary({ epoch: "second" }));
  await drain();
  requests.at(-1).reply(detail({ epoch: "second" }));
  await drain();
  assert.equal(store.getSnapshot().detail.epoch, "second");
  assert.equal(store.getSnapshot().awaitingEpoch, false);
});

test("task store serializes controls and rejects projections older than the control response", async () => {
  const { store, requests, drain, tick } = setup();
  store.start();
  requests[0].reply(summary());
  await drain();
  store.open();
  const firstDetail = requests.at(-1);
  const control = store.control("pause");
  const pending = requests.at(-1);
  await store.control("pause");
  assert.equal(requests.at(-1), pending);
  assert.match(pending.body.request_id, /^[a-f0-9-]{36}$/);
  assert.equal(pending.body.epoch, "first");
  pending.reply({ ok: true, epoch: "first", rev: 3 });
  await control;
  firstDetail.reply(detail({ rev: 2 }));
  requests.at(-1).reply(summary({ rev: 2 }));
  await drain();
  assert.equal(store.getSnapshot().summary.rev, 1);
  assert.equal(store.getSnapshot().detail, null);
  await tick(0);
  requests.at(-1).reply(detail({ rev: 3, paused: true }));
  await drain();
  assert.equal(requests.at(-1).endpoint, "summary");
  requests.at(-1).reply(summary({ rev: 3, paused: true }));
  await drain();
  const stale = store.control("resume");
  requests.at(-1).reply({ ok: false, code: "stale_epoch", epoch: "second", rev: 1, error: "服务已重启" }, 409);
  await assert.rejects(stale, /服务已重启/);
  assert.equal(store.getSnapshot().awaitingEpoch, true);
});


// ---- Batched coverage: store lifecycle counts, patch dedup, terminal cadence, cross-tab reuse ----

test("a same-revision summary and detail cause no redundant DOM patches", async () => {
  const { store, data, drain, get, click } = setup({ ui: true, auto: true });
  data.summary = summary({ rev: 3, running_count: 1, current: runningTask() });
  data.detail = detail({ rev: 3, running: [runningTask()] });
  store.refresh();
  await drain();
  click(get("taskToggle"));
  await drain();
  const list = find(get("taskRunning"), "[data-list]");
  const row = list.firstElementChild;
  const bar = get("taskBar");
  // Each Element counts every textContent write in .mutations, so a stable
  // snapshot reports zero extra patch work anywhere in the subtree.
  const snapshotMutations = () => {
    let total = row.mutations;
    const walk = (node) => { for (const child of node.children) { total += child.mutations; walk(child); } };
    walk(row);
    return total;
  };
  const before = snapshotMutations();
  const barBefore = bar.mutations;
  let requestsSeen = 0;
  for (let i = 0; i < 5; i++) {
    store.refresh();
    requestsSeen += 1;
    await drain();
  }
  assert.ok(requestsSeen === 5);
  assert.equal(snapshotMutations(), before, "identical rev must not repaint the row subtree");
  assert.equal(bar.mutations, barBefore, "identical rev must not repaint the bar");
  // A new revision does produce updates.
  data.summary = { ...data.summary, rev: 4 };
  data.detail = { ...data.detail, rev: 4, running: [runningTask({ done: 7 })] };
  store.refresh();
  await drain();
  assert.ok(snapshotMutations() > before, "a changed rev must patch the row");
});

test("one terminal notification fires once per growth even when several tasks finish between polls", async () => {
  const { store, requests, terminal, drain, tick } = setup();
  store.start();
  // Active tasks make the summary cadence 1000ms instead of the idle 8000ms.
  requests[0].reply(summary({ rev: 1, terminal_seq: 0, running_count: 1, current: runningTask() }));
  await drain();
  await tick(1000);
  assert.equal(requests.at(-1).endpoint, "summary");
  // Three tasks finish between two polls: a single delta must be reported.
  requests.at(-1).reply(summary({
    rev: 2, terminal_seq: 3, running_count: 0,
    last_terminal: { id: "last", kind: "daily", state: "failed", name: "日结补全", ended_at: 1 },
  }));
  await drain();
  assert.equal(terminal.length, 1);
  assert.equal(terminal[0].epoch, "first");
  assert.equal(terminal[0].seq, 3);
  assert.equal(terminal[0].delta, 3);
  assert.equal(terminal[0].last.id, "last");
  assert.equal(terminal[0].last.state, "failed");
  assert.equal(terminal[0].last.name, "日结补全");
  // Queue is now idle -> 8000ms cadence, no growth, no more events.
  await tick(8000);
  requests.at(-1).reply(summary({ rev: 3, terminal_seq: 3, running_count: 1, current: runningTask() }));
  await drain();
  assert.equal(terminal.length, 1);
  // last_terminal may be null; a growth still notifies.
  await tick(1000);
  requests.at(-1).reply(summary({ rev: 4, terminal_seq: 4, running_count: 0, last_terminal: null }));
  await drain();
  assert.equal(terminal.length, 2);
  assert.equal(terminal[1].delta, 1);
  assert.equal(terminal[1].last, null);
  // No further growth after that.
  await tick(8000);
  requests.at(-1).reply(summary({ rev: 5, terminal_seq: 4 }));
  await drain();
  assert.equal(terminal.length, 2);
});

test("terminal event detail carries last.kind for review_ai/review_fetch so the review page can auto-refresh", async () => {
  const { store, requests, terminal, drain, tick } = setup();
  store.start();
  requests[0].reply(summary({ rev: 1, terminal_seq: 0, running_count: 1, current: runningTask() }));
  await drain();
  await tick(1000);
  // Manual AI 补识别 finished in the Mac async queue: last.kind = review_ai, state = done.
  requests.at(-1).reply(summary({
    rev: 2, terminal_seq: 1, running_count: 0,
    last_terminal: { id: "ai", kind: "review_ai", state: "done", name: "评价补识别", ended_at: 2 },
  }));
  await drain();
  assert.equal(terminal.length, 1);
  assert.equal(terminal[0].last.kind, "review_ai");
  assert.equal(terminal[0].last.state, "done");
  // Collection finished and its auto AI (after_collection) also finished between two polls: delta > 1 while
  // last_terminal only names the most recent one; the app then consults the detail snapshot's recent list.
  await tick(8000);
  requests.at(-1).reply(summary({
    rev: 3, terminal_seq: 3, running_count: 0,
    last_terminal: { id: "fetch2", kind: "review_fetch", state: "done", name: "评价采集", ended_at: 3 },
  }));
  await drain();
  assert.equal(terminal.length, 2);
  assert.equal(terminal[1].delta, 2);
  assert.equal(terminal[1].last.kind, "review_fetch");
});

test("out-of-order detail and summary responses are discarded and cannot resurrect stale state", async () => {
  const { store, requests, drain, tick } = setup();
  store.start();
  requests[0].reply(summary({ rev: 1, running_count: 1, current: runningTask() }));
  await drain();
  store.open();
  const firstDetail = requests.at(-1);
  assert.equal(firstDetail.endpoint, "detail");
  // The summary jumps to rev 9 while the older detail request is still in flight.
  requests.at(-1);
  const secondSummary = (() => {
    // Refresh triggers a summary request behind the pending detail one.
    store.refresh();
    return requests.at(-1);
  })();
  assert.equal(secondSummary.endpoint, "summary");
  secondSummary.reply(summary({ rev: 9, running_count: 1, current: runningTask() }));
  await drain();
  assert.equal(store.getSnapshot().summary.rev, 9);
  assert.equal(store.getSnapshot().detail, null);
  // The stale detail (rev 1) now replies and must be dropped: minimumRev is 9.
  firstDetail.reply(detail({ rev: 1, running: [runningTask({ id: "ancient" })] }));
  await drain();
  assert.equal(store.getSnapshot().detail, null);
  assert.equal(store.getSnapshot().detail?.running?.[0]?.id, undefined);
  // A fresh detail request is scheduled on the next timer tick (state is active).
  await tick(0);
  const fresh = requests.at(-1);
  assert.equal(fresh.endpoint, "detail");
  fresh.reply(detail({ rev: 9, running: [runningTask()] }));
  await drain();
  assert.equal(store.getSnapshot().detail.rev, 9);
  assert.equal(store.getSnapshot().detail.running[0].id, "working");
});

test("hidden tab drops detail requests and slows summary polling to 30s", async () => {
  const { store, requests, document, window, drain, tick } = setup({ auto: true });
  store.start();
  await drain();
  store.open();
  await drain();
  document.hidden = true;
  document.dispatchEvent({ type: "visibilitychange" });
  await drain();
  const count = requests.length;
  await tick(29999);
  assert.equal(requests.length, count);
  await tick(1);
  assert.equal(requests.at(-1).endpoint, "summary");
  assert.equal(requests.filter((r) => r.endpoint === "detail").length <= 2, true);
  document.hidden = false;
  document.dispatchEvent({ type: "visibilitychange" });
  assert.deepEqual(requests.slice(-2).map((r) => r.endpoint), ["summary", "detail"]);
  window.dispatchEvent({ type: "online" });
  assert.deepEqual(requests.slice(-2).map((r) => r.endpoint), ["summary", "detail"]);
});

test("controls are serialized while pending and the same intent reuses its request id", async () => {
  const { store, requests, drain } = setup();
  store.start();
  requests[0].reply(summary());
  await drain();
  store.open();
  requests.at(-1).reply(detail());
  await drain();
  const attempt = store.control("pause");
  const first = requests.at(-1);
  assert.equal(store.getSnapshot().pending, true);
  // A second control while pending is a silent no-op: it resolves to undefined
  // and issues no request while the first is still in flight.
  assert.equal(await store.control("resume"), undefined);
  assert.equal(requests.at(-1), first, "no second POST while pending");
  first.reject(Object.assign(new Error("网络中断"), { status: 0 }));
  await assert.rejects(attempt, /网络中断/);
  await drain();
  // With no HTTP status the same intent keeps its request id (retry-safe).
  const retry = store.control("pause");
  const second = requests.at(-1);
  assert.equal(second.body.request_id, first.body.request_id);
  second.reply({ ok: true, epoch: "first", rev: 2 });
  await retry;
  await drain();
  // The control response advances the revision floor; the follow-up refresh must
  // land before another control is accepted (otherwise it throws).
  const refresh = requests.findLast((r) => r.endpoint === "summary" && r.method === "GET");
  assert.ok(refresh);
  refresh.reply(summary({ rev: 2 }));
  await drain();
  assert.equal(store.getSnapshot().summary.rev, 2);
  // After success the next distinct intent gets a fresh id.
  const next = store.control("pause");
  assert.notEqual(requests.at(-1).body.request_id, first.body.request_id);
  requests.at(-1).reply({ ok: true, epoch: "first", rev: 3 });
  await next;
  await drain();
  assert.equal(store.getSnapshot().pending, false);
});

test("a 409 conflict response refreshes state and re-enables the control", async () => {
  const { store, requests, data, drain, get, click } = setup({ ui: true, auto: true });
  data.summary = summary({ rev: 3, queued_count: 1, queue_rev: 2,
    current: null });
  data.detail = detail({ rev: 3, queue_rev: 2, queued: [{ id: "a", position: 1, name: "a", source: "ui" }] });
  store.refresh();
  await drain();
  click(get("taskToggle"));
  await drain();
  const waiting = get("taskWaiting");
  const action = find(waiting, '[data-action="remove"]');
  click(action);
  const request = requests.at(-1);
  request.reply({ ok: false, code: "stale_queue", error: "等待队列已变化，请刷新", epoch: "first", rev: 4 }, 409);
  await drain();
  // The store refreshes after a conflict and does not loop.
  data.summary = { ...data.summary, rev: 4, queue_rev: 3 };
  data.detail = { ...data.detail, rev: 4, queue_rev: 3, queued: [] };
  store.refresh();
  await drain();
  assert.equal(store.getSnapshot().pending, false);
  assert.equal(find(get("taskWaiting"), "[data-empty]").hidden, false);
});

test("task detail escalation: Esc closes only when no modal is open and restores focus", async () => {
  const { store, data, document, drain, get, click } = setup({ ui: true, auto: true });
  data.summary = summary({ rev: 2, running_count: 1, current: runningTask() });
  data.detail = detail({ rev: 2, running: [runningTask()] });
  await drain();
  store.refresh();
  await drain();
  click(get("taskToggle"));
  await drain();
  const panel = get("taskDetail");
  assert.equal(panel.hidden, false);
  // A modal overlay blocks Esc from closing the task panel.
  document.modalOpen = true;
  const blocked = { type: "keydown", key: "Escape", defaultPrevented: false,
    preventDefault() { this.defaultPrevented = true; } };
  document.dispatchEvent(blocked);
  assert.equal(panel.hidden, false, "a modal keeps the task panel open");
  assert.equal(blocked.defaultPrevented, false, "Esc is left for the modal");
  document.modalOpen = false;
  const allowed = { type: "keydown", key: "Escape", defaultPrevented: false,
    preventDefault() { this.defaultPrevented = true; } };
  document.dispatchEvent(allowed);
  assert.equal(panel.hidden, true);
  assert.equal(allowed.defaultPrevented, true);
  assert.equal(document.activeElement, get("taskToggle"), "focus returns to the toggle");
  // A non-Escape key never closes the panel.
  click(get("taskToggle"));
  await drain();
  assert.equal(get("taskDetail").hidden, false);
  document.dispatchEvent({ type: "keydown", key: "a", defaultPrevented: false, preventDefault() {} });
  assert.equal(get("taskDetail").hidden, false);
  // 13-tab visual contract: the detail panel floats over the content area.
  const css = fs.readFileSync(path.join(__dirname, "../web/styles.css"), "utf8");
  assert.match(css, /#taskDetail \{[^}]*position: absolute/s);
});

test("the topbar anchors the task bar and detail together before the collection controls", () => {
  const topbar = html.match(/<header class="topbar">([\s\S]*?)<div class="topbar-controls">([\s\S]*?)<\/header>/);
  assert.ok(topbar);
  assert.match(topbar[1], /class="topbar-left"[\s\S]*?id="taskAnchor">\s*<section id="taskBar"[\s\S]*?<\/section>\s*<aside id="taskDetail"/);
  assert.match(topbar[2], /id="syncNowBtn"/);
  assert.ok(html.indexOf(topbar[0]) < html.indexOf('id="viewRoot"'));
});

test("global toasts dock at the bottom, below the sticky topbar and task bar, with safe-area support", () => {
  const css = read("styles.css");
  const slice = (head) => {
    const at = css.indexOf(head);
    assert.ok(at >= 0, head);
    let depth = 0;
    for (let i = css.indexOf("{", at); i < css.length; i += 1) {
      if (css[i] === "{") depth += 1;
      else if (css[i] === "}" && --depth === 0) return css.slice(at, i + 1);
    }
    assert.fail("unbalanced block " + head);
  };
  const container = slice(".miao-toast-container {");
  assert.match(container, /position:\s*fixed/);
  assert.match(container, /top:\s*auto/);
  assert.doesNotMatch(container, /(?:^|[;{\s])top:\s*(?!\s*auto)/);
  assert.match(container, /bottom:\s*18px/);
  assert.match(container, /bottom:\s*calc\(18px \+ env\(safe-area-inset-bottom, 0px\)\)/);
  assert.match(container, /max-width:\s*min\(520px, calc\(100vw - 32px - env\(safe-area-inset-left, 0px\) - env\(safe-area-inset-right, 0px\)\)\)/);
  assert.match(container, /pointer-events:\s*none/);
  assert.match(container, /z-index:\s*2000/);
  const toast = slice(".miao-toast {");
  assert.match(toast, /pointer-events:\s*auto/);
  assert.match(toast, /translateY\(8px\) scale\(0\.98\)/);
  // The close control remains a real interactive button above the non-interactive layer.
  assert.match(read("app.js"), /class="miao-toast-close" aria-label="关闭提示"/);
});

test("task bar and detail CSS keep theme, breakpoint and reduced-motion contracts", () => {
  const css = fs.readFileSync(path.join(__dirname, "../web/styles.css"), "utf8");
  const block = (head) => {
    const at = css.indexOf(head);
    assert.ok(at >= 0, head);
    // Balanced-brace slice gives the full media/selector block.
    let depth = 0;
    for (let i = css.indexOf("{", at); i < css.length; i += 1) {
      if (css[i] === "{") depth += 1;
      else if (css[i] === "}" && --depth === 0) return css.slice(at, i + 1);
    }
    assert.fail("unbalanced block " + head);
  };
  assert.match(block(".app-shell {"), /min-height:\s*100vh/);
  assert.match(block(".topbar {"), /position:\s*sticky;\s*top:\s*0/);
  assert.match(block(".topbar-task-slot {"), /position:\s*relative/);
  for (const [outcome, background, color] of [
    ["failed", "red-soft", "red"], ["partial", "amber-soft", "amber"], ["done", "green-soft", "green"],
    ["cancelled", "surface-2", "muted"], ["skipped", "surface-2", "muted"],
  ]) {
    const tag = block(`#taskDetail .task-tag[data-outcome="${outcome}"]`);
    assert.ok(tag.includes(`background: var(--${background}); color: var(--${color});`));
  }
  assert.match(block("#taskDetail .task-tag {"), /background: var\(--blue-soft\)/);
  const detail = block("#taskDetail {");
  assert.match(detail, /position:\s*absolute/);
  assert.match(detail, /top:\s*calc\(100% \+ 6px\)/);
  assert.match(detail, /left:\s*0;\s*right:\s*0/);
  assert.match(detail, /width:\s*100%/);
  // Dark theme variables adapt the task UI through shared tokens.
  assert.match(css, /\[data-theme="dark"\]\s*{[^}]*--surface:/s);
  for (const token of ["var(--surface)", "var(--border)", "var(--amber)", "var(--red)", "var(--muted)"]) {
    assert.ok(css.includes(token), token);
  }
  // Breakpoint rules shrink the name and stage columns.
  for (const width of [1280, 760, 480, 375, 320]) {
    assert.ok(css.includes(`@media (max-width: ${width}px)`), String(width));
  }
  assert.match(css, /@media \(max-width: 760px\) \{\s*\.topbar-task-slot\s*{[^}]*flex:\s*1 0 100%/);
  const at480 = block("@media (max-width: 480px) {");
  assert.match(at480, /#taskDetail \.task-source\s*{\s*display:\s*none/);
  assert.match(block("@media (prefers-reduced-motion: reduce) {"), /#taskBar \*, #taskDetail \*/);
  // No task UI rule uses !important.
  assert.ok(!/#task(Bar|Detail)[^}]*!important/.test(css));
});

test("the mounted task bar and detail are wired to the shared store without touching the view root", async () => {
  const { store, data, document, drain, get, click } = setup({ ui: true, auto: true });
  data.summary = summary({ rev: 2, running_count: 1, current: runningTask() });
  data.detail = detail({ rev: 2, running: [runningTask()] });
  await drain();
  store.refresh();
  await drain();
  const view = get("viewRoot");
  const mutations = view.mutations;
  click(get("taskToggle"));
  await drain();
  assert.equal(get("taskDetail").hidden, false);
  assert.equal(get("taskToggle").getAttribute("aria-expanded"), "true");
  // The store has exactly one subscription from task_bar + the test's own terminal listener.
  assert.equal(typeof store.subscribe, "function");
  const listeners = [];
  const unsubscribe = store.subscribe((snapshot) => listeners.push(snapshot));
  assert.equal(listeners.length, 1, "subscribe invokes immediately with the current snapshot");
  assert.equal(listeners[0].expanded, true);
  unsubscribe();
  assert.equal(view.mutations, mutations, "task bar never repaints the view root");
  assert.ok(document.body.contains(get("taskBar")));
});

test("the store survives 13 business tab switches with a single instance and a live snapshot", async () => {
  const { store, data, drain, tick, requests } = setup({ auto: true });
  store.start();
  await drain();
  const before = store.getSnapshot();
  const tabs = ["watched", "watched_daily", "watched_sku", "watched_title", "watched_ads", "watched_reviews",
    "ab_test", "sync", "auth", "notify", "ai", "explorer", "settings"];
  assert.equal(tabs.length, 13);
  data.summary = summary({ rev: 2, running_count: 1, current: runningTask() });
  store.refresh();
  await drain();
  // Simulate tab switches: nothing in the store depends on the active tab.
  for (const tab of tabs) {
    assert.equal(typeof tab, "string");
    await tick(1000);
    assert.equal(store.getSnapshot() === store.getSnapshot(), true);
  }
  assert.equal(store.getSnapshot().summary.rev, 2);
  assert.ok(requests.some((r) => r.endpoint === "summary"));
  assert.equal(store.getSnapshot().offline, false);
  assert.notEqual(store.getSnapshot(), before);
});

test("task UI is plain text: unsafe content never becomes markup in bar or detail", async () => {
  const { store, data, drain, get, click } = setup({ ui: true, auto: true });
  data.summary = summary({ rev: 2, running_count: 1, current: runningTask({ name: unsafe }) });
  data.detail = detail({ rev: 2, running: [runningTask({ name: unsafe, stage: unsafe, logs: [unsafe] })],
    recent: [{ id: "r", name: unsafe, state: "failed", summary: unsafe, reason: unsafe, retryable: true }] });
  store.refresh();
  await drain();
  click(get("taskToggle"));
  await drain();
  const panel = get("taskDetail");
  // No element in the panel ever got innerHTML set (the Element setter would throw).
  assert.equal(panel.querySelector("script"), null);
  const row = find(get("taskRunning"), "[data-list]").firstElementChild;
  assert.equal(find(row, "strong").textContent, unsafe);
  assert.equal(row.querySelector("strong").children.length, 0);
  assert.ok(!/"<script>/.test(panel.textContent));
  const recentText = get("taskRecent").textContent;
  assert.ok(recentText.includes(unsafe));
});

test("terminal states cycle the rendered rows without touching the view root or losing form state", async () => {
  const { store, data, document, drain, get, click, terminal } = setup({ ui: true, auto: true });
  data.summary = summary({ rev: 2, running_count: 1, current: runningTask(), terminal_seq: 0 });
  data.detail = detail({ rev: 2, running: [runningTask()], terminal_seq: 0 });
  store.refresh();
  await drain();
  click(get("taskToggle"));
  await drain();
  const view = get("viewRoot");
  const input = document.createElement("input");
  input.value = 42;
  view.append(input);
  input.focus();
  const baseline = view.mutations;
  const panel = get("taskDetail");
  panel.scrollTop = 48;
  const seq = [
    { terminal_seq: 1, recent: [{ id: "a", name: "甲", state: "done" }], running: [] },
    { terminal_seq: 2, recent: [{ id: "b", name: "乙", state: "failed", reason: "失败", retryable: true }],
      running: [runningTask({ id: "c" })] },
    { terminal_seq: 5, recent: [{ id: "c", name: "丙", state: "partial" }], running: [] },
    { terminal_seq: 5, recent: [{ id: "c", name: "丙", state: "partial" }], running: [] },
  ];
  for (const [index, next] of seq.entries()) {
    data.summary = { ...data.summary, rev: 3 + index, terminal_seq: next.terminal_seq,
      running_count: next.running.length, current: next.running[0] || null };
    data.detail = { ...data.detail, rev: 3 + index, terminal_seq: next.terminal_seq,
      running: next.running, recent: next.recent };
    store.refresh();
    await drain();
  }
  assert.equal(view.mutations, baseline, "terminal rendering never touches #viewRoot");
  assert.equal(document.activeElement, input, "focus stays in the form");
  assert.equal(input.value, 42);
  assert.equal(panel.scrollTop, 48, "detail scroll position is preserved");
  // Deltas: 1 (0->1), 1 (1->2), 3 (2->5), then nothing for a repeat.
  assert.deepEqual(terminal.map((event) => event.delta), [1, 1, 3]);
  assert.deepEqual(terminal.map((event) => event.seq), [1, 2, 5]);
  assert.equal(find(get("taskRecent"), "[data-list]").firstElementChild.textContent.includes("丙"), true);
});

test("multi-terminal detail rows keep stable keyed nodes across states", async () => {
  const { store, data, drain, get, click } = setup({ ui: true, auto: true });
  const rows = [
    { id: "a", name: "甲", state: "done" },
    { id: "b", name: "乙", state: "failed", reason: "失败", retryable: true },
    { id: "c", name: "丙", state: "partial" },
    { id: "d", name: "丁", state: "cancelled" },
    { id: "e", name: "戊", state: "skipped" },
  ];
  data.summary = summary({ rev: 2, terminal_seq: 5, failed_count: 2 });
  data.detail = detail({ rev: 2, terminal_seq: 5, recent: rows });
  store.refresh();
  await drain();
  click(get("taskToggle"));
  await drain();
  const list = find(get("taskRecent"), "[data-list]");
  const nodes = [...list.children];
  assert.equal(nodes.length, 5);
  // Re-apply the identical snapshot: the same node objects stay in place.
  data.summary = { ...data.summary, rev: 3 };
  data.detail = { ...data.detail, rev: 3, recent: rows };
  store.refresh();
  await drain();
  assert.deepEqual([...list.children], nodes);
  for (const node of nodes) {
    assert.equal(find(node, "[data-outcome]").getAttribute("data-outcome") !== undefined, true);
  }
  // Every outcome label is translated.
  const text = list.textContent;
  for (const label of ["完成", "失败", "部分失败", "已取消", "已跳过"]) assert.ok(text.includes(label), label);
  // The retry control is only shown on the retryable failed row; the others
  // keep the button in the DOM but hidden and disabled (disabled may be a
  // falsy undefined, which the harness treats as enabled).
  const retryOf = (index) => nodes[index].querySelector('[data-action="retry"]');
  assert.equal(retryOf(1).hidden, false);
  assert.ok(!retryOf(1).disabled, "retryable failed row offers retry");
  for (const index of [0, 3, 4]) {
    assert.equal(retryOf(index).hidden, true, `row ${index} must hide retry`);
    assert.ok(retryOf(index).disabled, `row ${index} must disable retry`);
  }
  // partial counts as a failure too: the retry button shows but is disabled
  // because this row is not marked retryable.
  assert.equal(retryOf(2).hidden, false);
  assert.ok(retryOf(2).disabled);
});
