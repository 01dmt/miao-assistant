const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const appSource = fs.readFileSync(path.join(__dirname, "../web/app.js"), "utf8");
const competitorsSource = fs.readFileSync(path.join(__dirname, "../web/competitors.js"), "utf8");
const styles = fs.readFileSync(path.join(__dirname, "../web/styles.css"), "utf8");

// ---------------------------------------------------------------------------
// Shared helpers
// ---------------------------------------------------------------------------
function jsonResponse(data, status = 200) {
  return { ok: status >= 200 && status < 300, status, json: async () => data };
}

function jsonTextResponse(data, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    text: async () => JSON.stringify(data),
  };
}

function makeStorage() {
  const store = new Map();
  return {
    getItem: (key) => (store.has(key) ? store.get(key) : null),
    setItem: (key, value) => { store.set(key, String(value)); },
    removeItem: (key) => { store.delete(key); },
    clear: () => store.clear(),
  };
}

function makeMockElement(id = "") {
  const listeners = new Map();
  const classes = new Set();
  let innerHtml = "";
  const el = {
    id,
    tagName: "",
    attrs: {},
    isConnected: true,
    get innerHTML() { return innerHtml; },
    set innerHTML(value) {
      innerHtml = String(value ?? "");
      el._hasDynamicHtml = true;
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
    parentNode: null,
    classList: {
      add(...names) { names.forEach((name) => classes.add(name)); },
      remove(...names) { names.forEach((name) => classes.delete(name)); },
      toggle(name, force) {
        if (force === undefined) {
          if (classes.has(name)) classes.delete(name);
          else classes.add(name);
        } else if (force) {
          classes.add(name);
        } else {
          classes.delete(name);
        }
      },
      contains: (name) => classes.has(name),
    },
    addEventListener(event, handler) {
      el.handlers[event] = handler;
      if (!listeners.has(event)) listeners.set(event, []);
      listeners.get(event).push(handler);
    },
    removeEventListener(event, handler) {
      const list = listeners.get(event) || [];
      const index = list.indexOf(handler);
      if (index >= 0) list.splice(index, 1);
    },
    dispatch(event, payload = {}) {
      const ev = {
        target: el,
        currentTarget: el,
        preventDefault() {},
        stopPropagation() {},
        ...(payload && typeof payload === "object" ? payload : {}),
      };
      for (const fn of (listeners.get(event) || [])) fn(ev);
    },
    click() { el.dispatch("click"); },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    contains() { return false; },
    getAttribute(name) {
      return Object.hasOwn(el.attrs || {}, name) ? el.attrs[name] : null;
    },
    setAttribute(name, value) { el.attrs[name] = String(value ?? ""); },
    removeAttribute(name) { delete el.attrs[name]; },
    closest() { return null; },
    matches() { return false; },
    getClientRects() { return [{}]; },
    focus() {},
    select() {},
    scrollIntoView() {},
    showModal() { el.open = true; },
    close() { el.open = false; },
    append(child) { el.children.push(child); },
    remove() { el.isConnected = false; },
  };
  return el;
}

function parseCsv(text) {
  const source = String(text ?? "").replace(/^\uFEFF/, "");
  const rows = [];
  let row = [];
  let cell = "";
  let inQuotes = false;
  for (let i = 0; i < source.length; i += 1) {
    const ch = source[i];
    if (inQuotes) {
      if (ch === '"') {
        if (source[i + 1] === '"') { cell += '"'; i += 1; } else inQuotes = false;
      } else {
        cell += ch;
      }
    } else if (ch === '"') {
      inQuotes = true;
    } else if (ch === ",") {
      row.push(cell);
      cell = "";
    } else if (ch === "\r" && source[i + 1] === "\n") {
      row.push(cell);
      rows.push(row);
      row = [];
      cell = "";
      i += 1;
    } else {
      cell += ch;
    }
  }
  if (cell || row.length) {
    row.push(cell);
    rows.push(row);
  }
  const [headers = [], ...body] = rows;
  return {
    headers,
    records: body.map((columns) => Object.fromEntries(headers.map((key, index) => [key, columns[index] ?? ""]))),
    rows: body,
  };
}

// ---------------------------------------------------------------------------
// app.js harness
// ---------------------------------------------------------------------------
function loadApp({ hourly = null, daily = null, watchedItems = [], fetchOverride = null } = {}) {
  const nodes = new Map();
  const node = (id) => {
    if (!nodes.has(id)) nodes.set(id, makeMockElement(id));
    return nodes.get(id);
  };
  const requests = [];
  const pendingTimers = [];
  let nextTimerId = 1;
  let lastBlob = null;
  let lastDownload = null;

  class MockBlob {
    constructor(parts, options) {
      this.parts = parts;
      this.type = options?.type || "";
      this.text = parts.map((part) => String(part)).join("");
    }
  }

  const mockUrl = {
    createObjectURL: (blob) => {
      lastBlob = blob;
      return "blob:mock";
    },
    revokeObjectURL: () => {},
  };

  const doc = {
    getElementById: (id) => node(id),
    createElement: (tag) => {
      const el = makeMockElement();
      el.tagName = String(tag || "").toUpperCase();
      if (el.tagName === "A") {
        el.click = () => { lastDownload = { name: el.download, blob: lastBlob }; };
      }
      return el;
    },
    querySelector: () => null,
    querySelectorAll: () => [],
    addEventListener() {},
    removeEventListener() {},
    activeElement: null,
    hidden: false,
    documentElement: { setAttribute() {}, getAttribute: () => null },
    body: { append() {} },
  };

  const context = vm.createContext({
    console,
    URL: mockUrl,
    URLSearchParams,
    Blob: MockBlob,
    AbortController: globalThis.AbortController,
    document: doc,
    window: {
      location: { hostname: "localhost" },
      addEventListener() {},
      removeEventListener() {},
      localStorage: makeStorage(),
      sessionStorage: makeStorage(),
    },
    localStorage: makeStorage(),
    sessionStorage: makeStorage(),
    navigator: {},
    confirm: () => true,
    alert() {},
    prompt: () => null,
    requestAnimationFrame: undefined,
    setTimeout(fn, ms = 0) {
      const id = nextTimerId++;
      if (typeof fn === "function" && ms === 0) fn();
      else if (typeof fn === "function") pendingTimers.push({ id, ms, fn });
      return id;
    },
    clearTimeout(id) {
      const index = pendingTimers.findIndex((timer) => timer.id === id);
      if (index >= 0) pendingTimers.splice(index, 1);
    },
    setInterval: () => 1,
    clearInterval: () => {},
    async fetch(url) {
      const endpoint = String(url).split("?")[0];
      const parsedUrl = new URL(`http://localhost${url}`);
      requests.push({ url: String(url), endpoint, params: Object.fromEntries(parsedUrl.searchParams) });
      if (fetchOverride) {
        const custom = await fetchOverride({ url: String(url), endpoint, params: Object.fromEntries(parsedUrl.searchParams) });
        if (custom) return custom;
      }
      if (endpoint === "/api/hourly") return jsonResponse(hourly || { report_date: "2026-12-27", link_hourly_board: [] });
      if (endpoint === "/api/watched_daily") {
        return jsonResponse(daily || { date_range: { max_date: "2026-12-27" }, link_daily_board: [] });
      }
      if (endpoint === "/api/watched") return jsonResponse({ items: watchedItems, candidates: [] });
      if (endpoint === "/api/auth/sources") return jsonResponse({ platform: "macos", shops: [] });
      return jsonResponse({});
    },
  });

  const entry = "  init();\n})();";
  const exportsList = [
    "state", "renderWatched", "renderWatchedDaily", "renderMarketRankCell",
    "marketRankCsvValue", "downloadDailyTable", "isNum",
  ].join(", ");
  vm.runInContext(appSource.replace(entry, `  globalThis.qa = { ${exportsList} };\n})();`), context);
  const qa = context.qa;
  qa.state.shop = "测试店";
  qa.html = () => node("viewRoot").innerHTML;
  qa.dailyCsv = async () => {
    node("exportDailyTableBtn").handlers.click();
    assert.ok(lastDownload, "export button should trigger a CSV download");
    return parseCsv(lastDownload.blob.text);
  };
  qa.requests = requests;
  qa.node = node;
  return qa;
}

const hourlyLink = (item_id, rows) => ({ item_id, title: `商品 ${item_id}`, alias: "", rows });
const dailyLink = (item_id, rows) => ({ item_id, title: `商品 ${item_id}`, alias: "", rows });

const hourlyFixture = {
  report_date: "2026-12-27",
  available_dates: ["2026-12-27"],
  flow_hourly: [],
  alerts: [],
  thresholds: {},
  item_hourly: [],
  ad_hourly: [],
  link_hourly_board: [hourlyLink("1001", [
    {
      hour: "10:00",
      cumulative: { pay_amt: 1000, uv: 100, pay_units: 10, pay_buyers: 8 },
      delta: { pay_amt: 100, uv: 10 },
      market_rank: 31,
      market_rank_status: "ranked",
      market_rank_delta: 4,
      market_rank_cate_name: "连衣裙",
      market_rank_update_time: "2026-12-27 10:00",
      market_rank_error: "",
    },
    {
      hour: "11:00",
      cumulative: { pay_amt: 1200, uv: 120, pay_units: 12, pay_buyers: 9 },
      delta: { pay_amt: 200, uv: 20 },
      market_rank: 27,
      market_rank_status: "ranked",
      market_rank_delta: -4,
      market_rank_cate_name: "连衣裙",
      market_rank_update_time: "2026-12-27 11:00",
      market_rank_error: "",
    },
    {
      hour: "12:00",
      cumulative: { pay_amt: 1300, uv: 130 },
      delta: { pay_amt: 100, uv: 10 },
      market_rank: null,
      market_rank_status: "unranked",
      market_rank_delta: null,
      market_rank_cate_name: "连衣裙",
      market_rank_update_time: "2026-12-27 12:00",
      market_rank_error: "",
    },
    {
      hour: "13:00",
      cumulative: { pay_amt: 1400, uv: 140 },
      delta: { pay_amt: 100, uv: 10 },
      market_rank: null,
      market_rank_status: "timeout",
      market_rank_delta: null,
      market_rank_cate_name: "连衣裙",
      market_rank_update_time: "",
      market_rank_error: "生意参谋榜单排名查询超时",
    },
    {
      hour: "14:00",
      cumulative: { pay_amt: 1500, uv: 150 },
      delta: { pay_amt: 100, uv: 10 },
      market_rank: null,
      market_rank_status: "not_authorized",
      market_rank_delta: null,
      market_rank_cate_name: "",
      market_rank_update_time: "",
      market_rank_error: "类目无市场排行权限",
    },
    {
      hour: "15:00",
      cumulative: { pay_amt: 1600, uv: 160 },
      delta: { pay_amt: 100, uv: 10 },
    },
  ])],
};

const dailyFixture = {
  date_range: { max_date: "2026-12-27" },
  missing_daily_dates: [],
  link_daily_board: [dailyLink("1001", [
    {
      date: "2026-12-21",
      metrics: {
        pay_amt: 1000, uv: 100, pay_units: 10, pay_buyers: 8,
        market_rank: 53, market_rank_status: "ranked", market_rank_cqc: 3,
        market_rank_cate_name: "连衣裙", market_rank_error: "",
      },
    },
    {
      date: "2026-12-22",
      metrics: {
        pay_amt: 1000, uv: 100,
        market_rank: null, market_rank_status: "unranked", market_rank_cqc: null,
        market_rank_cate_name: "连衣裙", market_rank_error: "",
      },
    },
    {
      date: "2026-12-23",
      metrics: {
        pay_amt: 1000, uv: 100,
        market_rank: null, market_rank_status: "timeout", market_rank_cqc: null,
        market_rank_cate_name: "", market_rank_error: "生意参谋榜单排名查询超时",
      },
    },
    {
      date: "2026-12-24",
      metrics: {
        pay_amt: 1000, uv: 100,
        market_rank: null, market_rank_status: "not_authorized", market_rank_cqc: null,
        market_rank_cate_name: "", market_rank_error: "类目无市场排行权限",
      },
    },
    {
      date: "2026-12-25",
      metrics: {
        pay_amt: 1000, uv: 100,
        market_rank: 20, market_rank_status: "ranked", market_rank_cqc: -2,
        market_rank_cate_name: "连衣裙", market_rank_error: "",
      },
    },
  ])],
};

function rowByHour(html, hour) {
  return html.match(new RegExp(`<tr[^>]*>\\s*<td[^>]*><strong>${hour}</strong>[\\s\\S]+?</tr>`))?.[0] || "";
}

function rowByDate(html, date) {
  return html.match(new RegExp(`<tr[^>]*>\\s*<td[^>]*><strong>${date}</strong>[\\s\\S]+?</tr>`))?.[0] || "";
}

// ---------------------------------------------------------------------------
// app.js tests
// ---------------------------------------------------------------------------
test("renderMarketRankCell formats ranked, unranked, timeout, unavailable and missing states", () => {
  const qa = loadApp();
  const render = qa.renderMarketRankCell;

  const rankedUp = render(31, "ranked", 4, { cateName: "连衣裙", updateTime: "2026-12-27 10:00" });
  assert.match(rankedUp, /<strong>#31<\/strong>/);
  assert.match(rankedUp, /<span class="rank-delta is-up">↑4<\/span>/);
  assert.match(rankedUp, /title="类目：连衣裙 · 更新：2026-12-27 10:00"/);

  const rankedDown = render(27, "ranked", -4);
  assert.match(rankedDown, /<strong>#27<\/strong>/);
  assert.match(rankedDown, /<span class="rank-delta is-down">↓4<\/span>/);

  const flat = render(27, "ranked", 0);
  assert.match(flat, /<strong>#27<\/strong>/);
  assert.doesNotMatch(flat, /rank-delta/);
  assert.doesNotMatch(render(27, "ranked", null), /rank-delta/);

  assert.equal(render(null, "unranked", null), '<span class="rank-unranked" title="未进入类目 Top 300">-</span>');
  assert.equal(render(null, "timeout", null), '<span class="badge red rank-timeout" title="生意参谋榜单排名查询超时">超时</span>');
  assert.equal(
    render(null, "timeout", null, { error: "自定义<超时>" }),
    '<span class="badge red rank-timeout" title="自定义&lt;超时&gt;">超时</span>',
  );
  assert.equal(render(null, "not_authorized", null), '<span class="rank-unranked" title="类目无市场排行权限">-</span>');
  assert.equal(render(null, "no_category", null), '<span class="rank-unranked" title="未识别类目">-</span>');
  assert.equal(render(null, "unavailable", null), '<span class="rank-unranked" title="生意参谋未登录">-</span>');
  assert.equal(render(null, "no_category", null, { error: "接口返回错误" }), '<span class="rank-unranked" title="接口返回错误">-</span>');
  assert.equal(render(null, "missing", null), '<span style="color:var(--muted);">—</span>');
  assert.equal(render(undefined, undefined, undefined), '<span style="color:var(--muted);">—</span>');

  const errorState = render(null, "error", null, { error: "接口超时" });
  assert.match(errorState, /class="badge red rank-error"/);
  assert.match(errorState, />异常</);
  assert.match(errorState, /title="接口超时"/);
});

test("hourly report renders the 榜单排名 column right after 整点 and maps every market rank state", async () => {
  const qa = loadApp({ hourly: hourlyFixture, watchedItems: [{ item_id: "1001", title: "连衣裙" }] });
  await qa.renderWatched();
  const html = qa.html();

  assert.match(
    html,
    /<th>整点<\/th>\s*<th class="num" title="生意参谋实时类目交易总量榜（不限价格·全部店铺·Top 300；未上榜显示 -）">榜单排名<\/th>\s*<th class="num col-group-start">成交金额<\/th>/,
  );

  const upRow = rowByHour(html, "10:00");
  assert.match(upRow, /<strong>#31<\/strong>/);
  assert.match(upRow, /<span class="rank-delta is-up">↑4<\/span>/);
  assert.match(upRow, /title="类目：连衣裙 · 更新：2026-12-27 10:00"/);

  const downRow = rowByHour(html, "11:00");
  assert.match(downRow, /<strong>#27<\/strong>/);
  assert.match(downRow, /<span class="rank-delta is-down">↓4<\/span>/);

  assert.match(rowByHour(html, "12:00"), /<span class="rank-unranked" title="未进入类目 Top 300">-<\/span>/);
  assert.match(
    rowByHour(html, "13:00"),
    /<span class="badge red rank-timeout" title="生意参谋榜单排名查询超时">超时<\/span>/,
  );
  assert.match(rowByHour(html, "14:00"), /<span class="rank-unranked" title="类目无市场排行权限">-<\/span>/);
  assert.match(rowByHour(html, "15:00"), /<span style="color:var\(--muted\);">—<\/span>/);
});

test("hourly empty state keeps the widened 16-column colspan", async () => {
  const qa = loadApp({
    hourly: {
      report_date: "2026-12-27",
      available_dates: ["2026-12-27"],
      flow_hourly: [],
      alerts: [],
      thresholds: {},
      item_hourly: [],
      ad_hourly: [],
      link_hourly_board: [hourlyLink("1001", [])],
    },
    watchedItems: [{ item_id: "1001", title: "连衣裙" }],
  });
  await qa.renderWatched();
  assert.match(qa.html(), /colspan="16"/);
});

test("daily report renders the 榜单排名 column right after 日期 with deltas and fallbacks", async () => {
  const qa = loadApp({ daily: dailyFixture, watchedItems: [{ item_id: "1001", title: "连衣裙" }] });
  qa.state.dailyRangeDays = "7";
  qa.state.dailyPaidDate = "2026-12-25";
  await qa.renderWatchedDaily();
  const html = qa.html();

  assert.match(
    html,
    /<th>日期<\/th>\s*<th class="num" title="生意参谋离线类目交易总量日榜（不限价格·全部店铺·Top 300；未上榜显示 -）">榜单排名<\/th>\s*<th class="num col-group-start">成交金额<\/th>/,
  );

  const rankedUp = rowByDate(html, "2026-12-21");
  assert.match(rankedUp, /<strong>#53<\/strong>/);
  assert.match(rankedUp, /<span class="rank-delta is-up">↑3<\/span>/);

  assert.match(rowByDate(html, "2026-12-22"), /<span class="rank-unranked" title="未进入类目 Top 300">-<\/span>/);
  assert.match(
    rowByDate(html, "2026-12-23"),
    /<span class="badge red rank-timeout" title="生意参谋榜单排名查询超时">超时<\/span>/,
  );
  assert.match(rowByDate(html, "2026-12-24"), /<span class="rank-unranked" title="类目无市场排行权限">-<\/span>/);

  const rankedDown = rowByDate(html, "2026-12-25");
  assert.match(rankedDown, /<strong>#20<\/strong>/);
  assert.match(rankedDown, /<span class="rank-delta is-down">↓2<\/span>/);

  // Days without a settled row (2026-12-26 / 2026-12-27) fall back to an em dash.
  assert.match(rowByDate(html, "2026-12-26"), /<span style="color:var\(--muted\);">—<\/span>/);
  assert.match(rowByDate(html, "2026-12-27"), /<span style="color:var\(--muted\);">—<\/span>/);
});

test("daily empty state keeps the widened 19-column colspan", async () => {
  const qa = loadApp({
    daily: {
      date_range: { max_date: "2026-12-27" },
      missing_daily_dates: [],
      link_daily_board: [dailyLink("1001", [])],
    },
    watchedItems: [{ item_id: "1001", title: "连衣裙" }],
  });
  qa.state.dailyRangeDays = "all";
  await qa.renderWatchedDaily();
  assert.match(qa.html(), /colspan="19"/);
});

test("daily CSV export adds 榜单排名 right after 日期 with ranked/unranked/timeout/blank values", async () => {
  const qa = loadApp({ daily: dailyFixture, watchedItems: [{ item_id: "1001", title: "连衣裙" }] });
  qa.state.dailyRangeDays = "7";
  qa.state.dailyPaidDate = "2026-12-25";
  await qa.renderWatchedDaily();
  const csv = await qa.dailyCsv();

  assert.equal(csv.headers[0], "日期");
  assert.equal(csv.headers[1], "榜单排名");
  assert.equal(csv.headers[2], "成交金额");

  const byDate = Object.fromEntries(csv.records.map((record) => [record["日期"], record]));
  assert.equal(byDate["2026-12-21"]["榜单排名"], "53");
  assert.equal(byDate["2026-12-22"]["榜单排名"], "-");
  assert.equal(byDate["2026-12-23"]["榜单排名"], "超时");
  assert.equal(byDate["2026-12-24"]["榜单排名"], "");
  assert.equal(byDate["2026-12-25"]["榜单排名"], "20");
  assert.equal(byDate["2026-12-26"]["榜单排名"], "");
  assert.equal(byDate["2026-12-27"]["榜单排名"], "");
});

test("marketRankCsvValue rounds numeric ranks and ignores non-ranked statuses", () => {
  const qa = loadApp();
  assert.equal(qa.marketRankCsvValue({ market_rank: 53.4, market_rank_status: "ranked" }), 53);
  assert.equal(qa.marketRankCsvValue({ market_rank: "31", market_rank_status: "ranked" }), 31);
  assert.equal(qa.marketRankCsvValue({ market_rank: null, market_rank_status: "ranked" }), "");
  assert.equal(qa.marketRankCsvValue({ market_rank: null, market_rank_status: "unranked" }), "-");
  assert.equal(qa.marketRankCsvValue({ market_rank: null, market_rank_status: "timeout" }), "超时");
  assert.equal(qa.marketRankCsvValue({ market_rank: 20, market_rank_status: "not_authorized" }), "");
  assert.equal(qa.marketRankCsvValue({}), "");
  assert.equal(qa.marketRankCsvValue(undefined), "");
});

// ---------------------------------------------------------------------------
// competitors.js harness
// ---------------------------------------------------------------------------
function loadCompetitors({ fetchHandler = null } = {}) {
  const requests = [];
  const toasts = [];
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
    Element: function Element() {},
    document: {
      getElementById: () => null,
      createElement: () => makeMockElement(),
      body: { append() {} },
      addEventListener() {},
      removeEventListener() {},
      activeElement: null,
      hidden: false,
      querySelector: () => null,
      querySelectorAll: () => [],
    },
    window: { location: { hostname: "localhost" } },
    navigator: {},
    async fetch(url, init = {}) {
      const method = init.method || "GET";
      const endpoint = String(url).split("?")[0];
      const body = init.body ? JSON.parse(init.body) : undefined;
      requests.push({ url: String(url), endpoint, method, body });
      if (fetchHandler) {
        const custom = await fetchHandler({ url: String(url), endpoint, method, body, requests });
        if (custom) return custom;
      }
      return jsonTextResponse({ error: "unexpected request", code: "not_found" }, 404);
    },
  });
  vm.runInContext(competitorsSource, context);
  const api = context.MiaoCompetitors;
  const root = makeMockElement("compRoot");
  const host = { isActive: () => true, showToast: (message, type) => toasts.push({ message, type }) };
  api.setRoot({ ...host, root });
  api.state.active = true;
  return { api, root, host: { ...host, root }, requests, toasts };
}

function mountDetail(api, item, history = []) {
  api.state.items = [item];
  api.state.selectedId = item.item_id;
  api.state.detail = { item, history };
  api.state.screen = "detail";
  api.state.loading = false;
  api.state.listError = "";
  api.state.detailError = "";
  api.paint();
}

const baseCompetitor = {
  item_id: "1001",
  url: "https://item.taobao.com/item.htm?id=1001",
  label: "竞品 A",
  latest: {
    snapshot_id: "s1",
    captured_at: "2026-12-27T10:00:00+08:00",
    title: "连衣裙",
    main_images_1x1: [],
    main_images_3x4: [],
    skus: [],
    missing: [],
  },
};

const rankedMarketRank = {
  status: "ranked",
  rank: 27,
  cate_id: "50012345",
  cate_name: "连衣裙",
  update_time: "2026-12-27 10:00",
  pay_byr_cnt: "1200",
  uv: "8000",
  error: "",
  checked_at: "2026-12-27T10:05:00+08:00",
};

test("competitor normalization preserves cate_id, cate_name and market_rank on items and snapshots", () => {
  const { api } = loadCompetitors();
  const item = api.normalizeItem({
    ...baseCompetitor,
    cate_id: "50012345",
    cate_name: "连衣裙",
    market_rank: rankedMarketRank,
    latest: { ...baseCompetitor.latest, market_rank: rankedMarketRank },
  });
  assert.equal(item.cate_id, "50012345");
  assert.equal(item.cate_name, "连衣裙");
  assert.equal(item.market_rank.status, "ranked");
  assert.equal(item.market_rank.rank, 27);
  assert.equal(item.market_rank.cate_id, "50012345");
  assert.equal(item.market_rank.pay_byr_cnt, "1200");
  assert.equal(item.market_rank.uv, "8000");
  assert.equal(item.market_rank.checked_at, "2026-12-27T10:05:00+08:00");
  assert.equal(item.latest.market_rank.rank, 27);
  assert.equal(item.latest.market_rank.cate_name, "连衣裙");

  const bare = api.normalizeItem({ item_id: "1002" });
  assert.equal(bare.market_rank, null);
  assert.equal(bare.cate_id, "");
  assert.equal(bare.cate_name, "");
  assert.equal(api.normalizeMarketRank(null), null);
  assert.equal(api.normalizeMarketRank("ranked"), null);
  assert.equal(api.normalizeMarketRank([]), null);
  const unranked = api.normalizeMarketRank({ status: "unranked", rank: 0, error: "未进入" });
  assert.equal(unranked.status, "unranked");
  assert.equal(unranked.rank, null);
  assert.equal(unranked.error, "未进入");
});

test("competitor list card renders rank pills for ranked, unranked, timeout and unavailable states", () => {
  const { api } = loadCompetitors();

  const ranked = api.buildItemCard(api.normalizeItem({
    ...baseCompetitor,
    market_rank: rankedMarketRank,
  }));
  const rankedMeta = ranked.match(/<div class="comp-card-meta-bar">[\s\S]*?<\/div>/)?.[0] || "";
  assert.match(rankedMeta, /ID 1001<\/button>[\s\S]*?<span class="comp-rank-pill is-ranked"[^>]*>连衣裙类目 #27<\/span>/);
  assert.match(rankedMeta, /title="生意参谋类目交易总量榜（实时 Top 300） · 类目 连衣裙 · 更新 2026-12-27 10:00"/);

  const unranked = api.buildItemCard(api.normalizeItem({
    ...baseCompetitor,
    market_rank: { status: "unranked", rank: null, cate_name: "连衣裙" },
  }));
  assert.match(unranked, /<span class="comp-rank-pill is-unranked" title="未进入类目实时 Top 300">连衣裙类目 #未上榜<\/span>/);

  const timeout = api.buildItemCard(api.normalizeItem({
    ...baseCompetitor,
    market_rank: { status: "timeout", rank: null, error: "生意参谋榜单排名查询超时" },
  }));
  assert.match(timeout, /<span class="badge red comp-rank-pill is-timeout" title="生意参谋榜单排名查询超时">榜单超时<\/span>/);

  const noAuth = api.buildItemCard(api.normalizeItem({
    ...baseCompetitor,
    market_rank: { status: "not_authorized", rank: null, error: "类目无市场排行权限" },
  }));
  assert.match(noAuth, /<button type="button" class="comp-rank-pill is-not-authorized" data-comp-refresh-rank="1001"[^>]*>未开通此类目<\/button>/);

  const missing = api.buildItemCard(api.normalizeItem({ ...baseCompetitor, market_rank: null }));
  assert.match(missing, /<span class="comp-rank-pill is-unranked" title="尚未识别类目，暂无榜单排名">榜单 -<\/span>/);
  assert.doesNotMatch(missing, /comp-rank-pill is-ranked/);
});

test("cleared or changed category honors item.market_rank null and never shows the old snapshot rank as current", () => {
  const staleSnapshotRank = {
    status: "ranked",
    rank: 8,
    cate_id: "50002889",
    cate_name: "连衣裙",
    update_time: "2026-12-27 10:00",
  };
  const cases = [
    { cate_id: "", cate_name: "" },
    { cate_id: "350213", cate_name: "女装/衬衫" },
  ];
  for (const { cate_id, cate_name } of cases) {
    const { api, root } = loadCompetitors();
    const item = api.normalizeItem({
      ...baseCompetitor,
      cate_id,
      cate_name,
      market_rank: null,
      latest: { ...baseCompetitor.latest, market_rank: staleSnapshotRank },
    });

    assert.equal(item.market_rank, null);
    assert.equal(item.market_rank_provided, true);
    assert.equal(item.latest.market_rank.rank, 8);
    assert.equal(api.itemMarketRank(item), null);

    const pill = api.marketRankPill(item);
    assert.doesNotMatch(pill, /#8/);
    assert.match(pill, /榜单 -/);
    assert.match(
      pill,
      cate_id
        ? /title="当前类目尚未查询榜单排名"/
        : /title="尚未识别类目，暂无榜单排名"/,
    );

    const card = api.buildItemCard(item);
    assert.doesNotMatch(card, /#8/);
    assert.match(card, /<span class="comp-rank-pill is-unranked"[^>]*>榜单 -<\/span>/);

    mountDetail(api, item);
    const detail = root.innerHTML;
    assert.doesNotMatch(detail, /#8/);
    assert.match(detail, /<span class="badge comp-rank-status">未获取<\/span>/);
    assert.match(detail, /<span class="comp-rank-missing"[^>]*>-<\/span>/);
    if (cate_id) {
      assert.match(detail, /类目 ID <span class="comp-rank-cate-id">350213<\/span>/);
      assert.match(detail, /title="当前类目尚未查询榜单排名">-<\/span>/);
    } else {
      assert.match(detail, /尚未识别类目，可填写类目 ID 后刷新排名/);
      assert.match(detail, /title="尚未识别类目，填写类目 ID 后可查询榜单排名">-<\/span>/);
      assert.match(detail, /<details class="comp-rank-cate-edit" open>/);
    }

    // Snapshot history keeps the historical rank untouched.
    assert.match(
      api.buildCollectionDetails(item.latest),
      /<th scope="row">市场榜单<\/th>\s*<td><span class="badge green">已上榜<\/span><\/td>\s*<td>#8<\/td>/,
    );
    api.state.history = [item.latest];
    api.state.detail = { item, history: [item.latest] };
    api.state.detailLoadedFor = item.item_id;
    api.state.screen = "history";
    api.paint();
    assert.match(root.innerHTML, /<td>#8<\/td>/);
    assert.match(root.innerHTML, /<span class="badge green">已上榜<\/span>/);
  }
});

test("merging an item with explicit market_rank null clears a previously cached rank and category", () => {
  const { api, root } = loadCompetitors();
  const oldItem = api.normalizeItem({
    ...baseCompetitor,
    cate_id: "50002889",
    cate_name: "连衣裙",
    market_rank: { status: "ranked", rank: 27, cate_id: "50002889", cate_name: "连衣裙", update_time: "2026-12-27 10:00" },
    latest: { ...baseCompetitor.latest, market_rank: { status: "ranked", rank: 8, cate_id: "50002889" } },
  });
  api.state.items = [oldItem];
  api.state.selectedId = oldItem.item_id;
  api.state.detail = { item: oldItem, history: [] };
  api.state.screen = "detail";

  api.mergeItem(api.normalizeItem({
    ...baseCompetitor,
    cate_id: "350213",
    cate_name: "",
    market_rank: null,
    latest: { ...baseCompetitor.latest, market_rank: { status: "ranked", rank: 8, cate_id: "50002889" } },
  }));
  assert.equal(api.state.items[0].cate_id, "350213");
  assert.equal(api.state.items[0].cate_name, "");
  assert.equal(api.state.items[0].market_rank, null);
  assert.equal(api.itemMarketRank(api.state.items[0]), null);
  assert.equal(api.state.items[0].latest.market_rank.rank, 8);
  assert.doesNotMatch(api.buildItemCard(api.state.items[0]), /#8/);
  api.paint();
  assert.doesNotMatch(root.innerHTML, /#8|#27/);

  api.mergeItem(api.normalizeItem({
    ...baseCompetitor,
    cate_id: "",
    cate_name: "",
    market_rank: null,
    latest: { ...baseCompetitor.latest, market_rank: { status: "ranked", rank: 8, cate_id: "50002889" } },
  }));
  assert.equal(api.state.items[0].cate_id, "");
  assert.equal(api.state.items[0].cate_name, "");
  assert.equal(api.itemMarketRank(api.state.items[0]), null);
  api.paint();
  assert.doesNotMatch(root.innerHTML, /#8/);
});

test("refresh rank response with explicit market_rank null clears the stale current rank", async () => {
  const { api, root, toasts } = loadCompetitors({
    fetchHandler: ({ endpoint, method }) => (
      endpoint === "/api/competitors/rank" && method === "POST"
        ? jsonTextResponse({
          ok: true,
          item_id: "1001",
          market_rank: null,
          item: {
            ...baseCompetitor,
            cate_id: "350213",
            cate_name: "女装/衬衫",
            market_rank: null,
            latest: { ...baseCompetitor.latest, market_rank: { status: "ranked", rank: 8, cate_id: "50002889" } },
          },
        })
        : null
    ),
  });
  const item = api.normalizeItem({
    ...baseCompetitor,
    cate_id: "50002889",
    cate_name: "连衣裙",
    market_rank: { ...rankedMarketRank, cate_id: "50002889" },
    latest: { ...baseCompetitor.latest, market_rank: { status: "ranked", rank: 8, cate_id: "50002889" } },
  });
  mountDetail(api, item);

  await api.refreshMarketRank("1001");

  assert.equal(api.state.items[0].cate_id, "350213");
  assert.equal(api.state.items[0].market_rank, null);
  assert.equal(api.itemMarketRank(api.state.items[0]), null);
  assert.doesNotMatch(root.innerHTML, /#8|#27/);
  assert.match(root.innerHTML, /<span class="badge comp-rank-status">未获取<\/span>/);
  assert.match(api.marketRankPill(api.state.items[0]), /榜单 -/);
  assert.equal(toasts.at(-1).type, "success");
});

test("detail panel prefixes the checked_at fallback with 检测 and keeps 更新 for update_time", () => {
  const { api, root } = loadCompetitors();
  const checkedOnly = api.normalizeItem({
    ...baseCompetitor,
    cate_id: "50002889",
    cate_name: "连衣裙",
    market_rank: {
      status: "ranked",
      rank: 12,
      cate_id: "50002889",
      cate_name: "连衣裙",
      update_time: "",
      checked_at: "2026-12-27 10:05",
    },
  });
  mountDetail(api, checkedOnly);
  assert.match(root.innerHTML, /检测 2026-12-27 10:05/);
  assert.doesNotMatch(root.innerHTML, /更新 2026-12-27 10:05/);
  assert.match(api.marketRankPill(checkedOnly), /检测 2026-12-27 10:05/);

  const withUpdate = api.normalizeItem({
    ...baseCompetitor,
    cate_id: "50002889",
    cate_name: "连衣裙",
    market_rank: {
      status: "ranked",
      rank: 12,
      cate_id: "50002889",
      cate_name: "连衣裙",
      update_time: "2026-12-27 10:00",
      checked_at: "2026-12-27 10:05",
    },
  });
  mountDetail(api, withUpdate);
  assert.match(root.innerHTML, /更新 2026-12-27 10:00/);
  assert.doesNotMatch(root.innerHTML, /检测 2026-12-27 10:05/);
});

test("competitor detail renders the market rank panel, refresh button, category editor and metrics", () => {
  const { api, root } = loadCompetitors();
  const item = api.normalizeItem({
    ...baseCompetitor,
    cate_id: "50012345",
    cate_name: "连衣裙",
    market_rank: rankedMarketRank,
  });
  mountDetail(api, item);
  const html = root.innerHTML;

  assert.match(html, /<h3>市场榜单排名<\/h3>/);
  assert.match(html, /data-comp-rank-panel="1001"/);
  assert.match(html, /<strong class="comp-rank-value">#27<\/strong>/);
  assert.match(html, /<span class="badge green comp-rank-status">已上榜<\/span>/);
  assert.match(html, /data-comp-refresh-rank="1001"/);
  assert.match(html, />刷新排名<\/button>/);
  assert.match(html, /类目 连衣裙/);
  assert.match(html, /类目 ID <span class="comp-rank-cate-id">50012345<\/span>/);
  assert.match(html, /更新 2026-12-27 10:00/);
  assert.match(html, /支付买家 1200/);
  assert.match(html, /访客 8000/);
  assert.match(html, /data-comp-cate-form="1001"/);
  assert.match(html, /value="50012345"[^>]*data-comp-cate-input="1001"/);
  assert.match(html, /<summary>修改类目 ID<\/summary>/);
  assert.doesNotMatch(html, /comp-alert is-error/);
});

test("competitor detail renders an explicit timeout alert when item.market_rank is timed out", () => {
  const { api, root } = loadCompetitors();
  const item = api.normalizeItem({
    ...baseCompetitor,
    market_rank: { ...rankedMarketRank, status: "timeout", rank: null, error: "生意参谋榜单排名查询超时" },
  });
  mountDetail(api, item);
  const html = root.innerHTML;

  assert.match(
    html,
    /<div class="comp-alert is-error comp-rank-alert" role="alert"><span>生意参谋榜单排名查询超时<\/span><\/div>/,
  );
  assert.match(html, /<span class="badge red comp-rank-timeout">超时<\/span>/);
  assert.match(html, /<span class="badge red comp-rank-status">超时<\/span>/);
});

test("competitor refresh rank shows loading state, posts item_id and updates the local item on success", async () => {
  let respond;
  const pending = new Promise((resolve) => { respond = resolve; });
  const { api, root, requests, toasts } = loadCompetitors({
    fetchHandler: ({ endpoint, method }) => (
      endpoint === "/api/competitors/rank" && method === "POST" ? pending : null
    ),
  });
  const item = api.normalizeItem({
    ...baseCompetitor,
    cate_id: "50012345",
    market_rank: { status: "missing", rank: null, cate_id: "50012345", cate_name: "连衣裙" },
  });
  mountDetail(api, item);

  const running = api.refreshMarketRank("1001");
  assert.match(root.innerHTML, /刷新中\.\.\./);
  assert.match(root.innerHTML, /data-comp-refresh-rank="1001"[^>]*disabled/);

  respond(jsonTextResponse({
    ok: true,
    item_id: "1001",
    market_rank: { ...rankedMarketRank, update_time: "2026-12-27 11:00" },
  }));
  await running;

  const rankRequest = requests.find((request) => request.endpoint === "/api/competitors/rank");
  assert.ok(rankRequest);
  assert.equal(rankRequest.method, "POST");
  assert.deepEqual(rankRequest.body, { item_id: "1001" });
  assert.equal(api.state.items[0].market_rank.status, "ranked");
  assert.equal(api.state.items[0].market_rank.rank, 27);
  assert.match(root.innerHTML, /<strong class="comp-rank-value">#27<\/strong>/);
  assert.match(root.innerHTML, />刷新排名<\/button>/);
  assert.equal(toasts.at(-1).type, "success");
  assert.match(toasts.at(-1).message, /榜单排名已刷新：#27/);
});

test("competitor refresh rank turns a 504 rank_timeout into a timeout alert and pill state", async () => {
  const timeoutPayload = {
    ok: false,
    code: "rank_timeout",
    error: "生意参谋榜单排名查询超时",
    item_id: "1001",
    market_rank: {
      status: "timeout",
      rank: null,
      cate_id: "50012345",
      cate_name: "连衣裙",
      update_time: "",
      pay_byr_cnt: "",
      uv: "",
      error: "生意参谋榜单排名查询超时",
      checked_at: "2026-12-27T11:00:00+08:00",
    },
  };
  const { api, root, toasts } = loadCompetitors({
    fetchHandler: ({ endpoint, method }) => (
      endpoint === "/api/competitors/rank" && method === "POST"
        ? jsonTextResponse(timeoutPayload, 504) : null
    ),
  });
  const item = api.normalizeItem({
    ...baseCompetitor,
    cate_id: "50012345",
    cate_name: "连衣裙",
    market_rank: rankedMarketRank,
  });
  mountDetail(api, item);

  await api.refreshMarketRank("1001");

  assert.equal(api.state.items[0].market_rank.status, "timeout");
  assert.equal(api.state.rankErrors["1001"], "生意参谋榜单排名查询超时");
  const html = root.innerHTML;
  assert.match(
    html,
    /<div class="comp-alert is-error comp-rank-alert" role="alert"><span>生意参谋榜单排名查询超时<\/span><\/div>/,
  );
  assert.match(html, /<span class="badge red comp-rank-timeout">超时<\/span>/);
  assert.match(html, /<span class="badge red comp-rank-status">超时<\/span>/);
  assert.match(api.marketRankPill(api.state.items[0]), /<span class="badge red comp-rank-pill is-timeout"[^>]*>榜单超时<\/span>/);
  assert.equal(toasts.at(-1).type, "error");
  assert.equal(toasts.at(-1).message, "生意参谋榜单排名查询超时");
});

test("competitor refresh rank falls back to a timeout state even when the 504 body has no market_rank", async () => {
  const { api, root } = loadCompetitors({
    fetchHandler: ({ endpoint, method }) => (
      endpoint === "/api/competitors/rank" && method === "POST"
        ? jsonTextResponse({ ok: false, code: "rank_timeout", error: "生意参谋榜单排名查询超时", item_id: "1001" }, 504)
        : null
    ),
  });
  const item = api.normalizeItem({ ...baseCompetitor, market_rank: rankedMarketRank });
  mountDetail(api, item);

  await api.refreshMarketRank("1001");

  assert.equal(api.state.items[0].market_rank.status, "timeout");
  assert.equal(api.state.items[0].market_rank.rank, null);
  assert.match(api.state.items[0].market_rank.error, /生意参谋榜单排名查询超时/);
  assert.match(root.innerHTML, /comp-alert is-error comp-rank-alert" role="alert"/);
  assert.match(root.innerHTML, /生意参谋榜单排名查询超时/);
});

test("competitor refresh rank reports generic failures as an alert without hiding the error", async () => {
  const { api, root } = loadCompetitors({
    fetchHandler: ({ endpoint, method }) => (
      endpoint === "/api/competitors/rank" && method === "POST"
        ? jsonTextResponse({ ok: false, code: "internal_error", error: "榜单服务异常" }, 500)
        : null
    ),
  });
  const item = api.normalizeItem({ ...baseCompetitor, market_rank: rankedMarketRank });
  mountDetail(api, item);

  await api.refreshMarketRank("1001");

  assert.equal(api.state.items[0].market_rank.status, "error");
  assert.match(api.state.rankErrors["1001"], /榜单服务异常/);
  assert.match(root.innerHTML, /role="alert"/);
  assert.match(root.innerHTML, /榜单服务异常/);
});

test("competitor category ID editor posts item_id + cate_id and updates the panel", async () => {
  const { api, root, requests, toasts } = loadCompetitors({
    fetchHandler: ({ endpoint, method, body }) => (
      endpoint === "/api/competitors/item" && method === "POST"
        ? jsonTextResponse({
          item: {
            ...baseCompetitor,
            cate_id: body.cate_id,
            cate_name: "女装/连衣裙",
            market_rank: null,
          },
        })
        : null
    ),
  });
  const item = api.normalizeItem({
    ...baseCompetitor,
    cate_id: "",
    market_rank: { status: "no_category", rank: null, error: "未识别类目" },
  });
  mountDetail(api, item);

  assert.match(root.innerHTML, /<details class="comp-rank-cate-edit" open>/);
  assert.match(root.innerHTML, /<summary>填写类目 ID<\/summary>/);
  assert.match(root.innerHTML, /data-comp-cate-form="1001"/);

  await api.saveCateId("1001", "50012345");

  const post = requests.find((request) => request.endpoint === "/api/competitors/item");
  assert.ok(post);
  assert.equal(post.method, "POST");
  assert.deepEqual(post.body, { item_id: "1001", cate_id: "50012345" });
  assert.equal(api.state.items[0].cate_id, "50012345");
  assert.equal(api.state.items[0].cate_name, "女装/连衣裙");
  assert.equal(api.state.items[0].market_rank, null);
  assert.equal(api.itemMarketRank(api.state.items[0]), null);
  assert.match(root.innerHTML, /value="50012345"[^>]*data-comp-cate-input="1001"/);
  assert.match(root.innerHTML, /类目 ID <span class="comp-rank-cate-id">50012345<\/span>/);
  assert.match(root.innerHTML, /类目 女装\/连衣裙/);
  assert.equal(toasts.at(-1).type, "success");
});

test("competitor category ID editor rejects empty and malformed values before posting", async () => {
  const { api, requests } = loadCompetitors();
  const item = api.normalizeItem({ ...baseCompetitor, cate_id: "", market_rank: null });
  mountDetail(api, item);

  await api.saveCateId("1001", "   ");
  assert.match(api.state.itemErrors["1001"], /请输入类目 ID/);
  await api.saveCateId("1001", "类目 123");
  assert.match(api.state.itemErrors["1001"], /类目 ID 格式无效/);
  assert.equal(requests.filter((request) => request.endpoint === "/api/competitors/item").length, 0);
});

test("market_rank changes render tiles, details and comparison cards with rise/drop hints", () => {
  const { api } = loadCompetitors();
  const upEvent = {
    field: "market_rank",
    kind: "updated",
    before: "#31",
    after: "#27",
    before_rank: 31,
    after_rank: 27,
  };
  const downEvent = {
    field: "market_rank",
    kind: "updated",
    before: "#27",
    after: "#31",
    before_rank: 27,
    after_rank: 31,
  };
  const unrankedToRanked = {
    field: "market_rank",
    kind: "updated",
    before: "-",
    after: "#29",
    before_rank: null,
    after_rank: 29,
  };

  assert.match(api.changeDetails(upEvent), /榜单排名 · #31 → #27/);
  assert.match(api.changeDetails(upEvent), /<span class="rank-delta is-up">↑4<\/span>/);
  assert.match(api.changeDetails(downEvent), /榜单排名 · #27 → #31/);
  assert.match(api.changeDetails(downEvent), /<span class="rank-delta is-down">↓4<\/span>/);
  const unrankedDetail = api.changeDetails(unrankedToRanked);
  assert.match(unrankedDetail, /榜单排名 · - → #29/);
  assert.doesNotMatch(unrankedDetail, /rank-delta/);

  const snapshot = api.normalizeSnapshot({
    snapshot_id: "s2",
    captured_at: "2026-12-27T12:00:00+08:00",
    market_rank: { status: "ranked", rank: 27, cate_id: "50012345", cate_name: "连衣裙" },
    changes: {
      baseline_at: "2026-12-27T10:00:00+08:00",
      events: [upEvent],
      unavailable: [],
      detail_status: "not_requested",
    },
  });
  const tiles = api.changeTiles(snapshot.changes, snapshot);
  assert.equal(tiles.length, 1);
  assert.match(tiles[0], />榜单</);
  assert.match(tiles[0], /<strong>榜单排名<\/strong>/);
  assert.match(tiles[0], /#31 → #27/);

  const card = api.comparisonCard(upEvent, 0);
  assert.match(card, /<strong>榜单排名<\/strong>/);
  assert.match(card, /排名上升 4 位/);
  assert.match(card, /<span class="rank-delta is-up">↑4<\/span>/);
  assert.match(card, /#31/);
  assert.match(card, /#27/);

  const downCard = api.comparisonCard(downEvent, 0);
  assert.match(downCard, /排名下降 4 位/);
  assert.match(downCard, /<span class="rank-delta is-down">↓4<\/span>/);

  const baselineCard = api.comparisonCard(unrankedToRanked, 0);
  assert.match(baselineCard, /已更新/);
  assert.doesNotMatch(baselineCard, /rank-delta/);
});

test("collection details include a 市场榜单 row for every status", () => {
  const { api } = loadCompetitors();
  const make = (market_rank) => api.buildCollectionDetails(api.normalizeSnapshot({
    snapshot_id: "s1",
    captured_at: "2026-12-27T10:00:00+08:00",
    market_rank,
  }));

  const ranked = make({ status: "ranked", rank: 27 });
  assert.match(ranked, /<th scope="row">市场榜单<\/th>\s*<td><span class="badge green">已上榜<\/span><\/td>\s*<td>#27<\/td>/);

  const unranked = make({ status: "unranked", rank: null });
  assert.match(unranked, /<th scope="row">市场榜单<\/th>\s*<td><span class="badge ">未上榜<\/span><\/td>\s*<td>-<\/td>/);

  const timeout = make({ status: "timeout", rank: null, error: "生意参谋榜单排名查询超时" });
  assert.match(timeout, /<th scope="row">市场榜单<\/th>\s*<td><span class="badge red">超时<\/span><\/td>\s*<td>生意参谋榜单排名查询超时<\/td>/);

  const missing = make(null);
  assert.match(missing, /<th scope="row">市场榜单<\/th>\s*<td><span class="badge amber">未获取<\/span><\/td>\s*<td>—<\/td>/);

  const noCategory = make({ status: "no_category", rank: null, error: "未识别类目" });
  assert.match(noCategory, /<th scope="row">市场榜单<\/th>\s*<td><span class="badge amber">未获取<\/span><\/td>\s*<td>未识别类目<\/td>/);
});

test("styles.css defines the rank delta tokens, pills, panel and 390px-friendly rules", () => {
  assert.match(styles, /\.rank-delta\.is-up\s*\{[^}]*color:\s*var\(--red\)/);
  assert.match(styles, /\.rank-delta\.is-down\s*\{[^}]*color:\s*var\(--green\)/);
  assert.match(styles, /\.rank-unranked\s*\{/);
  assert.match(styles, /\.comp-rank-pill\s*\{[^}]*white-space:\s*nowrap/);
  assert.match(styles, /\.comp-rank-pill\.is-ranked\s*\{/);
  assert.match(styles, /\.comp-rank-panel\s*\{/);
  assert.match(styles, /\.comp-rank-cate-form\s*\{[^}]*flex-wrap:\s*wrap/);
  assert.match(styles, /@media \(max-width: 520px\)\s*\{[^}]*\.comp-rank-refresh\s*\{[^}]*margin-left:\s*0/);
  // Both themes rely on the shared CSS variables for rank colors.
  assert.match(styles, /\[data-theme="dark"\]\s*\{[^}]*--red:/);
  assert.match(styles, /\[data-theme="dark"\]\s*\{[^}]*--green:/);
});
