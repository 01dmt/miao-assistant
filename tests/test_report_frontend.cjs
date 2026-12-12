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

function app({ daily = [], hourly = [], sources = {} }) {
  const nodes = new Map();
  const node = (id) => {
    if (!nodes.has(id)) nodes.set(id, {
      innerHTML: "",
      handlers: {},
      querySelectorAll: () => [],
      addEventListener(event, handler) { this.handlers[event] = handler; },
    });
    return nodes.get(id);
  };
  let download;
  let pendingBlob;
  const noOp = () => {};
  const fixtures = {
    "/api/watched_daily": { link_daily_board: daily, date_range: { max_date: "2026-11-26" } },
    "/api/hourly": { ...sources, link_hourly_board: hourly, report_date: "2026-11-27" },
    "/api/watched": { items: [] },
  };
  const context = vm.createContext({
    Blob,
    URLSearchParams,
    URL: {
      createObjectURL(blob) { pendingBlob = blob; return "blob:report"; },
    },
    document: {
      getElementById: node,
      createElement: () => ({ click() { download = { name: this.download, blob: pendingBlob }; }, remove: noOp }),
      body: { append: noOp },
      addEventListener: noOp,
      querySelectorAll: () => [],
    },
    setTimeout: noOp,
    async fetch(url) {
      const endpoint = url.split("?")[0];
      assert.ok(Object.hasOwn(fixtures, endpoint), `Unexpected fetch: ${url}`);
      return { ok: true, json: async () => fixtures[endpoint] };
    },
  });
  const entry = "  init();\n})();";
  assert.ok(source.includes(entry));
  vm.runInContext(source.replace(entry, "  globalThis.qa = {state, renderWatchedDaily, renderWatched};\n})();"), context);
  return {
    ...context.qa,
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
      { date: "2026-11-26", metrics: { ...normal, ztc_roi: 99 } },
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
  assert.match(ui.html(), /推广 字段缺失/);
  assert.doesNotMatch(ui.html(), /99\.00|2026-11-19/);
  const csv = await ui.dailyCsv();
  assert.equal(csv.name, "日报_100000000001_近7天_2026-11-20_2026-11-26.csv");
  assert.equal(csv.rows.length, 7);
  const [normalRow, zeroRow, missingField, missingDay] = csv.rows;
  assert.deepEqual(
    ["商品 ID", "付费合计", "归因成交", "费比", "ROI", "直通车ROI", "人群ROI", "全站ROI"].map((key) => normalRow[key]),
    ["100000000001", "200.00", "500.00", "20.0%", "2.50", "4.00", "1.00", ""],
  );
  assert.deepEqual([zeroRow["费比"], zeroRow.ROI, zeroRow["直通车花费"]], ["0.0%", "", "0.00"]);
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
  const disjoint = { rank_window: "08:03 → 10:04", ad_window: "09:01 → 10:02", flow_window: "08:02 → 10:01" };
  const sample = { pay_amt: 1000, ztc_spend: 80, ztc_gmv: 250, ztc_roi: 3.12 };
  const ui = app({
    hourly: [link("100000000001", [
      { hour: "10:04", ...aligned, cumulative: normal, delta: sample },
      { hour: "11:00", missing: true, cumulative: {}, delta: {} },
      { hour: "12:00", ...disjoint, cumulative: normal, delta: sample },
    ])],
    sources: {
      item_hourly: [{
        hour: "10:04", prev_snapshot_at: "2026-11-27T08:03:27+08:00",
        snapshot_at: "2026-11-27T10:04:37+08:00",
      }],
    },
  });

  await ui.renderWatched();
  assert.match(ui.html(), /商品 截至 10:04 · 推广 截至 10:02 · 搜索 截至 10:01/);
  assert.match(ui.html(), /商品与推广窗口不同，费比留空/);
  assert.match(ui.html(), /2\.50x/);
  assert.match(ui.html(), /20\.0%/);
  assert.doesNotMatch(ui.html(), /导出当前表格|下载 CSV/);

  ui.state.hourlyMode = "delta";
  ui.state.hourlyPaidHour = "10:04";
  await ui.renderWatched();
  assert.match(ui.html(), /商品 08:03:27 → 10:04:37（跨整点） · 推广 08:03 → 10:04（跨整点） · 搜索 缺数据/);
  assert.match(ui.html(), /商品 缺数据 · 推广 缺数据 · 搜索 缺数据/);
  assert.match(ui.html(), /8\.0%/);
  assert.match(ui.html(), /3\.13x/);
  assert.doesNotMatch(ui.html(), /3\.12/);
});

test("decimal halfway rounding and signed revisions survive page and CSV", async () => {
  const ui = app({ daily: [link("100000000001", [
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
  const { rows: [tail, signed, missing] } = await ui.dailyCsv();
  assert.deepEqual([tail.ROI, tail["付费合计"], tail["费比"]], ["3.13", "0.30", "30.0%"]);
  assert.deepEqual([signed.ROI, signed["付费合计"], signed["费比"]], ["0.67", "-30.00", "-3.0%"]);
  assert.deepEqual([missing.ROI, missing["付费合计"], missing["费比"]], ["", "", ""]);
});
