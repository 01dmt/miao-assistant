const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
const normal = {
  pay_amt: 1000, ztc_spend: 100, ztc_gmv: 400, crowd_spend: 100, crowd_gmv: 100,
};
const link = (item_id, rows) => ({ item_id, title: item_id, rows });

function makeMockElement(id = "") {
  const listeners = new Map();
  const classes = new Set();
  return {
    id,
    innerHTML: "",
    textContent: "",
    value: "",
    disabled: false,
    open: false,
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
    querySelector: () => null,
    querySelectorAll: () => [],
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
    remove() {},
    focus() {},
    showModal() { this.open = true; },
    close() { this.open = false; },
  };
}

function app({
  daily = [],
  hourly = [],
  sources = {},
  jobs = [],
  watched = [],
  candidates = [],
  fetchOverride = null,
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
  const noOp = () => {};
  const fixtures = {
    "/api/watched_daily": { link_daily_board: daily, date_range: { max_date: "2026-11-26" } },
    "/api/hourly": { ...sources, link_hourly_board: hourly, report_date: "2026-11-27" },
    "/api/watched": { shop: "测试店铺", items: watched, candidates },
    "/api/jobs": { jobs, capabilities: [], scheduler: { hourly_builtin_enabled: true } },
    "/api/sync/status": { runs: [] },
  };
  const body = makeMockElement("body");
  const context = vm.createContext({
    Blob,
    URLSearchParams,
    URL: {
      createObjectURL(blob) { pendingBlob = blob; return "blob:report"; },
      revokeObjectURL: noOp,
    },
    confirm: () => true,
    alert: () => {},
    clearTimeout: noOp,
    clearInterval: noOp,
    setInterval: () => 1,
    setTimeout(fn, ms = 0) {
      if (typeof fn === "function" && ms === 0) fn();
      return 1;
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
      querySelectorAll: () => [],
      querySelector: () => null,
    },
    async fetch(url, opts = {}) {
      const endpoint = url.split("?")[0];
      const parsedBody = opts.body ? JSON.parse(opts.body) : undefined;
      requests.push({ url, endpoint, method: opts.method || "GET", body: parsedBody });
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
    "renderWatchedDaily",
    "renderWatched",
    "renderSyncCenter",
    "shiftIsoDate",
    "applyDatePreset",
    "calculateReportPaidMetrics",
    "renderSimpleBarChart",
    "postJson",
    "showToast",
    "hideToast",
    "bindImeSearchInput",
    "bindWatchedCards",
    "isCollectionBusyError",
    "formatApiError",
  ].join(", ");
  vm.runInContext(source.replace(entry, `  globalThis.qa = { ${exports} };\n})();`), context);
  return {
    ...context.qa,
    node,
    nodes,
    requests,
    toasts,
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
