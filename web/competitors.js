(() => {
  "use strict";
  if (globalThis.MiaoCompetitors) return;

  const MIN_INTERVAL = 15;
  const MAX_INTERVAL = 1440;
  const LIST_POLL_MS = 2000;
  const LIST_POLL_MAX = 60;
  const RISK_STAGES = new Map([
    ["identity", "核验买家身份"], ["item_html", "读取商品信息"], ["sku_html", "读取 SKU 价格"],
    ["item_page", "打开商品页"], ["shop_page", "打开店铺页"], ["desc_page", "打开图文详情"],
    ["degraded", "商品页提示访问异常"],
  ]);
  const BUYER_VERIFY_CODES = new Set(["risk", "identity_unverified"]);
  const BUYER_RELOGIN_CODES = new Set([
    "login", "buyer_changed", "buyer_identity_conflict", "bridge_unavailable", "buyer_identity_required",
  ]);
  const ERROR_HINTS = Object.freeze({
    invalid_request: "请求内容无效，请刷新页面后重试",
    invalid_url: "商品链接无效，请输入淘宝或天猫商品链接",
    invalid_label: "名称过长或包含不可用字符，请修改后重试",
    invalid_enabled: "启停状态无效，请刷新列表后重试",
    invalid_interval: "采集间隔须为 15–1440 分钟的整数",
    invalid_item_id: "商品编号无效，请刷新列表后重试",
    invalid_buyer_instance: "买家账号设置格式不正确，请重新登录买家账号后再试",
    buyer_instance_required: "请先打开浏览器登录竞品买家账号，再抓取",
    buyer_identity_required: "请先打开浏览器登录竞品买家账号，完成身份核验",
    buyer_changed: "当前登录的买家账号与原账号不一致，请打开窗口重新登录原账号",
    buyer_identity_conflict: "当前买家账号已绑定商家店铺，请改用独立的买家账号登录",
    identity_unverified: "买家身份核验未通过，请打开浏览器重新登录买家账号并完成验证",
    login: "买家账号尚未登录，请打开浏览器登录后再试",
    risk: "买家账号遇到平台验证，请打开窗口完成验证后再试",
    permission_denied: "买家浏览器无权访问该商品页面，请检查买家账号权限或商品链接",
    not_found: "商品页面不存在或已下架，请检查商品链接",
    bridge_unavailable: "买家浏览器未就绪，请打开窗口重新登录后再试",
    bridge_upgrade_required: "买家浏览器版本过低，请更新后重试",
    source_conflict: "商品页面跳转到了其他商品，请确认商品链接后重试",
    parse_failed: "商品页面解析失败，请稍后重试；若持续失败，请检查商品页是否可正常访问",
    sku_prices_truncated: "疑似页面价格未下发完整（多数 SKU 缺失价格），本次未覆盖上次快照，请重试或点击「打开页面补充」",
    fetch_failed: "请稍后重试；若持续失败，请重新打开买家浏览器后再试",
    competitor_not_found: "该竞品监控不存在，请刷新列表",
    source_unavailable: "竞品采集组件暂不可用，请确认本机服务已更新并重启",
    config_changed: "配置已变更，本次采集结果已放弃，请刷新后重试",
    not_due: "尚未到下次采集时间",
    identity_paused: "买家账号验证已暂停，请打开窗口重新登录后再试",
    scheduler_disabled: "本机未启用定时调度，请使用「立即抓取」",
    invalid_featured_sku: "请选择当前快照中的 SKU",
    rank_timeout: "生意参谋榜单排名查询超时",
    invalid_cate_id: "类目 ID 格式无效，请填写数字类目 ID",
    network_error: "网络请求失败，请检查本机服务连接",
    invalid_response: "服务返回格式异常，请稍后重试",
  });
  const state = {
    host: null,
    root: null,
    active: false,
    renderSeq: 0,
    listSeq: 0,
    detailSeq: 0,
    listLoadedAt: 0,
    detailLoadedAt: 0,
    loading: false,
    refreshing: false,
    listError: "",
    detailError: "",
    detailLoading: false,
    detailLoadedFor: "",
    items: [],
    config: { buyer_instance: "", scheduler_enabled: null },
    buyer: {
      loading: false,
      loaded: false,
      error: "",
      binding: {
        instance_id: "", label: "", status: "", verified_at: "", last_error: "", paused_reason: "",
      },
      coverage: null,
      browser: null,
    },
    buyerAction: { busy: false, windowOpen: false, feedback: "", feedbackTone: "", remoteUrl: "" },
    selectedId: "",
    screen: "list",
    filter: "all",
    sort: "changed",
    query: "",
    historyKey: "",
    historyFilter: "all",
    addOpen: false,
    mediaTab: "square",
    detailGalleryOpen: false,
    detailSkuOpen: false,
    detail: null,
    history: [],
    add: { url: "", label: "", busy: false, error: "" },
    intervalDrafts: {},
    busy: {},
    itemErrors: {},
    rankErrors: {},
    cateDrafts: {},
    fetching: {},
    terminalTimer: null,
    rootBound: false,
    boundRoot: null,
    lightbox: null,
    lightboxTrigger: null,
    lightboxMedia: null,
  };
  let listController = null;
  let detailController = null;

  const $id = (id) => document.getElementById(id);
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));

  function showToast(message, type = "info", duration = 3400) {
    try {
      state.host?.showToast?.(message, type, duration);
    } catch (_) {}
  }

  function asText(v) {
    if (v === null || v === undefined) return "";
    return String(v).trim();
  }

  function toNumberOrNull(v) {
    if (v === null || v === undefined || v === "") return null;
    const n = Number(v);
    return Number.isFinite(n) ? n : null;
  }

  function formatTime(value) {
    if (value === null || value === undefined || value === "") return "";
    const raw = String(value).trim();
    if (!raw) return "";
    const d = new Date(raw);
    if (Number.isNaN(d.getTime())) return raw.slice(0, 40);
    const pad = (n) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function formatShortTime(value) {
    const full = formatTime(value);
    if (!full) return "";
    const nowYear = String(new Date().getFullYear());
    if (full.startsWith(`${nowYear}-`)) return full.slice(5);
    return full;
  }

  function safeExternalUrl(raw) {
    const s = asText(raw);
    if (!s) return "";
    if (!/^https?:\/\//i.test(s)) return "";
    try {
      const u = new URL(s);
      if (u.protocol !== "http:" && u.protocol !== "https:") return "";
      if (!u.hostname || u.username || u.password) return "";
      return u.href;
    } catch (_) {
      return "";
    }
  }

  function safeMediaUrl(raw) {
    const s = asText(raw);
    if (!s) return "";
    if (/^https?:\/\//i.test(s)) return safeExternalUrl(s);
    if (s.startsWith("/") && !s.startsWith("//")) {
      return /[\\\u0000-\u001f]/.test(s) ? "" : s;
    }
    return "";
  }

  function sanitizeMessage(input, fallback = "") {
    let s = typeof input === "string" ? input : "";
    if (!s) return fallback;
    s = s.replace(/[\u0000-\u001f\u007f]+/g, " ").replace(/\s+/g, " ").trim();
    s = s.replace(/<(script|style)\b[^>]*>[\s\S]*?<\/\1>/gi, " ").replace(/<[^>]*>/g, " ").replace(/\s+/g, " ").trim();
    s = s.replace(/(?:set-)?cookie\s*[:=]\s*[^;,\s]+/gi, "[已隐藏]");
    s = s.replace(/(?:authorization|bearer|token|password|passwd|secret)\s*[:=]\s*\S+/gi, "[已隐藏]");
    s = s.replace(/cookie/gi, "登录态");
    if (!s || /<\?xml|<html|<!doctype|traceback|raw\s*response|set-cookie/i.test(s)) return fallback;
    if (/^[\[{]/.test(s)) return fallback;
    if (s.length > 160) s = `${s.slice(0, 157)}…`;
    return s;
  }

  function errorText(err, fallback = "操作失败") {
    const hint = errorHintForCode(err?.code);
    if (hint) return hint;
    return sanitizeMessage(err?.message || "", fallback);
  }

  function isRawErrorCode(value) {
    return /^[a-z][a-z0-9_]{2,47}$/.test(value);
  }

  function errorHintForCode(code) {
    const key = asText(code);
    return key && Object.prototype.hasOwnProperty.call(ERROR_HINTS, key) ? ERROR_HINTS[key] : "";
  }

  function describeErrorCode(code, fallback = "操作失败，请稍后重试") {
    const hint = errorHintForCode(code);
    if (hint) return hint;
    const msg = sanitizeMessage(fallback, "");
    if (msg && !isRawErrorCode(msg)) return msg;
    return "操作失败，请稍后重试";
  }

  function pickApiError(data) {
    if (!data || typeof data !== "object") return "";
    for (const key of ["error", "message", "detail"]) {
      const v = data[key];
      if (typeof v === "string" && v.trim()) return v;
      if (v && typeof v === "object" && typeof v.message === "string" && v.message.trim()) return v.message;
    }
    return "";
  }

  async function requestJson(method, path, body, options = {}) {
    const init = { method, cache: "no-store", headers: { Accept: "application/json" } };
    if (body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(body);
    }
    const timeoutMs = Number(options.timeoutMs) > 0 ? Number(options.timeoutMs) : 15000;
    const externalSignal = options.signal || null;
    let controller = null;
    let timedOut = false;
    let timer = null;
    const onExternalAbort = () => {
      try { controller?.abort(); } catch (_) {}
    };
    if (typeof AbortController === "function") {
      try {
        controller = new AbortController();
        init.signal = controller.signal;
        if (externalSignal) {
          if (externalSignal.aborted) controller.abort();
          else if (typeof externalSignal.addEventListener === "function") {
            externalSignal.addEventListener("abort", onExternalAbort, { once: true });
          }
        }
      } catch (_) {
        controller = null;
      }
    }
    let res;
    try {
      const fetchPromise = fetch(path, init);
      if (typeof setTimeout !== "function") {
        res = await fetchPromise;
      } else {
        const timeoutPromise = new Promise((_, reject) => {
          timer = setTimeout(() => {
            timedOut = true;
            try { controller?.abort(); } catch (_) {}
            const err = new Error("请求超时，请稍后重试");
            err.code = "timeout";
            reject(err);
          }, timeoutMs);
        });
        fetchPromise.catch(() => {});
        res = await Promise.race([fetchPromise, timeoutPromise]);
      }
    } catch (err) {
      if (timedOut) {
        const timeoutErr = new Error("请求超时，请稍后重试");
        timeoutErr.code = "timeout";
        throw timeoutErr;
      }
      if (err?.name === "AbortError" || externalSignal?.aborted || (controller && controller.signal.aborted)) {
        const abortErr = new Error("请求已取消");
        abortErr.name = "AbortError";
        throw abortErr;
      }
      const netErr = new Error("网络请求失败，请检查本机服务连接");
      netErr.code = "network_error";
      throw netErr;
    } finally {
      if (timer !== null && typeof clearTimeout === "function") {
        try { clearTimeout(timer); } catch (_) {}
      }
      if (externalSignal && typeof externalSignal.removeEventListener === "function") {
        try { externalSignal.removeEventListener("abort", onExternalAbort); } catch (_) {}
      }
    }
    let text = "";
    try { text = await res.text(); } catch (_) { text = ""; }
    let data = null;
    let parsed = true;
    if (text) {
      try { data = JSON.parse(text); } catch (_) { parsed = false; }
    }
    const apiCode = data && typeof data === "object" ? asText(data.code) : "";
    if (!res.ok) {
      const fallback = pickApiError(data) || (res.status === 401 || res.status === 403
        ? "未授权，请检查本地访问设置" : `请求失败（HTTP ${res.status}）`);
      const msg = apiCode ? describeErrorCode(apiCode, fallback) : sanitizeMessage(fallback, `请求失败（HTTP ${res.status}）`);
      const err = new Error(msg);
      err.status = res.status;
      err.code = apiCode || "http_error";
      err.data = data;
      throw err;
    }
    if (!parsed) {
      const err = new Error("服务返回格式异常，请稍后重试");
      err.code = "invalid_response";
      err.status = res.status;
      throw err;
    }
    if (data && typeof data === "object") {
      if (data.ok === false || data.accepted === false) {
        const err = new Error(apiCode
          ? describeErrorCode(apiCode, pickApiError(data))
          : sanitizeMessage(pickApiError(data), "操作未受理"));
        err.code = apiCode || "rejected";
        err.data = data;
        throw err;
      }
      if (typeof data.error === "string" && data.error.trim() && !("items" in data) && !("ok" in data)) {
        const err = new Error(apiCode
          ? describeErrorCode(apiCode, data.error)
          : sanitizeMessage(data.error, "操作失败"));
        err.code = apiCode || "api_error";
        err.data = data;
        throw err;
      }
    }
    return data ?? {};
  }

  function normalizeSku(raw) {
    const r = raw && typeof raw === "object" ? raw : {};
    return {
      sku_id: asText(r.sku_id),
      name: asText(r.name),
      image_url: asText(r.image_url) || null,
      price: asText(r.price),
      price_label: asText(r.price_label) || null,
      sale_price: asText(r.sale_price),
      sale_price_label: asText(r.sale_price_label) || null,
    };
  }

  function normalizeMarketRank(raw) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
    const rank = toNumberOrNull(raw.rank);
    return {
      status: asText(raw.status),
      rank: rank !== null && rank > 0 ? Math.round(rank) : null,
      cate_id: asText(raw.cate_id),
      cate_name: asText(raw.cate_name),
      update_time: asText(raw.update_time),
      pay_byr_cnt: asText(raw.pay_byr_cnt),
      uv: asText(raw.uv),
      error: asText(raw.error),
      checked_at: asText(raw.checked_at),
    };
  }

  function normalizeSnapshot(raw) {
    const r = raw && typeof raw === "object" ? raw : {};
    const asList = (v) => (Array.isArray(v) ? v.map((x) => asText(x)).filter(Boolean) : []);
    return {
      snapshot_id: asText(r.snapshot_id),
      captured_at: asText(r.captured_at) || null,
      title: asText(r.title),
      main_images_1x1: asList(r.main_images_1x1),
      main_images_3x4: asList(r.main_images_3x4),
      main_video_url: asText(r.main_video_url) || null,
      skus: Array.isArray(r.skus) ? r.skus.filter((x) => x && typeof x === "object").map(normalizeSku) : [],
      missing: Array.isArray(r.missing) ? r.missing.map((x) => asText(x)).filter(Boolean) : [],
      detail_count: Array.isArray(r.detail_images) ? r.detail_images.length : 0,
      detail_images: Array.isArray(r.detail_images) ? r.detail_images.map((image) => asText(image?.url)).filter(Boolean) : [],
      changes: r.changes && Array.isArray(r.changes.events) ? {
        baseline_at: asText(r.changes.baseline_at),
        events: r.changes.events.filter((event) => event && typeof event === "object"),
        unavailable: asList(r.changes.unavailable),
        detail_status: asText(r.changes.detail_status),
        detail_baseline_at: asText(r.changes.detail_baseline_at),
      } : null,
      market_rank: normalizeMarketRank(r.market_rank),
    };
  }

  function normalizeItem(raw) {
    if (!raw || typeof raw !== "object") throw new Error("监控对象格式异常");
    const id = asText(raw.item_id);
    if (!id) throw new Error("监控对象缺少编号");
    const hasOwn = (key) => Object.prototype.hasOwnProperty.call(raw, key);
    return {
      item_id: id,
      url: asText(raw.url),
      label: asText(raw.label),
      shop_name: asText(raw.shop_name),
      shop_icon: asText(raw.shop_icon),
      created_at: asText(raw.created_at) || null,
      featured_sku_id: asText(raw.featured_sku_id),
      enabled: Boolean(raw.enabled),
      interval_minutes: toNumberOrNull(raw.interval_minutes),
      last_checked_at: asText(raw.last_checked_at) || null,
      last_success_at: asText(raw.last_success_at) || null,
      next_run_at: asText(raw.next_run_at) || null,
      last_error: asText(raw.last_error),
      risk_stage: asText(raw.risk_stage),
      cate_id: asText(raw.cate_id),
      cate_name: asText(raw.cate_name),
      market_rank: normalizeMarketRank(raw.market_rank),
      // Whether the backend answered for the current category. An explicit
      // market_rank: null (category cleared/changed, not yet queried) is a real
      // answer and must not fall back to a previous snapshot's rank.
      market_rank_provided: hasOwn("market_rank"),
      cate_id_provided: hasOwn("cate_id"),
      cate_name_provided: hasOwn("cate_name"),
      latest: raw.latest && typeof raw.latest === "object" ? normalizeSnapshot(raw.latest) : null,
      last_change: raw.last_change && Array.isArray(raw.last_change.events) ? {
        snapshot_id: asText(raw.last_change.snapshot_id), captured_at: asText(raw.last_change.captured_at),
        events: raw.last_change.events.filter((event) => event && typeof event === "object"),
      } : null,
    };
  }

  function normalizeConfig(raw) {
    const r = raw && typeof raw === "object" ? raw : {};
    return {
      buyer_instance: asText(r.buyer_instance),
      scheduler_enabled: typeof r.scheduler_enabled === "boolean" ? r.scheduler_enabled : null,
    };
  }

  function parseListResponse(data) {
    if (!data || typeof data !== "object" || Array.isArray(data) || !Array.isArray(data.items)) {
      throw new Error("监控列表返回格式异常");
    }
    const items = data.items.map(normalizeItem);
    const seen = new Set();
    for (const it of items) {
      if (seen.has(it.item_id)) throw new Error("监控列表包含重复对象");
      seen.add(it.item_id);
    }
    return { items, config: normalizeConfig(data.config) };
  }

  function parseDetailResponse(data, itemId) {
    if (!data || typeof data !== "object" || Array.isArray(data)) {
      throw new Error("监控详情返回格式异常");
    }
    const id = asText(itemId);
    let item = null;
    let items = null;
    let config = null;
    if (data.item && typeof data.item === "object") {
      const candidate = normalizeItem(data.item);
      if (candidate.item_id === id) item = candidate;
    }
    if (Array.isArray(data.items)) {
      const parsed = parseListResponse(data);
      items = parsed.items;
      config = parsed.config;
      if (!item) item = items.find((it) => it.item_id === id) || null;
    } else if (data.item_id !== undefined) {
      const candidate = normalizeItem(data);
      if (candidate.item_id === id) item = candidate;
    }
    if (!item && !items) throw new Error("监控详情返回格式异常");
    let history = [];
    if (data.history !== undefined) {
      if (!Array.isArray(data.history)) throw new Error("历史记录返回格式异常");
      history = data.history.filter((h) => h && typeof h === "object").map(normalizeSnapshot);
    }
    if (data.config && typeof data.config === "object" && !config) config = normalizeConfig(data.config);
    return { item, items, config, history };
  }

  function findItem(id) {
    const key = asText(id);
    return state.items.find((it) => it.item_id === key) || null;
  }

  function detailItem() {
    const id = state.selectedId;
    if (!id) return null;
    if (state.detail?.item && state.detail.item.item_id === id) return state.detail.item;
    return findItem(id);
  }

  function normalizeLoadedItem(item) {
    const current = findItem(item.item_id);
    if (!current) return item;
    const hasOwn = (key) => Object.prototype.hasOwnProperty.call(item, key);
    const provided = (flag, key) => item[flag] === true || (item[flag] === undefined && hasOwn(key));
    const cateIdProvided = provided("cate_id_provided", "cate_id");
    const cateNameProvided = provided("cate_name_provided", "cate_name");
    const rankProvided = provided("market_rank_provided", "market_rank");
    return {
      ...item,
      url: item.url || current.url,
      shop_name: item.shop_name || current.shop_name || "",
      shop_icon: item.shop_icon || current.shop_icon || "",
      created_at: item.created_at || current.created_at || null,
      cate_id: cateIdProvided ? item.cate_id : (item.cate_id || current.cate_id || ""),
      cate_name: cateNameProvided ? item.cate_name : (item.cate_name || current.cate_name || ""),
      market_rank: rankProvided ? item.market_rank : (item.market_rank || current.market_rank || null),
    };
  }

  function mergeItem(item) {
    if (!item) return;
    const next = normalizeLoadedItem(item);
    const idx = state.items.findIndex((it) => it.item_id === next.item_id);
    if (idx >= 0) state.items[idx] = { ...state.items[idx], ...next };
    else state.items.push(next);
    if (state.detail?.item && state.detail.item.item_id === next.item_id) {
      state.detail = { ...state.detail, item: { ...state.detail.item, ...next } };
    }
  }

  function applyItemPayload(raw, fallbackUrl = "") {
    if (!raw || typeof raw !== "object" || raw.item_id === undefined) return null;
    const id = asText(raw.item_id);
    if (!id) return null;
    const current = findItem(id) || (state.detail?.item?.item_id === id ? state.detail.item : null) || {};
    const merged = { ...current, item_id: id };
    for (const [k, v] of Object.entries(raw)) {
      if (v !== undefined) merged[k] = v;
    }
    if (!merged.url && fallbackUrl) merged.url = fallbackUrl;
    const item = normalizeItem(merged);
    mergeItem(item);
    return item;
  }

  function extractItemResponse(res, fallbackUrl = "") {
    if (!res || typeof res !== "object") return null;
    if (res.item && typeof res.item === "object") {
      const raw = { ...res.item };
      if (raw.item_id === undefined && res.item_id !== undefined) raw.item_id = res.item_id;
      if (raw.url === undefined && res.url !== undefined) raw.url = res.url;
      return applyItemPayload(raw, fallbackUrl);
    }
    if (res.competitor && typeof res.competitor === "object") {
      const raw = { ...res.competitor };
      if (raw.item_id === undefined && res.item_id !== undefined) raw.item_id = res.item_id;
      return applyItemPayload(raw, fallbackUrl);
    }
    if (res.item_id !== undefined) return applyItemPayload(res, fallbackUrl);
    return null;
  }

  function setRoot(host) {
    state.host = host || null;
    state.root = host?.root || null;
  }

  function isActive() {
    return Boolean(state.active && state.host?.isActive?.() !== false && state.root);
  }

  function paint() {
    if (!isActive()) return;
    const root = state.root;
    const focus = captureFocus(root);
    const listScrollTop = root.querySelector(".comp-list")?.scrollTop || 0;
    root.innerHTML = buildView();
    const nextList = root.querySelector(".comp-list");
    if (nextList && listScrollTop) nextList.scrollTop = listScrollTop;
    restoreFocus(root, focus);
  }

  async function loadList({ silent = false, quiet = false, ensureSelection = true } = {}) {
    const seq = ++state.listSeq;
    if (listController) {
      try { listController.abort(); } catch (_) {}
    }
    listController = typeof AbortController === "function" ? new AbortController() : null;
    const controller = listController;
    const signal = controller ? controller.signal : undefined;
    const initialEmpty = !state.items.length;
    if (!silent) {
      state.refreshing = true;
      state.listError = "";
      if (initialEmpty) state.loading = true;
      paint();
    }
    try {
      let buyerError = null;
      const buyerPromise = requestJson("GET", "/api/auth/competitor-buyer", undefined, { signal }).catch((err) => {
        buyerError = err;
        return null;
      });
      const [data, buyerData] = await Promise.all([
        requestJson("GET", "/api/competitors", undefined, { signal }),
        buyerPromise,
      ]);
      if (seq !== state.listSeq || !isActive()) return false;
      if (buyerError) {
        state.buyer = {
          ...state.buyer,
          loading: false,
          loaded: state.buyer.loaded,
          error: errorText(buyerError, "读取买家账号状态失败"),
        };
      } else {
        const parsedBuyer = parseBuyerStatus(buyerData);
        state.buyer = { loading: false, loaded: true, error: "", ...parsedBuyer };
        if (parsedBuyer.browser?.visible === true) {
          state.buyerAction.windowOpen = true;
        }
      }
      const parsed = parseListResponse(data);
      state.items = parsed.items;
      state.config = { ...state.config, ...parsed.config };
      if (ensureSelection && !findItem(state.selectedId)) {
        state.selectedId = state.items.length ? state.items[0].item_id : "";
        state.detail = null;
        state.history = [];
        state.detailLoadedFor = "";
        state.detailError = "";
        state.detailLoadedAt = 0;
      }
      state.loading = false;
      state.refreshing = false;
      state.listError = "";
      state.listLoadedAt = Date.now();
      paint();
      return true;
    } catch (err) {
      if (err?.name === "AbortError" || seq !== state.listSeq || !isActive()) return false;
      state.loading = false;
      state.refreshing = false;
      const msg = errorText(err, "加载监控列表失败");
      if (!quiet || !state.items.length) state.listError = msg;
      paint();
      return false;
    } finally {
      if (listController === controller) listController = null;
    }
  }

  async function loadDetail(itemId, { silent = true } = {}) {
    const id = asText(itemId);
    if (!id) return false;
    const seq = ++state.detailSeq;
    if (detailController) {
      try { detailController.abort(); } catch (_) {}
    }
    detailController = typeof AbortController === "function" ? new AbortController() : null;
    const controller = detailController;
    const signal = controller ? controller.signal : undefined;
    state.detailLoading = true;
    state.detailError = "";
    paint();
    try {
      const data = await requestJson("GET", `/api/competitors?item_id=${encodeURIComponent(id)}`, undefined, { signal });
      if (seq !== state.detailSeq || !isActive() || state.selectedId !== id) return false;
      const parsed = parseDetailResponse(data, id);
      if (parsed.items) {
        state.items = parsed.items;
        if (!findItem(id)) {
          const msg = "该监控对象已不存在，列表已更新";
          state.detailLoading = false;
          state.detailError = "";
          if (!findItem(state.selectedId)) {
            state.selectedId = state.items[0]?.item_id || "";
            state.detail = null;
            state.history = [];
            state.detailLoadedFor = "";
            state.detailLoadedAt = 0;
          }
          state.listError = msg;
          paint();
          return false;
        }
      }
      if (parsed.config) {
        state.config = { ...state.config, ...parsed.config };
      }
      if (!parsed.item) throw new Error("该监控对象不存在或已删除");
      mergeItem(parsed.item);
      state.detail = { item: parsed.item, history: parsed.history };
      state.history = parsed.history;
      state.detailLoadedFor = id;
      state.detailLoadedAt = Date.now();
      state.detailLoading = false;
      state.detailError = "";
      paint();
      return true;
    } catch (err) {
      if (err?.name === "AbortError" || seq !== state.detailSeq || !isActive() || state.selectedId !== id) return false;
      state.detailLoading = false;
      state.detailLoadedFor = "";
      state.detailError = errorText(err, "加载详情失败");
      paint();
      return false;
    } finally {
      if (detailController === controller) detailController = null;
    }
  }

  function buildView() {
    if (state.loading && !state.items.length) {
      return `<div class="competitors-view"><div class="card"><div class="empty-state">正在加载竞品监控...</div></div></div>`;
    }
    if (state.listError && !state.items.length) {
      return `<div class="competitors-view"><section class="card comp-list-card">
        <div class="comp-alert is-error" role="alert">
          <span>加载失败：${esc(state.listError)}</span>
          <button type="button" class="btn" data-comp-retry-list data-comp-focus="retry-list">重试</button>
        </div>
      </section></div>`;
    }
    const item = detailItem();
    const screen = item ? state.screen : "list";
    const main = screen === "history" ? buildComparison(item)
      : screen === "detail" ? `${buildBack("list", "返回多链接总览")}${buildDetail()}`
      : buildOverview();
    return `<div class="competitors-view" aria-busy="${state.refreshing ? "true" : "false"}">
      ${main}
    </div>`;
  }

  function buildBack(screen, label) {
    return `<button type="button" class="comp-back" data-comp-screen="${screen}" data-comp-focus="back:${screen}">← ${esc(label)}</button>`;
  }

  function lastChange(item) {
    if (item.last_change?.events.length) return item.last_change;
    const latest = item.latest;
    return latest?.changes?.events.length ? {
      snapshot_id: latest.snapshot_id, captured_at: latest.captured_at, events: latest.changes.events,
    } : null;
  }

  function itemHasIssue(item) {
    return Boolean(itemErrorText(item) || item.latest?.missing.length || item.latest?.changes?.detail_status === "unavailable");
  }

  function buildOverview() {
    const filters = {
      all: ["全部", () => true],
      changed: ["有变化", (item) => Boolean(lastChange(item))],
      active: ["监控中", (item) => item.enabled],
      paused: ["已暂停", (item) => !item.enabled],
      attention: ["异常或缺项", itemHasIssue],
    };
    const needle = state.query.trim().toLowerCase();
    const result = state.items.filter((item) => filters[state.filter][1](item)
      && `${itemTitle(item)} ${item.shop_name || ""} ${item.latest?.title || ""} ${item.item_id} ${item.url}`.toLowerCase().includes(needle));
    function sortTime(item) {
      if (state.sort === "changed") return lastChange(item)?.captured_at || "";
      return item.last_success_at || "";
    }
    if (state.sort !== "original") result.sort((left, right) =>
      sortTime(right).localeCompare(sortTime(left)) || (right.last_success_at || "").localeCompare(left.last_success_at || ""));
    return `<section class="card comp-list-card" aria-label="多链接总览">
        <header class="comp-card-head">
          <div class="comp-head-title-wrap">
            <div class="card-title">多链接总览 <span class="comp-count">${state.items.length} 条</span></div>
          </div>
          <div class="comp-overview-actions">
            <button type="button" class="btn btn-ghost" data-comp-refresh data-comp-focus="refresh-list" ${state.refreshing ? "disabled" : ""}>${state.refreshing ? "刷新中…" : "刷新"}</button>
            <button type="button" class="btn btn-primary" data-comp-focus-add>${state.addOpen ? "收起添加" : "+ 添加链接"}</button>
          </div>
        </header>
        ${buildTopGrid()}
        ${state.listError ? `<div class="comp-alert is-error" role="alert">刷新失败：${esc(state.listError)}</div>` : ""}
        <div class="comp-overview-tools">
          <input type="text" inputmode="search" class="input" placeholder="搜索商品名称、店铺名、ID 或链接" aria-label="搜索监控对象" value="${esc(state.query)}" data-comp-search data-comp-focus="search">
          <div class="comp-filters" aria-label="筛选监控对象">${Object.entries(filters).map(([id, [label, match]]) =>
            `<button type="button" data-comp-filter="${id}" data-comp-focus="filter:${id}" aria-pressed="${state.filter === id}">${label} <span class="comp-filter-num">${state.items.filter(match).length}</span></button>`).join("")}</div>
          <label class="comp-sort">排序 <select data-comp-sort data-comp-focus="sort" aria-label="监控对象排序">
            ${Object.entries({ changed: "最近有变化", captured: "最近抓取", original: "添加顺序" }).map(([id, label]) =>
              `<option value="${id}" ${state.sort === id ? "selected" : ""}>${label}</option>`).join("")}</select></label>
        </div>
        ${result.length ? `<div class="comp-list">${result.map(buildItemCard).join("")}</div>` :
          `<div class="empty-state">${state.items.length ? "没有符合条件的监控对象" : "暂无监控对象，请添加淘宝或天猫商品链接"}</div>`}
      </section>`;
  }

  function schedulerInfo() {
    const v = state.config?.scheduler_enabled;
    if (v === true) return { tone: "green", label: "本机定时可用", hint: "按各对象间隔自动抓取" };
    if (v === false) return { tone: "amber", label: "本机定时不可用", hint: "本机未启用定时调度，仅手动抓取；开关与间隔仍会保存" };
    return { tone: "", label: "本机定时状态未知", hint: "未能读取本机定时状态，可手动抓取" };
  }

  function parseBuyerStatus(data) {
    const raw = data && typeof data === "object" ? data : {};
    const b = raw.binding && typeof raw.binding === "object" ? raw.binding : {};
    const instance = asText(b.instance_id);
    const label = asText(b.label);
    const browserRaw = raw.browser && typeof raw.browser === "object"
      ? raw.browser
      : (raw.buyer_browser && typeof raw.buyer_browser === "object" ? raw.buyer_browser : null);
    return {
      binding: {
        instance_id: instance,
        label: label === instance ? "" : label,
        status: asText(b.status),
        verified_at: asText(b.verified_at),
        last_error: asText(b.last_error),
        paused_reason: asText(b.paused_reason),
      },
      coverage: raw.coverage && typeof raw.coverage === "object" ? raw.coverage : null,
      browser: browserRaw
        ? { visible: browserRaw.visible === true, running: browserRaw.running === true }
        : null,
    };
  }

  function buyerAccountState(binding) {
    const bound = Boolean(asText(binding?.instance_id));
    if (!bound) return "unbound";
    const codes = [binding?.last_error, binding?.status, binding?.paused_reason]
      .map((value) => asText(value).toLowerCase())
      .filter(Boolean);
    if (codes.some((code) => BUYER_VERIFY_CODES.has(code))) return "needsVerify";
    if (codes.some((code) => BUYER_RELOGIN_CODES.has(code))) return "needsRelogin";
    return "healthy";
  }

  function buyerDisplayLabel(binding) {
    const label = asText(binding?.label);
    const instance = asText(binding?.instance_id);
    if (!label || (instance && label.includes(instance))) return "买家账号";
    return label;
  }

  function buyerStatusInfo(binding) {
    const id = asText(binding?.instance_id);
    if (!id) return { tone: "", label: "未绑定" };
    const raw = asText(binding?.status);
    const key = raw.toLowerCase();
    const map = {
      verified: ["green", "已核验"],
      ok: ["green", "已核验"],
      ready: ["green", "已核验"],
      valid: ["green", "已核验"],
      unverified: ["amber", "待核验"],
      pending: ["amber", "待核验"],
      buyer_identity_required: ["amber", "待核验"],
      login: ["red", "需登录"],
      login_required: ["red", "需登录"],
      not_logged_in: ["red", "需登录"],
      expired: ["red", "登录失效"],
      buyer_changed: ["red", "账号不符"],
      identity_unverified: ["amber", "身份待确认"],
      fetch_failed: ["amber", "连接异常"],
      buyer_identity_conflict: ["red", "账号冲突"],
      identity_conflict: ["red", "账号冲突"],
      conflict: ["red", "账号冲突"],
      paused: ["amber", "已暂停"],
      unconfigured: ["", "未绑定"],
      risk: ["amber", "需人工验证"],
      bridge_unavailable: ["red", "买家窗口未连接"],
      bridge_upgrade_required: ["amber", "买家窗口需更新"],
      source_unavailable: ["red", "组件不可用"],
      error: ["red", "核验失败"],
      failed: ["red", "核验失败"],
    };
    const reason = asText(binding?.last_error).toLowerCase();
    if (reason && Object.hasOwn(map, reason)) return { tone: map[reason][0], label: map[reason][1] };
    if (key === "verified" && !binding.verified_at) return { tone: "amber", label: "待核验" };
    if (map[key]) return { tone: map[key][0], label: map[key][1] };
    if (raw && /[\u4e00-\u9fff]/.test(raw)) return { tone: "amber", label: raw.slice(0, 24) };
    if (binding?.last_error) return { tone: "amber", label: "待核验" };
    return { tone: "", label: "已绑定" };
  }

  function buyerSummary() {
    const buyer = state.buyer;
    const binding = buyer.binding || {};
    const bound = Boolean(asText(binding.instance_id));
    const status = buyerStatusInfo(binding);
    if (buyer.loading && !buyer.loaded) {
      return { tone: "", label: "读取中...", hint: "正在读取竞品买家账号状态" };
    }
    if (state.buyerAction?.windowOpen === true) {
      const needsVerify = bound && buyerAccountState(binding) === "needsVerify";
      return {
        tone: status.tone,
        label: status.label,
        hint: needsVerify
          ? "浏览器窗口已打开，完成验证后点击「已完成验证，恢复监控」"
          : "浏览器窗口已打开，完成登录后点击「我已登录完成」",
      };
    }
    if (buyer.error) {
      return { tone: "amber", label: "状态暂不可读", hint: "请前往账号与连接查看买家账号状态" };
    }
    if (!bound) {
      return {
        tone: status.tone,
        label: status.label,
        hint: buyer.error
          ? "状态刷新失败，请前往账号与连接查看买家账号状态"
          : "尚未登录买家账号，点击「打开浏览器登录」完成登录",
      };
    }
    const parts = [buyerDisplayLabel(binding)];
    if (binding.verified_at) parts.push(`上次核验 ${formatTime(binding.verified_at)}`);
    else parts.push("尚无核验时间");
    if (buyer.error) parts.push("状态刷新失败");
    else if (binding.last_error || binding.paused_reason) {
      const rawError = binding.last_error || binding.paused_reason;
      const last = /[\u4e00-\u9fff]/.test(rawError)
        ? sanitizeMessage(rawError, "买家账号需要重新登录后再试")
        : describeErrorCode(rawError, "买家账号需要重新登录后再试");
      parts.push(last);
    }
    return { tone: status.tone, label: status.label, hint: parts.join(" · ") };
  }

  function buildBuyerActionButtons(accountState) {
    const action = state.buyerAction || {};
    const busy = Boolean(action.busy);
    const disabled = busy ? " disabled" : "";
    const button = (attrs, label, primary) =>
      `<button type="button" class="btn${primary ? " btn-primary" : ""}" ${attrs}${disabled}>${label}</button>`;
    const goAuth = button('data-comp-go-auth data-comp-focus="go-auth"', "账号设置", false);
    const loginLabel = accountState === "needsVerify"
      ? "打开窗口处理验证"
      : accountState === "needsRelogin" ? "打开窗口重新登录" : "打开浏览器登录";
    const hideLabel = accountState === "needsVerify" ? "已完成验证，恢复监控" : "我已登录完成";
    const loginBtn = button(
      'data-comp-buyer-action="login" data-comp-focus="buyer-login"', loginLabel, true,
    );
    const reopenBtn = button(
      'data-comp-buyer-action="login" data-comp-focus="buyer-login"', "重新打开窗口", false,
    );
    const hideBtn = button(
      'data-comp-buyer-action="hide" data-comp-focus="buyer-hide"', hideLabel, true,
    );
    if (action.windowOpen) {
      if (accountState === "healthy") return `${hideBtn}${goAuth}`;
      return `${hideBtn}${reopenBtn}`;
    }
    if (accountState === "healthy") return goAuth;
    if (accountState === "unbound") return `${loginBtn}${goAuth}`;
    return loginBtn;
  }

  function buildBuyerFeedback() {
    const action = state.buyerAction || {};
    const text = asText(action.feedback);
    if (!text) return "";
    const tone = action.feedbackTone === "error" ? "error"
      : action.feedbackTone === "info" ? "info" : "success";
    const remoteUrl = asText(action.remoteUrl);
    const link = remoteUrl
      ? ` <a class="comp-buyer-remote-link" href="${esc(remoteUrl)}" target="_blank" rel="noopener noreferrer">打开远程窗口</a>`
      : "";
    return `<div class="comp-buyer-feedback is-${tone}" data-comp-buyer-feedback role="${tone === "error" ? "alert" : "status"}">
      <span>${esc(text)}</span>${link}</div>`;
  }

  function buildTopGrid() {
    const sched = schedulerInfo();
    const buyer = buyerSummary();
    const buyerState = buyerAccountState(state.buyer?.binding || {});
    return `<div class="comp-top-grid">
      <section class="card comp-config-card" aria-label="竞品监控设置">
        <div class="comp-config-row">
          <div class="comp-config-status">
            <span class="comp-label">本机定时</span>
            <span class="badge ${esc(sched.tone)}">${esc(sched.label)}</span>
            <span class="comp-hint">${esc(sched.hint)}</span>
          </div>
        </div>
        <div class="comp-config-row comp-buyer-row">
          <div class="comp-config-status">
            <span class="comp-label">竞品买家账号</span>
            <span class="badge ${esc(buyer.tone)}">${esc(buyer.label)}</span>
            <span class="comp-hint">${esc(buyer.hint)}</span>
          </div>
          <div class="comp-buyer-actions">${buildBuyerActionButtons(buyerState)}</div>
        </div>
        ${buildBuyerFeedback()}
      </section>
      <section class="card comp-add-card${state.addOpen || !state.items.length ? " is-add-open" : ""}" aria-label="添加竞品">
        <form class="comp-add-form" id="compAddForm" novalidate>
          <div class="comp-add-head">
            <span class="card-title">添加竞品</span>
            <span class="card-sub">首次添加默认暂停，可按需开启定时</span>
            ${state.items.length ? `<button type="button" class="btn btn-ghost comp-add-close" data-comp-close-add>收起</button>` : ""}
          </div>
          <div class="comp-add-fields">
            <label class="comp-field comp-field-url" for="compAddUrl"><span>淘宝 / 天猫商品链接</span>
              <input class="input" id="compAddUrl" type="url" inputmode="url" autocomplete="off" spellcheck="false"
                placeholder="https://item.taobao.com/item.htm?id=..." value="${esc(state.add.url)}"
                data-comp-add="url" data-comp-focus="add-url"
                aria-describedby="compAddError" aria-invalid="${state.add.error ? "true" : "false"}"
                ${state.add.busy ? "disabled" : ""} />
            </label>
            <label class="comp-field comp-field-label" for="compAddLabel"><span>名称（可选）</span>
              <input class="input" id="compAddLabel" type="text" maxlength="500" autocomplete="off"
                placeholder="用于区分商品" value="${esc(state.add.label)}"
                data-comp-add="label" data-comp-focus="add-label"
                ${state.add.busy ? "disabled" : ""} />
            </label>
            <button class="btn btn-primary comp-add-submit" type="submit" data-comp-focus="add-submit" ${state.add.busy ? "disabled" : ""}>${state.add.busy ? "添加中..." : "添加监控"}</button>
          </div>
          <div class="comp-inline-error" id="compAddError" role="alert" ${state.add.error ? "" : "hidden"}>${esc(state.add.error)}</div>
        </form>
      </section>
    </div>`;
  }

  function statusBadges(item, fetching) {
    const badges = [];
    if (fetching) badges.push(`<span class="badge amber">抓取中</span>`);
    if (item.last_error) badges.push(`<span class="badge red">异常</span>`);
    else if (item.latest?.missing.length || item.latest?.changes?.detail_status === "unavailable") {
      badges.push(`<span class="badge amber">部分缺失</span>`);
    }
    if (!item.enabled) badges.push(`<span class="badge">已暂停</span>`);
    if (!fetching && !item.last_error && item.enabled) {
      if (item.last_success_at) badges.push(`<span class="badge green">监控中</span>`);
      else badges.push(`<span class="badge blue">待抓取</span>`);
    }
    return badges.join("");
  }

  function itemErrorText(item) {
    const client = sanitizeMessage(state.itemErrors[item.item_id]);
    if (client) return client;
    const raw = asText(item.last_error);
    if (!raw) return "";
    if (raw === "risk") {
      if (item.risk_stage === "gallery_truncated") {
        return "疑似风控降级，竖图从 5 张变为 3 张。本次未更新，仍显示上次成功快照。";
      }
      const stage = RISK_STAGES.get(item.risk_stage);
      return `检测到可能的访问限制${stage ? "（" + stage + "）" : ""}。请在买家浏览器确认并处理验证后再抓取。`;
    }
    return `采集失败：${describeErrorCode(raw, "请稍后重试")}`;
  }

  function itemTitle(item) {
    return item.label || item.latest?.title || item.url || item.item_id;
  }

  function focusPrice(item, snapshot = item.latest) {
    const skus = snapshot?.skus || [];
    const amount = (value) => /^\d+(?:\.\d+)?$/.test(value) && Number.isFinite(Number(value)) ? Number(value) : null;
    const min = (field) => skus.reduce((best, sku) => {
      const value = amount(sku[field]);
      return value !== null && (!best || value < amount(best[field])) ? sku : best;
    }, null);
    const selected = skus.find((sku) => sku.sku_id === item.featured_sku_id);
    if (selected) {
      if (amount(selected.sale_price) !== null) return { sku: selected, value: selected.sale_price, label: "指定主推 · 活动价" };
      if (amount(selected.price) !== null) return { sku: selected, value: selected.price, label: "指定主推 · 优惠前" };
      return { sku: selected, value: "", label: "指定主推" };
    }
    const sale = min("sale_price");
    if (sale) return { sku: sale, value: sale.sale_price, label: "最低展示活动价" };
    const regular = min("price");
    return regular ? { sku: regular, value: regular.price, label: "最低优惠前价" } : null;
  }

  function formatMoney(value) {
    return value ? `¥${value}` : "未获取";
  }

  // ---------------------------------------------------------------------------
  // 生意参谋 · 竞品市场榜单排名
  // ---------------------------------------------------------------------------
  const MARKET_RANK_STATUS_LABELS = {
    ranked: "已上榜",
    unranked: "未上榜",
    timeout: "超时",
    not_authorized: "未开通此类目",
    no_category: "未识别类目",
    unavailable: "未登录",
    error: "获取失败",
    missing: "未获取",
  };
  const MARKET_RANK_REASON_HINTS = {
    not_authorized: "店铺未开通该类目市场排行，点击重新查询",
    no_category: "未识别类目",
    unavailable: "生意参谋未登录",
    timeout: "生意参谋榜单排名查询超时",
    error: "榜单排名获取失败",
  };

  function marketRankStatusLabel(status) {
    return MARKET_RANK_STATUS_LABELS[asText(status)] || "未获取";
  }

  function marketRankReason(status) {
    return MARKET_RANK_REASON_HINTS[asText(status)] || "";
  }

  function marketRankNumber(mr) {
    if (!mr || typeof mr !== "object") return null;
    const rank = toNumberOrNull(mr.rank);
    if (rank === null || rank <= 0) return null;
    return Math.round(rank);
  }

  function marketRankLabel(value, rank) {
    const text = asText(value);
    if (text) return text;
    const n = toNumberOrNull(rank);
    return n !== null && n > 0 ? `#${Math.round(n)}` : "-";
  }

  function marketRankDelta(beforeRank, afterRank) {
    const before = toNumberOrNull(beforeRank);
    const after = toNumberOrNull(afterRank);
    if (before === null || after === null || before <= 0 || after <= 0) return 0;
    return Math.round(before) - Math.round(after);
  }

  function marketRankDeltaHtml(diff) {
    if (!diff) return "";
    return `<span class="rank-delta ${diff > 0 ? "is-up" : "is-down"}">${diff > 0 ? "↑" : "↓"}${Math.abs(diff)}</span>`;
  }

  function marketRankEventCaption(event) {
    const before = marketRankLabel(event?.before, event?.before_rank);
    const after = marketRankLabel(event?.after, event?.after_rank);
    return `${before} → ${after}`;
  }

  function marketRankChangeText(event) {
    const diff = marketRankDelta(event?.before_rank, event?.after_rank);
    if (diff > 0) return `排名上升 ${diff} 位`;
    if (diff < 0) return `排名下降 ${Math.abs(diff)} 位`;
    return "已更新";
  }

  function itemMarketRank(item) {
    if (!item || typeof item !== "object") return null;
    if (item.market_rank && typeof item.market_rank === "object") return item.market_rank;
    // The backend already answered for the current category: an explicit null
    // (category cleared or edited, not yet queried) must not resurrect the
    // previous category's rank from the latest snapshot.
    if (item.market_rank_provided === true) return null;
    if (item.market_rank_provided === undefined
      && Object.prototype.hasOwnProperty.call(item, "market_rank")) return null;
    const latest = item?.latest?.market_rank;
    if (!latest || typeof latest !== "object") return null;
    // Legacy items without a top-level market_rank may fall back only when the
    // snapshot rank belongs to the monitor's current, non-empty category.
    const cateId = asText(item.cate_id);
    if (!cateId) return null;
    if (asText(latest.cate_id) !== cateId) return null;
    return latest;
  }

  function formatRankCatePrefix(cateName) {
    const clean = asText(cateName);
    if (!clean) return "";
    return clean.endsWith("类目") ? clean : `${clean}类目`;
  }

  function marketRankPill(item) {
    const mr = itemMarketRank(item);
    const status = asText(mr?.status);
    const cateName = asText(mr?.cate_name) || asText(item?.cate_name);
    const catePrefix = formatRankCatePrefix(cateName);
    if (!mr || !status || status === "missing") {
      const cateId = asText(item?.cate_id);
      const title = asText(mr?.error)
        || (cateId ? "当前类目尚未查询榜单排名" : "尚未识别类目，暂无榜单排名");
      return `<span class="comp-rank-pill is-unranked" title="${esc(title)}">榜单 -</span>`;
    }
    if (status === "ranked") {
      const rank = marketRankNumber(mr);
      if (rank === null) {
        return `<span class="comp-rank-pill is-unranked" title="榜单排名数据缺失">榜单 -</span>`;
      }
      const meta = [
        cateName ? `类目 ${cateName}` : "",
        mr.update_time
          ? `更新 ${mr.update_time}`
          : (mr.checked_at ? `检测 ${mr.checked_at}` : ""),
      ].filter(Boolean).join(" · ");
      const title = `生意参谋类目交易总量榜（实时 Top 300）${meta ? ` · ${meta}` : ""}`;
      const label = catePrefix ? `${catePrefix} #${rank}` : `榜单 #${rank}`;
      return `<span class="comp-rank-pill is-ranked" title="${esc(title)}">${esc(label)}</span>`;
    }
    if (status === "unranked") {
      const label = catePrefix ? `${catePrefix} #未上榜` : "榜单 #未上榜";
      return `<span class="comp-rank-pill is-unranked" title="未进入类目实时 Top 300">${esc(label)}</span>`;
    }
    if (status === "timeout") {
      return `<span class="badge red comp-rank-pill is-timeout" title="${esc(mr.error || "生意参谋榜单排名查询超时")}">榜单超时</span>`;
    }
    if (status === "error") {
      return `<span class="badge red comp-rank-pill is-error" title="${esc(mr.error || "榜单排名获取失败")}">榜单异常</span>`;
    }
    if (status === "not_authorized") {
      const id = asText(item?.item_id);
      const rankBusy = Boolean(state.busy[id]?.rank);
      const tip = "店铺未开通此类目市场排行，后续抓取将跳过查榜；点击可重新查询";
      return `<button type="button" class="comp-rank-pill is-not-authorized" data-comp-refresh-rank="${esc(id)}" title="${esc(tip)}" ${rankBusy ? "disabled" : ""}>${rankBusy ? "查询中…" : "未开通此类目"}</button>`;
    }
    if (status === "no_category" || status === "unavailable") {
      return `<span class="comp-rank-pill is-unranked" title="${esc(mr.error || marketRankReason(status))}">榜单 -</span>`;
    }
    return "";
  }

  function buildMarketRankPanel(item) {
    const id = item.item_id;
    const mr = itemMarketRank(item);
    const status = asText(mr?.status) || "missing";
    const rank = marketRankNumber(mr);
    const cateName = asText(mr?.cate_name) || asText(item.cate_name);
    const cateId = asText(mr?.cate_id) || asText(item.cate_id);
    const updateRaw = asText(mr?.update_time);
    const checkedRaw = asText(mr?.checked_at);
    const updateTime = updateRaw || checkedRaw;
    const updatePrefix = updateRaw ? "更新" : "检测";
    const payByr = asText(mr?.pay_byr_cnt);
    const uv = asText(mr?.uv);
    const busy = state.busy[id] || {};
    const rankBusy = Boolean(busy.rank);
    const cateBusy = Boolean(busy.cate);
    const mrError = asText(mr?.error);
    const transientError = asText(state.rankErrors[id]);
    const timeoutText = status === "timeout" ? (mrError || "生意参谋榜单排名查询超时") : "";
    const errorAlert = transientError || timeoutText || (status === "error" ? (mrError || "榜单排名获取失败") : "");
    const tone = status === "ranked" ? "green"
      : (status === "timeout" || status === "error") ? "red"
        : status === "missing" ? "" : "amber";
    const rankHtml = status === "ranked" && rank !== null
      ? `<strong class="comp-rank-value">#${rank}</strong>`
      : status === "timeout"
        ? `<span class="badge red comp-rank-timeout">超时</span>`
        : status === "missing"
          ? `<span class="comp-rank-missing" title="${cateId ? "当前类目尚未查询榜单排名" : "尚未识别类目，填写类目 ID 后可查询榜单排名"}">-</span>`
          : `<span class="comp-rank-unranked" title="${esc(mrError || marketRankReason(status) || "暂未上榜")}">-</span>`;
    const metaParts = [
      cateName ? `<span>类目 ${esc(cateName)}</span>` : "",
      cateId ? `<span>类目 ID <span class="comp-rank-cate-id">${esc(cateId)}</span></span>` : "",
      updateTime ? `<span>${updatePrefix} ${esc(formatTime(updateTime) || updateTime)}</span>` : "",
      payByr ? `<span>支付买家 ${esc(payByr)}</span>` : "",
      uv ? `<span>访客 ${esc(uv)}</span>` : "",
    ].filter(Boolean);
    const draft = Object.prototype.hasOwnProperty.call(state.cateDrafts, id) ? state.cateDrafts[id] : cateId;
    return `<section class="comp-panel comp-rank-panel" aria-label="市场榜单排名" data-comp-rank-panel="${esc(id)}">
      <header class="comp-section-head">
        <h3>市场榜单排名</h3>
        ${status === "not_authorized"
          ? `<button type="button" class="badge amber comp-rank-status comp-rank-status-btn" data-comp-refresh-rank="${esc(id)}" title="点击重新检测该类目权限并查询排名" ${rankBusy ? "disabled" : ""}>${rankBusy ? "查询中…" : esc(marketRankStatusLabel(status))}</button>`
          : `<span class="badge${tone ? ` ${tone}` : ""} comp-rank-status">${esc(marketRankStatusLabel(status))}</span>`}
        <button type="button" class="btn comp-rank-refresh" data-comp-refresh-rank="${esc(id)}" data-comp-focus="refresh-rank:${esc(id)}" ${rankBusy ? "disabled" : ""}>${rankBusy ? "刷新中..." : "刷新排名"}</button>
      </header>
      ${errorAlert ? `<div class="comp-alert is-error comp-rank-alert" role="alert"><span>${esc(errorAlert)}</span></div>` : ""}
      ${status === "not_authorized" ? `<div class="comp-hint">当前店铺未开通该类目市场排行，后续抓取将自动跳过查榜；开通后点击「未开通」或「刷新排名」即可恢复查询。</div>` : ""}
      <div class="comp-rank-body">
        <div class="comp-rank-main"><span class="comp-rank-label">当前排名</span>${rankHtml}</div>
        <div class="comp-rank-meta">${metaParts.length ? metaParts.join("") : `<span class="comp-muted">尚未识别类目，可填写类目 ID 后刷新排名</span>`}</div>
      </div>
      <details class="comp-rank-cate-edit"${cateId ? "" : " open"}>
        <summary>${cateId ? "修改类目 ID" : "填写类目 ID"}</summary>
        <form class="comp-rank-cate-form" data-comp-cate-form="${esc(id)}" novalidate>
          <input class="input" type="text" inputmode="numeric" autocomplete="off" spellcheck="false" placeholder="输入生意参谋类目 ID" aria-label="类目 ID" value="${esc(draft)}" data-comp-cate-input="${esc(id)}" data-comp-focus="cate:${esc(id)}" ${cateBusy ? "disabled" : ""} />
          <button type="submit" class="btn" data-comp-focus="cate-save:${esc(id)}" ${cateBusy ? "disabled" : ""}>${cateBusy ? "保存中..." : "保存类目"}</button>
        </form>
        <div class="comp-hint">类目 ID 用于生意参谋市场排行查询；自动识别不到时可手动填写后刷新排名。</div>
      </details>
    </section>`;
  }

  function listThumb(raw, label, className = "") {
    const url = safeMediaUrl(raw);
    return `<span class="comp-thumb ${className}">
      ${url ? `<img src="${esc(url)}" alt="" loading="lazy" referrerpolicy="no-referrer" data-comp-thumb>
          <span class="comp-thumb-empty" data-comp-thumb-fallback hidden>加载失败</span>`
        : '<span class="comp-thumb-empty">未获取</span>'}
      ${label ? `<span class="comp-ratio-label">${esc(label)}</span>` : ""}
    </span>`;
  }

  function visualChangeUrl(event, snapshot) {
    if (["main_images_1x1", "main_images_3x4", "detail_images"].includes(event.field)) {
      return safeMediaUrl(event.value);
    }
    if (event.field === "sku_image_url") return safeMediaUrl(event.after || event.before);
    return safeMediaUrl(snapshot?.skus.find((sku) => sku.sku_id === asText(event.sku_id))?.image_url);
  }

  function changeTiles(change, snapshot) {
    const groups = new Map();
    for (const event of change?.events || []) {
      const field = asText(event.field);
      const key = field === "sku_price" || field === "sku_sale_price" ? "sku_prices" : field;
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(event);
    }
    return Array.from(groups, ([group, events]) => {
      const first = events[0];
      const thumbnail = events.map((event) => visualChangeUrl(event, snapshot)).find(Boolean);
      const added = events.filter((event) => event.kind === "added").length;
      const removed = events.filter((event) => event.kind === "removed").length;
      const label = group === "sku_prices" ? "SKU 价格" : missingLabel(group);
      const caption = group === "detail_images" ? `+${added} / −${removed}`
        : group === "sku_prices" && events.length === 1 ? `${formatMoney(first.before)} → ${formatMoney(first.after)}`
        : group === "market_rank" ? marketRankEventCaption(first)
        : events.length === 1 ? ({ updated: "已更新", moved: "换序", added: "新增", removed: "移除" }[first.kind] || "有变化")
        : `${events.length} 项`;
      const shortTag = group === "main_video_url" ? "▶"
        : group === "market_rank" ? "榜单"
        : (group === "sku_prices" || group === "price" || group === "sale_price") ? "价格"
        : group === "detail_images" ? "详情"
        : group.startsWith("main_images") ? "主图"
        : label.slice(0, 2);
      return `<span class="comp-change-tile">
        ${thumbnail ? listThumb(thumbnail, "", "comp-diff-thumb") : `<span class="comp-change-type">${esc(shortTag)}</span>`}
        <span><strong>${esc(label)}</strong><small>${esc(caption)}</small></span>
      </span>`;
    });
  }

  function buildShopChip(item) {
    const name = asText(item?.shop_name);
    const iconUrl = safeMediaUrl(item?.shop_icon);
    if (!name) {
      return `<span class="comp-shop-chip is-empty" title="下次抓取后自动识别店铺"><span class="comp-shop-fallback">店</span><span class="comp-shop-name">待识别店铺</span></span>`;
    }
    const initial = name.slice(0, 1);
    return `<span class="comp-shop-chip" title="${esc(name)}">
      <span class="comp-shop-avatar">${iconUrl
        ? `<img class="comp-shop-icon" src="${esc(iconUrl)}" alt="" loading="lazy" referrerpolicy="no-referrer" data-comp-shop-icon><span class="comp-shop-fallback" data-comp-shop-fallback hidden>${esc(initial)}</span>`
        : `<span class="comp-shop-fallback">${esc(initial)}</span>`}</span>
      <span class="comp-shop-name">${esc(name)}</span>
    </span>`;
  }

  function buildItemCard(item) {
    const id = item.item_id;
    const latest = item.latest;
    const squares = latest?.main_images_1x1.slice(0, 5) || [];
    const portraits = latest?.main_images_3x4.slice(0, 5) || [];
    const onlySquareGallery = !portraits.length && squares.length > 0;
    const price = focusPrice(item);
    const change = lastChange(item);
    const tiles = changeTiles(change, latest);
    const busy = state.busy[id] || {};
    const fetching = Boolean(state.fetching[id]);
    const interval = state.intervalDrafts[id] ?? item.interval_minutes ?? "";
    const title = itemTitle(item);
    const cardError = itemErrorText(item);
    const rankPill = marketRankPill(item);
    const createdFull = formatTime(item.created_at);
    const createdShort = formatShortTime(item.created_at);
    const pullRaw = item.last_success_at || item.last_checked_at;
    const pullFull = formatTime(pullRaw);
    const pullShort = formatShortTime(pullRaw);
    return `<article class="comp-item comp-overview-row${id === state.selectedId ? " is-selected" : ""}" data-comp-item-card="${esc(id)}">
      <div class="comp-card-main">
        <div class="comp-card-meta-bar">
          ${buildShopChip(item)}
          <button type="button" class="comp-id-pill" data-comp-copy-id="${esc(id)}" title="点击复制商品 ID ${esc(id)}">ID ${esc(id)}</button>
          ${rankPill ? `<span class="comp-rank-pill-wrap">${rankPill}</span>` : ""}
          <span class="comp-meta-times">
            ${createdShort ? `<span class="comp-time-chip" title="添加关注：${esc(createdFull)}">添加 ${esc(createdShort)}</span>` : ""}
            <span class="comp-time-chip" title="最近拉取：${esc(pullFull || "尚未拉取")}">拉取 ${esc(pullShort || "未拉取")}</span>
          </span>
        </div>
        <button type="button" class="comp-item-select" data-comp-select="${esc(id)}" data-comp-focus="select:${esc(id)}" aria-label="查看商品详情 ${esc(title)}">
          <span class="comp-item-main">
            <span class="comp-item-heading">
              <strong class="comp-item-name" title="${esc(title)}">${esc(title)}</strong>
              ${item.label && latest?.title ? `<span class="comp-item-title" title="${esc(latest.title)}">${esc(latest.title)}</span>` : ""}
            </span>
            ${cardError ? `<span class="comp-item-error" data-comp-item-error="${esc(id)}">${esc(cardError)}</span>` : ""}
          </span>
          <span class="comp-thumb-gallery">
            ${onlySquareGallery
              ? squares.map((url, index) =>
                listThumb(url, index === 0 ? "1:1" : "", "comp-thumb-square")).join("")
              : `${listThumb(squares[0], "1:1", "comp-thumb-square")}
            ${portraits.length ? portraits.map((url, index) =>
              listThumb(url, index === 0 ? "3:4" : "", "comp-thumb-tall")).join("")
              : listThumb("", "3:4", "comp-thumb-tall")}`}
          </span>
        </button>
      </div>
      <div class="comp-card-insight">
        <div class="comp-row-price">
          <span class="comp-price-top">
            <strong>${esc(formatMoney(price?.value))}</strong>
            ${price ? `<span class="comp-price-source${price.label.includes("优惠前") ? " is-regular" : ""}">${esc(price.label)}</span>` : ""}
          </span>
          ${price?.sku.name ? `<span class="comp-price-sku-name" title="${esc(price.sku.name)}">${esc(price.sku.name)}</span>` : ""}
          <span class="comp-price-sub-row">
            <span class="comp-sku-count-pill">SKU ${latest ? `${latest.skus.length} 个` : "未获取"}</span>
          </span>
        </div>
        <div class="comp-row-changes">
          ${change ? `<button type="button" class="comp-change-button" data-comp-item-history="${esc(id)}" data-comp-focus="change:${esc(id)}">
            <span class="comp-row-change-title">${changeBadge(`${change.events.length} 项变化`)} <small>${esc(formatShortTime(change.captured_at))}</small></span>
            <span class="comp-compact-tiles">${tiles.slice(0, 3).join("")}</span>
          </button>` : `<span class="comp-no-change-tag">${latest ? "暂无已确认的变化" : "等待首次抓取"}</span>`}
        </div>
      </div>
      <div class="comp-item-controls">
        <div class="comp-row-status">
          <span class="comp-status-badges">${statusBadges(item, fetching)}</span>
          <label class="ios-switch comp-enable${busy.toggle ? " is-busy" : ""}" title="${item.enabled ? "已开启定时监控" : "定时监控已暂停"}">
            <input type="checkbox" class="ios-switch-input" data-comp-enabled="${esc(id)}" data-comp-focus="toggle:${esc(id)}" aria-label="自动监控（${esc(title)}）"
              aria-disabled="${busy.toggle ? "true" : "false"}" ${item.enabled ? "checked" : ""}>
            <span class="ios-switch-track" aria-hidden="true"></span>
          </label>
        </div>
        <div class="comp-row-actions">
          <button type="button" class="btn comp-fetch-btn" data-comp-fetch="${esc(id)}" data-comp-focus="fetch:${esc(id)}" ${busy.fetch || fetching ? "disabled" : ""}>${fetching ? "抓取中…" : "立即抓取"}</button>
          <button type="button" class="btn comp-detail-btn" data-comp-select="${esc(id)}" data-comp-focus="open:${esc(id)}">详情 ›</button>
        </div>
        <form class="comp-interval-form" data-comp-interval-form="${esc(id)}" novalidate>
          <label>每 <input class="input comp-interval-input" type="number" inputmode="numeric" min="${MIN_INTERVAL}" max="${MAX_INTERVAL}" step="1" value="${esc(interval)}"
            data-comp-interval-input="${esc(id)}" data-comp-focus="interval:${esc(id)}" aria-label="监控间隔（分钟）"> 分钟</label>
          <button type="submit" class="btn btn-ghost" data-comp-focus="interval-save:${esc(id)}" ${busy.interval ? "disabled" : ""}>保存</button>
        </form>
      </div>
    </article>`;
  }

  function buildDetail() {
    const item = detailItem();
    if (!item) {
      return `<section class="card comp-detail-card"><div class="empty-state">请选择左侧监控对象查看快照</div></section>`;
    }
    const id = item.item_id;
    const fetching = Boolean(state.fetching[id]);
    const busy = state.busy[id] || {};
    const title = item.latest?.title || item.label || item.url || id;
    const productLink = safeExternalUrl(item.url);
    const latest = item.latest;
    const detailLoadError = sanitizeMessage(state.detailError);
    const itemError = detailLoadError ? "" : itemErrorText(item);
    return `<section class="card comp-detail-card" aria-label="监控详情">
      <header class="comp-detail-head">
        <div class="comp-detail-title-wrap">
          <h2 class="comp-detail-title" title="${esc(title)}">${esc(title)}</h2>
          <div class="comp-detail-meta">
            ${buildShopChip(item)}
            <button type="button" class="comp-id-pill" data-comp-copy-id="${esc(id)}" title="点击复制商品 ID ${esc(id)}">ID ${esc(id)}</button>
            ${item.label ? `<span>名称 ${esc(item.label)}</span>` : ""}
            ${item.created_at ? `<span>添加于 ${esc(formatTime(item.created_at))}</span>` : ""}
            ${productLink
              ? `<a class="comp-product-link" href="${esc(productLink)}" target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer">打开商品页 ↗</a>`
              : `<span class="comp-muted">链接无效</span>`}
          </div>
          <div class="comp-detail-status">
            ${statusBadges(item, fetching)}
            <span>最后成功：${esc(formatTime(item.last_success_at) || "未获取")}</span>
            <span>最后检查：${esc(formatTime(item.last_checked_at) || "未获取")}</span>
            ${item.next_run_at ? `<span>下次：${esc(formatTime(item.next_run_at))}</span>` : ""}
          </div>
        </div>
        <div class="comp-detail-actions">
          <button type="button" class="btn" data-comp-screen="history" data-comp-focus="open-history">查看变更历史</button>
          <button type="button" class="btn" data-comp-fetch="${esc(id)}" data-comp-rendered
            data-comp-focus="rendered:${esc(id)}" ${busy.fetch || fetching ? "disabled" : ""}>打开页面补充</button>
          <button type="button" class="btn btn-primary" data-comp-fetch="${esc(id)}" data-comp-focus="detail-fetch:${esc(id)}"
            aria-label="${fetching ? "正在抓取监控对象" : "立即抓取监控对象"} ${esc(id)}"
            ${busy.fetch || fetching ? "disabled" : ""}>${fetching ? "抓取中..." : "立即抓取"}</button>
        </div>
      </header>
      <div class="comp-hint">立即抓取和定时监控仅读取基础信息。需要补充价格、方图或图文详情时，可选「打开页面补充」，平台可能要求验证。</div>
      ${itemError ? `<div class="comp-alert is-error" data-comp-item-error-detail="${esc(id)}" role="alert"><span>${esc(itemError)}</span></div>` : ""}
      ${detailLoadError ? `<div class="comp-alert is-error" role="alert">
        <span>加载详情失败：${esc(detailLoadError)}</span>
        <button type="button" class="btn" data-comp-retry-detail data-comp-focus="retry-detail">重试</button>
      </div>` : ""}
      ${buildMarketRankPanel(item)}
      ${latest ? buildSnapshot(latest, item) : buildNoSnapshot(item)}
      ${buildHistory(item)}
    </section>`;
  }

  function buildNoSnapshot() {
    return `<div class="comp-snapshot comp-no-snapshot">
      <div class="comp-missing-box">暂无快照，尚未获取到商品数据</div>
    </div>`;
  }

  const MISSING_LABELS = {
    title: "名称",
    main_images_1x1: "1:1 主图",
    main_images_3x4: "3:4 主图",
    main_video_url: "主视频",
    detail_images: "图文详情",
    skus: "SKU",
    sku_name: "SKU 名称",
    sku_image_url: "SKU 图片",
    price: "优惠前价",
    sale_price: "展示活动价",
    sku_price: "优惠前价",
    sku_sale_price: "展示活动价",
    market_rank: "榜单排名",
  };

  function missingLabel(key) {
    const raw = asText(key);
    return MISSING_LABELS[raw] || raw || "未获取";
  }

  function displayPrice(value) {
    const s = asText(value);
    return s || "未获取";
  }

  function changeBadge(label) {
    return `<span class="badge amber comp-change-badge">${esc(label)}</span>`;
  }

  function positionChange(event) {
    if (event.kind === "added") return `新增 · 第 ${event.to_position} 位`;
    if (event.kind === "removed") return `移除 · 原第 ${event.from_position} 位`;
    return `顺序 · 第 ${event.from_position} 位 → 第 ${event.to_position} 位`;
  }

  function changePreview(value, label, kind = "image") {
    const url = safeMediaUrl(value);
    return url ? `<button type="button" class="comp-media-link comp-change-preview" data-comp-media="${esc(kind)}"
      data-comp-media-url="${esc(url)}" data-comp-media-caption="${esc(label)}">${esc(label)}</button>` : "";
  }

  function changeDetails(event) {
    const title = missingLabel(event.field);
    const sku = event.sku_id ? ` · ${asText(event.sku_name) || asText(event.sku_id)}（${asText(event.sku_id)}）` : "";
    if (event.field === "market_rank") {
      const before = marketRankLabel(event.before, event.before_rank);
      const after = marketRankLabel(event.after, event.after_rank);
      const diff = marketRankDelta(event.before_rank, event.after_rank);
      return `${esc(title + sku)} · ${esc(before)} → ${esc(after)}${marketRankDeltaHtml(diff)}`;
    }
    if (event.kind !== "updated") {
      const change = event.field === "detail_images" && event.kind === "removed"
        ? `减少 · 原第 ${event.from_position} 位` : positionChange(event);
      return `${esc(title + sku)} · ${esc(change)} ${changePreview(event.value, "查看图片")}`;
    }
    if (event.field === "main_video_url" || event.field === "sku_image_url") {
      const kind = event.field === "main_video_url" ? "video" : "image";
      return `${esc(title + sku)} · 已更换 ${changePreview(event.before, "原素材", kind)} ${changePreview(event.after, "新素材", kind)}`;
    }
    return `${esc(title + sku)} · ${esc(event.before)} → ${esc(event.after)}`;
  }

  function changeGroups(events) {
    return Array.from(new Set(events.map((event) => {
      if (event.field === "skus" && event.kind === "moved") return "SKU 顺序";
      if (event.kind === "moved" && ["main_images_1x1", "main_images_3x4"].includes(event.field)) {
        return `${missingLabel(event.field)}顺序`;
      }
      if (event.field === "sku_price" || event.field === "sku_sale_price") return "SKU 价格";
      return missingLabel(event.field);
    })));
  }

  function buildChanges(changes) {
    if (!changes) return "";
    const { baseline_at: baseline, events, unavailable } = changes;
    const description = changes.detail_status === "not_requested" ? "基础抓取未比较图文详情"
      : changes.detail_status === "baseline" ? "图文详情 · 已建立基准"
      : changes.detail_status === "unavailable" ? "图文详情 · 未取得完整图片，本次不比较" : "";
    const detailNote = description ? `<div class="comp-change-note">${esc(description)}</div>` : "";
    if (!baseline) return `<div class="comp-change-status">基准记录 · 无上一条可比较${detailNote}</div>`;
    const limit = unavailable.length
      ? `<div class="comp-change-note">部分字段缺少可比较数据 · ${esc(unavailable.map(missingLabel).join("、"))}</div>` : "";
    if (!events.length) {
      return `<div class="comp-change-status">${unavailable.length || description ? "已取得的数据未发现变化" : "未发现变化"}${limit}${detailNote}</div>`;
    }
    const detailEvents = events.filter(event => event.field === "detail_images");
    const additionCount = detailEvents.filter(event => event.kind === "added").length;
    const reductionCount = detailEvents.length - additionCount;
    const labels = changeGroups(events).filter(label => label !== "图文详情");
    if (detailEvents.length) labels.push(`图文详情新增 ${additionCount} 张、减少 ${reductionCount} 张`);
    return `<details class="comp-change-details">
      <summary>${changeBadge(`${events.length} 项变化`)} <span>${esc(labels.join("、"))}</span></summary>
      <div class="comp-change-note">对比上次成功快照 ${esc(formatTime(baseline))}</div>
      ${changes.detail_baseline_at && changes.detail_baseline_at !== baseline
        ? `<div class="comp-change-note">图文详情对比上次完整记录 ${esc(formatTime(changes.detail_baseline_at))}</div>` : ""}
      <ul>${events.map((event) => `<li>${changeDetails(event)}</li>`).join("")}</ul>
      ${limit}${detailNote}
    </details>`;
  }

  function buildSnapshot(snapshot, item) {
    const missing = Array.isArray(snapshot.missing) ? snapshot.missing : [];
    const events = snapshot.changes?.events || [];
    const hasTallEvents = events.some((e) => e.field === "main_images_3x4");
    const onlySquareMedia = !snapshot.main_images_3x4.length && snapshot.main_images_1x1.length > 0 && !hasTallEvents;
    const activeMediaTab = onlySquareMedia && state.mediaTab === "tall" ? "square" : state.mediaTab;
    const mediaTabs = onlySquareMedia
      ? { square: "1:1 主图", video: "主视频" }
      : { square: "1:1 主图", tall: "3:4 主图", video: "主视频" };
    const price = focusPrice(item, snapshot);
    const change = lastChange(item);
    const displayMissing = onlySquareMedia
      ? missing.filter((m) => m !== "main_images_3x4")
      : missing;
    const missingHtml = displayMissing.length
      ? `<div class="comp-missing-line"><span class="comp-missing-label">未获取项</span>${displayMissing.map((m) => `<span class="badge amber comp-missing-chip">${esc(missingLabel(m))}</span>`).join("")}</div>`
      : "";
    return `<div class="comp-snapshot">
      <div class="comp-detail-summary">
        <section class="comp-panel comp-price-panel" aria-label="主推 SKU 价格">
          <h3>主推 SKU 价格</h3>
          <strong>${esc(formatMoney(price?.value))}</strong>
          ${price ? `<span class="comp-price-source${price.label.includes("优惠前") ? " is-regular" : ""}">${esc(price.label)}</span>` : ""}
          <div class="comp-muted">${price?.sku.name ? `${esc(price.sku.name)} · ` : ""}共 ${snapshot.skus.length} 个 SKU</div>
        </section>
        <section class="comp-panel" aria-label="最近抓取与变化">
          <header class="comp-section-head"><h3>最近抓取与变化</h3><button type="button" class="btn btn-ghost" data-comp-screen="history" data-comp-history-key="${esc(change?.snapshot_id || "")}" data-comp-focus="latest-change">查看对比 →</button></header>
          <div class="comp-recent-times"><span>最近抓取 ${esc(formatTime(snapshot.captured_at) || "未获取")}</span><span>最近变化 ${esc(formatTime(change?.captured_at) || "无记录")}</span></div>
          ${change ? `<div class="comp-detail-tiles">${changeTiles(change, snapshot).slice(0, 4).join("")}</div>` : '<div class="comp-muted">暂无已确认的变化</div>'}
        </section>
      </div>
      ${missingHtml}
      ${buildChanges(snapshot.changes)}
      <div class="comp-media-tabs comp-filters" aria-label="切换商品媒体">
        ${Object.entries(mediaTabs).map(([key, label]) =>
          `<button type="button" data-comp-media-tab="${key}" data-comp-focus="media-tab:${key}" aria-pressed="${activeMediaTab === key}">${label}</button>`).join("")}
      </div>
      <div class="comp-media-sections" data-media-tab="${activeMediaTab}">
        ${buildMediaSection("1:1 主图", "1x1", snapshot.main_images_1x1, "1x1", events.filter((e) => e.field === "main_images_1x1"))}
        ${onlySquareMedia ? "" : buildMediaSection("3:4 主图", "3x4", snapshot.main_images_3x4, "3x4", events.filter((e) => e.field === "main_images_3x4"))}
        ${buildVideoSection(snapshot.main_video_url, events.some((e) => e.field === "main_video_url"))}
      </div>
      <div class="comp-detail-content">
        ${buildDescriptionGallery(snapshot)}
        ${buildSkuSection(snapshot.skus, events, item)}
      </div>
    </div>`;
  }

  function mediaImageCard(url, caption, focusKey, change = null) {
    return `<div class="comp-media-card${change ? " is-changed" : ""}">
      <button type="button" class="comp-media-btn" data-comp-media="image" data-comp-media-url="${esc(url)}"
        data-comp-media-caption="${esc(caption)}" data-comp-focus="${esc(focusKey)}" aria-label="在页面内查看 ${esc(caption)}">
        <img src="${esc(url)}" alt="${esc(caption)}" loading="lazy" referrerpolicy="no-referrer" data-comp-media-img />
        <span class="comp-media-fallback" data-comp-media-fallback hidden>图片加载失败</span>
      </button>
      <div class="comp-media-foot">
        ${change ? changeBadge(positionChange(change)) : ""}
        <a class="comp-media-link" href="${esc(url)}" target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer">原图 ↗</a>
        <button type="button" class="comp-media-retry" data-comp-media-retry data-comp-media-url="${esc(url)}" hidden>重试</button>
      </div>
    </div>`;
  }

  function buildMediaSection(title, key, urls, ratio, events) {
    const rawList = Array.isArray(urls) ? urls : [];
    const safeList = rawList.map((u, i) => ({ url: safeMediaUrl(u), index: i + 1 })).filter((entry) => entry.url);
    const invalidCount = rawList.length - safeList.length;
    const changesByPosition = new Map(events.filter((event) => event.to_position).map((event) => [event.to_position, event]));
    return `<section class="comp-media-section" data-media-panel="${ratio === "1x1" ? "square" : "tall"}" aria-label="${esc(title)}">
      <header class="comp-section-head">
        <h3>${esc(title)}</h3>
        ${safeList.length ? `<span class="comp-count">${safeList.length} 张</span>` : ""}
      </header>
      ${safeList.length
        ? `<div class="comp-media-grid is-${esc(ratio)}">
            ${safeList.map(({ url, index }) => mediaImageCard(url, `${title} ${index}`, `media:${key}:${index - 1}`, changesByPosition.get(index))).join("")}
          </div>`
        : `<div class="comp-missing-box">未获取</div>`}
      ${invalidCount > 0 ? `<div class="comp-hint">已忽略 ${invalidCount} 个无效链接</div>` : ""}
    </section>`;
  }

  function buildVideoSection(rawUrl, changed) {
    const url = safeMediaUrl(rawUrl);
    return `<section class="comp-media-section comp-video-section" data-media-panel="video" aria-label="主视频">
      <header class="comp-section-head">
        <h3>主视频</h3>
        ${changed ? changeBadge("已更换") : ""}
        ${url ? `<a class="comp-media-link" href="${esc(url)}" target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer">原视频 ↗</a>` : ""}
      </header>
      ${url
        ? `<div class="comp-media-card comp-video-card">
            <video class="comp-video" controls preload="metadata" playsinline src="${esc(url)}"
              data-comp-video data-comp-focus="video:0" aria-label="商品主视频"></video>
            <div class="comp-video-fallback" data-comp-media-fallback hidden>
              <span>视频无法加载</span>
              <button type="button" class="comp-media-retry" data-comp-media-retry data-comp-media-url="${esc(url)}">重试</button>
            </div>
            <div class="comp-media-foot">
              <a class="comp-media-link" href="${esc(url)}" target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer">新窗口播放 ↗</a>
              <button type="button" class="btn btn-ghost comp-lightbox-btn" data-comp-media="video"
                data-comp-media-url="${esc(url)}" data-comp-media-caption="主视频" data-comp-focus="video-open:0">放大播放</button>
            </div>
          </div>`
        : `<div class="comp-missing-box">未获取</div>`}
      ${rawUrl && !url ? `<div class="comp-hint">视频链接无效，已忽略</div>` : ""}
    </section>`;
  }

  function buildSkuSection(skus, events, item = null) {
    const list = Array.isArray(skus) ? skus : [];
    const skuChanges = new Map();
    for (const event of events) {
      if (!event.sku_id || event.kind === "removed") continue;
      if (!skuChanges.has(event.sku_id)) skuChanges.set(event.sku_id, {});
      skuChanges.get(event.sku_id)[event.field] = event;
    }
    return `<section class="comp-sku-section comp-panel" aria-label="SKU 列表">
      <header class="comp-section-head">
        <h3>SKU 规格与价格</h3>
        ${list.length ? `<span class="comp-count">${list.length} 个</span>` : ""}
      </header>
      ${item && list.length ? `<label class="comp-featured-picker">主推规格 <select aria-label="主推 SKU" data-comp-featured data-comp-focus="featured" ${state.busy[item.item_id]?.featured ? "disabled" : ""}>
        <option value="">自动取最低价</option>
        ${list.map((sku) => `<option value="${esc(sku.sku_id)}" ${sku.sku_id === item.featured_sku_id ? "selected" : ""}>${esc(sku.name || sku.sku_id)}</option>`).join("")}</select></label>` : ""}
      ${list.length
        ? `<div class="comp-table-wrap" tabindex="0" role="region" aria-label="SKU 价格表，可横向滚动">
            <table class="comp-sku-table">
              <thead>
                <tr>
                  <th scope="col">图片</th>
                  <th scope="col">名称</th>
                  <th scope="col">优惠前</th>
                  <th scope="col">展示活动价</th>
                </tr>
              </thead>
              <tbody>${(item && !state.detailSkuOpen ? list.slice(0, 4) : list).map((sku, i) =>
                buildSkuRow(sku, i, skuChanges.get(sku.sku_id), item?.featured_sku_id === sku.sku_id)).join("")}</tbody>
            </table>
          </div>`
        : `<div class="comp-missing-box">未获取</div>`}
      ${item && list.length > 4 ? `<button type="button" class="btn btn-ghost comp-expand" data-comp-toggle-skus data-comp-focus="expand-skus" aria-expanded="${state.detailSkuOpen}">${state.detailSkuOpen ? "收起 SKU" : `展开其余 ${list.length - 4} 个 SKU`}</button>` : ""}
    </section>`;
  }

  function buildSkuRow(sku, index, changes = {}, featured = false) {
    const id = sku.sku_id;
    const name = sku.name || "未获取";
    const img = safeMediaUrl(sku.image_url);
    const price = displayPrice(sku.price);
    const sale = displayPrice(sku.sale_price);
    const priceLabel = sku.price_label ? `<span class="comp-price-label">${esc(sku.price_label)}</span>` : "";
    const saleLabel = sku.sale_price_label ? `<span class="comp-price-label">${esc(sku.sale_price_label)}</span>` : "";
    const caption = `SKU 图片：${name}`.slice(0, 120);
    return `<tr${Object.keys(changes).length ? ' class="comp-changed-sku"' : ""}>
      <td class="comp-sku-img-cell">
        ${img ? `<button type="button" class="comp-sku-thumb-btn" data-comp-media="image"
            data-comp-media-url="${esc(img)}" data-comp-media-caption="${esc(caption)}"
            data-comp-focus="sku-media:${index}" aria-label="在页面内查看 ${esc(caption)}">
            <img src="${esc(img)}" alt="${esc(caption)}" loading="lazy" referrerpolicy="no-referrer" data-comp-sku-img />
            <span class="comp-sku-img-empty" data-comp-sku-fallback hidden>加载失败</span>
          </button>` : `<span class="comp-sku-img-empty">未获取</span>`}
        ${changes.sku_image_url ? changeBadge("换图") : ""}
      </td>
      <td>
        <div class="comp-sku-name">${esc(name)}</div>
        ${featured ? '<span class="comp-price-source">指定主推</span>' : ""}
        ${id ? `<div class="comp-sku-id">ID ${esc(id)}</div>` : ""}
        ${changes.skus ? changeBadge(positionChange(changes.skus)) : ""}
        ${changes.sku_name ? `<div class="comp-change-note">原名称 ${esc(changes.sku_name.before)}</div>` : ""}
      </td>
      <td>
        <div class="comp-price${price === "未获取" ? " is-missing" : ""}">${esc(price)}</div>
        ${priceLabel}
        ${changes.sku_price ? `<div class="comp-change-note">原价 ${esc(changes.sku_price.before)}</div>` : ""}
      </td>
      <td>
        <div class="comp-price${sale === "未获取" ? " is-missing" : ""}">${esc(sale)}</div>
        ${saleLabel}
        ${changes.sku_sale_price ? `<div class="comp-change-note">原展示活动价 ${esc(changes.sku_sale_price.before)}</div>` : ""}
      </td>
    </tr>`;
  }

  function buildDescriptionGallery(snapshot) {
    const images = snapshot.detail_images;
    const events = snapshot.changes?.events.filter((event) => event.field === "detail_images") || [];
    const added = events.filter((event) => event.kind === "added");
    const removed = events.filter((event) => event.kind === "removed");
    const stateLabel = {
      baseline: "已建立图文基准",
      not_requested: "基础抓取不读取详情图，可选择「打开页面补充」",
      unavailable: "本次未取得完整图片",
      compared: events.length ? "" : "未发现增减",
    }[snapshot.changes?.detail_status] || "";
    return `<section class="comp-description comp-panel" aria-label="图文详情">
      <header class="comp-section-head"><h3>图文详情</h3>
        <span class="comp-count">${images.length ? `${images.length} 张` : "未获取"}</span>
        ${events.length ? changeBadge(`新增 ${added.length} 张 · 减少 ${removed.length} 张`) : ""}
      </header>
      ${images.length ? `<button type="button" class="comp-image-stack" data-comp-toggle-gallery data-comp-focus="gallery" aria-expanded="${state.detailGalleryOpen}" aria-label="${state.detailGalleryOpen ? "收起" : "展开"}全部 ${images.length} 张详情图">
        <span class="comp-stack-images">${images.slice(0, 5).reverse().map((url, index) =>
          `<span class="comp-stack-layer" style="--stack-index:${index}">${listThumb(url, "")}</span>`).join("")}</span>
        ${images.length > 5 ? `<span class="comp-stack-remainder">+${images.length - 5} 张</span>` : ""}
        <span class="comp-stack-action">${state.detailGalleryOpen ? "收起详情图" : "展开全部详情图"} →</span>
      </button>` : '<div class="comp-missing-box">本次未获取图文详情</div>'}
      ${stateLabel ? `<div class="comp-change-note">${esc(stateLabel)}</div>` : ""}
      ${state.detailGalleryOpen ? `<div class="comp-media-grid comp-description-grid">${images.map((raw, index) => {
        const url = safeMediaUrl(raw);
        const event = added.find((entry) => entry.to_position === index + 1);
        return url ? mediaImageCard(url, `详情图 ${index + 1}`, `desc:${index}`, event) : "";
      }).join("")}</div>` : ""}
      ${events.length ? `<button type="button" class="btn btn-ghost" data-comp-screen="history" data-comp-history-key="${esc(snapshot.snapshot_id)}" data-comp-focus="desc-changes">查看新增与减少</button>` : ""}
    </section>`;
  }

  function historyKey(snapshot, index) {
    return snapshot.snapshot_id || `record:${index}:${snapshot.captured_at}`;
  }

  function historyLabel(record) {
    if (record.changes?.events.length) return `${record.changes.events.length} 项变化`;
    if (record.missing.length || record.changes?.detail_status === "unavailable") return "存在缺项";
    return record.changes?.baseline_at ? "无变化" : "基准记录";
  }

  function buildHistory(item) {
    const records = state.detailLoadedFor === item.item_id ? state.history : [];
    return `<section class="comp-history-section comp-panel" aria-label="近期记录">
      <header class="comp-section-head"><h3>近期抓取记录</h3>
        ${records.length ? `<span class="comp-count">${records.length} 条</span>` : ""}
        <button type="button" class="btn btn-primary" data-comp-screen="history" data-comp-focus="history-all">进入对比与采集明细 →</button>
      </header>
      ${records.length ? `<div class="comp-recent-strip">${records.slice(0, 4).map((record, index) =>
        `<button type="button" data-comp-screen="history" data-comp-history-key="${esc(historyKey(record, index))}" data-comp-focus="recent:${index}">
          <time>${esc(formatTime(record.captured_at))}</time><span>${esc(historyLabel(record))}</span>
        </button>`).join("")}</div>` : `<div class="comp-muted">${state.detailLoading ? "正在加载近期记录…" : "暂无历史记录"}</div>`}
    </section>`;
  }

  const HISTORY_FILTERS = {
    all: ["全部", () => true],
    changes: ["仅变化", (record) => Boolean(record.changes?.events.length)],
    missing: ["含缺项", (record) => Boolean(record.missing.length || record.changes?.detail_status === "unavailable")],
  };

  function buildComparison(item) {
    const records = state.history.map((record, index) => ({ record, key: historyKey(record, index) }))
      .filter(({ record }) => HISTORY_FILTERS[state.historyFilter][1](record));
    const current = records.find((row) => row.key === state.historyKey) || records[0];
    return `${buildBack("detail", "返回商品详情")}
      <section class="comp-comparison-head"><div><h2>变更历史与采集明细</h2><span>${esc(itemTitle(item))} · ID ${esc(item.item_id)}</span></div>
        <div class="comp-filters" aria-label="历史筛选">${Object.entries(HISTORY_FILTERS).map(([key, [label, test]]) =>
          `<button type="button" data-comp-history-filter="${key}" data-comp-focus="history-filter:${key}" aria-pressed="${state.historyFilter === key}">${label} ${state.history.filter(test).length}</button>`).join("")}</div>
      </section>
      ${state.detailError ? `<div class="comp-alert is-error" role="alert">${esc(state.detailError)} <button class="btn" type="button" data-comp-retry-detail data-comp-focus="retry-detail">重试</button></div>` : ""}
      ${records.length ? `<div class="comp-history-layout">
        <label class="comp-timeline-mobile">抓取记录 <select data-comp-record-select data-comp-focus="mobile-record" aria-label="选择抓取记录">
          ${records.map(({ record, key }) => `<option value="${esc(key)}" ${key === current.key ? "selected" : ""}>${esc(formatTime(record.captured_at))} · ${esc(historyLabel(record))}</option>`).join("")}</select></label>
        <aside class="card comp-timeline" aria-label="抓取时间线"><h3>抓取时间线</h3>
          ${records.map(({ record, key }) => `<button type="button" data-comp-record="${esc(key)}" data-comp-focus="record:${esc(key)}" aria-pressed="${key === current.key}">
            <time>${esc(formatTime(record.captured_at))}</time><strong>${esc(historyLabel(record))}</strong>
            ${record.changes?.events.length ? `<small>${esc(changeGroups(record.changes.events).join("、"))}</small>` : ""}
          </button>`).join("")}
        </aside>
        <div class="comp-history-inspector">${buildComparisonEvents(current.record)}${buildCollectionDetails(current.record)}</div>
      </div>` : `<div class="card"><div class="empty-state">${state.detailLoading ? "正在加载历史记录…" : "暂无符合条件的抓取记录"}</div></div>`}`;
  }

  function comparisonValue(raw, side, kind, index) {
    if (!raw) return `<div class="comp-compare-version"><span>${side}</span><span class="comp-muted">—</span></div>`;
    const url = safeMediaUrl(raw);
    return `<div class="comp-compare-version"><span>${side}</span>
      ${url && kind !== "text" ? `<button type="button" data-comp-media="${kind}" data-comp-media-url="${esc(url)}" data-comp-media-caption="${side}" data-comp-focus="compare:${index}:${side}">
        ${kind === "video" ? '<span class="comp-video-preview">▶ 查看视频</span>' : listThumb(url, "")}
      </button>` : `<strong>${esc(raw)}</strong>`}
    </div>`;
  }

  function comparisonCard(event, index) {
    const image = ["main_images_1x1", "main_images_3x4", "sku_image_url"].includes(event.field);
    const kind = image ? "image" : event.field === "main_video_url" ? "video" : "text";
    const price = ["sku_price", "sku_sale_price"].includes(event.field);
    let before = event.before;
    let after = event.after;
    if (event.field === "market_rank") {
      before = marketRankLabel(event.before, event.before_rank);
      after = marketRankLabel(event.after, event.after_rank);
    }
    if (event.kind !== "updated") {
      before = event.kind === "added" ? "" : event.value;
      after = event.kind === "removed" ? "" : event.value;
      if (!event.value && event.field === "skus") {
        before = event.from_position ? `第 ${event.from_position} 位` : "";
        after = event.to_position ? `第 ${event.to_position} 位` : "";
      }
    }
    if (price) {
      before = formatMoney(before);
      after = formatMoney(after);
    }
    const rankDiff = event.field === "market_rank" ? marketRankDelta(event.before_rank, event.after_rank) : 0;
    const change = event.field === "market_rank"
      ? marketRankChangeText(event)
      : (event.kind === "updated" ? (event.to_position ? `换图 · 第 ${event.to_position} 位` : "已更新") : positionChange(event));
    const name = event.sku_id ? ` · ${asText(event.sku_name) || asText(event.sku_id)}` : "";
    return `<article class="comp-comparison-card">
      <div class="comp-section-head"><strong>${esc(missingLabel(event.field) + name)}</strong>${changeBadge(change)}${rankDiff ? marketRankDeltaHtml(rankDiff) : ""}</div>
      <div class="comp-compare-pair">${comparisonValue(before, "变更前", kind, index)}<span aria-hidden="true">→</span>${comparisonValue(after, "变更后", kind, index)}</div>
    </article>`;
  }

  function comparisonEntries(events) {
    const key = (event, position) => `${event.field}:${position}`;
    const added = new Map(events.filter((event) => ["main_images_1x1", "main_images_3x4"].includes(event.field) && event.kind === "added")
      .map((event) => [key(event, event.to_position), event]));
    const paired = new Map(events.filter((event) => event.kind === "removed" && added.has(key(event, event.from_position)))
      .map((event) => [key(event, event.from_position), event]));
    return events.flatMap((event) => {
      if (event.kind === "removed" && paired.has(key(event, event.from_position))) return [];
      const old = event.kind === "added" && paired.get(key(event, event.to_position));
      return [old ? { ...event, kind: "updated", before: old.value, after: event.value } : event];
    });
  }

  function buildComparisonEvents(record) {
    const changes = record.changes;
    const events = changes?.events || [];
    const descriptions = events.filter((event) => event.field === "detail_images");
    const added = descriptions.filter((event) => event.kind === "added");
    const removed = descriptions.filter((event) => event.kind === "removed");
    const other = comparisonEntries(events.filter((event) => event.field !== "detail_images"));
    return `<section class="card comp-diff-section" aria-label="变更前后对比">
      <header class="comp-section-head"><h3>变更前后对比</h3>${events.length ? changeBadge(`${events.length} 项变化`) : ""}</header>
      <div class="comp-change-note">选中 ${esc(formatTime(record.captured_at))}${changes?.baseline_at ? ` · 对比 ${esc(formatTime(changes.baseline_at))}` : " · 基准记录"}</div>
      ${other.length ? `<div class="comp-diff-grid">${other.map(comparisonCard).join("")}</div>` : ""}
      ${record.detail_count || changes?.detail_status ? `<div class="comp-description-changes">
        <strong>图文详情</strong>
        ${changes?.detail_status === "compared" ? `<span class="comp-diff-count added">新增 ${added.length} 张</span><span class="comp-diff-count removed">减少 ${removed.length} 张</span>`
          : `<span class="comp-muted">${changes?.detail_status === "not_requested" ? "基础抓取未请求详情图" : changes?.detail_status === "unavailable" ? "本次未取得完整图片" : "图文基准记录"}</span>`}
        ${changes?.detail_baseline_at && changes.detail_baseline_at !== changes.baseline_at ? `<span class="comp-muted">对比上次完整记录 ${esc(formatTime(changes.detail_baseline_at))}</span>` : ""}
        ${descriptions.length ? `<div class="comp-description-diff-grid">${[...added, ...removed].map((event, index) =>
          `<div><small>${event.kind === "added" ? `新增 · 第 ${event.to_position} 位` : `减少 · 原第 ${event.from_position} 位`}</small>
          ${comparisonValue(event.value, "查看图文图片", "image", `desc:${index}`)}</div>`).join("")}</div>` : ""}
      </div>` : ""}
      ${!events.length ? `<p class="comp-muted">${changes?.baseline_at ? "已比较字段未发现变化" : "暂无上一条记录可比较"}</p>` : ""}
      ${changes?.unavailable.length ? `<p class="comp-change-note">无法比较：${esc(changes.unavailable.map(missingLabel).join("、"))}</p>` : ""}
    </section>`;
  }

  function buildCollectionDetails(record) {
    const skuCount = record.skus.length;
    const count = (key) => record.skus.filter((sku) => Boolean(sku[key])).length;
    const mr = record.market_rank && typeof record.market_rank === "object" ? record.market_rank : null;
    const mrStatus = asText(mr?.status) || "missing";
    const mrRank = marketRankNumber(mr);
    const mrError = asText(mr?.error);
    const marketRankRow = mrStatus === "ranked" && mrRank !== null
      ? ["市场榜单", `#${mrRank}`, true, "已上榜", "green"]
      : mrStatus === "unranked"
        ? ["市场榜单", "-", true, "未上榜", ""]
        : mrStatus === "timeout"
          ? ["市场榜单", mrError || "生意参谋榜单排名查询超时", false, "超时", "red"]
          : mrStatus === "missing"
            ? ["市场榜单", "—", false, "未获取", "amber"]
            : ["市场榜单", mrError || marketRankReason(mrStatus) || "—", false, "未获取", "amber"];
    const outcomes = [
      ["商品名称", record.title, Boolean(record.title)],
      ["1:1 主图", record.main_images_1x1.length ? `${record.main_images_1x1.length} 张` : "", Boolean(record.main_images_1x1.length)],
      ["3:4 主图", record.main_images_3x4.length ? `${record.main_images_3x4.length} 张` : "", Boolean(record.main_images_3x4.length)],
      ["主视频", record.main_video_url ? "1 条" : "", Boolean(record.main_video_url)],
      ["图文详情", record.detail_count ? `${record.detail_count} 张` : "", Boolean(record.detail_count)],
      ["SKU 规格", skuCount ? `${skuCount} 个` : "", Boolean(skuCount)],
      ...[["SKU 图片", "image_url"], ["优惠前价", "price"], ["展示活动价", "sale_price"]].map(([label, key]) => {
        const present = count(key);
        return [label, skuCount ? `${present} / ${skuCount} 个 SKU` : "", present > 0 && present === skuCount];
      }),
      marketRankRow,
    ];
    const completed = outcomes.filter((row) => row[2]).length;
    return `<section class="card comp-collected" aria-label="采集明细">
      <header class="comp-section-head"><h3>采集明细与字段覆盖</h3><span class="comp-count">完整字段 ${completed} / ${outcomes.length}</span></header>
      <div class="comp-collected-meta"><span>数据来源 <strong>专用买家账号</strong></span><span>抓取时间 <strong>${esc(formatTime(record.captured_at) || "未获取")}</strong></span></div>
      <table><thead><tr><th scope="col">字段</th><th scope="col">状态</th><th scope="col">采集结果</th></tr></thead><tbody>
        ${outcomes.map(([label, value, complete, statusText, tone]) => `<tr><th scope="row">${label}</th>
          <td><span class="badge ${tone !== undefined ? tone : (complete ? "green" : "amber")}">${esc(statusText || (complete ? "已获取" : value && !value.startsWith("0 /") ? "部分获取" : "未获取"))}</span></td>
          <td>${esc(value || "—")}</td></tr>`).join("")}
      </tbody></table>
      ${skuCount ? `<details class="comp-collected-skus"><summary>查看本次 ${skuCount} 个 SKU 明细</summary>${buildSkuSection(record.skus, record.changes?.events || [])}</details>` : ""}
    </section>`;
  }

  async function render(host) {
    setRoot(host);
    state.active = true;
    state.renderSeq += 1;
    const now = Date.now();
    const hasFreshList = state.items.length > 0 && state.listLoadedAt > 0
      && (now - state.listLoadedAt) < 30000;
    state.refreshing = false;
    state.listError = "";
    state.detailError = "";
    state.detailLoading = false;
    state.addOpen = false;
    state.add = { url: "", label: "", busy: false, error: "" };
    state.intervalDrafts = {};
    state.busy = {};
    state.itemErrors = {};
    state.rankErrors = {};
    state.cateDrafts = {};
    state.buyerAction = { busy: false, windowOpen: false, feedback: "", feedbackTone: "", remoteUrl: "" };
    if (hasFreshList) {
      state.loading = false;
      if (!findItem(state.selectedId)) {
        state.selectedId = state.items.length ? state.items[0].item_id : "";
      }
      const detailFresh = state.detail && state.detailLoadedFor === state.selectedId
        && state.detailLoadedAt > 0 && (now - state.detailLoadedAt) < 30000;
      if (state.screen !== "list" && state.selectedId && detailFresh) {
        state.history = state.detail.history || [];
      } else {
        state.screen = "list";
        if (!detailFresh) {
          state.detail = null;
          state.history = [];
          state.detailLoadedFor = "";
          state.historyFilter = "all";
          state.historyKey = "";
          state.detailLoadedAt = 0;
        }
      }
      ensureRootBound();
      paint();
      void loadList({ silent: true, quiet: true }).then((ok) => {
        if (ok && state.active && state.screen !== "list" && state.selectedId) {
          void loadDetail(state.selectedId, { silent: true });
        }
      }).catch(() => {});
      return;
    }
    state.loading = true;
    state.detailLoadedFor = "";
    state.items = [];
    state.detail = null;
    state.history = [];
    state.screen = "list";
    state.historyFilter = "all";
    state.historyKey = "";
    state.listLoadedAt = 0;
    state.detailLoadedAt = 0;
    state.config = { buyer_instance: "", scheduler_enabled: null };
    state.buyer = {
      loading: true,
      loaded: false,
      error: "",
      binding: {
        instance_id: "", label: "", status: "", verified_at: "", last_error: "", paused_reason: "",
      },
      coverage: null,
      browser: null,
    };
    ensureRootBound();
    paint();
    await loadList({ silent: true });
  }

  async function refresh(options = {}) {
    if (!isActive()) return;
    const silent = Boolean(options && options.silent);
    if (!silent) {
      state.itemErrors = {};
      state.listLoadedAt = 0;
      state.detailLoadedAt = 0;
    }
    const ok = await loadList({ silent });
    if (!ok || !isActive()) return;
    if (state.screen !== "list" && state.selectedId) await loadDetail(state.selectedId, { silent: true });
  }

  function leave() {
    state.active = false;
    state.renderSeq += 1;
    state.listSeq += 1;
    state.detailSeq += 1;
    if (listController) {
      try { listController.abort(); } catch (_) {}
      listController = null;
    }
    if (detailController) {
      try { detailController.abort(); } catch (_) {}
      detailController = null;
    }
    clearTimeout(state.terminalTimer);
    state.terminalTimer = null;
    stopAllFetchTracking();
    closeLightbox(false);
    state.refreshing = false;
    state.loading = false;
  }

  function getItemById(id) {
    const key = asText(id);
    if (!key) return null;
    return findItem(key) || (state.detail?.item?.item_id === key ? state.detail.item : null);
  }

  function validateProductUrl(raw) {
    const s = asText(raw);
    if (!s) return "请输入淘宝 / 天猫商品链接";
    if (!/^https?:\/\//i.test(s)) return "请输入以 http:// 或 https:// 开头的完整链接";
    let u;
    try { u = new URL(s); } catch (_) { return "请输入完整的商品链接"; }
    if ((u.protocol !== "http:" && u.protocol !== "https:") || !u.hostname) return "仅支持 http/https 链接";
    if (u.username || u.password) return "链接格式不安全，请去掉账号信息后重试";
    return "";
  }

  async function submitAdd() {
    if (state.add.busy) return;
    const url = asText(state.add.url);
    const label = asText(state.add.label);
    const problem = validateProductUrl(url);
    if (problem) {
      state.add.error = problem;
      paint();
      return;
    }
    state.add.busy = true;
    state.add.error = "";
    paint();
    try {
      const payload = { url };
      if (label) payload.label = label;
      const res = await requestJson("POST", "/api/competitors/item", payload);
      if (!isActive()) return;
      state.listLoadedAt = 0;
      state.detailLoadedAt = 0;
      const beforeIds = new Set(state.items.map((it) => it.item_id));
      const returned = extractItemResponse(res, url);
      state.add.busy = false;
      state.add.url = "";
      state.add.label = "";
      state.addOpen = false;
      let targetId = returned?.item_id || "";
      await loadList({ silent: true, quiet: true });
      if (!isActive()) return;
      if (!targetId) {
        const added = state.items.find((it) => !beforeIds.has(it.item_id));
        const matched = state.items.find((it) => it.url === url);
        targetId = added?.item_id || matched?.item_id || "";
      }
      if (targetId && findItem(targetId)) state.selectedId = targetId;
      paint();
      const paused = returned ? !returned.enabled : true;
      showToast(paused ? "已保存监控对象，当前为暂停" : "已保存监控对象", "success");
    } catch (err) {
      if (!isActive()) return;
      state.add.busy = false;
      const msg = errorText(err, "请稍后重试");
      state.add.error = `添加失败：${msg}`;
      paint();
    }
  }

  async function setItemEnabled(id, enabled) {
    const key = asText(id);
    const item = getItemById(key);
    if (!item || state.busy[key]?.toggle) return;
    if (!item.url) {
      state.itemErrors[key] = "缺少商品链接，无法更新启停状态";
      paint();
      return;
    }
    state.busy[key] = { ...(state.busy[key] || {}), toggle: true };
    delete state.itemErrors[key];
    paint();
    try {
      const res = await requestJson("POST", "/api/competitors/item", { url: item.url, enabled: Boolean(enabled) });
      if (!isActive()) return;
      state.listLoadedAt = 0;
      state.detailLoadedAt = 0;
      const returned = extractItemResponse(res, item.url);
      if (!returned && findItem(key)) mergeItem({ ...item, enabled: Boolean(enabled) });
      await loadList({ silent: true, quiet: true });
      if (!isActive()) return;
      state.busy[key] = { ...(state.busy[key] || {}), toggle: false };
      paint();
      if (enabled && state.config.scheduler_enabled === false) {
        showToast("已启用该监控；本机定时不可用，可手动抓取", "info", 3800);
      } else {
        showToast(enabled ? "已开启自动监控" : "已暂停该监控", "success");
      }
    } catch (err) {
      if (!isActive()) return;
      state.busy[key] = { ...(state.busy[key] || {}), toggle: false };
      const msg = errorText(err, "请稍后重试");
      state.itemErrors[key] = `更新启停失败：${msg}`;
      paint();
    }
  }

  async function saveItemInterval(id, rawValue) {
    const key = asText(id);
    const item = getItemById(key);
    if (!item || state.busy[key]?.interval) return;
    const raw = asText(rawValue);
    const minutes = Number(raw);
    if (!raw || !Number.isInteger(minutes) || minutes < MIN_INTERVAL || minutes > MAX_INTERVAL) {
      state.itemErrors[key] = `监控间隔需为 ${MIN_INTERVAL}–${MAX_INTERVAL} 之间的整数分钟`;
      paint();
      return;
    }
    if (!item.url) {
      state.itemErrors[key] = "缺少商品链接，无法保存间隔";
      paint();
      return;
    }
    state.busy[key] = { ...(state.busy[key] || {}), interval: true };
    delete state.itemErrors[key];
    paint();
    try {
      const res = await requestJson("POST", "/api/competitors/item", { url: item.url, interval_minutes: minutes });
      if (!isActive()) return;
      state.listLoadedAt = 0;
      state.detailLoadedAt = 0;
      const returned = extractItemResponse(res, item.url);
      if (!returned && findItem(key)) mergeItem({ ...item, interval_minutes: minutes });
      delete state.intervalDrafts[key];
      await loadList({ silent: true, quiet: true });
      if (!isActive()) return;
      state.busy[key] = { ...(state.busy[key] || {}), interval: false };
      paint();
      showToast(`间隔已保存：每 ${minutes} 分钟`, "success");
    } catch (err) {
      if (!isActive()) return;
      state.busy[key] = { ...(state.busy[key] || {}), interval: false };
      const msg = errorText(err, "请稍后重试");
      state.itemErrors[key] = `保存间隔失败：${msg}`;
      paint();
    }
  }

  function fetchBaseline(item) {
    return {
      last_checked_at: item.last_checked_at || "",
      last_success_at: item.last_success_at || "",
      captured_at: item.latest?.captured_at || "",
      last_error: item.last_error || "",
    };
  }

  function fetchProgressed(item, baseline) {
    if (!baseline) return true;
    return String(item.last_checked_at || "") !== baseline.last_checked_at
      || String(item.last_success_at || "") !== baseline.last_success_at
      || String(item.latest?.captured_at || "") !== baseline.captured_at
      || String(item.last_error || "") !== baseline.last_error;
  }

  function stopFetchTracking(id) {
    const entry = state.fetching[id];
    if (entry?.timer) clearTimeout(entry.timer);
    delete state.fetching[id];
  }

  function stopAllFetchTracking() {
    for (const id of Object.keys(state.fetching)) stopFetchTracking(id);
  }

  function startFetchTracking(id, taskId, item) {
    stopFetchTracking(id);
    const entry = {
      taskId,
      startedAt: Date.now(),
      attempts: 0,
      errors: 0,
      timer: null,
      inFlight: false,
      baseline: fetchBaseline(item),
    };
    state.fetching[id] = entry;
    entry.timer = setTimeout(() => { pollFetchItem(id, entry); }, 1200);
  }

  async function pollFetchItem(id, entry) {
    if (!isActive() || state.fetching[id] !== entry || entry.inFlight) return;
    entry.inFlight = true;
    if (entry.timer) clearTimeout(entry.timer);
    entry.timer = null;
    entry.attempts += 1;
    try {
      const data = await requestJson("GET", `/api/competitors?item_id=${encodeURIComponent(id)}`);
      if (!isActive() || state.fetching[id] !== entry) return;
      const parsed = parseDetailResponse(data, id);
      if (parsed.config) state.config = { ...state.config, ...parsed.config };
      if (parsed.items) {
        state.items = parsed.items;
        state.listLoadedAt = Date.now();
        if (!findItem(id)) {
          stopFetchTracking(id);
          state.listError = "该监控对象已不存在，列表已更新";
          paint();
          showToast("监控对象已不存在", "info");
          return;
        }
      }
      if (parsed.item) mergeItem(parsed.item);
      const current = findItem(id) || parsed.item;
      if (!current) {
        stopFetchTracking(id);
        paint();
        return;
      }
      if (state.selectedId === id && Array.isArray(parsed.history)) {
        state.detail = { item: parsed.item || current, history: parsed.history };
        state.history = parsed.history;
        state.detailLoadedFor = id;
        state.detailLoadedAt = Date.now();
        state.detailError = "";
        state.detailLoading = false;
      }
      if (fetchProgressed(current, entry.baseline)) {
        stopFetchTracking(id);
        if (current.last_error) {
          delete state.itemErrors[id];
          paint();
        } else {
          delete state.itemErrors[id];
          paint();
          const partial = current.latest?.missing.length || current.latest?.changes?.detail_status === "unavailable";
          if (partial) showToast("快照已更新，部分字段未获取，可在详情查看", "info");
          else showToast(current.latest?.changes?.detail_status === "not_requested"
            ? "基础信息已更新" : "抓取完成，快照已更新", "success");
        }
        return;
      }
      paint();
      if (entry.attempts >= LIST_POLL_MAX) {
        stopFetchTracking(id);
        paint();
        showToast("抓取任务仍在进行，请稍后刷新查看", "info", 4200);
        return;
      }
      entry.timer = setTimeout(() => { pollFetchItem(id, entry); }, LIST_POLL_MS);
    } catch (err) {
      if (!isActive() || state.fetching[id] !== entry) return;
      entry.errors += 1;
      if (entry.errors >= 3) {
        stopFetchTracking(id);
        state.itemErrors[id] = `抓取状态查询失败：${errorText(err, "请稍后刷新")}`;
        paint();
        return;
      }
      entry.timer = setTimeout(() => { pollFetchItem(id, entry); }, LIST_POLL_MS * entry.errors);
    } finally {
      entry.inFlight = false;
    }
  }

  async function triggerFetch(id, rendered = false) {
    const key = asText(id);
    const item = getItemById(key);
    if (!item || state.busy[key]?.fetch || state.fetching[key]) return;
    state.busy[key] = { ...(state.busy[key] || {}), fetch: true };
    delete state.itemErrors[key];
    paint();
    try {
      const payload = { item_id: key };
      if (rendered) payload.rendered = true;
      const res = await requestJson("POST", "/api/competitors/fetch", payload);
      if (!isActive()) return;
      state.listLoadedAt = 0;
      state.detailLoadedAt = 0;
      const rawTaskId = res && typeof res === "object" ? res.task_id : undefined;
      if (rawTaskId === undefined || rawTaskId === null || asText(rawTaskId) === "") {
        throw new Error("抓取请求未返回任务编号");
      }
      const taskId = asText(rawTaskId);
      state.busy[key] = { ...(state.busy[key] || {}), fetch: false };
      startFetchTracking(key, taskId, item);
      try { globalThis.window?.MiaoTasks?.refresh?.(); } catch (_) {}
      paint();
      showToast("已提交抓取任务", "success");
    } catch (err) {
      if (!isActive()) return;
      state.busy[key] = { ...(state.busy[key] || {}), fetch: false };
      const msg = errorText(err, "提交抓取失败");
      state.itemErrors[key] = `抓取失败：${msg}`;
      paint();
    }
  }

  async function refreshMarketRank(id) {
    const key = asText(id);
    const item = getItemById(key);
    if (!item || state.busy[key]?.rank) return;
    state.busy[key] = { ...(state.busy[key] || {}), rank: true };
    delete state.rankErrors[key];
    paint();
    try {
      const res = await requestJson("POST", "/api/competitors/rank", { item_id: key }, { timeoutMs: 60000 });
      if (!isActive()) return;
      state.listLoadedAt = 0;
      state.detailLoadedAt = 0;
      const payload = normalizeMarketRank(res?.market_rank);
      const returned = extractItemResponse(res);
      if (returned && payload && !returned.market_rank) {
        mergeItem({
          ...returned,
          cate_name: payload.cate_name || returned.cate_name,
          market_rank: payload,
        });
      } else if (!returned && payload) {
        mergeItem({
          ...item,
          cate_name: payload.cate_name || item.cate_name,
          market_rank: payload,
        });
      }
      state.busy[key] = { ...(state.busy[key] || {}), rank: false };
      delete state.rankErrors[key];
      paint();
      const updatedMr = itemMarketRank(getItemById(key) || item);
      const latestRank = marketRankNumber(updatedMr);
      if (updatedMr?.status === "not_authorized") {
        showToast("当前店铺未开通该类目市场排行，后续抓取将跳过查榜", "info");
      } else if (latestRank) {
        showToast(`榜单排名已刷新：#${latestRank}`, "success");
      } else if (updatedMr?.status === "unranked") {
        showToast(
          updatedMr.cate_name ? `已开通「${updatedMr.cate_name}」，当前暂未进入实时 Top 300` : "榜单排名已刷新（暂未上榜）",
          "success",
        );
      } else {
        showToast("榜单排名已刷新", "success");
      }
    } catch (err) {
      if (!isActive()) return;
      state.busy[key] = { ...(state.busy[key] || {}), rank: false };
      const data = err?.data && typeof err.data === "object" ? err.data : {};
      const isTimeout = Number(err?.status) === 504 || err?.code === "rank_timeout" || err?.code === "timeout";
      const message = isTimeout
        ? (asText(data.error) || "生意参谋榜单排名查询超时")
        : (errorText(err, "榜单排名刷新失败") || "榜单排名刷新失败");
      const current = getItemById(key) || item;
      const nextMr = normalizeMarketRank(data.market_rank) || {
        status: isTimeout ? "timeout" : "error",
        rank: null,
        cate_id: asText(current.cate_id) || asText(current.market_rank?.cate_id),
        cate_name: asText(current.cate_name) || asText(current.market_rank?.cate_name),
        update_time: "",
        pay_byr_cnt: "",
        uv: "",
        error: message,
        checked_at: new Date().toISOString(),
      };
      if (isTimeout) {
        nextMr.status = "timeout";
        if (!nextMr.error) nextMr.error = message;
      }
      mergeItem({ ...current, market_rank: nextMr });
      state.rankErrors[key] = message;
      paint();
      showToast(message, "error");
    }
  }

  async function saveCateId(id, rawValue) {
    const key = asText(id);
    const item = getItemById(key);
    if (!item || state.busy[key]?.cate) return;
    const cateId = asText(rawValue);
    if (!cateId) {
      state.itemErrors[key] = "请输入类目 ID";
      paint();
      return;
    }
    if (!/^[0-9A-Za-z_-]{1,64}$/.test(cateId)) {
      state.itemErrors[key] = "类目 ID 格式无效，请填写数字类目 ID";
      paint();
      return;
    }
    state.busy[key] = { ...(state.busy[key] || {}), cate: true };
    delete state.itemErrors[key];
    paint();
    try {
      const res = await requestJson("POST", "/api/competitors/item", { item_id: key, cate_id: cateId });
      if (!isActive()) return;
      state.listLoadedAt = 0;
      state.detailLoadedAt = 0;
      const returned = extractItemResponse(res, item.url);
      const cateChanged = cateId !== asText(item.cate_id);
      if (!returned) {
        mergeItem({
          ...item,
          cate_id: cateId,
          cate_id_provided: true,
          ...(cateChanged ? {
            cate_name: "",
            cate_name_provided: true,
            market_rank: null,
            market_rank_provided: true,
          } : {}),
        });
      } else if (asText(returned.cate_id) !== cateId) {
        mergeItem({
          ...returned,
          cate_id: cateId,
          cate_id_provided: true,
          ...(cateChanged ? {
            cate_name: "",
            cate_name_provided: true,
            market_rank: null,
            market_rank_provided: true,
          } : {}),
        });
      }
      delete state.cateDrafts[key];
      delete state.rankErrors[key];
      state.busy[key] = { ...(state.busy[key] || {}), cate: false };
      paint();
      showToast(`类目 ID 已保存：${cateId}`, "success");
    } catch (err) {
      if (!isActive()) return;
      state.busy[key] = { ...(state.busy[key] || {}), cate: false };
      state.itemErrors[key] = `保存类目 ID 失败：${errorText(err, "请稍后重试")}`;
      paint();
    }
  }

  async function selectItem(id, screen = "detail", keyToOpen = "") {
    const key = asText(id);
    if (!key || !findItem(key)) return;
    if (key !== state.selectedId) {
      state.detailGalleryOpen = false;
      state.detailSkuOpen = false;
      state.mediaTab = "square";
    }
    state.selectedId = key;
    state.screen = screen;
    state.historyKey = keyToOpen;
    state.historyFilter = "all";
    state.detailError = "";
    if (state.detailLoadedFor === key) {
      paint();
      focusBackButton();
      return;
    }
    if (state.detailLoadedFor !== key) {
      state.detail = null;
      state.history = [];
      state.detailLoadedFor = "";
    }
    const loaded = await loadDetail(key, { silent: true });
    if (loaded && state.selectedId === key && state.screen === screen) focusBackButton();
  }

  function focusBackButton() {
    state.root?.querySelector(".comp-back")?.focus({ preventScroll: true });
  }

  async function setFeaturedSku(id, skuId) {
    const item = findItem(id);
    if (!item || state.busy[id]?.featured || item.featured_sku_id === skuId) return;
    state.busy[id] = { ...state.busy[id], featured: true };
    paint();
    try {
      const reply = await requestJson("POST", "/api/competitors/item", { url: item.url, featured_sku_id: skuId });
      if (!isActive()) return;
      state.listLoadedAt = 0;
      state.detailLoadedAt = 0;
      extractItemResponse(reply, item.url);
    } catch (error) {
      if (isActive()) showToast(errorText(error, "保存主推 SKU 失败"), "error");
    } finally {
      if (state.busy[id]) state.busy[id].featured = false;
      paint();
    }
  }

  function isCompetitorTerminalDetail(detail) {
    const last = detail && typeof detail === "object" ? detail.last : null;
    if (!last || typeof last !== "object") return false;
    return asText(last.kind) === "competitor_fetch"
      || asText(last.job_id) === "competitor_fetch"
      || asText(last.name) === "竞品采集";
  }

  function handleTasksTerminal(details) {
    if (!isActive()) return false;
    const events = Array.isArray(details) ? details : [details];
    if (!events.some(isCompetitorTerminalDetail)) return false;
    clearTimeout(state.terminalTimer);
    state.terminalTimer = setTimeout(() => {
      state.terminalTimer = null;
      if (!isActive()) return;
      const ids = Object.keys(state.fetching);
      refresh().catch(() => {});
      ids.forEach((id) => {
        const entry = state.fetching[id];
        if (entry) pollFetchItem(id, entry);
      });
    }, 350);
    return true;
  }

  function captureFocus(root) {
    const el = document.activeElement;
    if (!el || !root.contains(el)) return null;
    const key = el.getAttribute?.("data-comp-focus") || "";
    if (!key) return null;
    const saved = { key };
    if (typeof el.selectionStart === "number" && typeof el.selectionEnd === "number") {
      saved.selectionStart = el.selectionStart;
      saved.selectionEnd = el.selectionEnd;
    }
    return saved;
  }

  function restoreFocus(root, saved) {
    if (!saved?.key) return;
    const nodes = root.querySelectorAll("[data-comp-focus]");
    for (const node of nodes) {
      if (node.getAttribute("data-comp-focus") !== saved.key) continue;
      if (node.disabled) return;
      try {
        node.focus({ preventScroll: true });
        if (saved.selectionStart !== undefined && typeof node.setSelectionRange === "function") {
          node.setSelectionRange(saved.selectionStart, saved.selectionEnd);
        }
      } catch (_) {}
      return;
    }
  }

  function clearAddErrorDom(input) {
    const el = $id("compAddError");
    if (el) {
      el.hidden = true;
      el.textContent = "";
    }
    input?.setAttribute?.("aria-invalid", "false");
  }

  function clearItemErrorDom(id) {
    for (const el of state.root?.querySelectorAll("[data-comp-item-error], [data-comp-item-error-detail]") || []) {
      const key = el.getAttribute("data-comp-item-error") || el.getAttribute("data-comp-item-error-detail") || "";
      if (key !== id) continue;
      el.hidden = true;
      el.textContent = "";
    }
  }

  function buyerRemoteDisplayUrl(res) {
    const port = asText(res?.remote_display_port);
    const path = asText(res?.remote_display_url_path);
    if (!port || !path) return "";
    const host = asText(globalThis.location?.hostname)
      || asText(globalThis.window?.location?.hostname)
      || "127.0.0.1";
    return `http://${host}:${port}${path}`;
  }

  async function runBuyerAction(action) {
    const st = state.buyerAction;
    if (!st || st.busy) return;
    if (action !== "login" && action !== "hide") return;
    st.busy = true;
    st.feedback = "";
    st.feedbackTone = "";
    if (action === "login") st.remoteUrl = "";
    paint();
    try {
      if (action === "login") {
        const res = await requestJson("POST", "/api/browser/action", { role: "buyer", action: "login" });
        if (!isActive()) return;
        const remoteUrl = buyerRemoteDisplayUrl(res);
        if (remoteUrl) {
          try {
            if (typeof globalThis.window?.open === "function") {
              globalThis.window.open(remoteUrl, "_blank", "noopener");
            }
          } catch (_) {}
          st.remoteUrl = remoteUrl;
          st.feedback = `${asText(res?.message) || "已打开买家浏览器窗口"}（远程画面：${remoteUrl}）`;
        } else {
          st.remoteUrl = "";
          st.feedback = asText(res?.message)
            || "已打开买家浏览器窗口，请在窗口中完成操作后点击「我已登录完成」";
        }
        st.feedbackTone = "success";
        st.windowOpen = true;
        return;
      }
      const res = await requestJson("POST", "/api/browser/action", {
        role: "buyer", action: "hide", enable: true, sync_binding: true,
      });
      if (!isActive()) return;
      if (res?.ok === true && res?.binding_synced !== false) {
        st.windowOpen = false;
        st.remoteUrl = "";
        st.feedback = asText(res?.message) || "已切回后台并恢复监控";
        st.feedbackTone = "success";
        if (res?.buyer && typeof res.buyer === "object") {
          const parsedBuyer = parseBuyerStatus(res.buyer);
          state.buyer = { loading: false, loaded: true, error: "", ...parsedBuyer };
          if (parsedBuyer.browser?.visible === true) st.windowOpen = true;
        }
        paint();
        await refresh({ silent: true });
        return;
      }
      const rawDetail = asText(res?.binding_error) || asText(res?.message) || asText(res?.error);
      const detailCode = asText(res?.binding_error_code)
        || (isRawErrorCode(rawDetail) ? rawDetail : "");
      const detail = detailCode
        ? describeErrorCode(detailCode, rawDetail)
        : sanitizeMessage(rawDetail, "");
      if (res?.binding_synced === false) {
        st.feedback = `买家账号绑定未同步${detail ? `：${detail}` : "，请稍后重试"}`;
      } else {
        st.feedback = detail || "恢复监控失败，请稍后重试";
      }
      st.feedbackTone = "error";
    } catch (err) {
      if (!isActive()) return;
      st.feedback = errorText(err, action === "login"
        ? "打开买家浏览器窗口失败，请稍后重试"
        : "恢复监控失败，请稍后重试");
      st.feedbackTone = "error";
    } finally {
      st.busy = false;
      if (isActive()) paint();
    }
  }

  function onClick(e) {
    const t = e.target instanceof Element ? e.target : null;
    if (!t) return;
    const buyerActionBtn = t.closest("[data-comp-buyer-action]");
    if (buyerActionBtn) {
      return runBuyerAction(buyerActionBtn.getAttribute("data-comp-buyer-action"));
    }
    if (t.closest("[data-comp-go-auth]")) {
      if (typeof state.host?.goAuth === "function") state.host.goAuth();
      else document.querySelector('#mainNav [data-tab="auth"]')?.click();
      return;
    }
    if (t.closest("[data-comp-retry-list]")) {
      if (!state.refreshing) refresh();
      return;
    }
    if (t.closest("[data-comp-refresh]")) {
      if (!state.refreshing) refresh();
      return;
    }
    if (t.closest("[data-comp-retry-detail]")) {
      if (state.selectedId) loadDetail(state.selectedId, { silent: false });
      return;
    }
    const refreshRankBtn = t.closest("[data-comp-refresh-rank]");
    if (refreshRankBtn) {
      refreshMarketRank(refreshRankBtn.getAttribute("data-comp-refresh-rank"));
      return;
    }
    const copyIdBtn = t.closest("[data-comp-copy-id]");
    if (copyIdBtn) {
      e.stopPropagation();
      const copyId = asText(copyIdBtn.getAttribute("data-comp-copy-id"));
      if (copyId) {
        if (globalThis.navigator?.clipboard?.writeText) {
          globalThis.navigator.clipboard.writeText(copyId).then(
            () => showToast(`已复制商品 ID ${copyId}`, "success", 2000),
            () => showToast(`商品 ID：${copyId}`, "info", 2200),
          );
        } else {
          showToast(`商品 ID：${copyId}`, "info", 2200);
        }
      }
      return;
    }
    if (t.closest("[data-comp-focus-add]")) {
      state.addOpen = !state.addOpen;
      paint();
      if (state.addOpen) {
        const input = state.root?.querySelector("#compAddUrl");
        input?.focus?.();
        input?.scrollIntoView?.({ block: "center" });
      }
      return;
    }
    if (t.closest("[data-comp-close-add]")) {
      state.addOpen = false;
      paint();
      state.root?.querySelector("[data-comp-focus-add]")?.focus();
      return;
    }
    const mediaTab = t.closest("[data-comp-media-tab]");
    if (mediaTab) {
      state.mediaTab = mediaTab.dataset.compMediaTab;
      paint();
      return;
    }
    const filter = t.closest("[data-comp-filter]");
    if (filter) {
      state.filter = filter.dataset.compFilter;
      paint();
      return;
    }
    const historyFilter = t.closest("[data-comp-history-filter]");
    if (historyFilter) {
      state.historyFilter = historyFilter.dataset.compHistoryFilter;
      paint();
      return;
    }
    const record = t.closest("[data-comp-record]");
    if (record) {
      state.historyKey = record.dataset.compRecord;
      paint();
      return;
    }
    const itemHistory = t.closest("[data-comp-item-history]");
    if (itemHistory) {
      const item = findItem(itemHistory.dataset.compItemHistory);
      if (item) selectItem(item.item_id, "history", lastChange(item)?.snapshot_id || "");
      return;
    }
    const screen = t.closest("[data-comp-screen]");
    if (screen) {
      const next = screen.dataset.compScreen;
      if (next === "list") {
        state.screen = "list";
        paint();
        const opener = [...state.root.querySelectorAll("[data-comp-select]")].find((node) => node.dataset.compSelect === state.selectedId);
        (opener || state.root.querySelector("[data-comp-search]"))?.focus({ preventScroll: true });
      } else {
        selectItem(state.selectedId, next, screen.dataset.compHistoryKey || "");
      }
      return;
    }
    if (t.closest("[data-comp-toggle-gallery]")) {
      state.detailGalleryOpen = !state.detailGalleryOpen;
      paint();
      return;
    }
    if (t.closest("[data-comp-toggle-skus]")) {
      state.detailSkuOpen = !state.detailSkuOpen;
      paint();
      return;
    }
    const select = t.closest("[data-comp-select]");
    if (select) {
      selectItem(select.getAttribute("data-comp-select"));
      return;
    }
    const fetchBtn = t.closest("[data-comp-fetch]");
    if (fetchBtn) {
      triggerFetch(fetchBtn.getAttribute("data-comp-fetch"), fetchBtn.hasAttribute("data-comp-rendered"));
      return;
    }
    const mediaRetry = t.closest("[data-comp-media-retry]");
    if (mediaRetry) {
      retryMedia(mediaRetry);
      return;
    }
    const mediaBtn = t.closest("[data-comp-media]");
    if (mediaBtn) {
      openLightbox(
        mediaBtn.getAttribute("data-comp-media"),
        mediaBtn.getAttribute("data-comp-media-url"),
        mediaBtn.getAttribute("data-comp-media-caption"),
        mediaBtn,
      );
    }
  }

  function onChange(e) {
    const t = e.target instanceof Element ? e.target : null;
    if (!t) return;
    if (t.matches("[data-comp-sort]")) {
      state.sort = t.value;
      paint();
      return;
    }
    if (t.matches("[data-comp-featured]")) {
      setFeaturedSku(state.selectedId, t.value);
      return;
    }
    if (t.matches("[data-comp-record-select]")) {
      state.historyKey = t.value;
      paint();
      return;
    }
    const toggle = t.closest("[data-comp-enabled]");
    if (toggle) {
      const id = toggle.getAttribute("data-comp-enabled") || "";
      if (state.busy[id]?.toggle) {
        const item = getItemById(id);
        if (item) toggle.checked = Boolean(item.enabled);
        return;
      }
      setItemEnabled(id, toggle.checked);
    }
  }

  function onSubmit(e) {
    const form = e.target instanceof Element ? e.target.closest("form") : null;
    if (!form || !state.root?.contains(form)) return;
    if (form.id === "compAddForm") {
      e.preventDefault();
      submitAdd();
      return;
    }
    if (form.hasAttribute("data-comp-interval-form")) {
      e.preventDefault();
      const id = form.getAttribute("data-comp-interval-form") || "";
      const input = form.querySelector("[data-comp-interval-input]");
      saveItemInterval(id, input ? input.value : "");
      return;
    }
    if (form.hasAttribute("data-comp-cate-form")) {
      e.preventDefault();
      const id = form.getAttribute("data-comp-cate-form") || "";
      const input = form.querySelector("[data-comp-cate-input]");
      saveCateId(id, input ? input.value : "");
    }
  }

  function onInput(e) {
    const t = e.target instanceof Element ? e.target : null;
    if (!t) return;
    if (t.matches("[data-comp-search]") && !e.isComposing) {
      state.query = t.value;
      paint();
      return;
    }
    if (t.matches("[data-comp-add]")) {
      const which = t.getAttribute("data-comp-add");
      if (which === "url") {
        state.add.url = t.value;
        if (state.add.error) {
          state.add.error = "";
          clearAddErrorDom(t);
        }
      } else if (which === "label") {
        state.add.label = t.value;
      }
      return;
    }
    if (t.matches("[data-comp-interval-input]")) {
      const id = t.getAttribute("data-comp-interval-input") || "";
      state.intervalDrafts[id] = t.value;
      if (state.itemErrors[id]) {
        delete state.itemErrors[id];
        clearItemErrorDom(id);
      }
      return;
    }
    if (t.matches("[data-comp-cate-input]")) {
      const id = t.getAttribute("data-comp-cate-input") || "";
      state.cateDrafts[id] = t.value;
      if (state.itemErrors[id]) {
        delete state.itemErrors[id];
        clearItemErrorDom(id);
      }
    }
  }

  function onMediaError(e) {
    const t = e.target;
    if (!(t instanceof Element)) return;
    if (t.matches("img[data-comp-media-img]")) {
      const card = t.closest(".comp-media-card");
      t.hidden = true;
      const fallback = card?.querySelector("[data-comp-media-fallback]");
      if (fallback) fallback.hidden = false;
      const retry = card?.querySelector("[data-comp-media-retry]");
      if (retry) retry.hidden = false;
    } else if (t.matches("img[data-comp-sku-img]")) {
      t.hidden = true;
      const btn = t.closest(".comp-sku-thumb-btn");
      const fallback = btn?.querySelector("[data-comp-sku-fallback]");
      if (fallback) fallback.hidden = false;
    } else if (t.matches("img[data-comp-thumb]")) {
      t.hidden = true;
      const wrap = t.closest(".comp-thumb");
      const fallback = wrap?.querySelector("[data-comp-thumb-fallback]");
      if (fallback) fallback.hidden = false;
    } else if (t.matches("img[data-comp-shop-icon]")) {
      t.hidden = true;
      const wrap = t.closest(".comp-shop-avatar");
      const fallback = wrap?.querySelector("[data-comp-shop-fallback]");
      if (fallback) fallback.hidden = false;
    } else if (t.matches("video[data-comp-video]")) {
      const card = t.closest(".comp-media-card");
      t.hidden = true;
      try { t.pause?.(); } catch (_) {}
      const fallback = card?.querySelector("[data-comp-media-fallback]");
      if (fallback) fallback.hidden = false;
      const retry = card?.querySelector("[data-comp-media-retry]");
      if (retry) retry.hidden = false;
    }
  }

  function retryMedia(btn) {
    const holder = btn.closest(".comp-media-card") || btn.closest(".comp-sku-thumb-btn") || btn.closest(".comp-thumb");
    if (!holder) return;
    const url = btn.getAttribute("data-comp-media-url") || "";
    const fallback = holder.querySelector("[data-comp-media-fallback], [data-comp-sku-fallback], [data-comp-thumb-fallback]");
    if (fallback) fallback.hidden = true;
    btn.hidden = true;
    const img = holder.querySelector("img[data-comp-media-img], img[data-comp-sku-img], img[data-comp-thumb]");
    const video = holder.querySelector("video[data-comp-video]");
    if (video) {
      video.hidden = false;
      video.removeAttribute("src");
      try { video.load?.(); } catch (_) {}
      video.setAttribute("src", url || video.getAttribute("data-comp-original-src") || "");
      try { video.load?.(); } catch (_) {}
      video.setAttribute("data-comp-original-src", url);
    } else if (img) {
      const target = url || img.getAttribute("src") || "";
      img.hidden = false;
      img.removeAttribute("src");
      setTimeout(() => {
        if (img.isConnected && target) img.src = target;
      }, 0);
    }
  }

  function bindRootHandlers(root) {
    const handlers = [
      ["click", onClick, false],
      ["change", onChange, false],
      ["submit", onSubmit, false],
      ["input", onInput, false],
      ["compositionend", onInput, false],
      ["error", onMediaError, true],
    ];
    for (const [type, fn, capture] of handlers) root.addEventListener(type, fn, capture);
    return handlers;
  }

  function ensureRootBound() {
    const root = state.root;
    if (!root) return;
    if (state.rootBound && state.boundRoot === root) return;
    if (state.rootBound && state.boundRoot && state.boundHandlers) {
      for (const [type, fn, capture] of state.boundHandlers) {
        state.boundRoot.removeEventListener(type, fn, capture);
      }
    }
    state.boundRoot = root;
    state.boundHandlers = bindRootHandlers(root);
    state.rootBound = true;
  }

  function showLightboxFallback(kind) {
    const body = $id("compLightboxBody");
    if (!body) return;
    const media = body.querySelector(kind === "video" ? "video.review-lightbox-video" : "img.review-lightbox-img");
    if (media) {
      media.hidden = true;
      if (kind === "video") {
        try { media.pause?.(); } catch (_) {}
      }
    }
    const text = body.querySelector("[data-comp-lightbox-fallback-text]");
    if (text) text.textContent = kind === "video" ? "视频加载失败" : "图片加载失败";
    const fallback = body.querySelector("[data-comp-lightbox-fallback]");
    if (fallback) fallback.hidden = false;
  }

  function handleLightboxMediaError(target) {
    if (!(target instanceof Element)) return;
    if (target.matches(".comp-lightbox-body img")) showLightboxFallback("image");
    else if (target.matches(".comp-lightbox-body video")) showLightboxFallback("video");
  }

  function retryLightboxMedia() {
    const body = $id("compLightboxBody");
    const mediaInfo = state.lightboxMedia;
    if (!body || !mediaInfo?.url) return;
    const fallback = body.querySelector("[data-comp-lightbox-fallback]");
    if (fallback) fallback.hidden = true;
    const video = body.querySelector("video.review-lightbox-video");
    const img = body.querySelector("img.review-lightbox-img");
    if (video) {
      video.hidden = false;
      video.removeAttribute("src");
      try { video.load?.(); } catch (_) {}
      video.setAttribute("src", mediaInfo.url);
      try { video.load?.(); } catch (_) {}
    } else if (img) {
      img.hidden = false;
      img.removeAttribute("src");
      setTimeout(() => {
        if (img.isConnected && state.lightbox?.open) img.src = mediaInfo.url;
      }, 0);
    }
  }

  function ensureLightbox() {
    let dialog = $id("compLightbox");
    if (dialog) {
      state.lightbox = dialog;
      return dialog;
    }
    dialog = document.createElement("dialog");
    dialog.id = "compLightbox";
    dialog.className = "review-media-dialog comp-lightbox";
    dialog.setAttribute("aria-labelledby", "compLightboxTitle");
    dialog.innerHTML = `<div class="review-media-dialog-head">
        <div class="review-media-dialog-title" id="compLightboxTitle">预览</div>
        <button type="button" class="btn btn-ghost" data-comp-lightbox-close>关闭</button>
      </div>
      <div class="review-media-dialog-body comp-lightbox-body" id="compLightboxBody"></div>`;
    document.body.append(dialog);
    dialog.addEventListener("click", (e) => {
      const t = e.target instanceof Element ? e.target : null;
      if (t?.closest("[data-comp-lightbox-retry]")) {
        retryLightboxMedia();
        return;
      }
      if (e.target === dialog || t?.closest("[data-comp-lightbox-close]")) closeLightbox(true);
    });
    dialog.addEventListener("close", () => cleanupLightboxAfterClose(true));
    dialog.addEventListener("cancel", (e) => {
      e.preventDefault();
      closeLightbox(true);
    });
    dialog.addEventListener("error", (e) => {
      handleLightboxMediaError(e.target);
    }, true);
    state.lightbox = dialog;
    return dialog;
  }

  function openLightbox(kind, rawUrl, caption, trigger) {
    const url = safeMediaUrl(rawUrl);
    const titleText = asText(caption) || "预览";
    const dialog = ensureLightbox();
    const title = $id("compLightboxTitle");
    const body = $id("compLightboxBody");
    if (title) title.textContent = titleText;
    state.lightboxMedia = url ? { kind: kind === "video" ? "video" : "image", url } : null;
    if (body) {
      if (!url) {
        body.innerHTML = `<div class="comp-missing-box">链接无效，无法预览</div>`;
      } else if (kind === "video") {
        body.innerHTML = `<video class="review-lightbox-video" controls playsinline preload="metadata" src="${esc(url)}"></video>
          <div class="comp-lightbox-fallback" data-comp-lightbox-fallback hidden>
            <span data-comp-lightbox-fallback-text>视频加载失败</span>
            <button type="button" class="btn" data-comp-lightbox-retry>重试</button>
          </div>
          <div class="comp-lightbox-meta"><a class="comp-media-link" href="${esc(url)}" target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer">新窗口打开原视频 ↗</a></div>`;
      } else {
        body.innerHTML = `<img class="review-lightbox-img" src="${esc(url)}" referrerpolicy="no-referrer" alt="${esc(titleText)}" />
          <div class="comp-lightbox-fallback" data-comp-lightbox-fallback hidden>
            <span data-comp-lightbox-fallback-text>图片加载失败</span>
            <button type="button" class="btn" data-comp-lightbox-retry>重试</button>
          </div>
          <div class="comp-lightbox-meta"><a class="comp-media-link" href="${esc(url)}" target="_blank" rel="noopener noreferrer" referrerpolicy="no-referrer">新窗口打开原图 ↗</a></div>`;
      }
      const media = body.querySelector("img.review-lightbox-img, video.review-lightbox-video");
      if (media) media.addEventListener("error", () => handleLightboxMediaError(media));
    }
    for (const video of state.root?.querySelectorAll("video") || []) {
      try { video.pause?.(); } catch (_) {}
    }
    state.lightboxTrigger = trigger || null;
    try {
      if (typeof dialog.showModal === "function") {
        if (!dialog.open) dialog.showModal();
      } else {
        dialog.setAttribute("open", "");
      }
    } catch (_) {
      dialog.setAttribute("open", "");
    }
  }

  function cleanupLightboxAfterClose(restoreFocus = true) {
    const body = $id("compLightboxBody");
    if (body) body.innerHTML = "";
    state.lightboxMedia = null;
    const trigger = state.lightboxTrigger;
    state.lightboxTrigger = null;
    if (restoreFocus && isActive()) {
      let target = trigger && trigger.isConnected ? trigger : null;
      if (!target && trigger) {
        const key = trigger.getAttribute?.("data-comp-focus") || "";
        if (key) {
          for (const candidate of document.querySelectorAll("[data-comp-focus]")) {
            if (candidate.getAttribute("data-comp-focus") === key) {
              target = candidate;
              break;
            }
          }
        }
      }
      if (target && target.isConnected) {
        try { target.focus({ preventScroll: true }); } catch (_) {}
      }
    }
  }

  function closeLightbox(restoreFocus = true) {
    const dialog = state.lightbox || $id("compLightbox");
    if (!dialog) {
      state.lightboxMedia = null;
      state.lightboxTrigger = null;
      return;
    }
    const wasOpen = Boolean(dialog.open);
    const body = $id("compLightboxBody");
    if (body) body.innerHTML = "";
    state.lightboxMedia = null;
    if (wasOpen) {
      try {
        if (typeof dialog.close === "function") dialog.close();
        else dialog.open = false;
      } catch (_) {
        try { dialog.open = false; } catch (_) {}
      }
    }
    cleanupLightboxAfterClose(restoreFocus);
  }

  function hasFreshCache() {
    return state.items.length > 0 && state.listLoadedAt > 0
      && (Date.now() - state.listLoadedAt) < 30000;
  }

  globalThis.MiaoCompetitors = {
    render, leave, refresh, handleTasksTerminal, describeErrorCode, hasFreshCache,
    state, setRoot, paint, buildView, buildItemCard, buildDetail, buildSnapshot,
    buildMarketRankPanel, buildCollectionDetails, changeTiles, changeDetails,
    comparisonCard, normalizeItem, normalizeSnapshot, normalizeMarketRank,
    marketRankPill, itemMarketRank, mergeItem, refreshMarketRank, saveCateId,
  };
})();
