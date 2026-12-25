(() => {
  const LEGACY_TITLE_EXTRA_ROOTS_KEY = "miao_title_extra_roots";

  function readLegacyTitleExtraRoots() {
    try {
      const raw = localStorage.getItem(LEGACY_TITLE_EXTRA_ROOTS_KEY);
      if (!raw) return [];
      const parsed = JSON.parse(raw);
      return Array.isArray(parsed)
        ? parsed.map((root) => (typeof root === "string" ? root.trim() : "")).filter(Boolean)
        : [];
    } catch {
      return [];
    }
  }

  const state = {
    meta: null,
    tab: "watched",
    analysisSub: "products",
    shop: "",
    start: "",
    end: "",
    hourlyDate: "",
    hourlyMode: "cumulative",
    hourlyAllSnapshots: false,
    hourlyFocusItemId: "",
    hourlySelectedFlow: "",
    hourlyPaidHour: "",
    dailyPaidDate: "",
    dailyRangeDays: "14",
    supplementsItems: [],
    supplementsWatched: [],
    supplementsCandidates: [],
    supplementsShop: "",
    supplementsLookupSeq: 0,
    supplementsLookupInput: "",
    supplementsImportInput: "",
    supplementsChannelEditKey: "",
    supplementsChannelDraft: {},
    supplementsLookup: {
      seq: 0,
      shop: "",
      orderId: "",
      items: [],
      status: "idle",
      error: "",
      notice: "",
      submitting: false,
      drafts: {},
      source: "live",
    },
    supplementsBatch: {
      seq: 0,
      shop: "",
      entries: [],
      running: false,
      stopped: false,
      submitting: false,
      total: 0,
      done: 0,
      currentOrderId: "",
      error: "",
      confirmError: "",
      input: "",
    },
    supplementsBookmarkletSeq: 0,
    supplementsBookmarklet: {
      status: "idle",
      value: "",
      error: "",
    },
    skuPreset: "live", // "live" | "1" | "7" | "15" | "30" | "custom"
    skuStart: "",
    skuEnd: "",
    skuSortKey: "pay_amt",
    skuSortDir: "desc",
    titlePreset: "7", // "1" | "7" | "30" | "custom_day" | "history"
    titleDay: "",
    titleHistoryStart: "",
    titleHistoryEnd: "",
    titleShowHistory: false,
    titleTab: "root_analysis", // "root_analysis" | "se_keyword" | "core_keyword" | "prop_keyword" | "words" | "recommend"
    titleSearch: "",
    titleExpandedRoot: "",
    titleSortKey: "uv",
    titleSortDir: "desc",
    marketRankPeriod: "day", // "day" | "recent7" | "recent30"
    marketRankSearch: "",
    marketRankSyncing: false,
    marketRankError: "",
    marketRankAutoTried: {},
    titleAiLoading: false,
    titleAiError: "",
    titleAiReportKey: "",
    titleAiReport: null,
    titleAiReady: false,
    titleAiModelHint: "",
    titleAiCollapsed: false,
    titleAiPayloadPreview: null,
    titleAiShowPayload: false,
    watchedAdsMode: "live", // "live" | "day" | "history"
    watchedAdsDay: "",
    watchedAdsRangePreset: "7", // "7" | "14" | "30" | "all" | "custom"
    watchedAdsStart: "",
    watchedAdsEnd: "",
    watchedAdsShowAll: false, // false = 默认仅显示当日有花费或开启状态的计划
    watchedAdsItemId: "",
    watchedAdsScene: "all",
    watchedAdsStatus: "all",
    watchedAdsSearch: "",
    watchedAdsHourlyDate: "",
    watchedAdsHourlyMode: "cumulative", // "cumulative" | "delta"
    watchedAdsHourlyView: "by_plan", // "by_plan" | "by_hour"
    watchedAdsHourlyPlanId: "all",
    watchedAdsHourlyHour: "",
    reviewsItemId: "all", // "all" | <item_id>
    reviewsFilter: "actionable", // "actionable" | "negative" | "media_review" | "pending" | "excluded" | "awaiting_order" | "all"
    reviewsHandled: "unhandled", // "unhandled" | "all"
    reviewsHandledManual: false, // 用户是否在当前筛选下手动切过处理状态
    reviewsNormalHandled: "unhandled", // 普通筛选下保存的处理状态，离开专属筛选时恢复
    reviewsLastFilter: "", // 上一次已应用的评价筛选，用于识别筛选模式切换
    reviewsHideDefault: true, // 默认隐藏平台无媒体默认模板（显式发 hide_default=1/0）
    reviewsShop: "",
    reviewsItems: [],
    reviewsNextCursor: null,
    reviewsSync: null,
    reviewsConfig: null,
    reviewsConfigSaving: false,
    reviewsCounts: null,
    reviewsWatchedItems: [],
    reviewsLoadingMore: false,
    reviewsFetching: false,
    reviewsActiveRunId: "",
    reviewsHandlingAll: false,
    reviewsReclassifying: false,
    reviewsPollTimer: null,
    reviewsLastKnownUnhandledNeg: null,
    reviewAssetMode: "assets", // "assets" | "links" | "taxonomy"
    reviewAssetView: "grid", // "grid" | "list"
    reviewAssetFilters: {
      product_id: "", style_id: "", display_form_id: "", link_id: "", used: "", copy: "", q: "",
    },
    reviewAssetData: null,
    reviewAssetSeq: 0,
    reviewAssetImporting: false,
    reviewAssetExportFolder: "",
    reviewsExclusions: [],
    reviewsExclusionsShop: "",
    reviewsExclusionsLoaded: false,
    reviewsExclusionsOpen: false,
    reviewsExclusionsLoading: false,
    reviewsExclusionsSaving: false,
    reviewsExclusionsError: "",
    reviewsExclusionDraft: "",
    reviewsExclusionFormError: "",
    reviewsExclusionNotice: "",
    reviewsProductContextOpen: false,
    reviewsProductContextShop: "",
    reviewsProductContextItemId: "",
    reviewsProductContextStrengths: "",
    reviewsProductContextWeaknesses: "",
    reviewsProductContextBaseStrengths: "",
    reviewsProductContextBaseWeaknesses: "",
    reviewsProductContextLoadedKey: "",
    reviewsProductContextLoading: false,
    reviewsProductContextSaving: false,
    reviewsProductContextLoadError: "",
    reviewsProductContextError: "",
    reviewsProductContextNotice: "",
    reviewsProductContextDirty: false,
    reviewsProductContextDrafts: {},
    reviewsProductContextCache: {},
    showWatchManager: false,
    showThresholdEditor: false,
    explorerDataset: "",
    explorerScope: "",
    explorerSearch: "",
    explorerOffset: 0,
    explorerLimit: 200,
    sort: {},
    abTestSelectedId: "",
    abTestFilterStatus: "all",
    abTestViewMode: "calendar", // "calendar" | "list"
    abTestCalMonth: "", // "YYYY-MM"
    abTestGranularity: "live", // "live" | "daily"
    abTestLiveDate: "", // "" = latest available live date
    abTestDailyDays: 14, // 7 | 14 | 30
    abTestCurveScope: "day", // "day" | "window"
    abTestMode: "totals",
    abTestChartMetric: "uv",
    abTestShowChannels: false,
    abTestShowForm: false,
    abTestEditingId: "",
    abTestPresetDate: "",
  };

  const TAB_TITLES = {
    watched: "关注商品 · 小时报",
    watched_daily: "关注商品 · 日报",
    watched_supplements: "关注商品 · 补单登记",
    watched_sku: "关注商品 · SKU 销量",
    watched_title: "关注商品 · 标题与选词",
    watched_ads: "关注商品 · 投流",
    watched_reviews: "关注商品 · 评价",
    review_assets: "素材管理 · 买家秀",
    competitors: "竞品监控 · 淘宝与天猫商品",
    ab_test: "A/B测试 · 改动效果对比与复盘",
    sync: "采集中心 · 自定义任务与能力边界",
    auth: "账号与连接",
    notify: "通知渠道 · Bark 与小时报推送",
    ai: "AI 配置",
    overview: "经营总览",
    analysis: "商品与广告复盘",
    explorer: "全量数据浏览器",
    settings: "系统设置 · 自启、更新与控制",
  };

  const $ = (id) => document.getElementById(id);
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const isNum = (v) => v !== null && v !== undefined && v !== "" && Number.isFinite(Number(v));
  const fmtCny = (v, d = 0) => isNum(v) ? "¥" + Number(v).toLocaleString("zh-CN", { minimumFractionDigits: d, maximumFractionDigits: d }) : "—";
  const fmtInt = (v) => isNum(v) ? Math.round(Number(v)).toLocaleString("zh-CN") : "—";
  const fmtNum = (v, d = 2) => isNum(v) ? Number(v).toLocaleString("zh-CN", { minimumFractionDigits: d, maximumFractionDigits: d }) : "—";
  const fmtPct = (v, d = 1) => isNum(v) ? (Number(v) * 100).toFixed(d) + "%" : "—";
  const fmtRate = (num, den, d = 1) => (isNum(num) && isNum(den) && Number(den) > 0 && Number(num) >= 0) ? ((Number(num) / Number(den)) * 100).toFixed(d) + "%" : "—";
  const calcPpc = (spend, clicks) => (isNum(spend) && isNum(clicks) && Number(clicks) > 0 && Number(spend) >= 0) ? Number(spend) / Number(clicks) : null;
  const validRoi = (roi, spend, attributed) => {
    if (!isNum(roi) || !isNum(spend) || Number(spend) <= 0
      || !isNum(attributed) || Number(attributed) < 0) return null;
    return Number(roi);
  };
  const shiftIsoDate = (isoDateStr, deltaDays = 0) => {
    const match = String(isoDateStr || "").trim().match(/^(\d{4})-(\d{2})-(\d{2})$/);
    if (!match) return "";
    const d = new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]) + Number(deltaDays)));
    return `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, "0")}-${String(d.getUTCDate()).padStart(2, "0")}`;
  };
  const COLLECTION_BUSY_MSG = "当前正在采集中，请等待采集结束后再切换账号或操作";
  const isCollectionBusyError = (err) => err?.code === "collection_busy";
  const formatApiError = (err, fallback = "操作失败") => (
    isCollectionBusyError(err) ? COLLECTION_BUSY_MSG : (err?.message || fallback)
  );

  let _toastTimer = null;
  function hideToast() {
    if (_toastTimer) {
      clearTimeout(_toastTimer);
      _toastTimer = null;
    }
    const container = $("miaoToastContainer");
    if (container) container.innerHTML = "";
  }
  function showToast(message, type = "info", duration = 3400) {
    const text = String(message || "").trim();
    if (!text) return;
    if (typeof document === "undefined" || !document.body || typeof document.createElement !== "function") return;
    let container = $("miaoToastContainer");
    if (!container) {
      container = document.createElement("div");
      container.id = "miaoToastContainer";
      container.className = "miao-toast-container";
      container.setAttribute?.("aria-live", "polite");
      document.body.append(container);
    }
    if (_toastTimer) {
      clearTimeout(_toastTimer);
      _toastTimer = null;
    }
    const tone = ["info", "success", "error"].includes(type) ? type : "info";
    const toast = document.createElement("div");
    toast.className = `miao-toast is-${tone}`;
    toast.setAttribute?.("role", tone === "error" ? "alert" : "status");
    toast.innerHTML = `<span class="miao-toast-dot" aria-hidden="true"></span><span class="miao-toast-msg">${esc(text)}</span><button type="button" class="miao-toast-close" aria-label="关闭提示">×</button>`;
    toast.querySelector?.(".miao-toast-close")?.addEventListener?.("click", hideToast);
    container.innerHTML = "";
    container.append?.(toast);
    if (typeof requestAnimationFrame === "function") {
      requestAnimationFrame(() => toast.classList?.add("is-visible"));
    } else {
      toast.classList?.add?.("is-visible");
    }
    if (duration > 0) {
      _toastTimer = setTimeout(() => {
        toast.classList?.remove?.("is-visible");
        setTimeout(() => {
          if (toast.parentNode === container) toast.remove?.();
        }, 200);
        _toastTimer = null;
      }, duration);
    }
  }

  function bindImeSearchInput(inputEl, { onSearch, delay = 180 } = {}) {
    if (!inputEl || typeof onSearch !== "function") return;
    let composing = false;
    let timer = null;
    const flush = (val) => {
      if (timer) { clearTimeout(timer); timer = null; }
      onSearch(val);
    };
    const schedule = (val) => {
      if (timer) clearTimeout(timer);
      timer = setTimeout(() => {
        timer = null;
        onSearch(val);
      }, delay);
    };
    inputEl.addEventListener("compositionstart", () => {
      composing = true;
      if (timer) { clearTimeout(timer); timer = null; }
    });
    inputEl.addEventListener("compositionend", (e) => {
      composing = false;
      flush(e.target?.value ?? inputEl.value ?? "");
    });
    inputEl.addEventListener("input", (e) => {
      if (composing || e.isComposing) return;
      schedule(e.target?.value ?? inputEl.value ?? "");
    });
  }
  const fmtCntRate = (num, den) => isNum(num) ? `<strong>${fmtInt(num)}</strong><span class="sub-code">${fmtRate(num, den, 1)}</span>` : "—";
  const shortTs = (ts) => ts ? String(ts).replace("T", " ").replace("+08:00", "") : "—";
  const fmtCell = (v, fmt) => {
    if (v === null || v === undefined || v === "") return "—";
    if (fmt === "amt") return fmtCny(v, 2);
    if (fmt === "pct") return fmtPct(v, 2);
    if (fmt === "int") return fmtInt(v);
    if (fmt === "num") return fmtNum(v, 2);
    return esc(v);
  };
  const fmtDelta = (cur, prev) => {
    if (!isNum(cur) || !isNum(prev) || Number(prev) === 0) return "";
    const diff = Number(cur) / Number(prev) - 1;
    return `<span class="${diff >= 0 ? "delta-up" : "delta-down"}">${diff >= 0 ? "+" : ""}${(diff * 100).toFixed(1)}%</span>`;
  };
  // Preserve decimal inputs through addition and halfway rounding.
  function reportDecimal(value) {
    if ((typeof value !== "number" && typeof value !== "string") || !isNum(value)) return null;
    const match = String(value).trim().match(/^([+-]?)(\d*)(?:\.(\d*))?(?:e([+-]?\d+))?$/i);
    if (!match) return null;
    const [, sign, integer, fraction = "", exponent = "0"] = match;
    if (!integer && !fraction) return null;
    const places = fraction.length - Number(exponent);
    if (!Number.isSafeInteger(places) || Math.abs(places) > 400) return null;
    return { units: BigInt(`${sign}${integer}${fraction}`), places };
  }

  function sumReportAmounts(amounts) {
    if (!amounts.length || amounts.includes(null)) return null;
    const places = Math.max(...amounts.map((amount) => amount.places));
    const units = amounts.reduce((sum, amount) => sum + amount.units * 10n ** BigInt(places - amount.places), 0n);
    return { units, places };
  }

  const reportAmountNumber = (amount) => amount ? Number(`${amount.units}e${-amount.places}`) : null;

  function divideReportAmounts(numerator, denominator, digits) {
    if (!numerator || !denominator || denominator.units === 0n) return null;
    const places = digits + denominator.places - numerator.places;
    let dividend = numerator.units * 10n ** BigInt(Math.max(places, 0));
    let divisor = denominator.units * 10n ** BigInt(Math.max(-places, 0));
    const sign = (dividend < 0n) === (divisor < 0n) ? 1n : -1n;
    if (dividend < 0n) dividend = -dividend;
    if (divisor < 0n) divisor = -divisor;
    const rounded = (2n * dividend + divisor) / (2n * divisor);
    return reportAmountNumber({ units: sign * rounded, places: digits });
  }

  const REPORT_AD_CHANNELS = [
    { key: "ztc", label: "直通车", color: "#2563eb" },
    { key: "crowd", label: "人群推广", color: "#f97316" },
    { key: "site", label: "全站推广", color: "#10b981" },
  ];
  const REPORT_AD_FIELDS = ["impressions", "clicks", "ad_orders", "dir_orders", "carts", "collects"];

  function calculateReportPaidMetrics(m, comparablePayWindow = true) {
    const channels = {};
    const spendAmounts = [];
    const attributedAmounts = [];
    for (const { key } of REPORT_AD_CHANNELS) {
      const active = m[`${key}_active`];
      const spend = reportDecimal(m[`${key}_spend`]);
      const attributed = reportDecimal(m[`${key}_gmv`]);
      const participates = active !== false && (active === true || spend !== null || attributed !== null
        || REPORT_AD_FIELDS.some((field) => reportDecimal(m[`${key}_${field}`]) !== null));
      channels[key] = {
        participates,
        spend: participates ? reportAmountNumber(spend) : null,
        attributed: participates ? reportAmountNumber(attributed) : null,
        roi: participates && spend?.units > 0n && attributed?.units >= 0n
          ? divideReportAmounts(attributed, spend, 2)
          : null,
      };
      if (participates) {
        spendAmounts.push(spend);
        attributedAmounts.push(attributed);
      }
    }
    if (REPORT_AD_CHANNELS.every(({ key }) => m[`${key}_active`] === false)) {
      spendAmounts.push(reportDecimal(0));
      attributedAmounts.push(reportDecimal(0));
    }
    const spend = sumReportAmounts(spendAmounts);
    const attributed = sumReportAmounts(attributedAmounts);
    const pay = reportDecimal(m.pay_amt);
    return {
      channels,
      spend: reportAmountNumber(spend),
      attributedAmount: reportAmountNumber(attributed),
      roi: spend?.units > 0n && attributed?.units >= 0n
        ? divideReportAmounts(attributed, spend, 2)
        : null,
      // The report displays the fee ratio to one decimal place as a percentage.
      feeRatio: comparablePayWindow && pay?.units > 0n && spend?.units > 0n
        ? divideReportAmounts(spend, pay, 3)
        : null,
    };
  }

  const HOURLY_WINDOW_TOLERANCE_MINUTES = 10;

  function parseHourlyWindowPart(raw) {
    const match = String(raw ?? "").trim().match(
      /^(?:(\d\d-\d\d)\s+)?(\d\d:\d\d(?::\d\d)?)\s*→\s*(?:(\d\d-\d\d)\s+)?(\d\d:\d\d(?::\d\d)?)$/
    );
    if (!match) return null;
    const toMinutes = (time, dayTag) => {
      const [h, m, s = 0] = time.split(":").map(Number);
      return h * 60 + m + s / 60 + (dayTag ? 1440 : 0);
    };
    const startDay = match[1] || "";
    const endDay = match[3] || "";
    return {
      start: match[2],
      end: match[4],
      startText: startDay ? `${startDay} ${match[2]}` : match[2],
      endText: endDay ? `${endDay} ${match[4]}` : match[4],
      startMin: toMinutes(match[2], startDay),
      endMin: toMinutes(match[4], endDay),
    };
  }

  function parseHourlyWindow(raw) {
    const text = String(raw ?? "").trim();
    if (!text) return null;
    const parts = text.split(/\s*\/\s*/).map(parseHourlyWindowPart);
    if (!parts.length || parts.some((p) => !p)) return null;
    const startMins = parts.map((p) => p.startMin);
    const endMins = parts.map((p) => p.endMin);
    const minStartIdx = startMins.indexOf(Math.min(...startMins));
    const maxEndIdx = endMins.indexOf(Math.max(...endMins));
    return {
      start: parts[minStartIdx].start,
      end: parts[maxEndIdx].end,
      startText: parts[minStartIdx].startText,
      endText: parts[maxEndIdx].endText,
      startMin: startMins[minStartIdx],
      endMin: endMins[maxEndIdx],
      startSpread: Math.max(...startMins) - Math.min(...startMins),
      endSpread: Math.max(...endMins) - Math.min(...endMins),
    };
  }

  function hourlyReportWindows(row, isDelta, slots) {
    const sources = [
      ["商品", row.rank_window], ["推广", row.ad_window], ["搜索", row.flow_window],
    ];
    const windows = sources.map(([, window]) => parseHourlyWindow(window));
    const [rank, ads] = windows;
    const comparablePayWindow = rank && ads
      ? ads.endSpread <= HOURLY_WINDOW_TOLERANCE_MINUTES
        && Math.abs(rank.endMin - ads.endMin) <= HOURLY_WINDOW_TOLERANCE_MINUTES
        && (!isDelta || (
          ads.startSpread <= HOURLY_WINDOW_TOLERANCE_MINUTES
          && Math.abs(rank.startMin - ads.startMin) <= HOURLY_WINDOW_TOLERANCE_MINUTES
        ))
      : row.rank_window === undefined && row.ad_window === undefined;
    const labels = sources.map(([label, rawWindow], index) => {
      const window = windows[index];
      if (!window) return `${label} ${rawWindow || "缺数据"}`;
      const slot = slots[index];
      const end = window.end.length >= 8 ? window.endText : (slot?.snapshot_at?.slice(11, 19) || window.endText);
      if (!isDelta) return `${label} 截至 ${end}`;
      const start = window.start.length >= 8 ? window.startText : (slot?.prev_snapshot_at?.slice(11, 19) || window.startText);
      const span = window.endMin - window.startMin;
      const gap = window.start === "00:00" && !slot?.prev_snapshot_at && span > 81
        ? "（自日初）" : span > 81 ? "（跨整点）" : "";
      return `${label} ${start} → ${end}${gap}`;
    });
    return { label: labels.join(" · "), comparablePayWindow };
  }

  function dailyReportSource(row, paid) {
    const m = row.metrics || {};
    const item = [m.pay_amt, m.uv, m.pay_units, m.pay_buyers, m.cart_cnt, m.collect_cnt].some(isNum);
    const search = [m.search_item_uv, m.search_item_pay_buyers].some(isNum);
    const channels = Object.values(paid.channels);
    let ads = paid.spend === 0 && paid.attributedAmount === 0 ? "无投放" : "缺数据";
    if (channels.some((channel) => channel.participates)) {
      ads = paid.spend === null || paid.attributedAmount === null ? "字段缺失" : "日结";
    }
    const hasNegativeRevision = channels.some((channel) => channel.spend < 0 || channel.attributed < 0);
    const supplementCount = supplementCountOf(m.supplement_count ?? row.supplement_count);
    return [
      row.snapshot_time ? `快照 ${shortTs(row.snapshot_time)}` : null,
      `商品 ${item ? "日结" : "缺数据"}`,
      `推广 ${ads}`,
      `搜索 ${search ? "日结" : "缺数据"}`,
      supplementCount ? `已扣补单 ${supplementCount} 笔` : null,
      hasNegativeRevision ? "推广含负值" : null,
    ].filter(Boolean).join(" · ");
  }

  const SUPPLEMENT_CHANNELS = [
    { key: "ztc", label: "直通车" },
    { key: "search", label: "搜索" },
    { key: "none", label: "未指定" },
  ];
  const SUPPLEMENT_CHANNEL_RULE = "补单扣除口径：商品成交金额、支付件数、支付人数、访客按登记各扣一次；同日同品同买家合并后按组只扣 1 笔（含直通车直接成交笔数、归因订单及搜索买家/访客），直通车另扣归因金额并保留点击花费；搜索按应扣买家/访客扣搜索买家与访客。费比 = 推广花费 ÷ 扣减后商品成交金额，转化率按扣减后的分子/分母计算。";
  const SUPPLEMENT_DEDUCT_HINT = "已按补单登记扣除商品成交金额、支付件数、支付人数、访客各一次；同日同品同买家合并后按组只扣 1 笔：直通车扣直接成交笔数、归因金额、归因订单（保留点击花费），搜索按应扣买家/访客扣搜索买家与访客；费比=推广花费÷扣减后商品成交金额，转化率按扣减后口径计算";

  function normalizeSupplementChannel(value) {
    const key = String(value ?? "").trim().toLowerCase();
    return key === "ztc" || key === "search" ? key : "none";
  }

  function supplementChannelLabel(value) {
    const key = normalizeSupplementChannel(value);
    const found = SUPPLEMENT_CHANNELS.find((channel) => channel.key === key);
    return found ? found.label : "未指定";
  }

  function supplementCountOf(value) {
    if (!isNum(value)) return 0;
    const count = Math.trunc(Number(value));
    return count > 0 ? count : 0;
  }

  function supplementDeductTitle(count) {
    return `本行已按补单登记扣除 ${supplementCountOf(count)} 笔：商品成交金额、支付件数、支付人数、访客各扣一次；同日同品同买家合并后按组只扣 1 笔：直通车扣直接成交笔数、归因金额、归因订单（保留点击花费），搜索按应扣买家/访客扣搜索买家与访客；费比=推广花费÷扣减后商品成交金额，转化率按扣减后口径计算`;
  }

  function supplementFollowupTitle(count) {
    return `同买家追加购买：已扣金额/件数，不额外增加下单数（${supplementCountOf(count)} 笔追加原单）`;
  }

  function renderSupplementDeductHint(count, followupCount = 0) {
    const n = supplementCountOf(count);
    const f = supplementCountOf(followupCount);
    if (!n && !f) return "";
    const parts = [];
    if (n) {
      parts.push(`<span class="badge amber supplement-deduct-badge" title="${esc(supplementDeductTitle(n))}">已扣补单 ${n} 笔</span>`);
    }
    if (f) {
      parts.push(`<span class="badge amber supplement-followup-badge" title="${esc(supplementFollowupTitle(f))}">同买家追加购买已扣金额/件数 ${f} 笔，不额外增加下单数</span>`);
    }
    return parts.join("");
  }

  async function parseApiResponse(res) {
    let data = {};
    try { data = await res.json(); } catch { data = {}; }
    if (!res.ok || data?.accepted === false) {
      const err = new Error(formatApiError({ code: data?.code, message: data?.error || data?.message }, `HTTP ${res.status}`));
      err.status = res.status;
      err.code = data?.code || "";
      err.data = data;
      err.taskErrorRecorded = res.headers?.get("X-Miao-Task-Error-Recorded") === "1";
      throw err;
    }
    return data;
  }

  async function api(path, params = {}) {
    const usp = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => { if (v !== undefined && v !== null && v !== "") usp.set(k, v); });
    const res = await fetch(usp.toString() ? `${path}?${usp}` : path);
    return parseApiResponse(res);
  }

  async function postJson(path, body, headers = {}) {
    const res = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...headers },
      body: JSON.stringify(body),
    });
    return parseApiResponse(res);
  }

  const taskSubmissions = new Map();

  function reportTaskError(title, err, message = formatApiError(err)) {
    const tasks = globalThis.window?.MiaoTasks;
    if (tasks) {
      if (!err?.taskErrorRecorded) tasks.reportError(message, title);
      tasks.refresh();
    } else {
      showToast(title ? `${title}：${message}` : message, "error");
    }
  }

  async function postObservedTask(path, payload) {
    const tasks = globalThis.window?.MiaoTasks;
    tasks?.clearError();
    const result = await postJson(path, payload);
    if (result?.ok === false) throw new Error(result.error || result.message || "平台返回失败");
    tasks?.refresh();
    return result;
  }

  function submitTask(path, payload) {
    const key = JSON.stringify([path, payload]);
    if (taskSubmissions.has(key)) return taskSubmissions.get(key);
    globalThis.window?.MiaoTasks?.clearError();
    const request = postQueuedTask(path, payload).finally(() => taskSubmissions.delete(key));
    taskSubmissions.set(key, request);
    return request;
  }

  async function postQueuedTask(path, payload) {
    const result = await postJson(path, payload, { "X-Miao-Queue": "1" });
    if (result.accepted === true) {
      globalThis.window?.MiaoTasks?.refresh();
      if (result.task_id) {
        showToast(result.queued ? "已加入队列" : result.running ? "已开始" : "任务已受理", "info");
      }
    }
    return result;
  }

  function renderDonutChart(slices, total) {
    const showShares = total > 0 && !slices.some((slice) => slice.value < 0);
    const R = 22, C = 2 * Math.PI * R;
    let offset = 0;
    const arcs = showShares
      ? slices.filter((s) => s.value > 0).map((s) => {
          const val = s.value;
          const len = (val / total) * C;
          const seg = `<circle cx="30" cy="30" r="${R}" fill="none" stroke="${s.color}" stroke-width="11"
            stroke-dasharray="${len.toFixed(2)} ${(C - len).toFixed(2)}"
            stroke-dashoffset="${(-offset).toFixed(2)}" transform="rotate(-90 30 30)">
            <title>${esc(s.label)}: ${fmtCny(val, 2)} (${((val / total) * 100).toFixed(1)}%)</title></circle>`;
          offset += len;
          return seg;
        }).join("")
      : `<circle cx="30" cy="30" r="${R}" fill="none" stroke="var(--border)" stroke-width="11" />`;

    const legend = slices.map((s) => {
      const pct = showShares && s.value !== null ? fmtPct(s.value / total) : "";
      return `<div class="pie-legend-row">
        <span class="pie-legend-left"><i class="pie-swatch" style="background:${s.color}"></i>${esc(s.label)}</span>
        <span style="font-variant-numeric:tabular-nums;"><strong>${fmtCny(s.value, 2)}</strong> <span style="color:var(--muted);">${pct}</span></span>
      </div>`;
    }).join("");

    return `
      <div class="pie-inline">
        <svg viewBox="0 0 60 60" style="width:58px;height:58px;flex-shrink:0;">${arcs}</svg>
        <div class="pie-legend">${legend}</div>
      </div>`;
  }

  function renderSimpleBarChart(rows, xKey, yKey, label, color = "var(--chart-2)", xSuffix = "") {
    if (!rows.length) return `<div class="empty-state">暂无数据</div>`;
    const W = Math.max(460, rows.length * 36), H = 175, padL = 42, padR = 12, padT = 16, padB = 28;
    const innerW = W - padL - padR, innerH = H - padT - padB;
    const values = rows.map((r) => Number(r[yKey]) || 0);
    const maxV = Math.max(1, ...values);
    const minV = Math.min(0, ...values);
    const scale = innerH / (maxV - minV);
    const zeroY = padT + maxV * scale;
    const step = innerW / rows.length;
    const barW = Math.max(10, Math.min(24, step * 0.58));
    const bars = rows.map((r, i) => {
      const v = Number(r[yKey]) || 0;
      const h = Math.abs(v) * scale;
      const x = padL + i * step + (step - barW) / 2;
      const y = v >= 0 ? zeroY - h : zeroY;
      return `<rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${barW.toFixed(1)}" height="${h.toFixed(1)}" rx="3" fill="${color}"><title>${esc(r.title || r[xKey])} ${label}: ${v}</title></rect>
              <text x="${(x + barW / 2).toFixed(1)}" y="${H - 8}" text-anchor="middle" font-size="10" fill="var(--muted)">${esc(r[xKey])}${esc(xSuffix)}</text>`;
    }).join("");
    return `<div class="chart-box"><svg viewBox="0 0 ${W} ${H}" style="width:100%;height:175px;">${bars}</svg></div>`;
  }

  function renderComboChart(rows, xKey, barKey, lineKey, barLabel, lineLabel) {
    if (!rows.length) return `<div class="empty-state">当前区间暂无趋势数据</div>`;
    const W = Math.max(660, rows.length * 26), H = 230, padL = 54, padR = 54, padT = 16, padB = 30;
    const innerW = W - padL - padR, innerH = H - padT - padB;
    const maxBar = Math.max(...rows.map((r) => Number(r[barKey]) || 0), 1);
    const maxLine = Math.max(...rows.map((r) => Number(r[lineKey]) || 0), 1);
    const step = innerW / rows.length;
    const barW = Math.max(6, Math.min(18, step * 0.55));
    const bars = rows.map((r, i) => {
      const v = Number(r[barKey]) || 0;
      const h = (v / maxBar) * innerH;
      const x = padL + i * step + (step - barW) / 2;
      const y = padT + innerH - h;
      return `<rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${barW.toFixed(1)}" height="${h.toFixed(1)}" rx="2" fill="var(--chart-1)" opacity="0.78"><title>${esc(r[xKey])} ${barLabel}: ${fmtCny(v, 2)} | ${lineLabel}: ${fmtCny(r[lineKey], 2)}</title></rect>`;
    }).join("");
    const pts = rows.map((r, i) => ({ x: padL + i * step + step / 2, y: padT + innerH - ((Number(r[lineKey]) || 0) / maxLine) * innerH, r }));
    const poly = pts.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
    const every = Math.max(1, Math.ceil(rows.length / 10));
    const xTicks = rows.map((r, i) => (i % every === 0 || i === rows.length - 1)
      ? `<text x="${(padL + i * step + step / 2).toFixed(1)}" y="${H - 8}" text-anchor="middle" font-size="10" fill="var(--muted)">${esc(String(r[xKey]).slice(5))}</text>` : "").join("");
    return `
      <div class="chart-legend">
        <span><i class="legend-dot" style="background:var(--chart-1)"></i>${esc(barLabel)}</span>
        <span><i class="legend-dot" style="background:var(--chart-2)"></i>${esc(lineLabel)}</span>
      </div>
      <div class="chart-box"><svg viewBox="0 0 ${W} ${H}" style="width:100%;height:230px;">${bars}<polyline fill="none" stroke="var(--chart-2)" stroke-width="2" points="${poly}" />${xTicks}</svg></div>`;
  }

  async function triggerSync(jobId = "watched_hourly") {
    try {
      await submitTask("/api/sync/trigger", { job_id: jobId, shop: state.shop });
    } catch (err) {
      reportTaskError("触发采集失败", err);
    }
  }

  async function triggerDailyBackfillDates(dates) {
    try {
      const payload = { dates };
      if (state.shop) payload.shop = state.shop;
      await submitTask("/api/sync/backfill_daily", payload);
    } catch (err) {
      reportTaskError("启动单日补全失败", err);
    }
  }

  let _closeActiveCal = null;
  function _localTodayIso() {
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  }

  function renderCalendarTrigger(id, value, prefix = "") {
    return `<span class="cal-wrap" id="${esc(id)}Wrap">
      <button type="button" class="cal-trigger" id="${esc(id)}Btn">
        <span>📅 ${prefix ? `${esc(prefix)} ` : ""}${esc(value || "选择日期")}</span>
        <span class="cal-caret">▾</span>
      </button>
      <div class="cal-popover hidden" id="${esc(id)}Pop"></div>
    </span>`;
  }

  function mountCalendarPicker(id, opts) {
    const wrap = $(`${id}Wrap`);
    const btn = $(`${id}Btn`);
    const pop = $(`${id}Pop`);
    if (!wrap || !btn || !pop) return;

    const availSet = new Set(opts.availableDates || []);
    const selectedIso = opts.value || "";
    const todayIso = _localTodayIso();
    const allowToday = opts.allowToday !== false;

    const initDateStr = selectedIso || (opts.availableDates && opts.availableDates[0]) || todayIso;
    const initParts = initDateStr.split("-").map(Number);
    let viewYear = initParts[0] || new Date().getFullYear();
    let viewMonth = (initParts[1] || (new Date().getMonth() + 1)) - 1; // 0-indexed

    const closePop = () => {
      pop.classList.add("hidden");
      if (_closeActiveCal === closePop) _closeActiveCal = null;
    };

    const paintCal = () => {
      const firstDow = (new Date(viewYear, viewMonth, 1).getDay() + 6) % 7; // Mon=0..Sun=6
      const daysInMonth = new Date(viewYear, viewMonth + 1, 0).getDate();
      const cells = [];
      for (let i = 0; i < firstDow; i++) cells.push(`<span class="cal-day empty"></span>`);
      for (let d = 1; d <= daysInMonth; d++) {
        const iso = `${viewYear}-${String(viewMonth + 1).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
        const isFuture = iso > todayIso || (!allowToday && iso === todayIso);
        const hasData = availSet.has(iso);
        const isSel = iso === selectedIso;
        const isToday = iso === todayIso;
        const cls = [
          "cal-day",
          isFuture ? "future" : (hasData ? "has-data" : "no-data"),
          isSel ? "selected" : "",
          isToday ? "is-today" : "",
        ].filter(Boolean).join(" ");
        const tip = isFuture
          ? "暂无未来数据"
          : (hasData ? `${iso}（已有数据，点击查看）` : `${iso}（暂无数据，点击尝试补全）`);
        cells.push(`<button type="button" class="${cls}" data-cal-day="${iso}" data-has-data="${hasData ? "1" : "0"}" title="${esc(tip)}">${d}</button>`);
      }

      pop.innerHTML = `
        <div class="cal-head">
          <button type="button" class="cal-nav-btn" data-cal-nav="-1" title="上个月">‹</button>
          <span class="cal-month-title">${viewYear}年 ${String(viewMonth + 1).padStart(2, "0")}月</span>
          <button type="button" class="cal-nav-btn" data-cal-nav="1" title="下个月">›</button>
        </div>
        <div class="cal-weekdays"><span>一</span><span>二</span><span>三</span><span>四</span><span>五</span><span>六</span><span>日</span></div>
        <div class="cal-grid">${cells.join("")}</div>
        <div class="cal-foot">
          <span><i class="cal-dot-ok"></i>有数据</span>
          <span><i class="cal-dot-miss"></i>灰色点击补全</span>
        </div>`;

      pop.querySelectorAll("button[data-cal-nav]").forEach((navBtn) => {
        navBtn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          viewMonth += Number(navBtn.dataset.calNav);
          if (viewMonth < 0) { viewMonth = 11; viewYear -= 1; }
          if (viewMonth > 11) { viewMonth = 0; viewYear += 1; }
          paintCal();
        });
      });

      pop.querySelectorAll("button[data-cal-day]").forEach((dayBtn) => {
        dayBtn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          const iso = dayBtn.dataset.calDay;
          const hasData = dayBtn.dataset.hasData === "1";
          closePop();
          if (hasData) {
            opts.onSelect?.(iso);
          } else {
            opts.onMissing?.(iso);
          }
        });
      });
    };

    btn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const willOpen = pop.classList.contains("hidden");
      if (_closeActiveCal && _closeActiveCal !== closePop) _closeActiveCal();
      if (willOpen) {
        paintCal();
        pop.classList.remove("hidden");
        _closeActiveCal = closePop;
      } else {
        closePop();
      }
    });

    pop.addEventListener("click", (ev) => ev.stopPropagation());
  }

  document.addEventListener("click", () => { if (_closeActiveCal) _closeActiveCal(); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && _closeActiveCal) _closeActiveCal(); });
  const stopSupplementTasksOnPageLeave = () => stopSupplementLookupTasks();
  const stopBuyerCftPollOnPageLeave = () => {
    stopCompetitorBuyerCftPolling();
    stopShopBrowserCftPolling();
  };
  globalThis.window?.addEventListener?.("pagehide", stopSupplementTasksOnPageLeave);
  globalThis.window?.addEventListener?.("beforeunload", stopSupplementTasksOnPageLeave);
  globalThis.window?.addEventListener?.("pagehide", stopBuyerCftPollOnPageLeave);
  globalThis.window?.addEventListener?.("beforeunload", stopBuyerCftPollOnPageLeave);

  function switchToTab(tabName, scrollToId = "") {
    state.tab = tabName;
    $("mainNav")?.querySelectorAll(".nav-item").forEach((b) => {
      const matched = b.dataset.tab === tabName;
      b.classList.toggle("active", matched);
      if (matched) b.closest(".nav-group")?.classList.add("open");
    });
    const p = renderActiveTab();
    if (scrollToId) {
      Promise.resolve(p).then(() => {
        setTimeout(() => {
          const el = $(scrollToId);
          if (el) el.scrollIntoView?.({ behavior: "smooth", block: "start" });
        }, 60);
      });
    }
  }

  function gotoWatchedCards() {
    switchToTab("sync", "watchedCards");
  }

  function renderSafeMarkdown(mdText) {
    const raw = String(mdText || "").replace(/\r\n/g, "\n").trim();
    if (!raw) return "";
    const fmtInline = (s) => {
      let out = esc(s);
      out = out.replace(/`([^`]+)`/g, "<code>$1</code>");
      out = out.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
      return out;
    };
    const lines = raw.split("\n");
    const html = [];
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      if (!line.trim()) { i += 1; continue; }
      // Fenced code block
      if (line.trim().startsWith("```")) {
        const codeLines = [];
        i += 1;
        while (i < lines.length && !lines[i].trim().startsWith("```")) {
          codeLines.push(lines[i]);
          i += 1;
        }
        i += 1;
        html.push(`<pre class="ai-md-pre"><code>${esc(codeLines.join("\n"))}</code></pre>`);
        continue;
      }
      // Horizontal rule
      if (/^---+$/.test(line.trim())) {
        html.push("<hr />");
        i += 1;
        continue;
      }
      // Headings
      const hm = line.match(/^(#{1,4})\s+(.+)$/);
      if (hm) {
        const lvl = Math.min(4, Math.max(3, hm[1].length + 1));
        html.push(`<h${lvl}>${fmtInline(hm[2])}</h${lvl}>`);
        i += 1;
        continue;
      }
      // Markdown pipe table
      if (line.includes("|") && i + 1 < lines.length && /^\s*\|?[\s:-]+\|[\s|:-]*$/.test(lines[i + 1])) {
        const parseRow = (ln) => ln.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
        const headers = parseRow(line);
        i += 2;
        const bodyRows = [];
        while (i < lines.length && lines[i].includes("|") && lines[i].trim()) {
          bodyRows.push(parseRow(lines[i]));
          i += 1;
        }
        html.push(
          `<div class="table-wrap" style="margin:10px 0;"><table><thead><tr>${headers.map((h) => `<th>${fmtInline(h)}</th>`).join("")}</tr></thead>`
          + `<tbody>${bodyRows.map((row) => `<tr>${headers.map((_, ci) => `<td>${fmtInline(row[ci] || "")}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`
        );
        continue;
      }
      // Blockquote
      if (line.trim().startsWith(">")) {
        const qLines = [];
        while (i < lines.length && lines[i].trim().startsWith(">")) {
          qLines.push(lines[i].trim().replace(/^>\s?/, ""));
          i += 1;
        }
        html.push(`<blockquote>${qLines.map((q) => fmtInline(q)).join("<br />")}</blockquote>`);
        continue;
      }
      // Unordered list
      if (/^\s*[-*•]\s+/.test(line)) {
        const items = [];
        while (i < lines.length && /^\s*[-*•]\s+/.test(lines[i])) {
          items.push(lines[i].replace(/^\s*[-*•]\s+/, ""));
          i += 1;
        }
        html.push(`<ul>${items.map((it) => `<li>${fmtInline(it)}</li>`).join("")}</ul>`);
        continue;
      }
      // Ordered list
      if (/^\s*\d+[.)、]\s+/.test(line)) {
        const items = [];
        while (i < lines.length && /^\s*\d+[.)、]\s+/.test(lines[i])) {
          items.push(lines[i].replace(/^\s*\d+[.)、]\s+/, ""));
          i += 1;
        }
        html.push(`<ol>${items.map((it) => `<li>${fmtInline(it)}</li>`).join("")}</ol>`);
        continue;
      }
      // Paragraph
      const pLines = [];
      while (i < lines.length && lines[i].trim() && !lines[i].trim().startsWith("#") && !lines[i].trim().startsWith("```") && !lines[i].trim().startsWith(">") && !/^\s*[-*•]\s+/.test(lines[i]) && !/^\s*\d+[.)、]\s+/.test(lines[i])) {
        pLines.push(lines[i].trim());
        i += 1;
      }
      html.push(`<p>${pLines.map((pl) => fmtInline(pl)).join("<br />")}</p>`);
    }
    return html.join("\n");
  }

  function _resolveTitleWindow() {
    const p = state.titlePreset || "7";
    if (p === "history" && state.titleHistoryStart && state.titleHistoryEnd) {
      const start = state.titleHistoryStart;
      const end = state.titleHistoryEnd;
      const days = Math.max(1, Math.round((new Date(end) - new Date(start)) / 86400000) + 1);
      const label = start === end ? `历史单日 (${start})` : `历史 · ${days} 天 (${start} ~ ${end})`;
      return { start, end, label };
    }
    if (p === "1" || p === "7" || p === "30") {
      const n = Number(p);
      const end = _isoDaysAgo(1);
      const start = _isoDaysAgo(n);
      const label = n === 1 ? `昨日 (${end})` : `近 ${n} 天 (${start} ~ ${end})`;
      return { start, end, label };
    }
    const d = state.titleDay || _isoDaysAgo(1);
    state.titleDay = d;
    return { start: d, end: d, label: `单日 (${d})` };
  }

  function downloadCsvRecords(records, filename) {
    const csv = records.map((row) => row.map((value) => `"${String(value ?? "").replace(/"/g, '""')}"`).join(",")).join("\r\n");
    const url = URL.createObjectURL(new Blob(["\uFEFF", csv], { type: "text/csv;charset=utf-8" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function downloadRootTable(rows, totals, filename) {
    const columns = ["关键词（词根）", "是否标题词", "命中搜索词数", "求和项:访客", "求和项:成交", "转化", "求和项:收藏", "求和项:加购", "加购率"];
    const integer = (value) => isNum(value) ? Math.round(Number(value)) : "";
    const metrics = (row) => [
      integer(row.uv), integer(row.pay_buyers), isNum(row.pay_rate) ? fmtPct(row.pay_rate, 2) : "",
      integer(row.collect_buyers), integer(row.cart_cnt), row.uv > 0 ? fmtRate(row.cart_cnt, row.uv) : "",
    ];
    const records = [
      columns,
      ...rows.map((row) => [
        /^[\s\uFEFF]*[=+\-@＝＋－＠]/.test(row.root) ? "'" + row.root : row.root,
        row.in_title ? "是" : "自定义",
        row.matched_count,
        ...metrics(row),
      ]),
    ];
    if (totals.search_term_count) {
      records.push(["总计（生意参谋导出搜索词）", "", totals.search_term_count, ...metrics(totals)]);
    }
    downloadCsvRecords(records, filename);
  }

  function downloadMarketRankTable(rows, dateRangeLabel, filename) {
    const columns = ["排名", "搜索词", "搜索人气", "点击率", "支付转化率", "统计区间"];
    const records = [
      columns,
      ...rows.map((row) => [
        isNum(row.rank) ? Math.round(Number(row.rank)) : "",
        /^[\s\uFEFF]*[=+\-@＝＋－＠]/.test(String(row.keyword || "")) ? "'" + row.keyword : (row.keyword || ""),
        row.popularity || "",
        isNum(row.click_rate) ? fmtPct(row.click_rate, 0) : "",
        row.pay_rate || "",
        dateRangeLabel || "",
      ]),
    ];
    downloadCsvRecords(records, filename);
  }

  function downloadDailyTable(rows, itemId, filename) {
    const columns = [
      "日期", "成交金额", "成功退款金额", "当日成交退款额", "总退款率", "访客", "支付件数", "支付人数", "支付率",
      "加购", "加购率", "收藏", "收藏率",
      "搜索访客", "搜索成交", "搜索转化率", "费比", "ROI",
      "直通车花费", "直通车ROI", "直通车PPC", "直通车点击", "直通车成交", "直通车转化率", "直通车加购", "直通车加购率", "直通车收藏", "直通车收藏率",
      "人群花费", "人群ROI", "人群PPC", "人群点击", "人群成交", "人群转化率", "人群加购", "人群加购率", "人群收藏", "人群收藏率",
      "全站花费", "全站ROI", "全站PPC", "全站点击", "全站成交", "全站转化率", "全站加购", "全站加购率", "全站收藏", "全站收藏率",
      "商品 ID", "补单扣除笔数", "付费合计", "归因成交", "数据来源",
    ];
    const integer = (v) => (isNum(v) ? Math.round(Number(v)) : "");
    const amount = (v) => (isNum(v) ? Number(v).toFixed(2) : "");
    const rate = (num, den, d = 1) => (
      isNum(num) && isNum(den) && Number(den) > 0 && Number(num) >= 0
        ? ((Number(num) / Number(den)) * 100).toFixed(d) + "%"
        : ""
    );
    const records = [
      columns,
      ...rows.map((r) => {
        const m = r.metrics || {};
        const { feeRatio, roi, channels, spend, attributedAmount } = r.paid;
        return [
          r.date || "",
          amount(m.pay_amt),
          amount(m.refund_amt),
          amount(m.pay_refund_amt),
          rate(m.refund_amt, m.pay_amt),
          integer(m.uv),
          integer(m.pay_units),
          integer(m.pay_buyers),
          rate(m.pay_buyers, m.uv),
          integer(m.cart_cnt),
          rate(m.cart_cnt, m.uv),
          integer(m.collect_cnt),
          rate(m.collect_cnt, m.uv),
          integer(m.search_item_uv),
          integer(m.search_item_pay_buyers),
          rate(m.search_item_pay_buyers, m.search_item_uv),
          isNum(feeRatio) ? fmtPct(feeRatio, 1) : "",
          isNum(roi) ? Number(roi).toFixed(2) : "",
          amount(channels.ztc.spend),
          amount(channels.ztc.roi),
          amount(calcPpc(channels.ztc.spend, m.ztc_clicks)),
          integer(m.ztc_clicks),
          integer(m.ztc_dir_orders),
          rate(m.ztc_dir_orders, m.ztc_clicks),
          integer(m.ztc_carts),
          rate(m.ztc_carts, m.ztc_clicks),
          integer(m.ztc_collects),
          rate(m.ztc_collects, m.ztc_clicks),
          amount(channels.crowd.spend),
          amount(channels.crowd.roi),
          amount(calcPpc(channels.crowd.spend, m.crowd_clicks)),
          integer(m.crowd_clicks),
          integer(m.crowd_dir_orders),
          rate(m.crowd_dir_orders, m.crowd_clicks),
          integer(m.crowd_carts),
          rate(m.crowd_carts, m.crowd_clicks),
          integer(m.crowd_collects),
          rate(m.crowd_collects, m.crowd_clicks),
          amount(channels.site.spend),
          amount(channels.site.roi),
          amount(calcPpc(channels.site.spend, m.site_clicks)),
          integer(m.site_clicks),
          integer(m.site_dir_orders),
          rate(m.site_dir_orders, m.site_clicks),
          integer(m.site_carts),
          rate(m.site_carts, m.site_clicks),
          integer(m.site_collects),
          rate(m.site_collects, m.site_clicks),
          itemId,
          supplementCountOf(m.supplement_count ?? r.supplement_count) || "",
          amount(spend),
          amount(attributedAmount),
          r.sourceLabel,
        ];
      }),
    ];
    downloadCsvRecords(records, filename);
  }

  function renderProductSwitcherCard({
    title,
    subtitle,
    items,
    activeId,
    dataAttr = "data-pick-item",
    actionsHtml = "",
    contextHtml = "",
    emptyText = "尚未配置关注商品，请点击「配置关注商品」添加。",
    renderSub,
    renderFooter,
    allCard = null,
  }) {
    const list = items || [];
    const cardsHtml = [
      allCard ? `<button type="button" class="watched-switch-card ${activeId === "all" ? "active" : ""}" ${dataAttr}="all">
        <div class="watched-switch-meta">
          <div class="watched-switch-title">${esc(allCard.title || "全部商品")}</div>
          <div class="watched-switch-sub">
            <span>${allCard.leftHtml || ""}</span>
            <span>${allCard.rightHtml || ""}</span>
          </div>
        </div>
      </button>` : "",
      ...list.map((it) => {
        const active = it.item_id === activeId;
        const sub = renderSub ? renderSub(it) : { left: `ID ${esc(it.item_id)}`, right: "" };
        const star = it.watched === false ? "" : "★ ";
        const footer = renderFooter?.(it);
        const cardClass = `watched-switch-card ${active ? "active" : ""}`;
        const picker = `<button type="button" class="${footer ? "review-switch-pick" : cardClass}" ${dataAttr}="${esc(it.item_id)}">
          ${it.pict_url ? `<img class="item-thumb" src="${esc(it.pict_url)}" referrerpolicy="no-referrer" alt="" />` : ""}
          <div class="watched-switch-meta">
            <div class="watched-switch-title" title="${esc(it.title || it.item_id)}">${star}${it.alias ? `[${esc(it.alias)}] ` : ""}${esc(it.title || it.item_id)}</div>
            <div class="watched-switch-sub">
              <span>${sub.left || ""}</span>
              <span>${sub.right || ""}</span>
            </div>
          </div>
        </button>`;
        return footer ? `<div class="${cardClass} review-switch-product">${picker}${footer}</div>` : picker;
      }),
    ].filter(Boolean).join("");

    return `
      <div class="card" style="padding:12px 14px;">
        <div class="card-header" style="margin-bottom:10px;">
          <div>
            <div class="card-title">${esc(title || `选择关注商品（共 ${list.length} 款）`)}</div>
            ${subtitle ? `<div class="card-sub">${esc(subtitle)}</div>` : ""}
          </div>
          ${actionsHtml ? `<div class="toolbar">${actionsHtml}</div>` : ""}
        </div>
        ${contextHtml || ""}
        ${(list.length || allCard) ? `<div class="watched-switcher-grid">${cardsHtml}</div>` : `<div class="empty-state" style="padding:18px 0;">${esc(emptyText)}</div>`}
      </div>`;
  }

  async function renderWatchedTitle() {
    const [watchData] = await Promise.all([
      api("/api/watched", { shop: state.shop }),
      fetchShopSources(),
    ]);
    const watchedList = watchData.items || [];
    if (!state.hourlyFocusItemId || !watchedList.some((w) => w.item_id === state.hourlyFocusItemId)) {
      state.hourlyFocusItemId = watchedList.length ? watchedList[0].item_id : "";
    }
    const activeItem = watchedList.find((w) => w.item_id === state.hourlyFocusItemId) || null;
    const win = _resolveTitleWindow();
    let data = await api("/api/title", {
      shop: state.shop,
      item_id: state.hourlyFocusItemId,
      start: win.start,
      end: win.end,
    });

    if (activeItem && data.has_data) {
      const legacyRoots = readLegacyTitleExtraRoots();
      if (legacyRoots.length) {
        const merged = [...(data.analysis_roots || [])];
        const seen = new Set(merged.map((root) => String(root || "").toLowerCase()));
        let added = 0;
        for (const root of legacyRoots) {
          const key = root.toLowerCase();
          if (seen.has(key)) continue;
          seen.add(key);
          merged.push(root);
          added += 1;
        }
        try {
          if (added > 0) {
            await postJson("/api/title/roots", {
              shop: data.shop || state.shop,
              item_id: activeItem.item_id,
              roots: merged,
            });
            data = await api("/api/title", {
              shop: state.shop,
              item_id: state.hourlyFocusItemId,
              start: win.start,
              end: win.end,
            });
          }
          localStorage.removeItem(LEGACY_TITLE_EXTRA_ROOTS_KEY);
        } catch {
          // Keep legacy roots in localStorage so migration can retry on next load.
        }
      }
    }

    const words = data.words || [];
    const aiReportKey = `${data.shop || state.shop || ""}:${state.hourlyFocusItemId || ""}:${win.start}_${win.end}`;
    if (activeItem && state.titleAiReportKey !== aiReportKey) {
      state.titleAiReportKey = aiReportKey;
      state.titleAiReport = null;
      state.titleAiError = "";
      state.titleAiShowPayload = false;
      state.titleAiPayloadPreview = null;
      try {
        const aiInfo = await api("/api/title/ai_report", {
          shop: data.shop || state.shop,
          item_id: activeItem.item_id,
          start: win.start,
          end: win.end,
        });
        state.titleAiReady = Boolean(aiInfo.ai_ready);
        state.titleAiModelHint = aiInfo.effective_model || "";
        state.titleAiReport = aiInfo.has_report ? aiInfo.report : null;
      } catch {
        // Ignore report cache lookup errors so main title view always renders
      }
    }
    const aiReport = state.titleAiReport;
    const historyRecords = data.history_records || [];
    const latestHistory = historyRecords[0] || null;
    const marketRank = data.market_search_rank || { has_data: false, has_today_data: false, windows: {} };
    const rankWindows = marketRank.windows || {};
    const rankPeriod = ["day", "recent7", "recent30"].includes(state.marketRankPeriod) ? state.marketRankPeriod : "day";
    const activeRankWin = rankWindows[rankPeriod] || {};
    const activeRankRows = activeRankWin.rows || [];
    const getFilteredRankRows = () => {
      const rankQuery = (state.marketRankSearch || "").trim().toLowerCase();
      return rankQuery
        ? activeRankRows.filter((r) => String(r.keyword || "").toLowerCase().includes(rankQuery))
        : activeRankRows;
    };
    const buildMarketRankTableHtml = () => {
      const rows = getFilteredRankRows();
      return `
        <div class="table-wrap" style="max-height:640px;">
          <table>
            <thead><tr>
              <th class="num" style="width:72px;">排名</th>
              <th>搜索词</th>
              <th class="num">搜索人气</th>
              <th class="num">点击率</th>
              <th class="num">支付转化率</th>
            </tr></thead>
            <tbody>
              ${rows.map((r) => `<tr>
                <td class="num"><strong>${isNum(r.rank) ? fmtInt(r.rank) : "—"}</strong></td>
                <td><strong>${esc(r.keyword)}</strong></td>
                <td class="num">${esc(r.popularity || "—")}</td>
                <td class="num">${isNum(r.click_rate) ? fmtPct(r.click_rate, 0) : "—"}</td>
                <td class="num">${esc(r.pay_rate || "—")}</td>
              </tr>`).join("") || `<tr><td colspan="5" class="empty-state">${activeRankRows.length ? "暂无匹配的搜索词" : "当前周期暂无排行数据"}</td></tr>`}
            </tbody>
          </table>
        </div>
        <div class="card-sub" style="margin-top:8px;">当前展示 ${fmtInt(rows.length)} / ${fmtInt(activeRankRows.length)} 条</div>`;
    };
    const filteredRankRows = getFilteredRankRows();
    const rankDayCount = (rankWindows.day?.rows || []).length;
    const rank7Count = (rankWindows.recent7?.rows || []).length;
    const rank30Count = (rankWindows.recent30?.rows || []).length;
    const rankDateLabel = activeRankWin.start_date
      ? (activeRankWin.start_date === activeRankWin.end_date ? activeRankWin.start_date : `${activeRankWin.start_date} ~ ${activeRankWin.end_date}`)
      : (marketRank.data_date || "");
    const rankCateLabel = marketRank.cate_name || (marketRank.cate_id ? `类目 ${marketRank.cate_id}` : "");
    const defaultRoots = data.default_roots || [];
    const analysisRoots = data.analysis_roots || [];
    const hasCustomRoots = Boolean(data.has_custom_roots);
    const titleWordSet = new Set(defaultRoots.map((w) => String(w || "").toLowerCase()));
    const rec = data.recommend || {};
    const seList = data.se_keyword || [];
    const coreList = data.core_keyword || [];
    const propList = data.prop_keyword || [];
    const rootAnalysis = data.root_analysis || { rows: [], totals: {} };
    const rootRows = rootAnalysis.rows || [];
    const rootTotals = rootAnalysis.totals || {};
    const recFlat = [
      ...(rec.rec_cate_words || []).map((x) => ({ ...x, group: "类目词" })),
      ...(rec.rec_prop_words || []).map((x) => ({ ...x, group: "属性词" })),
      ...(rec.rec_tail_words || []).map((x) => ({ ...x, group: "长尾词" })),
      ...(rec.rec_brand_words || []).map((x) => ({ ...x, group: "品牌词" })),
    ];

    const maxWordUv = Math.max(...words.map((w) => Number(w.uv) || 0), 1);
    const chipsHtml = words.map((w) => {
      const uv = Number(w.uv) || 0;
      const cls = !isNum(w.uv) || uv === 0 ? "dead" : uv >= maxWordUv * 0.65 ? "hot" : uv >= maxWordUv * 0.25 ? "mid" : "low";
      const tip = isNum(w.uv) ? `搜索引导访客 ${fmtInt(w.uv)} · 转化率 ${fmtPct(w.pay_rate, 1)}` : "零搜索引流词（可考虑替换优化）";
      return `<span class="title-chip ${cls}" title="${esc(tip)}">${esc(w.word)}${isNum(w.uv) ? `<span class="title-chip-uv">${fmtInt(w.uv)}</span>` : ""}</span>`;
    }).join("");

    const activeTab = state.titleTab || "root_analysis";
    const sortArrow = (k) => {
      const sk = state.titleSortKey || "uv";
      const sd = state.titleSortDir || "desc";
      return sk === k ? (sd === "asc" ? " ↑" : " ↓") : "";
    };

    const sortList = (arr) => {
      const sk = state.titleSortKey || "uv";
      const sd = state.titleSortDir || "desc";
      return [...arr].sort((a, b) => {
        const av = a[sk], bv = b[sk];
        if (av === null || av === undefined) return 1;
        if (bv === null || bv === undefined) return -1;
        const cmp = isNum(av) && isNum(bv) ? Number(av) - Number(bv) : String(av).localeCompare(String(bv), "zh-CN");
        return sd === "asc" ? cmp : -cmp;
      });
    };

    // Conditional formatting color scale for conversion rate (Excel-style green -> yellow -> red)
    const rateHeatStyle = (rate, maxRate) => {
      if (!isNum(rate)) return "";
      const r = Number(rate);
      if (r <= 0) return "background:rgba(34,197,94,0.32);color:#14532d;";
      const ratio = Math.min(1, r / Math.max(maxRate || 0.25, 0.15));
      if (ratio >= 0.75) return "background:rgba(239,68,68,0.42);color:#7f1d1d;";
      if (ratio >= 0.45) return "background:rgba(249,115,22,0.32);color:#7c2d12;";
      if (ratio >= 0.2) return "background:rgba(250,204,21,0.38);color:#713f12;";
      return "background:rgba(132,204,22,0.30);color:#365314;";
    };

    const csvUrl = `/api/title.csv?shop=${encodeURIComponent(state.shop || "")}&item_id=${encodeURIComponent(state.hourlyFocusItemId || "")}&start=${encodeURIComponent(win.start)}&end=${encodeURIComponent(win.end)}&tab=${encodeURIComponent(activeTab)}`;
    const needsSearchExport = !data.has_search_export && ["root_analysis", "se_keyword"].includes(activeTab);
    let sortedRootRows = [];

    const buildTitleTableHtml = () => {
      const q = (state.titleSearch || "").trim().toLowerCase();
      sortedRootRows = activeTab === "root_analysis"
        ? sortList(q ? rootRows.filter((row) => String(row.root || "").toLowerCase().includes(q)) : rootRows)
        : [];
      if (needsSearchExport) {
        return `<div class="empty-state">请重新拉取标题数据，获取生意参谋官方搜索词导出。</div>`;
      }
      if (activeTab === "root_analysis") {
        const maxRate = Math.max(...rootRows.map((r) => (isNum(r.pay_rate) ? Number(r.pay_rate) : 0)), 0.2);
        const bodyRows = sortedRootRows.map((r) => {
          const expanded = state.titleExpandedRoot === r.root;
          const mainRow = `<tr class="clickable" data-root-expand="${esc(r.root)}">
            <td>
              <strong>${esc(r.root)}</strong>
              ${r.in_title ? "" : `<span class="badge blue" style="margin-left:4px;">自定义</span>`}
              <span class="sub-code">${expanded ? "▾ 收起" : "▸ 查看"}命中的 ${fmtInt(r.matched_count)} 条搜索词</span>
            </td>
            <td class="num"><strong>${fmtInt(r.uv)}</strong></td>
            <td class="num"><strong>${fmtInt(r.pay_buyers)}</strong></td>
            <td class="num root-rate-cell" style="${rateHeatStyle(r.pay_rate, maxRate)}">${isNum(r.pay_rate) ? fmtPct(r.pay_rate, 2) : ""}</td>
            <td class="num">${fmtInt(r.collect_buyers)}</td>
            <td class="num">${fmtInt(r.cart_cnt)}</td>
            <td class="num" style="color:var(--muted);">${r.uv > 0 ? fmtRate(r.cart_cnt, r.uv) : "—"}</td>
          </tr>`;
          if (!expanded) return mainRow;
          const mlist = r.matched_keywords || [];
          const detailHtml = mlist.length
            ? `<div class="root-detail-tags">${mlist.map((mk) => `<span class="root-detail-tag"><strong>${esc(mk.keyword)}</strong><span>访客 ${fmtInt(mk.uv)}</span><span>成交 ${fmtInt(mk.pay_buyers)}</span><span>${fmtPct(mk.pay_rate, 1)}</span></span>`).join("")}</div>`
            : `<span class="card-sub">当前入店搜索词中暂无包含「${esc(r.root)}」的搜索词</span>`;
          return mainRow + `<tr class="root-detail-row"><td colspan="7">${detailHtml}</td></tr>`;
        }).join("");

        const totRow = rootTotals.search_term_count ? `
          <tr class="root-total-row">
            <td>总计 <span class="sub-code">生意参谋导出 ${fmtInt(rootTotals.search_term_count)} 条搜索词</span></td>
            <td class="num">${fmtInt(rootTotals.uv)}</td>
            <td class="num">${fmtInt(rootTotals.pay_buyers)}</td>
            <td class="num root-rate-cell" style="${rateHeatStyle(rootTotals.pay_rate, maxRate)}">${fmtPct(rootTotals.pay_rate, 2)}</td>
            <td class="num">${fmtInt(rootTotals.collect_buyers)}</td>
            <td class="num">${fmtInt(rootTotals.cart_cnt)}</td>
            <td class="num">${rootTotals.uv > 0 ? fmtRate(rootTotals.cart_cnt, rootTotals.uv) : "—"}</td>
          </tr>` : "";

        return `
          <div class="toolbar" style="margin-bottom:10px;">
            <label class="card-sub" for="analysisRootsInput"><strong>分析词根管理</strong></label>
            <input class="input" id="analysisRootsInput" placeholder="输入词根，用逗号或空格分隔" style="width:220px;" />
            <button type="button" class="btn" id="addAnalysisRootsBtn">添加词根</button>
            ${hasCustomRoots ? `<button type="button" class="btn btn-ghost" id="resetAnalysisRootsBtn">恢复默认分词</button>` : ""}
            ${analysisRoots.length ? `<button type="button" class="btn btn-ghost" id="clearAnalysisRootsBtn">清空词根</button>` : ""}
            <span class="card-sub">共 ${analysisRoots.length} 个词根 · 仅作用于当前商品</span>
          </div>
          <div class="title-chips root-manage-chips" role="group" aria-label="分析词根管理">
            ${analysisRoots.length ? analysisRoots.map((root) => {
              const isTitleWord = titleWordSet.has(String(root || "").toLowerCase());
              return `
                <span class="title-chip root-manage-chip ${isTitleWord ? "is-title" : "is-custom"}" title="${esc(isTitleWord ? "标题拆出词根（悬停可删除）" : "自定义添加词根（悬停可删除）")}">
                  ${esc(root)}
                  <button type="button" class="root-manage-remove" data-remove-root="${esc(root)}" aria-label="删除词根 ${esc(root)}">×</button>
                </span>`;
            }).join("") : `<span class="card-sub">暂无分析词根，可在上方输入添加，或点击「恢复默认分词」</span>`}
          </div>
          <div class="table-wrap title-table-wrap">
            <table>
              <thead><tr>
                <th>关键词（词根）</th>
                <th class="num sortable" data-title-sort="uv">求和项:访客${sortArrow("uv")}</th>
                <th class="num sortable" data-title-sort="pay_buyers">求和项:成交${sortArrow("pay_buyers")}</th>
                <th class="num sortable" data-title-sort="pay_rate">转化${sortArrow("pay_rate")}</th>
                <th class="num sortable" data-title-sort="collect_buyers">求和项:收藏${sortArrow("collect_buyers")}</th>
                <th class="num sortable" data-title-sort="cart_cnt">求和项:加购${sortArrow("cart_cnt")}</th>
                <th class="num">加购率</th>
              </tr></thead>
              <tbody>
                ${bodyRows || `<tr><td colspan="7" class="empty-state">${analysisRoots.length ? "暂无匹配的词根分析数据" : "暂无分析词根，请先添加词根或恢复默认分词"}</td></tr>`}
                ${totRow}
              </tbody>
            </table>
          </div>`;
      }
      if (activeTab === "se_keyword" || activeTab === "core_keyword" || activeTab === "prop_keyword") {
        const src = activeTab === "se_keyword" ? seList : activeTab === "core_keyword" ? coreList : propList;
        const filtered = q ? src.filter((r) => String(r.keyword || "").toLowerCase().includes(q)) : src;
        const sorted = sortList(filtered);
        return `
          <div class="table-wrap title-table-wrap">
            <table>
              <thead><tr>
                <th>关键词</th>
                <th class="num sortable" data-title-sort="uv">访客数${sortArrow("uv")}</th>
                <th class="num sortable" data-title-sort="pay_buyers">支付买家数${sortArrow("pay_buyers")}</th>
                <th class="num sortable" data-title-sort="pay_rate">支付转化率${sortArrow("pay_rate")}</th>
                <th class="num sortable" data-title-sort="collect_buyers">商品收藏人数${sortArrow("collect_buyers")}</th>
                <th class="num sortable" data-title-sort="cart_cnt">加购人数${sortArrow("cart_cnt")}</th>
              </tr></thead>
              <tbody>
                ${sorted.map((r) => `<tr>
                  <td><strong>${esc(r.keyword)}</strong>${r.is_title ? ` <span class="badge blue" style="margin-left:4px;">标题</span>` : ""}</td>
                  <td class="num"><strong>${fmtInt(r.uv)}</strong></td>
                  <td class="num"><strong>${fmtInt(r.pay_buyers)}</strong></td>
                  <td class="num">${fmtPct(r.pay_rate, 2)}</td>
                  <td class="num">${fmtInt(r.collect_buyers)}</td>
                  <td class="num">${fmtInt(r.cart_cnt)}</td>
                </tr>`).join("") || `<tr><td colspan="6" class="empty-state">暂无匹配的关键词数据</td></tr>`}
              </tbody>
            </table>
          </div>`;
      }
      if (activeTab === "words") {
        const filtered = q ? words.filter((w) => String(w.word || "").toLowerCase().includes(q)) : words;
        const sorted = sortList(filtered);
        return `
          <div class="table-wrap title-table-wrap">
            <table>
              <thead><tr>
                <th>标题分词</th>
                <th class="num sortable" data-title-sort="uv">搜索引导访客${sortArrow("uv")}</th>
                <th class="num sortable" data-title-sort="pay_rate">支付转化率${sortArrow("pay_rate")}</th>
                <th>诊断建议</th>
              </tr></thead>
              <tbody>
                ${sorted.map((w) => {
                  const dead = !isNum(w.uv) || Number(w.uv) === 0;
                  return `<tr>
                    <td><strong>${esc(w.word)}</strong></td>
                    <td class="num"><strong>${fmtInt(w.uv)}</strong></td>
                    <td class="num">${fmtPct(w.pay_rate, 2)}</td>
                    <td>${dead ? `<span class="badge amber">零引流 · 可考虑替换</span>` : `<span class="badge green">有效引流</span>`}</td>
                  </tr>`;
                }).join("") || `<tr><td colspan="4" class="empty-state">暂无分词数据</td></tr>`}
              </tbody>
            </table>
          </div>`;
      }
      const filtered = q ? recFlat.filter((r) => String(r.word || "").toLowerCase().includes(q) || String(r.group || "").includes(q)) : recFlat;
      return `
        <div class="table-wrap title-table-wrap">
          <table>
            <thead><tr>
              <th>分类</th>
              <th>推荐词</th>
              <th class="num">推荐分</th>
              <th class="num">热度排名 (越小越热)</th>
              <th class="num">竞争度排名</th>
              <th>关联原标题词</th>
            </tr></thead>
            <tbody>
              ${filtered.map((r) => {
                const rel = Array.isArray(r.reason) ? [r.reason[1], r.reason[4]].filter(Boolean).join(" / ") : "";
                return `<tr>
                  <td><span class="badge blue">${esc(r.group)}</span></td>
                  <td><strong>${esc(r.word)}</strong></td>
                  <td class="num">${isNum(r.score) && Number(r.score) > 0 ? fmtNum(r.score, 2) : "—"}</td>
                  <td class="num">Top ${fmtNum(Number(r.hot_pctile || 0) * 100, 2)}%</td>
                  <td class="num">Top ${fmtNum(Number(r.compete_pctile || 0) * 100, 2)}%</td>
                  <td style="color:var(--muted);">${esc(rel || "—")}</td>
                </tr>`;
              }).join("") || `<tr><td colspan="6" class="empty-state">暂无官方推荐词</td></tr>`}
            </tbody>
          </table>
        </div>`;
    };
    const tableHtml = buildTitleTableHtml();

    const titleSwitcherHtml = renderProductSwitcherCard({
      title: `选择关注商品（共 ${watchedList.length} 款）`,
      subtitle: "点击商品卡片切换下方「标题与选词优化」数据",
      items: watchedList,
      activeId: state.hourlyFocusItemId,
      dataAttr: "data-title-pick-item",
      actionsHtml: `<button class="btn" id="titleGotoWatchBtn">配置关注商品 (${watchedList.length})</button>`,
      contextHtml: shopSourceBannerHtml(watchData.shop || state.shop, { compact: true }),
      renderSub: (w) => ({ left: `ID ${esc(w.item_id)}`, right: w.item_id === state.hourlyFocusItemId ? "<strong>当前查看</strong>" : "" }),
    });

    $("viewRoot").innerHTML = `
      ${titleSwitcherHtml}
      <div class="card">
        <div class="card-header">
          <div class="item-head">
            ${activeItem?.pict_url ? `<img class="item-thumb item-thumb-lg" src="${esc(activeItem.pict_url)}" referrerpolicy="no-referrer" alt="" />` : ""}
            <div>
              <div class="card-title">关注商品 · 标题与选词优化 <span class="badge blue">${esc(win.label)}</span></div>
              <div class="card-sub">${activeItem ? `${activeItem.alias ? `[${esc(activeItem.alias)}] ` : ""}${esc(activeItem.title)}（${esc(activeItem.item_id)}）` : "请先添加关注商品"}${data.observed_at ? ` · 最近拉取 ${esc(shortTs(data.observed_at))}` : ""}</div>
            </div>
          </div>
          <div class="toolbar">
            <div class="preset-group" id="titlePresetToggle">
              <button class="pill ${state.titlePreset === "1" ? "active" : ""}" data-preset="1">昨日</button>
              <button class="pill ${state.titlePreset === "7" ? "active" : ""}" data-preset="7">近 7 天</button>
              <button class="pill ${state.titlePreset === "30" ? "active" : ""}" data-preset="30">近 30 天</button>
              <button class="pill ${state.titlePreset === "custom_day" ? "active" : ""}" data-preset="custom_day">指定单日</button>
            </div>
            ${state.titlePreset === "custom_day" ? renderCalendarTrigger("titleDayCal", win.start) : ""}
            <button type="button" class="btn ${state.titleShowHistory ? "btn-primary" : ""}" id="titleHistoryToggleBtn" ${!activeItem ? "disabled" : ""}>历史分析 (${historyRecords.length})</button>
            <button type="button" class="btn ${aiReport ? "btn-ai-ready" : "btn-ai"}" id="runTitleAiBtn" ${!activeItem || !data.has_data || state.titleAiLoading ? "disabled" : ""}>${state.titleAiLoading ? "AI 诊断中..." : (aiReport ? "AI 重新诊断" : "AI 优化诊断")}</button>
            <button class="btn btn-primary" id="fetchTitleBtn" ${!activeItem ? "disabled" : ""}>${data.has_data ? "重新拉取标题数据" : "拉取标题数据"}</button>
          </div>
        </div>

        ${state.titleShowHistory ? `
          <div class="title-history-panel">
            <div class="title-history-head">
              <div>
                <strong>历史分析记录</strong>
                <span class="card-sub" style="margin-left:8px;">共 ${historyRecords.length} 条本地缓存 · 点击「进入查看」即可载入该历史区间并自动沿用当前商品的分析词根</span>
              </div>
              <button type="button" class="btn btn-ghost" id="titleHistoryCloseBtn">收起</button>
            </div>
            ${historyRecords.length ? `
              <div class="table-wrap" style="max-height:280px;">
                <table>
                  <thead><tr>
                    <th>分析区间</th>
                    <th>拉取时间</th>
                    <th class="num">标题分词</th>
                    <th class="num">搜索词条数</th>
                    <th>数据来源</th>
                    <th class="num">操作</th>
                  </tr></thead>
                  <tbody>
                    ${historyRecords.map((rec) => {
                      const isCurrent = rec.start_date === win.start && rec.end_date === win.end;
                      const rangeText = rec.start_date === rec.end_date ? rec.start_date : `${rec.start_date} ~ ${rec.end_date}`;
                      const dayBadge = rec.days === 1 ? "单日" : `${rec.days} 天`;
                      return `<tr style="${isCurrent ? "background:var(--accent-soft);" : ""}">
                        <td>
                          <strong>${esc(rangeText)}</strong>
                          <span class="badge blue" style="margin-left:6px;">${esc(dayBadge)}</span>
                          ${isCurrent ? `<span class="badge green" style="margin-left:4px;">当前查看</span>` : ""}
                        </td>
                        <td style="color:var(--muted);">${esc(shortTs(rec.observed_at))}</td>
                        <td class="num">${fmtInt(rec.word_count)}</td>
                        <td class="num">${fmtInt(rec.search_term_count)}</td>
                        <td>${rec.has_search_export ? `<span class="badge green">官方导出</span>` : `<span class="badge amber">旧版接口</span>`}</td>
                        <td class="num">
                          <button type="button" class="btn ${isCurrent ? "btn-ghost" : "btn-primary"}" data-open-history-start="${esc(rec.start_date)}" data-open-history-end="${esc(rec.end_date)}">${isCurrent ? "当前已打开" : "进入查看"}</button>
                        </td>
                      </tr>`;
                    }).join("")}
                  </tbody>
                </table>
              </div>` : `<div class="card-sub">该商品暂无历史分析缓存，请先点击「拉取标题数据」。</div>`}
          </div>` : ""}

        ${data.has_data ? `
          <div style="margin-bottom:6px;display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;">
            <span class="card-sub"><strong>当前标题分词热力图</strong>（红色=高引流核心词，绿色虚线=零引流待优化词，悬停看明细）</span>
          </div>
          <div class="title-chips">${chipsHtml || `<span class="card-sub">暂无分词</span>`}</div>

          <div class="card-header" style="margin-top:8px;">
            <div class="preset-group" id="titleTabToggle">
              <button class="pill ${activeTab === "root_analysis" ? "active" : ""}" data-tab="root_analysis">词根分析 (${rootRows.length})</button>
              <button class="pill ${activeTab === "se_keyword" ? "active" : ""}" data-tab="se_keyword">搜索词 (${seList.length})</button>
              <button class="pill ${activeTab === "core_keyword" ? "active" : ""}" data-tab="core_keyword">品类词 (${coreList.length})</button>
              <button class="pill ${activeTab === "prop_keyword" ? "active" : ""}" data-tab="prop_keyword">修饰词 (${propList.length})</button>
              <button class="pill ${activeTab === "words" ? "active" : ""}" data-tab="words">标题分词 (${words.length})</button>
              <button class="pill ${activeTab === "recommend" ? "active" : ""}" data-tab="recommend">官方推荐词 (${recFlat.length})</button>
            </div>
            <div class="toolbar">
              <input class="input" id="titleSearchInput" placeholder="搜索关键词..." value="${esc(state.titleSearch || "")}" style="width:180px;" />
              ${!needsSearchExport && activeTab === "root_analysis" ? `<button type="button" class="btn" id="exportRootTableBtn">导出当前表格</button>` : ""}
              ${!needsSearchExport && activeTab !== "root_analysis" ? `<a class="btn" href="${csvUrl}" download>下载 CSV ↓</a>` : ""}
            </div>
          </div>

          <div id="titleTableContainer">${tableHtml}</div>
        ` : `
          <div class="empty-state">
            <div style="margin-bottom:10px;">本地尚未缓存「${esc(win.label)}」的标题与搜索词数据</div>
            <div class="toolbar" style="justify-content:center;">
              <button class="btn btn-primary" id="emptyFetchTitleBtn" ${!activeItem ? "disabled" : ""}>立即从商品 360 拉取标题与搜索词</button>
              ${latestHistory ? `<button type="button" class="btn" id="emptyOpenLatestHistoryBtn">查看最近历史分析 (${esc(latestHistory.start_date === latestHistory.end_date ? latestHistory.start_date : `${latestHistory.start_date} ~ ${latestHistory.end_date}`)})</button>` : ""}
              ${historyRecords.length > 1 ? `<button type="button" class="btn btn-ghost" id="emptyShowHistoryBtn">全部历史分析 (${historyRecords.length})</button>` : ""}
            </div>
          </div>
        `}
      </div>

      ${(state.titleAiLoading || state.titleAiError || aiReport) ? `
      <div class="card ai-report-card" style="margin-top:16px;" id="titleAiReportCard">
        <div class="card-header">
          <div>
            <div class="card-title">
              AI 搜索词与标题优化诊断
              ${state.titleAiLoading ? `<span class="badge amber">AI 分析中...</span>` : ""}
              ${!state.titleAiLoading && aiReport ? `<span class="badge green">${esc(aiReport.model || aiReport.provider || "AI")}</span>` : ""}
              ${!state.titleAiLoading && aiReport?.latency_ms ? `<span class="badge">${(aiReport.latency_ms / 1000).toFixed(1)}s</span>` : ""}
              ${!state.titleAiLoading && aiReport?.market_has_data ? `<span class="badge blue">含市场排行 ${esc(aiReport.market_rank_date || "")}</span>` : ""}
            </div>
            <div class="card-sub">
              ${state.titleAiLoading
                ? `正在聚合近 7 天 / 30 天搜索词与市场排行（日 / 7 天 / 30 天）并调用 ${esc(state.titleAiModelHint || "AI 模型")} 生成优化报告，约需 5~25 秒...`
                : (aiReport
                    ? `生成于 ${esc(shortTs(aiReport.generated_at))} · 区间 ${esc(aiReport.start_date)} ~ ${esc(aiReport.end_date)}${aiReport.usage?.total_tokens ? ` · Tokens ${fmtInt(aiReport.usage.total_tokens)}` : ""}${aiReport.payload_chars ? ` · 喂入简报 ${fmtInt(aiReport.payload_chars)} 字符` : ""}`
                    : "可在 AI 配置页面随时自定义系统提示词与生成参数")}
            </div>
          </div>
          <div class="toolbar">
            ${aiReport ? `<button type="button" class="btn btn-ghost" id="toggleAiPayloadBtn">${state.titleAiShowPayload ? "隐藏喂入数据" : "查看喂入数据"}</button>` : ""}
            <button type="button" class="btn btn-ghost" id="goAiPromptConfigBtn">配置提示词</button>
            ${aiReport ? `<button type="button" class="btn" id="copyTitleAiReportBtn">复制报告</button>` : ""}
            ${aiReport ? `<button type="button" class="btn btn-ghost" id="toggleTitleAiCollapseBtn">${state.titleAiCollapsed ? "展开报告" : "收起"}</button>` : ""}
            <button type="button" class="btn btn-primary" id="rerunTitleAiBtn" ${!activeItem || !data.has_data || state.titleAiLoading ? "disabled" : ""}>${state.titleAiLoading ? "分析中..." : "重新生成"}</button>
          </div>
        </div>
        ${state.titleAiError ? `
          <div class="ai-error-box">
            <strong>AI 分析失败：</strong>${esc(state.titleAiError)}
            <button type="button" class="btn btn-ghost" style="margin-left:10px;" id="aiErrorGoCfgBtn">去检查 AI 配置</button>
          </div>` : ""}
        ${state.titleAiShowPayload && state.titleAiPayloadPreview ? `
          <div class="ai-payload-box">
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
              <span class="card-sub"><strong>实际喂给 AI 的精简结构化数据（JSON）</strong> — 调试提示词时可直接复制参考</span>
              <button type="button" class="btn btn-ghost" id="copyAiPayloadBtn">复制 JSON</button>
            </div>
            <pre class="ai-payload-pre">${esc(JSON.stringify(state.titleAiPayloadPreview, null, 2))}</pre>
          </div>` : ""}
        ${!state.titleAiCollapsed && aiReport ? `
          ${(() => {
            const ra = aiReport.root_actions || {};
            const addList = ra.add || [];
            const remList = ra.remove || [];
            const tryList = ra.try || [];
            if (!addList.length && !remList.length && !tryList.length) return "";
            const renderChips = (list, cls) => list.map((item) => {
              const tip = [item.reason, item.source].filter(Boolean).join("｜");
              return `<span class="ai-root-pill ${cls}" title="${esc(tip || item.root)}">${esc(item.root)}</span>`;
            }).join("");
            return `
              <div class="ai-root-summary">
                <div class="card-sub" style="margin-bottom:8px;"><strong>词根优化结论速览</strong>（悬停标签查看数据依据，下方完整报告含详细来源表）</div>
                ${addList.length ? `<div class="ai-root-row"><span class="ai-root-label is-add">建议添加</span><div class="ai-root-pills">${renderChips(addList, "is-add")}</div></div>` : ""}
                ${remList.length ? `<div class="ai-root-row"><span class="ai-root-label is-del">建议删除</span><div class="ai-root-pills">${renderChips(remList, "is-del")}</div></div>` : ""}
                ${tryList.length ? `<div class="ai-root-row"><span class="ai-root-label is-try">建议尝试</span><div class="ai-root-pills">${renderChips(tryList, "is-try")}</div></div>` : ""}
              </div>`;
          })()}
          ${(aiReport.validated_titles && aiReport.validated_titles.length) ? `
            <div style="margin-bottom:14px;">
              <div class="card-sub" style="margin-bottom:8px;"><strong>候选标题自动校验（淘宝 60 字节上限 · 合规词 · 词根变动与覆盖来源）</strong></div>
              <div class="ai-cand-grid">
                ${aiReport.validated_titles.map((c) => {
                  const issues = [];
                  if (!c.ok_length) issues.push(`超长 ${c.tb_bytes - 60} 字节`);
                  if (c.has_orphan_bracket) issues.push("未闭合【");
                  if (c.forbidden_hits?.length) issues.push("违禁词:" + c.forbidden_hits.join("/"));
                  if (c.brand_hits?.length) issues.push("竞品词:" + c.brand_hits.join("/"));
                  const deltaPop = Number(c.pop7_delta || 0);
                  const deltaBadge = deltaPop > 0
                    ? `<span class="badge green">7d覆盖人气 +${fmtInt(deltaPop)}</span>`
                    : (deltaPop < 0 ? `<span class="badge amber">7d覆盖人气 ${fmtInt(deltaPop)}</span>` : "");
                  const redundantBadge = c.redundant_hints?.length
                    ? `<span class="badge amber" title="仅作提醒供运营权衡：前后共用可自然省字；词中重复（如吹风机+大风力）建议兼顾中文可读性与字序，自行决定是否压缩">重复字提示：${esc(c.redundant_hints.join("、"))}</span>`
                    : "";
                  const addRoots = c.added_roots || [];
                  const delRoots = c.deleted_roots || [];
                  const tryRoots = c.tried_roots || [];
                  return `
                    <div class="ai-cand-card ${issues.length ? "has-issue" : ""}">
                      <div class="ai-cand-head">
                        <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
                          <span class="badge blue">方案 ${c.index}</span>
                          <span class="badge ${c.ok_length ? "green" : "red"}">${c.tb_bytes}/60 字节 ${c.ok_length ? "✓" : "超限"}</span>
                          ${issues.length ? `<span class="badge red">${esc(issues.join(" · "))}</span>` : `<span class="badge green">合规通过</span>`}
                          ${redundantBadge}
                          ${deltaBadge}
                        </div>
                        <button type="button" class="btn btn-ghost" data-copy-title="${esc(c.title)}">复制标题</button>
                      </div>
                      <div class="ai-cand-title">${esc(c.title)}</div>
                      ${(addRoots.length || delRoots.length || tryRoots.length) ? `
                        <div class="ai-cand-roots">
                          ${addRoots.length ? `<div class="ai-cand-root-line"><span class="ai-root-label is-add">添加</span><div class="ai-root-pills">${addRoots.map((r) => `<span class="ai-root-pill is-add">${esc(r)}</span>`).join("")}</div></div>` : ""}
                          ${tryRoots.length ? `<div class="ai-cand-root-line"><span class="ai-root-label is-try">尝试</span><div class="ai-root-pills">${tryRoots.map((r) => `<span class="ai-root-pill is-try">${esc(r)}</span>`).join("")}</div></div>` : ""}
                          ${delRoots.length ? `<div class="ai-cand-root-line"><span class="ai-root-label is-del">删除</span><div class="ai-root-pills">${delRoots.map((r) => `<span class="ai-root-pill is-del">${esc(r)}</span>`).join("")}</div></div>` : ""}
                        </div>` : ""}
                      ${(c.gained_keywords?.length || c.lost_keywords?.length) ? `
                        <div class="ai-cand-sources">
                          ${c.gained_keywords?.length ? `<div class="ai-cand-src-line"><span class="ai-src-tag is-add">新增来源</span><span>${esc(c.gained_keywords.join(" · "))}</span></div>` : ""}
                          ${c.lost_keywords?.length ? `<div class="ai-cand-src-line"><span class="ai-src-tag is-del">舍弃来源</span><span>${esc(c.lost_keywords.join(" · "))}</span></div>` : ""}
                        </div>` : ""}
                    </div>`;
                }).join("")}
              </div>
            </div>` : ""}
          <div class="ai-md">${renderSafeMarkdown(aiReport.content)}</div>
        ` : ""}
      </div>` : ""}

      <div class="card" style="margin-top:16px;" id="marketSearchRankCard">
        <div class="card-header">
          <div>
            <div class="card-title">
              搜索排行
              ${rankCateLabel ? `<span class="badge blue">${esc(rankCateLabel)}</span>` : ""}
              ${rankDateLabel ? `<span class="badge">${esc(rankDateLabel)}</span>` : ""}
              ${state.marketRankSyncing
                ? `<span class="badge amber">正在同步今日排行...</span>`
                : (marketRank.has_today_data ? `<span class="badge green">今日已同步</span>` : "")}
            </div>
            <div class="card-sub">
              市场（普惠版）搜索人气榜 · 日 / 近 7 天 / 近 30 天各最多 300 条（拉取标题数据时顺便同步当日榜单，已有缓存自动跳过；平时查看不自动拉取）
              ${marketRank.observed_at ? ` · 最近拉取 ${esc(shortTs(marketRank.observed_at))}` : ""}
              ${state.marketRankError ? ` · <span style="color:var(--red);">同步失败：${esc(state.marketRankError)}</span>` : ""}
            </div>
          </div>
          <div class="toolbar">
            <div class="preset-group" id="marketRankPeriodToggle">
              <button class="pill ${rankPeriod === "day" ? "active" : ""}" data-rank-period="day">日 (${rankDayCount})</button>
              <button class="pill ${rankPeriod === "recent7" ? "active" : ""}" data-rank-period="recent7">近 7 天 (${rank7Count})</button>
              <button class="pill ${rankPeriod === "recent30" ? "active" : ""}" data-rank-period="recent30">近 30 天 (${rank30Count})</button>
            </div>
            <input class="input" id="marketRankSearchInput" placeholder="搜索排行词..." value="${esc(state.marketRankSearch || "")}" style="width:170px;" />
            <button type="button" class="btn${filteredRankRows.length ? "" : " hidden"}" id="exportMarketRankBtn">导出当前表格</button>
            <button type="button" class="btn" id="fetchMarketRankBtn" ${!activeItem || state.marketRankSyncing ? "disabled" : ""}>${state.marketRankSyncing ? "同步中..." : (marketRank.has_data ? "重新拉取排行" : "立即拉取排行")}</button>
          </div>
        </div>
        ${marketRank.has_data ? `
          <div id="marketRankTableContainer">${buildMarketRankTableHtml()}</div>
        ` : `
          <div class="empty-state">
            ${state.marketRankSyncing
              ? `<div>正在同步今日市场搜索排行（日 / 近 7 天 / 近 30 天，各 6 页 × 50 条），请稍候...</div>`
              : `<div style="margin-bottom:10px;">本地尚未缓存该类目的市场搜索排行数据</div>
                 <button type="button" class="btn btn-primary" id="emptyFetchMarketRankBtn" ${!activeItem ? "disabled" : ""}>立即拉取搜索排行（日 / 7天 / 30天）</button>`}
          </div>
        `}
      </div>`;

    document.querySelectorAll("[data-title-pick-item]").forEach((btn) => btn.addEventListener("click", () => {
      const iid = btn.dataset.titlePickItem;
      if (!iid || iid === state.hourlyFocusItemId) return;
      state.hourlyFocusItemId = iid;
      state.watchedAdsItemId = iid;
      state.titleExpandedRoot = "";
      if (state.titlePreset === "history") state.titlePreset = "7";
      renderWatchedTitle();
    }));
    $("titleGotoWatchBtn")?.addEventListener("click", gotoWatchedCards);
    $("titlePresetToggle")?.querySelectorAll(".pill").forEach((btn) => btn.addEventListener("click", () => {
      state.titlePreset = btn.dataset.preset;
      renderWatchedTitle();
    }));
    const openHistoryRange = (start, end) => {
      if (!start || !end) return;
      state.titlePreset = "history";
      state.titleHistoryStart = start;
      state.titleHistoryEnd = end;
      state.titleShowHistory = false;
      state.titleExpandedRoot = "";
      renderWatchedTitle();
    };
    $("titleHistoryToggleBtn")?.addEventListener("click", () => {
      state.titleShowHistory = !state.titleShowHistory;
      renderWatchedTitle();
    });
    $("titleHistoryCloseBtn")?.addEventListener("click", () => {
      state.titleShowHistory = false;
      renderWatchedTitle();
    });
    document.querySelectorAll("[data-open-history-start]").forEach((btn) => btn.addEventListener("click", () => {
      openHistoryRange(btn.dataset.openHistoryStart, btn.dataset.openHistoryEnd);
    }));
    $("emptyOpenLatestHistoryBtn")?.addEventListener("click", () => {
      if (latestHistory) openHistoryRange(latestHistory.start_date, latestHistory.end_date);
    });
    $("emptyShowHistoryBtn")?.addEventListener("click", () => {
      state.titleShowHistory = true;
      renderWatchedTitle();
    });
    if (state.titlePreset === "custom_day") {
      mountCalendarPicker("titleDayCal", {
        value: win.start,
        availableDates: data.available_single_dates || [],
        allowToday: false,
        onSelect: (iso) => {
          state.titleDay = iso;
          renderWatchedTitle();
        },
        onMissing: async (iso) => {
          if (!activeItem) return;
          if (!confirm(`日期 ${iso} 暂无本地标题数据，是否立即从商品 360 尝试拉取补全？`)) return;
          const btn = $("fetchTitleBtn");
          const label = btn?.textContent;
          if (btn) { btn.disabled = true; btn.textContent = `补全 ${iso} 中...`; }
          try {
            await postObservedTask("/api/title/fetch", {
              shop: state.shop,
              item_id: activeItem.item_id,
              start: iso,
              end: iso,
            });
            state.titleDay = iso;
            await renderWatchedTitle();
          } catch (err) {
            reportTaskError("补全标题失败", err);
          } finally {
            if (btn) { btn.disabled = false; btn.textContent = label; }
          }
        },
      });
    }
    $("titleTabToggle")?.querySelectorAll(".pill").forEach((btn) => btn.addEventListener("click", () => {
      state.titleTab = btn.dataset.tab;
      state.titleSortKey = "uv";
      state.titleSortDir = "desc";
      renderWatchedTitle();
    }));
    $("exportRootTableBtn")?.addEventListener("click", () => {
      downloadRootTable(sortedRootRows, rootTotals, `词根分析_${data.item_id}_${win.start}_${win.end}.csv`);
    });
    const saveAnalysisRoots = async (nextRoots, { reset = false, keepDraft = null, focusInput = false } = {}) => {
      if (!activeItem) return;
      try {
        await postJson("/api/title/roots", {
          shop: data.shop || state.shop,
          item_id: activeItem.item_id,
          reset,
          roots: reset ? undefined : nextRoots,
        });
        if (state.titleExpandedRoot && !reset && !nextRoots.includes(state.titleExpandedRoot)) {
          state.titleExpandedRoot = "";
        }
        await renderWatchedTitle();
        const input = $("analysisRootsInput");
        if (input) {
          if (keepDraft !== null) input.value = keepDraft;
          if (focusInput) input.focus({ preventScroll: true });
        }
      } catch (err) {
        alert("保存分析词根失败：" + err.message);
      }
    };
    const addAnalysisRoots = async () => {
      const input = $("analysisRootsInput");
      if (!input) return;
      const incoming = input.value.split(/[\s,，、]+/).filter(Boolean);
      if (!incoming.length) return;
      const nextRoots = [...analysisRoots];
      const seen = new Set(nextRoots.map((root) => root.toLowerCase()));
      let added = 0;
      for (const root of incoming) {
        const key = root.toLowerCase();
        if (seen.has(key)) continue;
        seen.add(key);
        nextRoots.push(root);
        added += 1;
      }
      if (!added) {
        input.value = "";
        input.focus({ preventScroll: true });
        return;
      }
      await saveAnalysisRoots(nextRoots, { keepDraft: "", focusInput: true });
    };
    const updateTitleTableLocal = () => {
      const box = $("titleTableContainer");
      if (!box) return;
      const draft = $("analysisRootsInput")?.value || "";
      box.innerHTML = buildTitleTableHtml();
      const restored = $("analysisRootsInput");
      if (restored && draft) restored.value = draft;
      bindTitleTableEvents();
    };
    const bindTitleTableEvents = () => {
      const box = $("titleTableContainer");
      if (!box) return;
      box.querySelectorAll("th[data-title-sort]").forEach((th) => th.addEventListener("click", () => {
        const k = th.dataset.titleSort;
        if (state.titleSortKey === k) state.titleSortDir = state.titleSortDir === "desc" ? "asc" : "desc";
        else { state.titleSortKey = k; state.titleSortDir = "desc"; }
        updateTitleTableLocal();
      }));
      box.querySelectorAll("tr[data-root-expand]").forEach((tr) => tr.addEventListener("click", () => {
        const rw = tr.dataset.rootExpand;
        state.titleExpandedRoot = state.titleExpandedRoot === rw ? "" : rw;
        updateTitleTableLocal();
      }));
      $("addAnalysisRootsBtn")?.addEventListener("click", addAnalysisRoots);
      $("analysisRootsInput")?.addEventListener("keydown", (e) => {
        if (e.key === "Enter" && !e.isComposing) addAnalysisRoots();
      });
      box.querySelectorAll(".root-manage-remove").forEach((btn) => btn.addEventListener("click", async () => {
        const draft = $("analysisRootsInput")?.value || "";
        const nextRoots = analysisRoots.filter((root) => root !== btn.dataset.removeRoot);
        await saveAnalysisRoots(nextRoots, { keepDraft: draft });
      }));
      $("clearAnalysisRootsBtn")?.addEventListener("click", () => {
        saveAnalysisRoots([], { keepDraft: "", focusInput: true });
      });
      $("resetAnalysisRootsBtn")?.addEventListener("click", () => {
        saveAnalysisRoots(null, { reset: true });
      });
    };
    bindTitleTableEvents();
    bindImeSearchInput($("titleSearchInput"), {
      onSearch: (val) => {
        state.titleSearch = val;
        updateTitleTableLocal();
      },
    });

    const doFetch = async (btnEl) => {
      if (!activeItem) return;
      const label = btnEl?.textContent;
      if (btnEl) { btnEl.disabled = true; btnEl.textContent = "下载搜索词并拉取标题中..."; }
      try {
        const fetched = await postObservedTask("/api/title/fetch", {
          shop: state.shop,
          item_id: activeItem.item_id,
          start: win.start,
          end: win.end,
        });
        await renderWatchedTitle();
        const latestRank = fetched?.market_search_rank || marketRank;
        if (!latestRank?.has_today_data && !state.marketRankSyncing) {
          void triggerMarketRankFetch(false, latestRank?.cate_id);
        }
      } catch (err) {
        reportTaskError("标题数据拉取失败", err);
      } finally {
        if (btnEl) { btnEl.disabled = false; btnEl.textContent = label; }
      }
    };
    $("fetchTitleBtn")?.addEventListener("click", (e) => doFetch(e.currentTarget));
    $("emptyFetchTitleBtn")?.addEventListener("click", (e) => doFetch(e.currentTarget));

    const runTitleAiAnalyze = async () => {
      if (!activeItem || !data.has_data || state.titleAiLoading) return;
      state.titleAiLoading = true;
      state.titleAiError = "";
      state.titleAiCollapsed = false;
      renderWatchedTitle();
      try {
        const report = await postObservedTask("/api/title/ai_analyze", {
          shop: data.shop || state.shop,
          item_id: activeItem.item_id,
          start_date: win.start,
          end_date: win.end,
          force: true,
        });
        state.titleAiLoading = false;
        state.titleAiReport = report;
        state.titleAiError = "";
        if (state.tab === "watched_title") await renderWatchedTitle();
      } catch (err) {
        reportTaskError("标题 AI 分析失败", err);
        state.titleAiLoading = false;
        state.titleAiError = err.message || String(err);
        if (state.tab === "watched_title") await renderWatchedTitle();
      }
    };
    $("runTitleAiBtn")?.addEventListener("click", runTitleAiAnalyze);
    $("rerunTitleAiBtn")?.addEventListener("click", runTitleAiAnalyze);
    $("goAiPromptConfigBtn")?.addEventListener("click", () => switchToTab("ai", "aiPromptConfigCard"));
    $("aiErrorGoCfgBtn")?.addEventListener("click", () => switchToTab("ai"));
    $("toggleTitleAiCollapseBtn")?.addEventListener("click", () => {
      state.titleAiCollapsed = !state.titleAiCollapsed;
      renderWatchedTitle();
    });
    $("toggleAiPayloadBtn")?.addEventListener("click", async () => {
      if (state.titleAiShowPayload) {
        state.titleAiShowPayload = false;
        renderWatchedTitle();
        return;
      }
      try {
        const res = await api("/api/title/ai_payload", {
          shop: data.shop || state.shop,
          item_id: activeItem.item_id,
          start: win.start,
          end: win.end,
        });
        state.titleAiPayloadPreview = res.payload || null;
        state.titleAiShowPayload = true;
        renderWatchedTitle();
      } catch (err) {
        reportTaskError("获取喂入数据失败", err);
      }
    });
    $("copyAiPayloadBtn")?.addEventListener("click", async (e) => {
      if (!state.titleAiPayloadPreview) return;
      try {
        await navigator.clipboard.writeText(JSON.stringify(state.titleAiPayloadPreview, null, 2));
        e.target.textContent = "已复制 ✓";
        setTimeout(() => { e.target.textContent = "复制 JSON"; }, 1600);
      } catch {
        alert("复制失败，请手动选中复制");
      }
    });
    $("copyTitleAiReportBtn")?.addEventListener("click", async (e) => {
      if (!aiReport?.content) return;
      try {
        await navigator.clipboard.writeText(aiReport.content);
        e.target.textContent = "已复制 ✓";
        setTimeout(() => { e.target.textContent = "复制报告"; }, 1600);
      } catch {
        alert("复制失败，请手动选中复制");
      }
    });
    document.querySelectorAll("[data-copy-title]").forEach((btn) => btn.addEventListener("click", async () => {
      const txt = btn.dataset.copyTitle || "";
      if (!txt) return;
      try {
        await navigator.clipboard.writeText(txt);
        const prev = btn.textContent;
        btn.textContent = "已复制 ✓";
        setTimeout(() => { btn.textContent = prev; }, 1600);
      } catch {
        prompt("请手动复制标题：", txt);
      }
    }));

    const triggerMarketRankFetch = async (forceFetch = false, cateIdOverride = undefined) => {
      if (!activeItem || state.marketRankSyncing) return;
      state.marketRankSyncing = true;
      state.marketRankError = "";
      renderWatchedTitle();
      try {
        await postObservedTask("/api/title/search_rank/fetch", {
          shop: data.shop || state.shop,
          item_id: activeItem.item_id,
          cate_id: cateIdOverride || marketRank.cate_id || undefined,
          force: forceFetch,
        });
        state.marketRankSyncing = false;
        if (state.tab === "watched_title") await renderWatchedTitle();
      } catch (err) {
        reportTaskError("搜索排行拉取失败", err);
        state.marketRankSyncing = false;
        state.marketRankError = err.message || String(err);
        if (state.tab === "watched_title") await renderWatchedTitle();
      }
    };

    $("marketRankPeriodToggle")?.querySelectorAll(".pill").forEach((btn) => btn.addEventListener("click", () => {
      state.marketRankPeriod = btn.dataset.rankPeriod;
      renderWatchedTitle();
    }));
    bindImeSearchInput($("marketRankSearchInput"), {
      onSearch: (val) => {
        state.marketRankSearch = val;
        const box = $("marketRankTableContainer");
        if (box) box.innerHTML = buildMarketRankTableHtml();
        const exportBtn = $("exportMarketRankBtn");
        if (exportBtn) exportBtn.classList.toggle("hidden", getFilteredRankRows().length === 0);
      },
    });
    $("exportMarketRankBtn")?.addEventListener("click", () => {
      const rows = getFilteredRankRows();
      if (!rows.length) return;
      const pName = rankPeriod === "day" ? "日" : rankPeriod === "recent7" ? "近7天" : "近30天";
      const safeCate = String(rankCateLabel || marketRank.cate_id || "类目").replace(/[\\/:*?"<>|\s>]+/g, "_");
      const safeDate = String(rankDateLabel || "").replace(/\s*~\s*/g, "_");
      downloadMarketRankTable(rows, rankDateLabel, `搜索排行_${safeCate}_${pName}_${safeDate}.csv`);
    });
    $("fetchMarketRankBtn")?.addEventListener("click", () => triggerMarketRankFetch(true));
    $("emptyFetchMarketRankBtn")?.addEventListener("click", () => triggerMarketRankFetch(true));
    bindShopSourceLinks($("viewRoot"));
  }

  function _isoDaysAgo(daysAgo) {
    const d = new Date();
    d.setDate(d.getDate() - daysAgo);
    const y = d.getFullYear();
    const m = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${y}-${m}-${day}`;
  }

  function _resolveSkuWindow() {
    const p = state.skuPreset || "live";
    if (p === "live") {
      return { mode: "live", start: "", end: "", label: "今日实时（含库存 & 近7天销量）" };
    }
    if (p === "1" || p === "7" || p === "15" || p === "30") {
      const n = Number(p);
      const end = _isoDaysAgo(1);
      const start = _isoDaysAgo(n);
      const label = n === 1 ? `昨日 (${end})` : `近 ${n} 天 (${start} ~ ${end})`;
      return { mode: "range", start, end, label };
    }
    const end = state.skuEnd || _isoDaysAgo(1);
    const start = state.skuStart || _isoDaysAgo(3);
    state.skuStart = start;
    state.skuEnd = end;
    return { mode: "range", start, end, label: start === end ? `单日 (${start})` : `自定义 (${start} ~ ${end})` };
  }

  function _cleanSkuName(name) {
    return String(name || "").replace(/^颜色分类:/, "").trim();
  }

  async function renderWatchedSku() {
    const [watchData] = await Promise.all([
      api("/api/watched", { shop: state.shop }),
      fetchShopSources(),
    ]);
    const watchedList = watchData.items || [];
    if (!state.hourlyFocusItemId || !watchedList.some((w) => w.item_id === state.hourlyFocusItemId)) {
      state.hourlyFocusItemId = watchedList.length ? watchedList[0].item_id : "";
    }
    const activeItem = watchedList.find((w) => w.item_id === state.hourlyFocusItemId) || null;
    const win = _resolveSkuWindow();
    const data = await api("/api/sku", {
      shop: state.shop,
      item_id: state.hourlyFocusItemId,
      mode: win.mode,
      start: win.start,
      end: win.end,
    });

    const isLive = win.mode === "live";
    const totals = data.totals || {};
    const rawRows = data.rows || [];
    const sk = state.skuSortKey || "pay_amt";
    const sd = state.skuSortDir || "desc";
    const rows = [...rawRows].sort((a, b) => {
      const av = a[sk], bv = b[sk];
      if (av === null || av === undefined) return 1;
      if (bv === null || bv === undefined) return -1;
      const cmp = isNum(av) && isNum(bv) ? Number(av) - Number(bv) : String(av).localeCompare(String(bv), "zh-CN");
      return sd === "asc" ? cmp : -cmp;
    });
    const sortArrow = (k) => (sk === k ? (sd === "asc" ? " ↑" : " ↓") : "");

    const topBars = rows.slice(0, 10);
    const maxAmt = Math.max(...topBars.map((r) => Number(r.pay_amt) || 0), 1);

    const skuSwitcherHtml = renderProductSwitcherCard({
      title: `选择关注商品（共 ${watchedList.length} 款）`,
      subtitle: "点击商品卡片切换下方「SKU 销量与库存」分析",
      items: watchedList,
      activeId: state.hourlyFocusItemId,
      dataAttr: "data-sku-pick-item",
      actionsHtml: `<button class="btn" id="skuGotoWatchBtn">配置关注商品 (${watchedList.length})</button>`,
      contextHtml: shopSourceBannerHtml(watchData.shop || state.shop, { compact: true }),
      renderSub: (w) => ({ left: `ID ${esc(w.item_id)}`, right: w.item_id === state.hourlyFocusItemId ? "<strong>当前查看</strong>" : "" }),
    });

    $("viewRoot").innerHTML = `
      ${skuSwitcherHtml}
      <div class="card">
        <div class="card-header">
          <div class="item-head">
            ${activeItem?.pict_url ? `<img class="item-thumb item-thumb-lg" src="${esc(activeItem.pict_url)}" referrerpolicy="no-referrer" alt="" />` : ""}
            <div>
              <div class="card-title">关注商品 · SKU 销量分析 <span class="badge blue">${esc(win.label)}</span></div>
              <div class="card-sub">${activeItem ? `${activeItem.alias ? `[${esc(activeItem.alias)}] ` : ""}${esc(activeItem.title)}（${esc(activeItem.item_id)}）` : "请先添加关注商品"}${data.observed_at ? ` · 最近拉取 ${esc(shortTs(data.observed_at))}` : ""}</div>
            </div>
          </div>
          <div class="toolbar">
            <div class="preset-group" id="skuPresetToggle">
              <button class="pill ${state.skuPreset === "live" ? "active" : ""}" data-preset="live">今日实时</button>
              <button class="pill ${state.skuPreset === "1" ? "active" : ""}" data-preset="1">昨日</button>
              <button class="pill ${state.skuPreset === "7" ? "active" : ""}" data-preset="7">近 7 天</button>
              <button class="pill ${state.skuPreset === "15" ? "active" : ""}" data-preset="15">近 15 天</button>
              <button class="pill ${state.skuPreset === "30" ? "active" : ""}" data-preset="30">近 30 天</button>
              <button class="pill ${state.skuPreset === "custom" ? "active" : ""}" data-preset="custom">自定义</button>
            </div>
            ${state.skuPreset === "custom" ? `
              <label class="date-input"><span>起</span><input type="date" id="skuStartInput" value="${esc(win.start)}" /></label>
              <label class="date-input"><span>止</span><input type="date" id="skuEndInput" value="${esc(win.end)}" /></label>
            ` : ""}
            <button class="btn btn-primary" id="fetchSkuBtn" ${!activeItem ? "disabled" : ""}>${data.has_data ? "重新拉取 SKU" : "拉取 SKU 数据"}</button>
          </div>
        </div>

        ${data.has_data ? `
          <div class="kpi-grid" style="margin-bottom:14px;">
            <div class="kpi-card">
              <div class="kpi-label"><span>SKU 总支付金额</span><span class="badge blue">${fmtInt(totals.sku_count)} 个SKU</span></div>
              <div class="kpi-value">${fmtCny(totals.pay_amt, 2)}</div>
            </div>
            <div class="kpi-card">
              <div class="kpi-label"><span>总支付件数</span></div>
              <div class="kpi-value">${fmtInt(totals.pay_units)}</div>
            </div>
            <div class="kpi-card">
              <div class="kpi-label"><span>总支付人数</span></div>
              <div class="kpi-value">${fmtInt(totals.pay_buyers)}</div>
            </div>
            <div class="kpi-card">
              <div class="kpi-label"><span>总加购件数</span></div>
              <div class="kpi-value">${fmtInt(totals.cart_cnt)}</div>
            </div>
            ${isLive ? `
              <div class="kpi-card">
                <div class="kpi-label"><span>近 7 天总销量</span></div>
                <div class="kpi-value">${fmtInt(totals.recent7_pay_cnt)}</div>
              </div>
              <div class="kpi-card">
                <div class="kpi-label"><span>现有总库存</span></div>
                <div class="kpi-value">${fmtInt(totals.current_stock)}</div>
              </div>
            ` : ""}
          </div>

          <div class="table-wrap">
            <table>
              <thead><tr>
                <th>SKU 规格</th>
                <th class="num sortable" data-sku-sort="pay_amt">支付金额${sortArrow("pay_amt")}</th>
                <th class="num">金额占比</th>
                <th class="num sortable" data-sku-sort="pay_units">支付件数${sortArrow("pay_units")}</th>
                <th class="num">销量占比</th>
                <th class="num sortable" data-sku-sort="pay_buyers">支付人数${sortArrow("pay_buyers")}</th>
                <th class="num sortable" data-sku-sort="cart_cnt">加购件数${sortArrow("cart_cnt")}</th>
                <th class="num sortable" data-sku-sort="unit_price">件均价${sortArrow("unit_price")}</th>
                ${isLive ? `
                  <th class="num sortable" data-sku-sort="recent7_pay_cnt">近7天销量${sortArrow("recent7_pay_cnt")}</th>
                  <th class="num sortable" data-sku-sort="current_stock">现有库存${sortArrow("current_stock")}</th>
                  <th class="num sortable" data-sku-sort="sell_rate">售罄率${sortArrow("sell_rate")}</th>
                  <th class="num sortable" data-sku-sort="stock_days">可售天数${sortArrow("stock_days")}</th>
                ` : ""}
              </tr></thead>
              <tbody>
                ${rows.map((r) => `<tr>
                  <td title="${esc(r.sku_name)} (SKU ID: ${esc(r.sku_id)})">
                    <span class="cell-title" style="max-width:340px;"><strong>${esc(_cleanSkuName(r.sku_name))}</strong></span>
                    <span class="sub-code">${esc(r.sku_id)}</span>
                  </td>
                  <td class="num"><strong>${fmtCny(r.pay_amt, 2)}</strong></td>
                  <td class="num" style="color:var(--muted);">${fmtPct(r.amt_share, 1)}</td>
                  <td class="num"><strong>${fmtInt(r.pay_units)}</strong></td>
                  <td class="num" style="color:var(--muted);">${fmtPct(r.unit_share, 1)}</td>
                  <td class="num">${fmtInt(r.pay_buyers)}</td>
                  <td class="num">${fmtInt(r.cart_cnt)}</td>
                  <td class="num">${fmtCny(r.unit_price, 1)}</td>
                  ${isLive ? `
                    <td class="num"><strong>${fmtInt(r.recent7_pay_cnt)}</strong></td>
                    <td class="num">${fmtInt(r.current_stock)}</td>
                    <td class="num">${fmtPct(r.sell_rate, 2)}</td>
                    <td class="num">${fmtInt(r.stock_days)}</td>
                  ` : ""}
                </tr>`).join("") || `<tr><td colspan="${isLive ? 12 : 8}" class="empty-state">该时间窗口暂无有动销的 SKU 记录</td></tr>`}
              </tbody>
            </table>
          </div>
        ` : `
          <div class="empty-state">
            <div style="margin-bottom:10px;">本地尚未缓存「${esc(win.label)}」的 SKU 数据</div>
            <button class="btn btn-primary" id="emptyFetchSkuBtn" ${!activeItem ? "disabled" : ""}>立即从商品 360 拉取 SKU 数据</button>
          </div>
        `}
      </div>

      ${data.has_data && topBars.length ? `
        <div class="card">
          <div class="card-header">
            <div class="card-title">Top ${topBars.length} SKU 成交金额分布</div>
            <div class="card-sub">${esc(data.note || "")}</div>
          </div>
          <div class="bar-list">
            ${topBars.map((r) => {
              const pctW = Math.max(1, Math.round(((Number(r.pay_amt) || 0) / maxAmt) * 100));
              return `<div class="bar-row">
                <div class="bar-row-top">
                  <span class="cell-title" style="max-width:60%;">${esc(_cleanSkuName(r.sku_name))}</span>
                  <span><strong>${fmtCny(r.pay_amt, 2)}</strong>（${fmtInt(r.pay_units)} 件 · ${fmtPct(r.amt_share, 1)}）</span>
                </div>
                <div class="bar-track"><div class="bar-fill" style="width:${pctW}%"></div></div>
              </div>`;
            }).join("")}
          </div>
        </div>
      ` : ""}`;

    document.querySelectorAll("[data-sku-pick-item]").forEach((btn) => btn.addEventListener("click", () => {
      const iid = btn.dataset.skuPickItem;
      if (!iid || iid === state.hourlyFocusItemId) return;
      state.hourlyFocusItemId = iid;
      state.watchedAdsItemId = iid;
      renderWatchedSku();
    }));
    $("skuGotoWatchBtn")?.addEventListener("click", gotoWatchedCards);
    $("skuPresetToggle")?.querySelectorAll(".pill").forEach((btn) => btn.addEventListener("click", () => {
      state.skuPreset = btn.dataset.preset;
      renderWatchedSku();
    }));
    $("skuStartInput")?.addEventListener("change", (e) => {
      state.skuStart = e.target.value;
      renderWatchedSku();
    });
    $("skuEndInput")?.addEventListener("change", (e) => {
      state.skuEnd = e.target.value;
      renderWatchedSku();
    });
    document.querySelectorAll("th[data-sku-sort]").forEach((th) => th.addEventListener("click", () => {
      const k = th.dataset.skuSort;
      if (state.skuSortKey === k) state.skuSortDir = state.skuSortDir === "desc" ? "asc" : "desc";
      else { state.skuSortKey = k; state.skuSortDir = "desc"; }
      renderWatchedSku();
    }));

    const doFetch = async (btnEl) => {
      if (!activeItem) return;
      const label = btnEl?.textContent;
      if (btnEl) { btnEl.disabled = true; btnEl.textContent = "拉取中..."; }
      try {
        await postObservedTask("/api/sku/fetch", {
          shop: state.shop,
          item_id: activeItem.item_id,
          mode: win.mode,
          start: win.start,
          end: win.end,
        });
        await renderWatchedSku();
      } catch (err) {
        reportTaskError("SKU 数据拉取失败", err);
      } finally {
        if (btnEl) { btnEl.disabled = false; btnEl.textContent = label; }
      }
    };
    $("fetchSkuBtn")?.addEventListener("click", (e) => doFetch(e.currentTarget));
    $("emptyFetchSkuBtn")?.addEventListener("click", (e) => doFetch(e.currentTarget));
    bindShopSourceLinks($("viewRoot"));
  }

  async function renderWatchedDaily() {
    const [data, watchData] = await Promise.all([
      api("/api/watched_daily", { shop: state.shop }),
      api("/api/watched", { shop: state.shop }),
      fetchShopSources(),
    ]);
    const board = data.link_daily_board || [];
    const watchedList = watchData.items || [];
    const missingDates = data.missing_daily_dates || [];

    if (!state.hourlyFocusItemId || !board.some((b) => b.item_id === state.hourlyFocusItemId)) {
      state.hourlyFocusItemId = board.length ? board[0].item_id : "";
    }
    const activeLink = board.find((b) => b.item_id === state.hourlyFocusItemId) || null;
    const allRows = activeLink ? activeLink.rows : [];
    const daysOpt = state.dailyRangeDays || "14";
    const endDate = data.date_range?.max_date || allRows.at(-1)?.date;
    const rowsByDate = new Map(allRows.map((row) => [row.date, row]));
    const linkRows = [];
    if (activeLink && endDate && (daysOpt !== "all" || allRows.length)) {
      const start = new Date(`${daysOpt === "all" ? allRows[0].date : endDate}T00:00:00Z`);
      if (daysOpt !== "all") start.setUTCDate(start.getUTCDate() - Number(daysOpt) + 1);
      const end = new Date(`${endDate}T00:00:00Z`);
      for (const day = start; day <= end; day.setUTCDate(day.getUTCDate() + 1)) {
        const date = day.toISOString().slice(0, 10);
        const row = rowsByDate.get(date) || { date, missing: true, metrics: {} };
        const paid = calculateReportPaidMetrics(row.metrics || {});
        linkRows.push({ ...row, paid, sourceLabel: dailyReportSource(row, paid) });
      }
    }
    const displayRows = [...linkRows].reverse();
    const supplementTotal = linkRows.reduce(
      (sum, r) => sum + supplementCountOf(r.metrics?.supplement_count ?? r.supplement_count), 0,
    );
    const paidRow = linkRows.find((r) => r.date === state.dailyPaidDate)
      || displayRows.find((r) => !r.missing) || displayRows[0];
    state.dailyPaidDate = paidRow?.date || "";
    const { feeRatio: totalFeeRatio, roi: totalRoi, spend: totalPaidSpend, attributedAmount, channels } =
      paidRow?.paid || calculateReportPaidMetrics({});
    const linkPayAmt = paidRow?.metrics?.pay_amt;
    const paidSlices = REPORT_AD_CHANNELS.map((channel) => ({ ...channel, value: channels[channel.key].spend }));

    const uvChartRows = linkRows.filter((r) => isNum(r.metrics?.uv)).map((r) => ({
      day: r.date.slice(5), title: r.date, val: Math.max(0, Number(r.metrics.uv) || 0),
    }));
    const spendChartRows = linkRows.filter((r) => isNum(r.paid.channels.ztc.spend)).map((r) => ({
      day: r.date.slice(5), title: r.date, val: r.paid.channels.ztc.spend,
    }));

    const dailySwitcherHtml = renderProductSwitcherCard({
      title: `选择关注商品（共 ${board.length} 款）`,
      subtitle: "点击商品卡片切换下方「日报经营表」与趋势图",
      items: board,
      activeId: state.hourlyFocusItemId,
      dataAttr: "data-daily-pick-item",
      actionsHtml: `<button class="btn" id="dailyGotoWatchBtn">配置关注商品 (${watchedList.length})</button>`,
      contextHtml: shopSourceBannerHtml(watchData.shop || data.shop || state.shop, { compact: true }),
      renderSub: (b) => {
        const bRows = b.rows || [];
        const latest = bRows.length ? bRows[bRows.length - 1] : null;
        return {
          left: `${bRows.length} 天日结`,
          right: latest ? `${esc(latest.date.slice(5))} <strong>${fmtCny(latest.metrics?.pay_amt, 0)}</strong> · UV ${fmtInt(latest.metrics?.uv)}` : `ID ${esc(b.item_id)}`,
        };
      },
    });

    $("viewRoot").innerHTML = `
      ${dailySwitcherHtml}
      <div class="card">
        <div class="card-header">
          <div class="item-head">
            ${activeLink?.pict_url ? `<img class="item-thumb item-thumb-lg" src="${esc(activeLink.pict_url)}" referrerpolicy="no-referrer" alt="" />` : ""}
            <div>
              <div class="card-title">关注商品 · 日报经营表 <span class="badge blue">正式日结</span>${supplementTotal ? `<span class="badge amber supplement-deduct-badge" title="${esc(SUPPLEMENT_DEDUCT_HINT)}">已扣补单 ${supplementTotal} 笔</span>` : ""}</div>
              <div class="card-sub">${activeLink ? `${activeLink.watched ? "★ 关注中 · " : ""}${activeLink.alias ? `[${esc(activeLink.alias)}] ` : ""}${esc(activeLink.title)}（${esc(activeLink.item_id)}）· 每日 09:00 自动抓取，若延迟 12:00 自动补抓` : "暂无关注商品往日日结数据"}</div>
              ${supplementTotal ? `<div class="card-sub supplement-deduct-note">补单扣除已计入本表：商品成交金额、支付件数、支付人数、访客各扣一次；同日同品同买家合并后按组只扣 1 笔（直通车扣直接成交笔数、归因金额、归因订单并保留点击花费，搜索按应扣买家/访客扣搜索买家与访客）；费比=推广花费÷扣减后商品成交金额，转化率按扣减后口径计算。</div>` : ""}
            </div>
          </div>
          <div class="toolbar">
            ${activeLink?.watched ? `<button class="btn" id="dailyEditAliasBtn">改备注</button>` : ""}
            <button class="btn ${missingDates.length ? "btn-primary" : ""}" id="backfillDailyBtn" title="${missingDates.length ? `待补日结：${missingDates.join(", ")}` : "近 30 天截至昨日日结均已完整"}">
              ${missingDates.length ? `补全往日日结 (缺 ${missingDates.length} 天)` : "检查/补全往日日结"}
            </button>
            <div class="preset-group" id="dailyRangeToggle">
              <button class="pill ${daysOpt === "7" ? "active" : ""}" data-days="7">近 7 天</button>
              <button class="pill ${daysOpt === "14" ? "active" : ""}" data-days="14">近 14 天</button>
              <button class="pill ${daysOpt === "30" ? "active" : ""}" data-days="30">近 30 天</button>
              <button class="pill ${daysOpt === "all" ? "active" : ""}" data-days="all">全部 (${allRows.length}天)</button>
            </div>
            ${activeLink ? `<button class="btn" id="dailyDrawerBtn">30天/SKU</button>` : ""}
            ${activeLink && linkRows.length ? `<button type="button" class="btn" id="exportDailyTableBtn">导出当前表格</button>` : ""}
          </div>
        </div>

        <div class="table-wrap">
          <table class="hourly-main-table">
            <thead><tr>
              <th>日期</th>
              <th class="num col-group-start">成交金额</th>
              <th class="num">成功退款金额</th>
              <th class="num">当日成交退款额</th>
              <th class="num col-rate">总退款率</th>
              <th class="num">访客</th>
              <th class="num col-group-start">支付件数</th>
              <th class="num">支付人数</th><th class="num col-rate" title="支付率 = 补单扣减后支付人数 ÷ 补单扣减后访客">支付率</th>
              <th class="num col-group-start">加购</th><th class="num col-rate">加购率</th>
              <th class="num col-group-start">收藏</th><th class="num col-rate">收藏率</th>
              <th class="num col-group-start">搜索访客<span class="sub-code">商品及其他/引导</span></th>
              <th class="num">搜索成交</th><th class="num col-rate" title="搜索转化率 = 补单扣减后搜索成交 ÷ 补单扣减后搜索访客">搜索转化率</th>
              <th class="num col-group-start" title="费比 = 推广花费 ÷ 补单扣减后商品成交金额；直通车补单保留点击花费">费比</th>
              <th class="num">ROI</th>
            </tr></thead>
            <tbody>
              ${displayRows.map((r) => {
                const m = r.metrics || {};
                const { feeRatio, roi } = r.paid;
                return `<tr>
                  <td title="${esc(r.sourceLabel)}"><strong>${esc(r.date)}</strong>${renderSupplementDeductHint(m.supplement_count ?? r.supplement_count)}</td>
                  <td class="num col-group-start"><strong>${fmtCny(m.pay_amt, 2)}</strong></td>
                  <td class="num">${fmtCny(m.refund_amt, 2)}</td>
                  <td class="num">${fmtCny(m.pay_refund_amt, 2)}</td>
                  <td class="num col-rate">${fmtRate(m.refund_amt, m.pay_amt)}</td>
                  <td class="num"><strong>${fmtInt(m.uv)}</strong></td>
                  <td class="num col-group-start"><strong>${fmtInt(m.pay_units)}</strong></td>
                  <td class="num"><strong>${fmtInt(m.pay_buyers)}</strong></td>
                  <td class="num col-rate">${fmtRate(m.pay_buyers, m.uv)}</td>
                  <td class="num col-group-start">${fmtInt(m.cart_cnt)}</td>
                  <td class="num col-rate">${fmtRate(m.cart_cnt, m.uv)}</td>
                  <td class="num col-group-start">${fmtInt(m.collect_cnt)}</td>
                  <td class="num col-rate">${fmtRate(m.collect_cnt, m.uv)}</td>
                  <td class="num col-group-start"><strong>${fmtInt(m.search_item_uv)}</strong></td>
                  <td class="num"><strong>${fmtInt(m.search_item_pay_buyers)}</strong></td>
                  <td class="num col-rate">${fmtRate(m.search_item_pay_buyers, m.search_item_uv)}</td>
                  <td class="num col-group-start"><strong>${fmtPct(feeRatio, 1)}</strong></td>
                  <td class="num"><strong>${isNum(roi) ? fmtNum(roi, 2) + "x" : "—"}</strong></td>
                </tr>`;
              }).join("") || `<tr><td colspan="18" class="empty-state">该商品暂无往日数据</td></tr>`}
            </tbody>
          </table>
        </div>

        <div style="margin-top:16px;">
          <div class="paid-header-bar">
            <div>
              <div class="card-title">付费统计 · ${esc(paidRow?.date || "—")} <span class="badge blue">正式日结</span></div>
              <div class="card-sub" style="margin-top:3px;">直通车 · 人群推广 · 全站推广（万相台口径 · 直接成交笔数 · 点击下方任意日期行切换）</div>
              <div class="card-sub" style="margin-top:2px;">付费合计 <strong>${fmtCny(totalPaidSpend, 2)}</strong> ｜ 归因成交 <strong>${fmtCny(attributedAmount, 2)}</strong> ｜ 单品成交 <strong>${fmtCny(linkPayAmt, 2)}</strong></div>
              ${supplementTotal ? `<div class="card-sub" style="margin-top:2px;">补单扣除：商品成交金额/件数/买家/访客各扣一次；同日同品同买家合并后按组只扣 1 笔（直通车扣直接成交笔数、归因金额、归因订单（保留点击花费）或搜索买家/访客）；费比=推广花费÷扣减后商品成交金额，转化率按扣减后口径计算。</div>` : ""}
            </div>
            <div class="paid-header-metrics">
              <div class="mini-kpi">
                <div class="mini-kpi-label">总费比</div>
                <div class="mini-kpi-val">${fmtPct(totalFeeRatio, 1)}</div>
              </div>
              <div class="mini-kpi">
                <div class="mini-kpi-label">综合 ROI</div>
                <div class="mini-kpi-val">${isNum(totalRoi) ? fmtNum(totalRoi, 2) + "x" : "—"}</div>
              </div>
              ${renderDonutChart(paidSlices, totalPaidSpend)}
            </div>
          </div>

          <div class="table-wrap">
            <table>
              <thead><tr>
                <th>日期</th>
                <th class="num">直通车花费</th><th class="num" title="直通车 ROI = 补单扣减后直通车归因成交金额 ÷ 直通车花费（点击花费保留）">直通车ROI</th><th class="num">直通车PPC</th><th class="num">直通车点击</th>
                <th class="num" title="直通车直接成交笔数：同日同品同买家合并后按组只扣 1 笔，不按原单逐笔扣">直通车成交</th><th class="num" title="直通车转化率 = 补单扣减后直通车直接成交笔数 ÷ 点击（点击花费保留）">直通车转化率</th>
                <th class="num">直通车加购</th><th class="num">直通车加购率</th>
                <th class="num">直通车收藏</th><th class="num">直通车收藏率</th>
                <th class="num">人群花费</th><th class="num">人群ROI</th><th class="num">人群PPC</th><th class="num">人群点击</th>
                <th class="num">人群成交</th><th class="num">人群转化率</th>
                <th class="num">人群加购</th><th class="num">人群加购率</th>
                <th class="num">人群收藏</th><th class="num">人群收藏率</th>
                <th class="num">全站花费</th><th class="num">全站ROI</th><th class="num">全站PPC</th><th class="num">全站点击</th>
                <th class="num">全站成交</th><th class="num">全站转化率</th>
                <th class="num">全站加购</th><th class="num">全站加购率</th>
                <th class="num">全站收藏</th><th class="num">全站收藏率</th>
              </tr></thead>
              <tbody>
                ${displayRows.map((r) => {
                  const m = r.metrics || {};
                  const active = paidRow && r.date === paidRow.date;
                  return `<tr class="clickable" data-daily-paid-date="${esc(r.date)}" style="${active ? "background:var(--accent-soft);" : ""}">
                    <td><strong>${esc(r.date)}</strong></td>
                    <td class="num"><strong>${fmtCny(r.paid.channels.ztc.spend, 2)}</strong></td>
                    <td class="num"><strong>${fmtNum(r.paid.channels.ztc.roi, 2)}</strong></td>
                    <td class="num">${fmtCny(calcPpc(r.paid.channels.ztc.spend, m.ztc_clicks), 2)}</td>
                    <td class="num"><strong>${fmtInt(m.ztc_clicks)}</strong></td>
                    <td class="num"><strong>${fmtInt(m.ztc_dir_orders)}</strong></td>
                    <td class="num" style="color:var(--muted);">${fmtRate(m.ztc_dir_orders, m.ztc_clicks)}</td>
                    <td class="num"><strong>${fmtInt(m.ztc_carts)}</strong></td>
                    <td class="num" style="color:var(--muted);">${fmtRate(m.ztc_carts, m.ztc_clicks)}</td>
                    <td class="num"><strong>${fmtInt(m.ztc_collects)}</strong></td>
                    <td class="num" style="color:var(--muted);">${fmtRate(m.ztc_collects, m.ztc_clicks)}</td>
                    <td class="num"><strong>${fmtCny(r.paid.channels.crowd.spend, 2)}</strong></td>
                    <td class="num"><strong>${fmtNum(r.paid.channels.crowd.roi, 2)}</strong></td>
                    <td class="num">${fmtCny(calcPpc(r.paid.channels.crowd.spend, m.crowd_clicks), 2)}</td>
                    <td class="num"><strong>${fmtInt(m.crowd_clicks)}</strong></td>
                    <td class="num"><strong>${fmtInt(m.crowd_dir_orders)}</strong></td>
                    <td class="num" style="color:var(--muted);">${fmtRate(m.crowd_dir_orders, m.crowd_clicks)}</td>
                    <td class="num"><strong>${fmtInt(m.crowd_carts)}</strong></td>
                    <td class="num" style="color:var(--muted);">${fmtRate(m.crowd_carts, m.crowd_clicks)}</td>
                    <td class="num"><strong>${fmtInt(m.crowd_collects)}</strong></td>
                    <td class="num" style="color:var(--muted);">${fmtRate(m.crowd_collects, m.crowd_clicks)}</td>
                    <td class="num"><strong>${fmtCny(r.paid.channels.site.spend, 2)}</strong></td>
                    <td class="num"><strong>${fmtNum(r.paid.channels.site.roi, 2)}</strong></td>
                    <td class="num">${fmtCny(calcPpc(r.paid.channels.site.spend, m.site_clicks), 2)}</td>
                    <td class="num"><strong>${fmtInt(m.site_clicks)}</strong></td>
                    <td class="num"><strong>${fmtInt(m.site_dir_orders)}</strong></td>
                    <td class="num" style="color:var(--muted);">${fmtRate(m.site_dir_orders, m.site_clicks)}</td>
                    <td class="num"><strong>${fmtInt(m.site_carts)}</strong></td>
                    <td class="num" style="color:var(--muted);">${fmtRate(m.site_carts, m.site_clicks)}</td>
                    <td class="num"><strong>${fmtInt(m.site_collects)}</strong></td>
                    <td class="num" style="color:var(--muted);">${fmtRate(m.site_collects, m.site_clicks)}</td>
                  </tr>`;
                }).join("") || `<tr><td colspan="31" class="empty-state">暂无往日付费数据</td></tr>`}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      <div class="grid-2">
        <div class="card">
          <div class="card-header"><div class="card-title">单品每日访客趋势</div></div>
          ${renderSimpleBarChart(uvChartRows, "day", "val", "单品访客", "var(--chart-1)", "")}
        </div>
        <div class="card">
          <div class="card-header"><div class="card-title">单品每日直通车花费趋势</div></div>
          ${renderSimpleBarChart(spendChartRows, "day", "val", "直通车花费", "var(--chart-2)", "")}
        </div>
      </div>`;

    document.querySelectorAll("[data-daily-pick-item]").forEach((btn) => btn.addEventListener("click", () => {
      const iid = btn.dataset.dailyPickItem;
      if (!iid || iid === state.hourlyFocusItemId) return;
      state.hourlyFocusItemId = iid;
      state.watchedAdsItemId = iid;
      state.dailyPaidDate = "";
      renderWatchedDaily();
    }));
    $("dailyRangeToggle")?.querySelectorAll(".pill").forEach((btn) => btn.addEventListener("click", () => {
      state.dailyRangeDays = btn.dataset.days;
      state.dailyPaidDate = "";
      renderWatchedDaily();
    }));
    $("dailyGotoWatchBtn")?.addEventListener("click", gotoWatchedCards);
    $("dailyEditAliasBtn")?.addEventListener("click", async () => {
      if (!activeLink) return;
      const next = prompt(`修改商品 ${activeLink.item_id} 的备注简称（留空则清除备注）：`, activeLink.alias || "");
      if (next === null) return;
      try {
        await postJson("/api/watched", { action: "update_alias", shop: state.shop, item_id: activeLink.item_id, alias: next.trim() });
        await renderWatchedDaily();
      } catch (err) { alert("保存备注失败：" + err.message); }
    });
    $("dailyDrawerBtn")?.addEventListener("click", () => {
      if (activeLink) openProductDrawer(activeLink.item_id, activeLink.alias || activeLink.title);
    });
    $("exportDailyTableBtn")?.addEventListener("click", () => {
      if (!activeLink || !linkRows.length) return;
      const itemLabel = String(activeLink.alias || activeLink.item_id).replace(/[\\/:*?"<>|\s]+/g, "_");
      const rangeLabel = daysOpt === "all" ? `全部${linkRows.length}天` : `近${daysOpt}天`;
      const firstDate = linkRows[0]?.date || "";
      const lastDate = linkRows[linkRows.length - 1]?.date || "";
      downloadDailyTable(displayRows, activeLink.item_id, `日报_${itemLabel}_${rangeLabel}_${firstDate}_${lastDate}.csv`);
    });
    $("backfillDailyBtn")?.addEventListener("click", async () => {
      try {
        const payload = { lookback_days: 30 };
        if (state.shop) payload.shop = state.shop;
        await submitTask("/api/sync/backfill_daily", payload);
      } catch (err) {
        reportTaskError("启动日结补全失败", err);
      }
    });
    document.querySelectorAll("tr[data-daily-paid-date]").forEach((tr) => tr.addEventListener("click", () => {
      state.dailyPaidDate = tr.dataset.dailyPaidDate;
      renderWatchedDaily();
    }));
    bindShopSourceLinks($("viewRoot"));
  }

  function beijingNowMinute() {
    const now = new Date().toLocaleString("sv-SE", { timeZone: "Asia/Shanghai" });
    return String(now).slice(0, 16).replace(" ", "T");
  }

  function normalizeSupplementPaidAt(value) {
    const raw = String(value ?? "").trim().replace(" ", "T").slice(0, 16);
    return /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(raw) ? raw : "";
  }

  function readSupplementForm() {
    const itemId = String($("supplementItemId")?.value ?? "").trim();
    const orderId = String($("supplementOrderId")?.value ?? "").trim();
    const paidAt = normalizeSupplementPaidAt($("supplementPaidAt")?.value);
    const channel = normalizeSupplementChannel($("supplementChannel")?.value);
    const amountRaw = String($("supplementAmount")?.value ?? "").trim();
    const unitsRaw = String($("supplementUnits")?.value ?? "").trim();
    const buyersRaw = String($("supplementBuyers")?.value ?? "").trim();
    const uvRaw = String($("supplementUv")?.value ?? "").trim();
    const errors = [];
    if (!itemId) errors.push("请填写商品 ID");
    if (!orderId) errors.push("请填写订单号");
    if (!paidAt) errors.push("支付时间格式应为 YYYY-MM-DDTHH:mm（北京时间）");
    const amount = Number(amountRaw);
    if (!amountRaw || !Number.isFinite(amount) || amount < 0) errors.push("成交金额需为不小于 0 的数字");
    const units = Number(unitsRaw);
    if (!unitsRaw || !Number.isInteger(units) || units < 1) errors.push("件数需为正整数");
    const buyers = Number(buyersRaw);
    if (!buyersRaw || !Number.isInteger(buyers) || buyers < 0 || buyers > 1) errors.push("应扣买家数需为 0 或 1");
    const uv = Number(uvRaw);
    if (!uvRaw || !Number.isInteger(uv) || uv < 0 || uv > 1) errors.push("应扣访客数需为 0 或 1");
    return {
      errors,
      record: { item_id: itemId, order_id: orderId, paid_at: paidAt, amount, units, buyers, uv, channel },
    };
  }

  function resolveSupplementShop(shop = "") {
    return String(shop || state.shop || state.supplementsShop || "").trim();
  }

  async function addSupplementRecord(record, shop = "", options = {}) {
    const effectiveShop = resolveSupplementShop(shop);
    if (!effectiveShop) throw new Error("当前没有可用店铺，无法登记补单");
    const payload = {
      action: "add",
      shop: effectiveShop,
      item_id: String(record.item_id ?? ""),
      order_id: String(record.order_id ?? ""),
      paid_at: normalizeSupplementPaidAt(record.paid_at),
      amount: Number(record.amount),
      units: Number(record.units),
      buyers: Number(record.buyers),
      uv: Number(record.uv),
      channel: normalizeSupplementChannel(record.channel),
    };
    const data = await postJson("/api/supplements", payload);
    const items = Array.isArray(data?.items)
      ? data.items
      : [...(state.supplementsItems || []), payload];
    if (options?.applyState !== false) state.supplementsItems = items;
    if (options?.repaint !== false) {
      paintWatchedSupplements(items, state.supplementsWatched || [], effectiveShop);
    }
    return data;
  }

  async function addSupplementGroup(record, shop = "", options = {}) {
    const effectiveShop = resolveSupplementShop(shop);
    if (!effectiveShop) throw new Error("当前没有可用店铺，无法登记补单");
    const orders = (Array.isArray(record?.orders) ? record.orders : []).map((order) => ({
      order_id: String(order?.order_id ?? ""),
      paid_at: normalizeSupplementPaidAt(order?.paid_at),
      amount: Number(order?.amount),
      units: Number(order?.units),
    })).sort((a, b) => (
      a.paid_at.localeCompare(b.paid_at) || a.order_id.localeCompare(b.order_id)
    ));
    const payload = {
      action: "add_group",
      shop: effectiveShop,
      item_id: String(record?.item_id ?? ""),
      channel: normalizeSupplementChannel(record?.channel),
      buyers: Number(record?.buyers),
      uv: Number(record?.uv),
      orders,
    };
    const data = await postJson("/api/supplements", payload);
    const items = Array.isArray(data?.items) ? data.items : null;
    if (items && options?.applyState !== false) state.supplementsItems = items;
    if (options?.repaint !== false && items) {
      paintWatchedSupplements(items, state.supplementsWatched || [], effectiveShop);
    }
    return data;
  }

  async function appendSupplementGroup(record, shop = "", options = {}) {
    const effectiveShop = resolveSupplementShop(shop);
    if (!effectiveShop) throw new Error("当前没有可用店铺，无法追加合并订单");
    const orders = (Array.isArray(record?.orders) ? record.orders : []).map((order) => ({
      order_id: String(order?.order_id ?? ""),
      paid_at: normalizeSupplementPaidAt(order?.paid_at),
      amount: Number(order?.amount),
      units: Number(order?.units),
    })).sort((a, b) => (
      a.paid_at.localeCompare(b.paid_at) || a.order_id.localeCompare(b.order_id)
    ));
    // append_group 只传锚点与新增原单；渠道、买家、访客由后端继承，且绝不发送 buyer_tag。
    const payload = {
      action: "append_group",
      shop: effectiveShop,
      item_id: String(record?.item_id ?? ""),
      anchor_order_id: String(record?.anchor_order_id ?? ""),
      orders,
    };
    const data = await postJson("/api/supplements", payload);
    const items = Array.isArray(data?.items) ? data.items : null;
    if (items && options?.applyState !== false) state.supplementsItems = items;
    if (options?.repaint !== false && items) {
      paintWatchedSupplements(items, state.supplementsWatched || [], effectiveShop);
    }
    return data;
  }

  async function setSupplementChannel(itemId, orderId, channel, shop = "", options = {}) {
    const effectiveShop = resolveSupplementShop(shop);
    if (!effectiveShop) throw new Error("当前没有可用店铺，无法修改成交渠道");
    const payload = {
      action: "set_channel",
      shop: effectiveShop,
      item_id: String(itemId ?? ""),
      order_id: String(orderId ?? ""),
      channel: normalizeSupplementChannel(channel),
    };
    const data = await postJson("/api/supplements", payload);
    const stillCurrent = () => (
      resolveSupplementShop() === effectiveShop
      && (typeof options?.stillCurrent !== "function" || options.stillCurrent())
    );
    if (!stillCurrent()) return data;
    const targetRecord = supplementRecordOf(payload.shop, payload.item_id, payload.order_id);
    const targetGroupId = String(targetRecord?.group_id ?? "").trim();
    const items = Array.isArray(data?.items)
      ? data.items
      : (state.supplementsItems || []).map((rec) => (
        String(rec.shop ?? "") === payload.shop
        && String(rec.item_id ?? "") === payload.item_id
        && (
          String(rec.order_id ?? "") === payload.order_id
          || (targetGroupId && String(rec.group_id ?? "").trim() === targetGroupId)
        )
          ? { ...rec, channel: payload.channel }
          : rec
      ));
    state.supplementsItems = items;
    if (options?.repaint !== false) {
      paintWatchedSupplements(items, state.supplementsWatched || [], effectiveShop);
    }
    return data;
  }

  async function removeSupplementRecord(itemId, orderId, shop = "") {
    const effectiveShop = resolveSupplementShop(shop);
    if (!effectiveShop) throw new Error("当前没有可用店铺，无法删除补单");
    const payload = {
      action: "remove",
      shop: effectiveShop,
      item_id: String(itemId ?? ""),
      order_id: String(orderId ?? ""),
    };
    const data = await postJson("/api/supplements", payload);
    const targetRecord = supplementRecordOf(payload.shop, payload.item_id, payload.order_id);
    const targetGroupId = String(targetRecord?.group_id ?? "").trim();
    const items = Array.isArray(data?.items)
      ? data.items
      : (state.supplementsItems || []).filter((rec) => !(
        String(rec.shop ?? "") === payload.shop
        && String(rec.item_id ?? "") === payload.item_id
        && (
          String(rec.order_id ?? "") === payload.order_id
          || (targetGroupId && String(rec.group_id ?? "").trim() === targetGroupId)
        )
      ));
    state.supplementsItems = items;
    paintWatchedSupplements(items, state.supplementsWatched || [], effectiveShop);
    return data;
  }

  function lookupNumberOrNull(value) {
    if (value === null || value === undefined) return null;
    if (typeof value === "boolean") return null;
    if (typeof value === "string" && !value.trim()) return null;
    const num = Number(value);
    return Number.isFinite(num) ? num : null;
  }

  function normalizeSupplementLookupItems(rawItems) {
    return (Array.isArray(rawItems) ? rawItems : [])
      .filter((raw) => raw && typeof raw === "object" && !Array.isArray(raw))
      .map((raw) => {
        const itemId = raw.item_id === null || raw.item_id === undefined ? "" : String(raw.item_id).trim();
        const title = raw.title === null || raw.title === undefined ? "" : String(raw.title);
        const sku = raw.sku === null || raw.sku === undefined ? "" : String(raw.sku);
        const paidRaw = raw.paid_at === null || raw.paid_at === undefined ? "" : String(raw.paid_at).trim();
        // 只使用千牛返回的付款时间；缺失就是缺失，绝不用创建时间或当前时间代替。
        const paidAt = paidRaw ? normalizeSupplementPaidAt(paidRaw) : "";
        const amountValue = lookupNumberOrNull(raw.amount);
        const amount = amountValue !== null && amountValue >= 0 ? amountValue : null;
        const unitsValue = lookupNumberOrNull(raw.units);
        const units = unitsValue !== null && Number.isInteger(unitsValue) && unitsValue >= 1 ? unitsValue : null;
        return { itemId, title, sku, paidAt, amount, units };
      });
  }

  function normalizeSupplementBuyerTag(data) {
    if (!data || typeof data !== "object" || Array.isArray(data)) return "";
    const raw = data.buyer_tag;
    if (typeof raw !== "string") return "";
    return raw.trim();
  }

  function supplementPublicLookupData(data) {
    if (!data || typeof data !== "object" || Array.isArray(data)) return data;
    const { buyer_tag: _buyerTag, ...rest } = data;
    return rest;
  }

  const MAX_SUPPLEMENT_SNAPSHOT_BYTES = 1024 * 1024;

  function normalizeSupplementLookupResponse(data, requestedShop, requestedOrder, label = "千牛") {
    if (!data || typeof data !== "object" || Array.isArray(data)) {
      throw new Error(`${label}返回格式异常`);
    }
    const respOrder = data.order_id === null || data.order_id === undefined ? "" : String(data.order_id).trim();
    if (respOrder && respOrder !== requestedOrder) {
      throw new Error(`${label}返回的订单号与查询不一致，已忽略本次结果`);
    }
    const respShop = data.shop === null || data.shop === undefined ? "" : String(data.shop).trim();
    if (respShop && respShop !== requestedShop) {
      throw new Error(`${label}返回的店铺与当前店铺不一致，已忽略本次结果`);
    }
    if (!Array.isArray(data.items)) {
      throw new Error(`${label}返回缺少商品明细`);
    }
    return normalizeSupplementLookupItems(data.items);
  }

  function parseSupplementOrderIds(raw) {
    const seen = new Set();
    const orders = [];
    String(raw ?? "").split(/\r\n|\r|\n/).forEach((line) => {
      const orderId = line.trim();
      if (!orderId || seen.has(orderId)) return;
      seen.add(orderId);
      orders.push(orderId);
    });
    return orders;
  }

  function createSupplementLookupEntry(orderId, shop, options = {}) {
    return {
      seq: options.seq ?? state.supplementsLookupSeq,
      shop: shop || "",
      orderId: String(orderId ?? ""),
      items: [],
      status: options.status || "pending",
      error: options.error || "",
      notice: options.notice || "",
      submitting: false,
      watchSubmitting: false,
      watchErrors: {},
      rowErrors: {},
      // buyer_tag 只允许存在于本次批次的内存里，绝不写入 DOM/日志/本地存储/登记请求。
      buyerTag: "",
      drafts: {},
      source: options.source || "live",
      snapshotFileName: options.snapshotFileName || "",
      snapshotCapturedAt: options.snapshotCapturedAt || "",
    };
  }

  function createSupplementBatch(shop = "", options = {}) {
    return {
      seq: options.seq ?? state.supplementsLookupSeq,
      shop: shop || "",
      entries: [],
      running: false,
      stopped: false,
      submitting: false,
      total: 0,
      done: 0,
      currentOrderId: "",
      error: options.error || "",
      confirmError: "",
      input: options.input ?? "",
    };
  }

  function supplementShopStillMatches(expected) {
    const target = String(expected || "").trim();
    if (!target) return true;
    const stateShop = String(state.shop || "").trim();
    const supplementShop = String(state.supplementsShop || "").trim();
    if (stateShop && stateShop !== target) return false;
    if (supplementShop && supplementShop !== target) return false;
    return (stateShop || supplementShop) === target;
  }

  function supplementRegisteredKey(shop, itemId, orderId) {
    return `${String(shop ?? "")}|${String(itemId ?? "")}|${String(orderId ?? "")}`;
  }

  function supplementRegisteredKeySet(shop) {
    const targetShop = String(shop ?? "");
    const set = new Set();
    (state.supplementsItems || []).forEach((rec) => {
      const recShop = String(rec?.shop ?? targetShop);
      if (targetShop && recShop && recShop !== targetShop) return;
      const itemId = String(rec?.item_id ?? "").trim();
      const orderId = String(rec?.order_id ?? "").trim();
      if (!itemId || !orderId) return;
      set.add(supplementRegisteredKey(recShop || targetShop, itemId, orderId));
    });
    return set;
  }

  function supplementWatchedIdSet() {
    return new Set((state.supplementsWatched || [])
      .map((item) => String(item?.item_id ?? "").trim())
      .filter(Boolean));
  }

  function supplementRecordOf(shop, itemId, orderId) {
    const targetShop = String(shop ?? "").trim();
    return (state.supplementsItems || []).find((rec) => (
      String(rec?.item_id ?? "").trim() === String(itemId ?? "").trim()
      && String(rec?.order_id ?? "").trim() === String(orderId ?? "").trim()
      && (!targetShop || String(rec?.shop ?? targetShop).trim() === targetShop)
    )) || null;
  }

  function supplementBatchCounts(batch) {
    const entries = Array.isArray(batch?.entries) ? batch.entries : [];
    return {
      total: entries.length,
      done: entries.filter((entry) => ["ready", "empty", "error"].includes(entry.status)).length,
      success: entries.filter((entry) => entry.status === "ready").length,
      empty: entries.filter((entry) => entry.status === "empty").length,
      failed: entries.filter((entry) => entry.status === "error").length,
      loading: entries.find((entry) => entry.status === "loading") || null,
      pending: entries.filter((entry) => entry.status === "pending").length,
    };
  }

  function supplementBatchProgressText(batch) {
    if (!batch || batch.error) return "";
    const counts = supplementBatchCounts(batch);
    if (!counts.total) return "";
    if (batch.running && counts.total === 1 && batch.entries[0]?.source === "snapshot") {
      return "正在解析本地 JSON 快照（非实时）…";
    }
    if (batch.running) {
      const current = counts.loading?.orderId || batch.currentOrderId || "";
      const index = Math.min(counts.done + 1, counts.total);
      return `正在顺序查询第 ${index}/${counts.total} 单${current ? `（${current}）` : ""}…（成功 ${counts.success} · 无结果 ${counts.empty} · 失败 ${counts.failed}）`;
    }
    if (counts.done >= counts.total) {
      return `查询完成 ${counts.total}/${counts.total} 单：成功 ${counts.success} · 无结果 ${counts.empty} · 失败 ${counts.failed}`;
    }
    return `已完成 ${counts.done}/${counts.total} 单：成功 ${counts.success} · 无结果 ${counts.empty} · 失败 ${counts.failed}`;
  }

  function supplementEntryStatusMeta(entry) {
    switch (entry?.status) {
      case "loading": return { label: "查询中", badge: "blue" };
      case "ready": return { label: "成功", badge: "green" };
      case "empty": return { label: "无结果", badge: "amber" };
      case "error": return { label: "失败", badge: "red" };
      case "pending": return { label: "待查询", badge: "" };
      default: return { label: "未查询", badge: "" };
    }
  }

  function batchStillCurrent(batch, seq) {
    return Boolean(batch)
      && state.supplementsBatch === batch
      && batch.seq === seq
      && state.supplementsLookupSeq === seq
      && !batch.stopped
      && supplementShopStillMatches(batch.shop);
  }

  function stopSupplementLookupTasks(options = {}) {
    const clear = options.clear !== false;
    const batch = state.supplementsBatch;
    if (batch) {
      batch.stopped = true;
      batch.running = false;
      batch.submitting = false;
      batch.currentOrderId = "";
      // 清理内存中的匿名买家标记，避免跨批次残留。
      (batch.entries || []).forEach((entry) => { if (entry) entry.buyerTag = ""; });
    }
    state.supplementsLookupSeq = Number(state.supplementsLookupSeq || 0) + 1;
    if (!clear) return;
    const seq = state.supplementsLookupSeq;
    const shop = resolveSupplementShop();
    state.supplementsBatch = createSupplementBatch(shop, { seq });
    state.supplementsLookup = createSupplementLookupEntry("", shop, { seq, status: "idle" });
  }

  function ensureSupplementBatchShop() {
    const batch = state.supplementsBatch;
    if (!batch || !Array.isArray(batch.entries) || !batch.entries.length) return false;
    if (supplementShopStillMatches(batch.shop)) return false;
    stopSupplementLookupTasks();
    return true;
  }

  function handleStaleSupplementBatch(batch) {
    if (state.supplementsBatch !== batch) return false;
    if (!supplementShopStillMatches(batch.shop)) {
      stopSupplementLookupTasks();
      paintSupplementLookup();
      return true;
    }
    return false;
  }

  function syncSupplementOrderInputs(value, options = {}) {
    const text = String(value ?? "").trim();
    const syncMain = options.syncMain !== false;
    if (syncMain) state.supplementsLookupInput = text;
    state.supplementsImportInput = text;
    const main = $("supplementLookupOrderId");
    if (main && syncMain) main.value = text;
    const fallback = $("supplementImportOrderId");
    if (fallback) fallback.value = text;
    updateSupplementOrderCount(syncMain ? text : String(main?.value ?? ""));
  }

  function updateSupplementOrderCount(raw) {
    const el = $("supplementOrderCount");
    if (!el) return;
    el.textContent = `共 ${parseSupplementOrderIds(raw).length} 单`;
  }

  function handleSupplementOrderInput(source) {
    const importError = $("supplementImportError");
    if (importError) importError.textContent = "";
    const main = $("supplementLookupOrderId");
    const fallback = $("supplementImportOrderId");
    if (source === main) {
      const raw = String(main?.value ?? "");
      state.supplementsLookupInput = raw;
      updateSupplementOrderCount(raw);
      const orders = parseSupplementOrderIds(raw);
      if (fallback) {
        if (!orders.length) {
          state.supplementsImportInput = "";
          fallback.value = "";
        } else if (orders.length === 1) {
          state.supplementsImportInput = orders[0];
          fallback.value = orders[0];
        }
      }
      stopSupplementLookupTasks();
      paintSupplementLookup();
      return;
    }
    if (source === fallback) {
      const value = String(fallback?.value ?? "").trim();
      state.supplementsImportInput = value;
      const orders = parseSupplementOrderIds(String(main?.value ?? ""));
      if (main && orders.length <= 1) {
        state.supplementsLookupInput = value;
        main.value = value;
        updateSupplementOrderCount(value);
      }
      stopSupplementLookupTasks();
      paintSupplementLookup();
      return;
    }
    const raw = String(source?.value ?? "");
    state.supplementsLookupInput = raw;
    updateSupplementOrderCount(raw);
    stopSupplementLookupTasks();
    paintSupplementLookup();
  }

  function parseSupplementRowKey(key) {
    const match = String(key ?? "").match(/^(\d+)-(\d+)$/);
    return match ? [Number(match[1]), Number(match[2])] : null;
  }

  function supplementDraftFor(entry, itemIndex) {
    if (!entry.drafts || typeof entry.drafts !== "object") entry.drafts = {};
    if (!entry.drafts[itemIndex] || typeof entry.drafts[itemIndex] !== "object") {
      entry.drafts[itemIndex] = {};
    }
    return entry.drafts[itemIndex];
  }

  function supplementDraftValue(draft, field, fallback) {
    return draft && Object.hasOwn(draft, field) ? String(draft[field] ?? "") : String(fallback ?? "");
  }

  function supplementImageUrl(value) {
    const raw = String(value ?? "").trim();
    if (!raw) return "";
    if (/^https?:\/\//i.test(raw) || raw.startsWith("//") || raw.startsWith("/") || /^data:image\//i.test(raw)) {
      return raw;
    }
    return "";
  }

  function supplementPictUrlMap() {
    const map = new Map();
    [state.supplementsWatched, state.supplementsCandidates].forEach((list) => {
      (Array.isArray(list) ? list : []).forEach((item) => {
        const itemId = String(item?.item_id ?? "").trim();
        const url = supplementImageUrl(item?.pict_url ?? item?.pictUrl);
        if (itemId && url && !map.has(itemId)) map.set(itemId, url);
      });
    });
    return map;
  }

  const SUPPLEMENT_CHANNEL_ORDER = ["ztc", "search", "none"];

  function renderSupplementChannelButtons(selected = "none", options = {}) {
    const current = normalizeSupplementChannel(selected);
    const rowKey = String(options.rowKey ?? "");
    const key = String(options.key ?? "");
    const target = String(options.target ?? "");
    const scope = String(options.scope ?? "");
    const groupKey = String(options.groupKey || rowKey || (key ? `${target}|${key}` : target));
    const disabled = options.disabled ? " disabled" : "";
    return `<div class="supplement-channel-group"${groupKey ? ` data-supplement-channel-group="${esc(groupKey)}"` : ""}${target ? ` data-supplement-channel-target="${esc(target)}"` : ""}${scope ? ` data-supplement-channel-scope="${esc(scope)}"` : ""}>${SUPPLEMENT_CHANNEL_ORDER.map((channelKey) => {
      const label = supplementChannelLabel(channelKey);
      const active = channelKey === current;
      const attrs = [
        "type=\"button\"",
        `class="supplement-channel-btn${active ? " is-active" : ""}"`,
        `data-supplement-channel-option="${channelKey}"`,
        groupKey ? `data-supplement-channel-group="${esc(groupKey)}"` : "",
        rowKey ? `data-supplement-channel-row="${esc(rowKey)}"` : "",
        key ? `data-supplement-channel-key="${esc(key)}"` : "",
        target ? `data-supplement-channel-target="${esc(target)}"` : "",
        scope ? `data-supplement-channel-scope="${esc(scope)}"` : "",
        `aria-pressed="${active ? "true" : "false"}"`,
        disabled,
      ].filter(Boolean).join(" ");
      return `<button ${attrs}><span class="supplement-channel-check" aria-hidden="true">✓</span>${esc(label)}</button>`;
    }).join("")}</div>`;
  }

  function isSupplementChannelActive(btn) {
    if (!btn) return false;
    const cls = String(btn.attrs?.class ?? "").split(/\s+/);
    if (cls.includes("is-active")) return true;
    if (btn.classList?.contains?.("is-active")) return true;
    if (btn.attrs?.["aria-pressed"] === "true") return true;
    if (typeof btn.getAttribute === "function" && btn.getAttribute("aria-pressed") === "true") return true;
    return false;
  }

  function supplementSameBuyerGroups(batch) {
    const entries = Array.isArray(batch) ? batch : (Array.isArray(batch?.entries) ? batch.entries : []);
    const byTag = new Map();
    entries.forEach((entry) => {
      const tag = typeof entry?.buyerTag === "string" ? entry.buyerTag.trim() : "";
      if (!tag) return;
      if (!byTag.has(tag)) byTag.set(tag, []);
      byTag.get(tag).push(entry);
    });
    const groups = [];
    const orderGroup = new Map();
    byTag.forEach((list) => {
      const orderIds = [];
      list.forEach((entry) => {
        const orderId = String(entry?.orderId ?? "").trim();
        if (orderId && !orderIds.includes(orderId)) orderIds.push(orderId);
      });
      if (orderIds.length < 2) return;
      const index = groups.length + 1;
      groups.push({ index, orderIds });
      orderIds.forEach((orderId) => orderGroup.set(orderId, index));
    });
    return { groups, orderGroup };
  }

  function supplementBuyerTagOf(entry) {
    return typeof entry?.buyerTag === "string" ? entry.buyerTag.trim() : "";
  }

  function supplementBatchBuyerStats(batch) {
    const entries = Array.isArray(batch?.entries) ? batch.entries : [];
    const ctx = supplementRenderContext(batch);
    const merge = ctx.mergeGroups;
    const buyerTags = new Set();
    const unidentifiedOrderIds = new Set();
    const originalOrderIds = new Set();
    let detailCount = 0;
    entries.forEach((entry, entryIndex) => {
      if (!entry || entry.status !== "ready" || !Array.isArray(entry.items) || !entry.items.length) return;
      const orderId = String(entry.orderId ?? "").trim() || `#${entryIndex}`;
      entry.items.forEach((item, itemIndex) => {
        const key = `${entryIndex}-${itemIndex}`;
        const group = merge.groupByEntryItem.get(key);
        if (group && (group.leader.entryIndex !== entryIndex || group.leader.itemIndex !== itemIndex)) return;
        detailCount += 1;
      });
      const tag = supplementBuyerTagOf(entry);
      if (tag) buyerTags.add(tag);
      else unidentifiedOrderIds.add(orderId);
      originalOrderIds.add(orderId);
    });
    return {
      buyerCount: buyerTags.size,
      unidentifiedCount: unidentifiedOrderIds.size,
      originalCount: originalOrderIds.size,
      detailCount,
    };
  }

  function supplementMergeGroups(batch) {
    const empty = { groups: [], groupByKey: new Map(), groupByEntryItem: new Map() };
    if (!batch || batch.running) return empty;
    const entries = Array.isArray(batch.entries) ? batch.entries : [];
    if (!entries.length) return empty;
    if (entries.some((entry) => !entry || entry.status === "pending" || entry.status === "loading")) return empty;
    const buckets = new Map();
    entries.forEach((entry, entryIndex) => {
      if (!entry || entry.status !== "ready" || !Array.isArray(entry.items)) return;
      if (entry.source && entry.source !== "live") return;
      const tag = typeof entry.buyerTag === "string" ? entry.buyerTag.trim() : "";
      if (!tag) return;
      const shop = String(entry.shop || batch.shop || "").trim();
      entry.items.forEach((item, itemIndex) => {
        const itemId = String(item?.itemId ?? "").trim();
        const paidAt = normalizeSupplementPaidAt(item?.paidAt || "");
        const date = paidAt.slice(0, 10);
        if (!itemId || !date) return;
        // 买家标记只作为本次内存分桶键，绝不写入 DOM、日志、存储或请求。
        const bucketKey = JSON.stringify([shop, itemId, date, tag]);
        if (!buckets.has(bucketKey)) buckets.set(bucketKey, []);
        buckets.get(bucketKey).push({
          entry,
          entryIndex,
          item,
          itemIndex,
          orderId: String(entry.orderId ?? "").trim(),
          itemId,
          paidAt,
          date,
          shop,
        });
      });
    });
    const groups = [];
    buckets.forEach((members) => {
      const distinctOrders = new Set(members.map((member) => member.orderId).filter(Boolean));
      if (distinctOrders.size < 2) return;
      members.sort((a, b) => (
        a.paidAt.localeCompare(b.paidAt)
        || a.orderId.localeCompare(b.orderId)
        || a.entryIndex - b.entryIndex
        || a.itemIndex - b.itemIndex
      ));
      const leader = members[0];
      groups.push({
        key: `${leader.entryIndex}-${leader.itemIndex}`,
        shop: leader.shop,
        itemId: leader.itemId,
        date: leader.date,
        members,
        leader,
        orderIds: members.map((member) => member.orderId).filter(Boolean),
      });
    });
    groups.sort((a, b) => (
      a.leader.entryIndex - b.leader.entryIndex
      || a.leader.itemIndex - b.leader.itemIndex
    ));
    const groupByKey = new Map();
    const groupByEntryItem = new Map();
    groups.forEach((group) => {
      groupByKey.set(group.key, group);
      group.members.forEach((member) => {
        groupByEntryItem.set(`${member.entryIndex}-${member.itemIndex}`, group);
      });
    });
    return { groups, groupByKey, groupByEntryItem };
  }

  function supplementGroupState(group, ctx) {
    const members = (group?.members || []).map((member) => {
      const elig = supplementRowEligibility(member.entry, member.item, ctx);
      return { ...member, elig, registered: elig.registered, watched: elig.watched, eligible: elig.eligible };
    });
    const registeredMembers = members.filter((member) => member.registered);
    const newMembers = members.filter((member) => member.eligible);
    const watched = members.length > 0 && members.every((member) => member.watched);
    const allRegistered = members.length > 0 && registeredMembers.length === members.length;
    const mixed = registeredMembers.length > 0 && newMembers.length > 0;
    const registeredUnits = new Map();
    registeredMembers.forEach((member) => {
      const recShop = String(member.shop || group?.shop || ctx?.effectiveShop || "");
      const record = supplementRecordOf(recShop, member.itemId, member.orderId);
      const groupId = String(record?.group_id ?? "").trim();
      const unitKey = groupId ? `group:${groupId}` : `order:${member.orderId}`;
      if (!registeredUnits.has(unitKey)) registeredUnits.set(unitKey, { members: [], records: [] });
      const unit = registeredUnits.get(unitKey);
      unit.members.push(member);
      if (record) unit.records.push(record);
    });
    const conflict = registeredUnits.size > 1 && newMembers.length > 0;
    const anchorUnit = registeredUnits.size === 1 ? [...registeredUnits.values()][0] : null;
    const anchorMember = anchorUnit
      ? (anchorUnit.members.find((member) => {
        const recShop = String(member.shop || group?.shop || ctx?.effectiveShop || "");
        return String(supplementRecordOf(recShop, member.itemId, member.orderId)?.group_id ?? "").trim();
      }) || anchorUnit.members[0])
      : null;
    const anchorRecord = anchorMember
      ? supplementRecordOf(
        String(anchorMember.shop || group?.shop || ctx?.effectiveShop || ""),
        anchorMember.itemId,
        anchorMember.orderId,
      )
      : null;
    const inheritedBuyers = anchorUnit
      ? anchorUnit.records.reduce((max, record) => Math.max(max, Number(record?.buyers) || 0), 0)
      : 0;
    const inheritedUv = anchorUnit
      ? anchorUnit.records.reduce((max, record) => Math.max(max, Number(record?.uv) || 0), 0)
      : 0;
    const inheritedChannel = normalizeSupplementChannel(anchorRecord?.channel);
    const selectable = Boolean(ctx?.canWrite)
      && !ctx?.submitting
      && watched
      && newMembers.length > 0
      && !conflict;
    return {
      members,
      registeredMembers,
      newMembers,
      watched,
      allRegistered,
      mixed,
      conflict,
      registeredUnitCount: registeredUnits.size,
      anchorMember,
      anchorRecord,
      inheritedBuyers,
      inheritedUv,
      inheritedChannel,
      selectable,
    };
  }

  function supplementGroupTotals(group, members = null) {
    const target = Array.isArray(members) ? members : (group?.members || []);
    let amount = 0;
    let units = 0;
    let amountMissing = 0;
    let unitsMissing = 0;
    target.forEach((member) => {
      const draft = member.entry?.drafts?.[member.itemIndex] || {};
      const amountRaw = String(supplementDraftValue(
        draft, "amount", member.item?.amount == null ? "" : member.item.amount,
      )).trim();
      const amountNum = Number(amountRaw);
      if (amountRaw === "" || !Number.isFinite(amountNum) || amountNum < 0) amountMissing += 1;
      else amount += amountNum;
      const unitsRaw = String(supplementDraftValue(
        draft, "units", member.item?.units == null ? "" : member.item.units,
      )).trim();
      const unitsNum = Number(unitsRaw);
      if (unitsRaw === "" || !Number.isInteger(unitsNum) || unitsNum < 1) unitsMissing += 1;
      else units += unitsNum;
    });
    return { amount, units, amountMissing, unitsMissing, memberCount: target.length };
  }

  function captureLookupDrafts() {
    const batch = state.supplementsBatch;
    const preview = $("supplementLookupPreview");
    if (!batch || !preview || !Array.isArray(batch.entries)) return;
    batch.entries.forEach((entry, entryIndex) => {
      if (!entry || !Array.isArray(entry.items)) return;
      entry.items.forEach((item, itemIndex) => {
        const key = `${entryIndex}-${itemIndex}`;
        const draft = supplementDraftFor(entry, itemIndex);
        const box = preview.querySelector(`#supplementRowSelect-${key}`);
        if (box) draft.selected = Boolean(box.checked);
        ["paid_at", "amount", "units", "buyers", "uv"].forEach((field) => {
          const el = preview.querySelector(`#supplementDetail-${key}-${field}`);
          if (el) draft[field] = String(el.value ?? "");
        });
        const group = preview.querySelector(`[data-supplement-channel-group="${key}"]`);
        if (group && typeof group.querySelectorAll === "function") {
          const buttons = [...(group.querySelectorAll("[data-supplement-channel-option]") || [])];
          const active = buttons.find((btn) => isSupplementChannelActive(btn));
          if (active) draft.channel = normalizeSupplementChannel(active.dataset?.supplementChannelOption);
        }
      });
    });
    preview.querySelectorAll("[data-supplement-group-field]").forEach((input) => {
      const key = input.dataset?.supplementGroupKey || "";
      const field = input.dataset?.supplementGroupField || "";
      const pos = parseSupplementRowKey(key);
      if (!pos || !field) return;
      const [entryIndex, itemIndex] = pos;
      const entry = batch.entries?.[entryIndex];
      if (!entry?.items?.[itemIndex]) return;
      supplementDraftFor(entry, itemIndex)[field] = String(input.value ?? "");
    });
  }

  function supplementRenderContext(batch) {
    const effectiveShop = resolveSupplementShop(batch?.shop || "");
    const canWrite = Boolean(effectiveShop);
    const shop = String(batch?.shop || effectiveShop);
    return {
      effectiveShop,
      canWrite,
      watchedIds: supplementWatchedIdSet(),
      registeredKeys: supplementRegisteredKeySet(shop),
      pictMap: supplementPictUrlMap(),
      submitting: Boolean(batch?.submitting),
      channelEditKey: String(state.supplementsChannelEditKey || ""),
      channelDraft: state.supplementsChannelDraft || {},
      buyerGroups: supplementSameBuyerGroups(batch),
      mergeGroups: supplementMergeGroups(batch),
    };
  }

  function supplementRowEligibility(entry, item, ctx) {
    const itemId = String(item?.itemId ?? "").trim();
    const lookupShop = String(entry?.shop || ctx?.effectiveShop || "");
    const key = supplementRegisteredKey(lookupShop, itemId, entry?.orderId);
    const effectiveKey = supplementRegisteredKey(ctx?.effectiveShop || lookupShop, itemId, entry?.orderId);
    const registered = Boolean(itemId) && (
      ctx?.registeredKeys?.has(key) || ctx?.registeredKeys?.has(effectiveKey)
    );
    const watched = Boolean(itemId) && Boolean(ctx?.watchedIds?.has(itemId));
    const eligible = Boolean(ctx?.canWrite)
      && entry?.status === "ready"
      && Boolean(itemId)
      && watched
      && !registered
      && !ctx?.submitting;
    return { itemId, key, registered, watched, eligible };
  }

  function supplementSelectionSnapshot(batch) {
    const entries = Array.isArray(batch?.entries) ? batch.entries : [];
    const ctx = supplementRenderContext(batch);
    const countCtx = { ...ctx, submitting: false };
    const merge = ctx.mergeGroups;
    const selected = [];
    const buyerTags = new Set();
    const unidentifiedOrderIds = new Set();
    const originalOrderIds = new Set();
    const snapshot = {
      selected,
      // 买家下单数、原单数、商品明细数必须分开统计。
      buyerCount: 0,
      unidentifiedCount: 0,
      originalCount: 0,
      detailCount: 0,
      orderCount: 0,
      rowCount: 0,
      count: 0,
      units: 0,
      amount: 0,
      amountMissing: 0,
      channels: { none: 0, ztc: 0, search: 0 },
    };
    entries.forEach((entry, entryIndex) => {
      if (!entry || entry.status !== "ready" || !Array.isArray(entry.items)) return;
      entry.items.forEach((item, itemIndex) => {
        const key = `${entryIndex}-${itemIndex}`;
        const draft = entry.drafts?.[itemIndex] || {};
        const group = merge.groupByEntryItem.get(key);
        if (group) {
          if (group.leader.entryIndex !== entryIndex || group.leader.itemIndex !== itemIndex) return;
          if (!draft.selected) return;
          const groupState = supplementGroupState(group, countCtx);
          if (!groupState.selectable || !groupState.newMembers.length) return;
          const leaderDraft = supplementDraftFor(group.leader.entry, group.leader.itemIndex);
          const channel = groupState.mixed
            ? groupState.inheritedChannel
            : normalizeSupplementChannel(leaderDraft.channel);
          selected.push({
            kind: "group",
            group,
            members: groupState.newMembers,
            entry: group.leader.entry,
            entryIndex: group.leader.entryIndex,
            item: group.leader.item,
            itemIndex: group.leader.itemIndex,
            draft: leaderDraft,
            channel,
            groupState,
          });
          snapshot.channels[channel] += 1;
          const tag = supplementBuyerTagOf(group.members[0]?.entry);
          groupState.newMembers.forEach((member) => {
            const memberOrderId = String(member.orderId ?? "").trim();
            if (memberOrderId) {
              originalOrderIds.add(memberOrderId);
              if (!tag) unidentifiedOrderIds.add(memberOrderId);
            }
            const memberDraft = member.entry?.drafts?.[member.itemIndex] || {};
            const unitsRaw = String(supplementDraftValue(
              memberDraft, "units", member.item?.units == null ? "" : member.item.units,
            )).trim();
            const units = Number(unitsRaw);
            if (unitsRaw !== "" && Number.isFinite(units) && units > 0) snapshot.units += units;
            const amountRaw = String(supplementDraftValue(
              memberDraft, "amount", member.item?.amount == null ? "" : member.item.amount,
            )).trim();
            const amount = Number(amountRaw);
            if (amountRaw !== "" && Number.isFinite(amount) && amount >= 0) snapshot.amount += amount;
            else snapshot.amountMissing += 1;
          });
          if (tag) buyerTags.add(tag);
          return;
        }
        if (!draft.selected) return;
        const elig = supplementRowEligibility(entry, item, countCtx);
        if (!elig.eligible) return;
        const orderId = String(entry?.orderId ?? "").trim();
        const tag = supplementBuyerTagOf(entry);
        if (orderId) {
          originalOrderIds.add(orderId);
          if (!tag) unidentifiedOrderIds.add(orderId);
        }
        if (tag) buyerTags.add(tag);
        selected.push({ kind: "single", entry, entryIndex, item, itemIndex, draft });
        const unitsRaw = String(supplementDraftValue(draft, "units", item?.units == null ? "" : item.units)).trim();
        const units = Number(unitsRaw);
        if (unitsRaw !== "" && Number.isFinite(units) && units > 0) snapshot.units += units;
        const amountRaw = String(supplementDraftValue(draft, "amount", item?.amount == null ? "" : item.amount)).trim();
        const amount = Number(amountRaw);
        if (amountRaw !== "" && Number.isFinite(amount) && amount >= 0) snapshot.amount += amount;
        else snapshot.amountMissing += 1;
        const channel = normalizeSupplementChannel(draft.channel);
        snapshot.channels[channel] += 1;
      });
    });
    snapshot.detailCount = selected.length;
    snapshot.rowCount = snapshot.detailCount;
    snapshot.originalCount = originalOrderIds.size;
    snapshot.buyerCount = buyerTags.size;
    snapshot.unidentifiedCount = unidentifiedOrderIds.size;
    snapshot.orderCount = snapshot.buyerCount;
    snapshot.count = snapshot.buyerCount;
    return snapshot;
  }

  function countSupplementEligibleRows(batch) {
    const ctx = supplementRenderContext(batch);
    const countCtx = { ...ctx, submitting: false };
    const merge = ctx.mergeGroups;
    let count = 0;
    (batch?.entries || []).forEach((entry, entryIndex) => {
      if (!entry || entry.status !== "ready" || !Array.isArray(entry.items)) return;
      entry.items.forEach((item, itemIndex) => {
        const key = `${entryIndex}-${itemIndex}`;
        const group = merge.groupByEntryItem.get(key);
        if (group) {
          if (group.leader.entryIndex !== entryIndex || group.leader.itemIndex !== itemIndex) return;
          const groupState = supplementGroupState(group, countCtx);
          if (groupState.selectable && groupState.newMembers.length) count += 1;
          return;
        }
        if (supplementRowEligibility(entry, item, countCtx).eligible) count += 1;
      });
    });
    return count;
  }

  function fmtSupplementUnits(value) {
    if (!isNum(value)) return "0";
    const num = Number(value);
    return Number.isInteger(num) ? fmtInt(num) : fmtNum(num, 2);
  }

  function supplementBuyerCountText(buyerCount, unidentifiedCount, unit = "个买家下单") {
    const buyers = supplementCountOf(buyerCount);
    const unidentified = supplementCountOf(unidentifiedCount);
    return `${buyers} ${unit}${unidentified ? `（另有 ${unidentified} 笔未识别）` : ""}`;
  }

  function updateSupplementSelectionSummary() {
    const preview = $("supplementLookupPreview");
    const batch = state.supplementsBatch;
    if (!preview || !batch) return;
    const snapshot = supplementSelectionSnapshot(batch);
    const selectedEl = preview.querySelector("#supplementSelectedSummary");
    if (selectedEl) {
      selectedEl.textContent = `已选 ${supplementBuyerCountText(snapshot.buyerCount, snapshot.unidentifiedCount)} / ${snapshot.originalCount} 个原单 / ${snapshot.detailCount} 个商品明细 / ${fmtSupplementUnits(snapshot.units)} 件`;
      selectedEl.setAttribute("data-supplement-order-count", String(snapshot.buyerCount));
      selectedEl.setAttribute("data-supplement-buyer-count", String(snapshot.buyerCount));
      selectedEl.setAttribute("data-supplement-unidentified-count", String(snapshot.unidentifiedCount));
      selectedEl.setAttribute("data-supplement-original-count", String(snapshot.originalCount));
      selectedEl.setAttribute("data-supplement-row-count", String(snapshot.detailCount));
      selectedEl.setAttribute("data-supplement-detail-count", String(snapshot.detailCount));
    }
    const channelsEl = preview.querySelector("#supplementSelectedChannels");
    if (channelsEl) {
      channelsEl.textContent = SUPPLEMENT_CHANNEL_ORDER
        .filter((channel) => snapshot.channels[channel] > 0)
        .map((channel) => `${supplementChannelLabel(channel)} ${snapshot.channels[channel]} 个商品明细`)
        .join(" · ");
      channelsEl.setAttribute("title", "渠道按商品明细统计");
      channelsEl.setAttribute("data-supplement-count-basis", "item");
    }
    const amountEl = preview.querySelector("#supplementSelectedAmount");
    if (amountEl) {
      if (snapshot.rowCount > 0 && snapshot.amountMissing > 0) {
        amountEl.textContent = `—（${snapshot.amountMissing} 行缺金额）`;
        amountEl.setAttribute("title", "存在缺金额商品行，未计算合计，避免误显示为 0");
        amountEl.setAttribute("data-supplement-amount-missing", String(snapshot.amountMissing));
      } else {
        amountEl.textContent = fmtCny(snapshot.amount, 2);
        amountEl.setAttribute("title", "");
        amountEl.setAttribute("data-supplement-amount-missing", "0");
      }
    }
    const confirmBtn = preview.querySelector("#supplementBatchConfirmBtn");
    if (confirmBtn) {
      confirmBtn.textContent = `确认登记所选 ${supplementBuyerCountText(snapshot.buyerCount, snapshot.unidentifiedCount)}`;
      confirmBtn.disabled = !snapshot.rowCount
        || Boolean(batch.submitting)
        || !resolveSupplementShop(batch.shop);
    }
    const selectAll = preview.querySelector("#supplementSelectAll");
    if (selectAll) {
      const totalEligible = countSupplementEligibleRows(batch);
      selectAll.checked = totalEligible > 0 && snapshot.rowCount === totalEligible;
      selectAll.indeterminate = snapshot.rowCount > 0 && snapshot.rowCount < totalEligible;
      selectAll.disabled = !totalEligible || Boolean(batch.submitting);
    }
  }

  function updateSupplementGroupDisplay(batch, group) {
    const preview = $("supplementLookupPreview");
    if (!preview || !group) return;
    const state = supplementGroupState(group, supplementRenderContext(batch));
    const totals = supplementGroupTotals(group);
    const newTotals = supplementGroupTotals(group, state.newMembers);
    const displayTotals = state.mixed && !state.conflict ? newTotals : totals;
    const row = preview.querySelector(`[data-supplement-group-key="${group.key}"]`);
    if (row) {
      if (typeof row.setAttribute === "function") {
        row.setAttribute("data-supplement-group-amount", displayTotals.amountMissing ? "" : String(displayTotals.amount));
        row.setAttribute("data-supplement-group-units", displayTotals.unitsMissing ? "" : String(displayTotals.units));
        row.setAttribute("data-supplement-group-all-amount", totals.amountMissing ? "" : String(totals.amount));
        row.setAttribute("data-supplement-group-all-units", totals.unitsMissing ? "" : String(totals.units));
        row.setAttribute("data-supplement-group-new-amount", newTotals.amountMissing ? "" : String(newTotals.amount));
        row.setAttribute("data-supplement-group-new-units", newTotals.unitsMissing ? "" : String(newTotals.units));
      }
      const amountEl = row.querySelector?.(".supplement-group-amount");
      if (amountEl) amountEl.textContent = displayTotals.amountMissing ? "—" : fmtCny(displayTotals.amount, 2);
      const unitsEl = row.querySelector?.(".supplement-group-units");
      if (unitsEl) unitsEl.textContent = displayTotals.unitsMissing ? "—" : `${fmtInt(displayTotals.units)} 件`;
      const hintEl = row.querySelector?.(".supplement-group-total-hint");
      if (hintEl) {
        hintEl.textContent = state.mixed && !state.conflict
          ? `待追加 ${state.newMembers.length} 个原单合计 ${newTotals.amountMissing ? "—" : fmtCny(newTotals.amount, 2)}；含已登记 ${state.registeredMembers.length} 个原单合计 ${totals.amountMissing ? "—" : fmtCny(totals.amount, 2)}`
          : `${group.members.length} 个原单合计`;
      }
    }
    group.members.forEach((member) => {
      const memberKey = `${member.entryIndex}-${member.itemIndex}`;
      const memberRow = preview.querySelector(`[data-supplement-group-member="${memberKey}"]`);
      if (!memberRow) return;
      const draft = member.entry?.drafts?.[member.itemIndex] || {};
      const amountValue = supplementDraftValue(draft, "amount", member.item?.amount == null ? "" : member.item.amount);
      const amountNum = Number(amountValue);
      const memberAmountEl = memberRow.querySelector?.(".supplement-group-member-amount");
      if (memberAmountEl) {
        memberAmountEl.textContent = String(amountValue).trim() !== "" && Number.isFinite(amountNum) && amountNum >= 0
          ? fmtCny(amountNum, 2) : "—";
      }
      const unitsValue = supplementDraftValue(draft, "units", member.item?.units == null ? "" : member.item.units);
      const unitsNum = Number(unitsValue);
      const memberUnitsEl = memberRow.querySelector?.(".supplement-group-member-units");
      if (memberUnitsEl) {
        memberUnitsEl.textContent = String(unitsValue).trim() !== "" && Number.isInteger(unitsNum) && unitsNum >= 1
          ? `${fmtInt(unitsNum)} 件` : "—";
      }
    });
  }

  function updateSupplementRowDisplay(batch, entry, itemIndex, draft) {
    const preview = $("supplementLookupPreview");
    if (!preview) return;
    const entryIndex = (batch?.entries || []).indexOf(entry);
    if (entryIndex < 0) return;
    const group = supplementMergeGroups(batch).groupByEntryItem.get(`${entryIndex}-${itemIndex}`);
    if (group) {
      updateSupplementGroupDisplay(batch, group);
      return;
    }
    const item = entry.items?.[itemIndex];
    const row = preview.querySelector(`[data-supplement-row="${entryIndex}-${itemIndex}"]`);
    if (!row || !item) return;
    const paidValue = supplementDraftValue(draft, "paid_at", item.paidAt || "");
    const amountValue = supplementDraftValue(draft, "amount", item.amount == null ? "" : item.amount);
    const unitsValue = supplementDraftValue(draft, "units", item.units == null ? "" : item.units);
    const timeEl = row.querySelector?.(".supplement-order-time");
    if (timeEl) timeEl.textContent = supplementOrderTimeText(paidValue);
    const amountEl = row.querySelector?.(".supplement-amount");
    const amountNum = Number(amountValue);
    if (amountEl) {
      amountEl.textContent = String(amountValue).trim() !== "" && Number.isFinite(amountNum) && amountNum >= 0
        ? fmtCny(amountNum, 2) : "—";
    }
    const unitsEl = row.querySelector?.(".supplement-units");
    const unitsNum = Number(unitsValue);
    if (unitsEl) {
      unitsEl.textContent = String(unitsValue).trim() !== "" && Number.isInteger(unitsNum) && unitsNum >= 1
        ? `${fmtInt(unitsNum)} 件` : "—";
    }
  }

  function supplementOrderTimeText(paidAt) {
    const normalized = normalizeSupplementPaidAt(paidAt);
    if (!normalized) return "付款时间缺失";
    return `${normalized.slice(5, 10)} ${normalized.slice(11, 16)}`;
  }

  function renderSupplementDetailRow(entry, entryIndex, item, itemIndex, draft) {
    const key = `${entryIndex}-${itemIndex}`;
    const paidValue = supplementDraftValue(draft, "paid_at", item?.paidAt || "");
    const amountValue = supplementDraftValue(draft, "amount", item?.amount == null ? "" : item.amount);
    const unitsValue = supplementDraftValue(draft, "units", item?.units == null ? "" : item.units);
    const buyersValue = supplementDraftValue(draft, "buyers", "1");
    const uvValue = supplementDraftValue(draft, "uv", "1");
    const missing = [];
    if (!normalizeSupplementPaidAt(paidValue)) missing.push("付款时间缺失或无效，请手填（不使用创建时间代替付款）");
    const amountNum = Number(amountValue);
    if (String(amountValue).trim() === "" || !Number.isFinite(amountNum) || amountNum < 0) missing.push("成交金额缺失或无效，请手填");
    const unitsNum = Number(unitsValue);
    if (String(unitsValue).trim() === "" || !Number.isInteger(unitsNum) || unitsNum < 1) missing.push("件数缺失或无效，请手填");
    return `<tr class="supplement-detail-row" data-supplement-detail="${key}">
      <td colspan="6">
        <div class="supplement-detail-grid">
          <label class="supplement-field">支付时间（北京时间）
            <input class="input" id="supplementDetail-${key}-paid_at" data-supplement-field="paid_at" data-supplement-row="${key}" type="datetime-local" step="60" value="${esc(normalizeSupplementPaidAt(paidValue))}" />
          </label>
          <label class="supplement-field">成交金额（元）
            <input class="input" id="supplementDetail-${key}-amount" data-supplement-field="amount" data-supplement-row="${key}" type="number" min="0" step="0.01" value="${esc(amountValue)}" />
          </label>
          <label class="supplement-field">件数
            <input class="input" id="supplementDetail-${key}-units" data-supplement-field="units" data-supplement-row="${key}" type="number" min="1" step="1" value="${esc(unitsValue)}" />
          </label>
          <label class="supplement-field">应扣买家数（0 或 1）
            <input class="input" id="supplementDetail-${key}-buyers" data-supplement-field="buyers" data-supplement-row="${key}" type="number" min="0" max="1" step="1" value="${esc(buyersValue)}" />
          </label>
          <label class="supplement-field">应扣访客数（0 或 1）
            <input class="input" id="supplementDetail-${key}-uv" data-supplement-field="uv" data-supplement-row="${key}" type="number" min="0" max="1" step="1" value="${esc(uvValue)}" />
          </label>
          <div class="supplement-detail-actions">
            <button type="button" class="btn btn-ghost" data-supplement-row-edit-toggle="${key}" aria-expanded="true">收起</button>
          </div>
        </div>
        ${missing.length ? `<div class="supplement-row-missing-hint">${esc(missing.join("；"))}</div>` : ""}
      </td>
    </tr>`;
  }

  function renderSupplementItemRow(entry, entryIndex, item, itemIndex, ctx) {
    const key = `${entryIndex}-${itemIndex}`;
    const itemId = String(item?.itemId ?? "").trim();
    const orderId = String(entry?.orderId ?? "");
    const draft = entry.drafts?.[itemIndex] || {};
    const fieldValue = (field, fallback) => supplementDraftValue(draft, field, fallback);
    const paidValue = fieldValue("paid_at", item?.paidAt || "");
    const amountValue = fieldValue("amount", item?.amount == null ? "" : item.amount);
    const unitsValue = fieldValue("units", item?.units == null ? "" : item.units);
    const channelValue = normalizeSupplementChannel(fieldValue("channel", "none"));
    const elig = supplementRowEligibility(entry, item, ctx);
    const lookupShop = String(entry?.shop || ctx.effectiveShop || "");
    const registered = elig.registered;
    const watched = elig.watched;
    const missingId = !itemId;
    const selectable = Boolean(ctx.canWrite) && entry?.status === "ready" && Boolean(itemId) && watched && !registered;
    let rowState = "ready";
    if (registered) rowState = "registered";
    else if (missingId) rowState = "missing";
    else if (!watched) rowState = "unwatched";
    const selected = Boolean(draft.selected) && selectable;
    const sameBuyerGroup = ctx.buyerGroups?.orderGroup?.get(orderId) || 0;
    const unidentifiedBuyer = entry?.status === "ready" && !supplementBuyerTagOf(entry);
    const submitting = Boolean(entry.submitting || entry.watchSubmitting || ctx.submitting);
    const rowClasses = ["supplement-result-row", `is-${rowState}`];
    if (selected) rowClasses.push("is-selected");
    if (sameBuyerGroup) rowClasses.push("is-same-buyer");
    if (unidentifiedBuyer) rowClasses.push("is-unidentified-buyer");
    const checkDisabled = elig.eligible ? "" : " disabled";
    const sameBuyerAttr = `${sameBuyerGroup ? ` data-supplement-same-buyer="1"` : ""}${unidentifiedBuyer ? ` data-supplement-unidentified="1"` : ""}`;

    const pictUrl = itemId ? (ctx.pictMap?.get(itemId) || "") : "";
    const thumbHtml = pictUrl
      ? `<button type="button" class="supplement-thumb-btn" data-supplement-image-zoom="${esc(pictUrl)}" data-supplement-image-title="${esc(item?.title || itemId)}" aria-label="放大商品图"><img class="supplement-thumb" src="${esc(pictUrl)}" referrerpolicy="no-referrer" alt="" loading="lazy" /></button>`
      : `<span class="supplement-thumb-placeholder" aria-label="暂无商品图">无图</span>`;

    const missingFields = [];
    if (!normalizeSupplementPaidAt(paidValue)) missingFields.push("付款时间缺失或无效，请手填（不使用创建时间代替付款）");
    const amountNum = Number(amountValue);
    if (String(amountValue).trim() === "" || !Number.isFinite(amountNum) || amountNum < 0) missingFields.push("成交金额缺失或无效，请手填");
    const unitsNum = Number(unitsValue);
    if (String(unitsValue).trim() === "" || !Number.isInteger(unitsNum) || unitsNum < 1) missingFields.push("件数缺失或无效，请手填");
    const missingHint = missingFields.length
      ? `<div class="supplement-row-missing-hint">${esc(missingFields.join("；"))}</div>` : "";
    const infoMissing = [];
    if (!item?.title) infoMissing.push("标题缺失");
    if (!item?.sku) infoMissing.push("SKU 缺失");
    const infoHint = infoMissing.length
      ? `<div class="supplement-row-missing-hint">${esc(infoMissing.join(" / "))}</div>` : "";
    const sameBuyerBadge = sameBuyerGroup
      ? `<span class="badge amber supplement-same-buyer-badge">疑似同一买家</span>` : "";
    const unidentifiedBadge = unidentifiedBuyer
      ? `<span class="badge amber supplement-unidentified-badge">未识别买家标识</span>
         <div class="supplement-unidentified-hint">未返回匿名买家标识，无法识别是否同人，按原单独立登记，不猜测合并。</div>` : "";
    const sourceBadge = entry?.source === "snapshot"
      ? `<span class="badge amber supplement-snapshot-badge">快照</span>` : "";

    let channelCell = "";
    if (registered) {
      const record = supplementRecordOf(lookupShop, itemId, orderId);
      const recordChannel = normalizeSupplementChannel(record?.channel);
      const editKey = elig.key;
      const editing = Boolean(ctx.channelEditKey) && ctx.channelEditKey === editKey;
      if (editing) {
        const editValue = normalizeSupplementChannel(ctx.channelDraft?.[editKey] ?? recordChannel);
        const disabled = (!ctx.canWrite || ctx.submitting) ? " disabled" : "";
        channelCell = `<div class="supplement-channel-editor" data-supplement-channel-editor="${esc(editKey)}">
          ${renderSupplementChannelButtons(editValue, { key: editKey, target: "registered", scope: "preview", disabled: !ctx.canWrite || ctx.submitting })}
          <button type="button" class="btn btn-primary supplement-channel-save" data-supplement-channel-save="1" data-supplement-channel-key="${esc(editKey)}" data-supplement-shop="${esc(lookupShop)}" data-supplement-item="${esc(itemId)}" data-supplement-order="${esc(orderId)}"${disabled}>保存渠道</button>
          <button type="button" class="btn btn-ghost" data-supplement-channel-cancel="${esc(editKey)}"${disabled}>取消</button>
        </div>`;
      } else {
        channelCell = `<div class="supplement-channel-static">
          <span class="supplement-channel-label is-${esc(recordChannel)}">${esc(supplementChannelLabel(recordChannel))}</span>
          <button type="button" class="supplement-link-btn" data-supplement-channel-edit="${esc(editKey)}" data-supplement-shop="${esc(lookupShop)}" data-supplement-item="${esc(itemId)}" data-supplement-order="${esc(orderId)}"${(!ctx.canWrite || ctx.submitting) ? " disabled" : ""}>修改渠道</button>
        </div>`;
      }
    } else {
      channelCell = renderSupplementChannelButtons(channelValue, {
        rowKey: key,
        target: "row",
        scope: "preview",
        disabled: !ctx.canWrite || ctx.submitting || missingId,
      });
    }

    let statusCell = "";
    if (registered) {
      statusCell = `<span class="supplement-status-text is-registered">已登记</span>`;
    } else if (missingId) {
      statusCell = `<span class="supplement-status-text is-missing">缺少商品 ID</span>`;
    } else if (!watched) {
      const watchError = entry.watchErrors?.[itemIndex] || "";
      statusCell = `<span class="supplement-status-text is-unwatched">未关注</span>
        <button type="button" class="btn btn-ghost supplement-watch-btn" id="supplementWatchAdd-${key}" data-supplement-watch-add="${key}"${(!ctx.canWrite || submitting) ? " disabled" : ""}>添加关注</button>
        ${watchError ? `<span class="supplement-form-error">${esc(watchError)}</span>` : ""}`;
    } else {
      const expanded = Boolean(draft.expanded);
      const rowError = entry.rowErrors?.[itemIndex] || "";
      statusCell = `<span class="supplement-status-text is-ready">可登记</span>
        <button type="button" class="supplement-link-btn" data-supplement-row-edit-toggle="${key}" aria-expanded="${expanded ? "true" : "false"}">${expanded ? "收起" : "修改明细"}</button>
        ${rowError ? `<span class="supplement-form-error">${esc(rowError)}</span>` : ""}`;
    }

    const amountValid = String(amountValue).trim() !== "" && Number.isFinite(Number(amountValue)) && Number(amountValue) >= 0;
    const unitsValid = String(unitsValue).trim() !== "" && Number.isInteger(Number(unitsValue)) && Number(unitsValue) >= 1;

    return `<tr class="${rowClasses.join(" ")}" data-supplement-row="${key}" data-supplement-order="${esc(orderId)}" data-supplement-item="${esc(itemId)}" data-supplement-row-state="${rowState}"${sameBuyerAttr}>
      <td class="supplement-cell-select" data-label="选择">
        <input type="checkbox" id="supplementRowSelect-${key}" class="supplement-row-check" data-supplement-row-select="${key}" aria-label="选择订单 ${esc(orderId)} 商品 ${esc(itemId || "缺失")}"${selected ? " checked" : ""}${checkDisabled} />
      </td>
      <td class="supplement-cell-product" data-label="商品 / 规格">
        <div class="supplement-product-main">
          ${thumbHtml}
          <div class="supplement-product-info">
            <div class="supplement-product-name">${esc(item?.title || "（标题缺失）")}</div>
            <div class="supplement-product-sku">${esc(item?.sku || "（SKU 缺失）")}</div>
            <div class="supplement-product-id">ID ${esc(itemId || "缺失")}</div>
            ${sameBuyerBadge}
            ${unidentifiedBadge}
            ${infoHint}
          </div>
        </div>
        ${missingId ? `<div class="supplement-row-missing-hint">缺少真实商品 ID，禁止按标题猜商品 ID</div>` : ""}
        ${missingHint}
      </td>
      <td class="supplement-cell-order" data-label="订单号 / 付款时间">
        <div class="supplement-order-id">${esc(orderId)}</div>
        <div class="supplement-order-time">${esc(supplementOrderTimeText(paidValue))}</div>
        ${sourceBadge}
      </td>
      <td class="supplement-cell-amount" data-label="实付 / 件数">
        <div class="supplement-amount">${amountValid ? fmtCny(Number(amountValue), 2) : "—"}</div>
        <div class="supplement-units">${unitsValid ? `${fmtInt(Number(unitsValue))} 件` : "—"}</div>
      </td>
      <td class="supplement-cell-channel" data-label="成交渠道">${channelCell}</td>
      <td class="supplement-cell-status" data-label="登记状态">${statusCell}</td>
    </tr>`;
  }

  function renderSupplementGroupRow(group, ctx) {
    const { leader } = group;
    const key = group.key;
    const leaderDraft = supplementDraftFor(leader.entry, leader.itemIndex);
    const state = supplementGroupState(group, ctx);
    const selectionState = supplementGroupState(group, { ...ctx, submitting: false });
    const totals = supplementGroupTotals(group);
    const newTotals = supplementGroupTotals(group, state.newMembers);
    const displayTotals = state.mixed && !state.conflict ? newTotals : totals;
    const itemId = group.itemId;
    const orderIds = group.members.map((member) => member.orderId).filter(Boolean);
    const count = group.members.length;
    const channelValue = normalizeSupplementChannel(supplementDraftValue(leaderDraft, "channel", "none"));
    const selected = Boolean(leaderDraft.selected) && selectionState.selectable;
    const checkDisabled = (!selectionState.selectable || Boolean(ctx.submitting)) ? " disabled" : "";
    const expanded = Boolean(leaderDraft.expanded);
    const submitting = Boolean(leader.entry?.submitting || leader.entry?.watchSubmitting || ctx.submitting);
    const lookupShop = String(group.shop || ctx.effectiveShop || "");
    const rowState = state.conflict
      ? "conflict"
      : (state.allRegistered ? "registered" : (state.mixed ? "mixed" : (!state.watched ? "unwatched" : "ready")));
    const rowClasses = ["supplement-result-row", "supplement-group-row", `is-${rowState}`, "is-same-buyer"];
    if (selected) rowClasses.push("is-selected");
    if (state.conflict) rowClasses.push("is-conflict");
    const groupError = group.members
      .map((member) => member.entry?.rowErrors?.[member.itemIndex] || "")
      .find(Boolean) || "";
    const watchError = group.members
      .map((member) => member.entry?.watchErrors?.[member.itemIndex] || "")
      .find(Boolean) || "";
    const pictUrl = itemId ? (ctx.pictMap?.get(itemId) || "") : "";
    const thumbHtml = pictUrl
      ? `<button type="button" class="supplement-thumb-btn" data-supplement-image-zoom="${esc(pictUrl)}" data-supplement-image-title="${esc(leader.item?.title || itemId)}" aria-label="放大商品图"><img class="supplement-thumb" src="${esc(pictUrl)}" referrerpolicy="no-referrer" alt="" loading="lazy" /></button>`
      : `<span class="supplement-thumb-placeholder" aria-label="暂无商品图">无图</span>`;
    const infoMissing = [];
    if (!leader.item?.title) infoMissing.push("标题缺失");
    if (!leader.item?.sku) infoMissing.push("SKU 缺失");
    const infoHint = infoMissing.length
      ? `<div class="supplement-row-missing-hint">${esc(infoMissing.join(" / "))}</div>` : "";
    const conflictHint = state.conflict
      ? `<div class="supplement-group-conflict-hint" role="alert">同人同日同品已存在 ${state.registeredUnitCount} 个独立合并组，禁止自动合并；请先核对已登记记录，避免重复计买家。</div>`
      : "";
    const mixedHint = state.mixed && !state.conflict
      ? `<div class="supplement-group-mixed-hint" role="note">含已登记原单：已登记 ${state.registeredMembers.length} 单、未登记 ${state.newMembers.length} 单，请核对后仅登记未登记原单；将追加到已登记合并组，继承渠道与买家/访客，不重复计买家。</div>`
      : "";
    const sourceBadge = leader.entry?.source === "snapshot"
      ? `<span class="badge amber supplement-snapshot-badge">快照</span>` : "";

    let channelCell = "";
    if (state.allRegistered && !state.conflict) {
      const record = supplementRecordOf(lookupShop, itemId, leader.orderId);
      const recordChannel = normalizeSupplementChannel(record?.channel);
      const editKey = supplementRegisteredKey(lookupShop, itemId, leader.orderId);
      const editing = Boolean(ctx.channelEditKey) && ctx.channelEditKey === editKey;
      if (editing) {
        const editValue = normalizeSupplementChannel(ctx.channelDraft?.[editKey] ?? recordChannel);
        const disabled = (!ctx.canWrite || ctx.submitting) ? " disabled" : "";
        channelCell = `<div class="supplement-channel-editor" data-supplement-channel-editor="${esc(editKey)}">
          ${renderSupplementChannelButtons(editValue, { key: editKey, target: "registered", scope: "preview", disabled: !ctx.canWrite || ctx.submitting })}
          <button type="button" class="btn btn-primary supplement-channel-save" data-supplement-channel-save="1" data-supplement-channel-key="${esc(editKey)}" data-supplement-shop="${esc(lookupShop)}" data-supplement-item="${esc(itemId)}" data-supplement-order="${esc(leader.orderId)}" data-supplement-group-save="1"${disabled}>保存整组渠道</button>
          <button type="button" class="btn btn-ghost" data-supplement-channel-cancel="${esc(editKey)}"${disabled}>取消</button>
        </div>`;
      } else {
        channelCell = `<div class="supplement-channel-static">
          <span class="supplement-channel-label is-${esc(recordChannel)}">${esc(supplementChannelLabel(recordChannel))}</span>
          <button type="button" class="supplement-link-btn" data-supplement-channel-edit="${esc(editKey)}" data-supplement-shop="${esc(lookupShop)}" data-supplement-item="${esc(itemId)}" data-supplement-order="${esc(leader.orderId)}"${(!ctx.canWrite || ctx.submitting) ? " disabled" : ""}>修改整组渠道</button>
        </div>`;
      }
    } else if (state.conflict) {
      channelCell = `<div class="supplement-channel-static" data-supplement-group-conflict="1">
        <span class="supplement-channel-label is-none">多组冲突</span>
        <span class="supplement-channel-inherit-note">禁止自动合并，请核对</span>
      </div>`;
    } else if (state.mixed) {
      const inherited = normalizeSupplementChannel(state.inheritedChannel);
      channelCell = `<div class="supplement-channel-static" data-supplement-group-inherited-channel="${esc(inherited)}">
        <span class="supplement-channel-label is-${esc(inherited)}">${esc(supplementChannelLabel(inherited))}</span>
        <span class="supplement-channel-inherit-note">追加继承已登记原单渠道</span>
      </div>`;
    } else {
      channelCell = renderSupplementChannelButtons(channelValue, {
        rowKey: key,
        target: "row",
        scope: "preview",
        disabled: !ctx.canWrite || ctx.submitting,
      });
    }

    let statusCell = "";
    if (state.conflict) {
      statusCell = `<span class="supplement-status-text is-conflict">多组冲突，请核对</span>
        <button type="button" class="supplement-link-btn" data-supplement-row-edit-toggle="${key}" data-supplement-group-toggle="${key}" aria-expanded="${expanded ? "true" : "false"}">${expanded ? "收起原单" : "展开原单"}</button>
        ${groupError ? `<span class="supplement-form-error">${esc(groupError)}</span>` : ""}`;
    } else if (state.allRegistered) {
      statusCell = `<span class="supplement-status-text is-registered">已登记</span>
        <button type="button" class="supplement-link-btn" data-supplement-row-edit-toggle="${key}" data-supplement-group-toggle="${key}" aria-expanded="${expanded ? "true" : "false"}">${expanded ? "收起原单" : "查看原单"}</button>`;
    } else if (!state.watched) {
      statusCell = `<span class="supplement-status-text is-unwatched">未关注</span>
        <button type="button" class="btn btn-ghost supplement-watch-btn" id="supplementWatchAdd-${key}" data-supplement-watch-add="${key}"${(!ctx.canWrite || submitting) ? " disabled" : ""}>添加关注</button>
        <button type="button" class="supplement-link-btn" data-supplement-row-edit-toggle="${key}" data-supplement-group-toggle="${key}" aria-expanded="${expanded ? "true" : "false"}">${expanded ? "收起原单" : "展开原单"}</button>
        ${watchError ? `<span class="supplement-form-error">${esc(watchError)}</span>` : ""}`;
    } else {
      statusCell = `<span class="supplement-status-text ${state.mixed ? "is-mixed" : "is-ready"}">${state.mixed ? "含已登记原单" : "可登记"}</span>
        <button type="button" class="supplement-link-btn" data-supplement-row-edit-toggle="${key}" data-supplement-group-toggle="${key}" aria-expanded="${expanded ? "true" : "false"}">${expanded ? "收起原单" : "展开原单"}</button>
        ${groupError ? `<span class="supplement-form-error">${esc(groupError)}</span>` : ""}`;
    }

    const amountText = displayTotals.amountMissing ? "—" : fmtCny(displayTotals.amount, 2);
    const unitsText = displayTotals.unitsMissing ? "—" : `${fmtInt(displayTotals.units)} 件`;
    const totalHint = state.mixed && !state.conflict
      ? `待追加 ${state.newMembers.length} 个原单合计 ${newTotals.amountMissing ? "—" : fmtCny(newTotals.amount, 2)}；含已登记 ${state.registeredMembers.length} 个原单合计 ${totals.amountMissing ? "—" : fmtCny(totals.amount, 2)}`
      : `${count} 个原单合计`;
    const mixedBadge = state.conflict
      ? `<span class="badge amber supplement-group-conflict-badge">多组冲突，禁止自动合并</span>`
      : (state.mixed ? `<span class="badge amber supplement-group-mixed-badge">含已登记原单，将追加登记</span>` : "");
    const mixedAttrs = `${state.mixed && !state.conflict ? ` data-supplement-group-mixed="1" data-supplement-group-anchor="${esc(state.anchorMember?.orderId || "")}"` : ""}${state.conflict ? ` data-supplement-group-conflict="1"` : ""}`;
    return `<tr class="${rowClasses.join(" ")}" data-supplement-row="${key}" data-supplement-order="${esc(leader.orderId)}" data-supplement-item="${esc(itemId)}" data-supplement-row-state="${rowState}" data-supplement-same-buyer="1" data-supplement-group-row="1" data-supplement-group-key="${key}" data-supplement-group-count="${count}" data-supplement-group-orders="${esc(orderIds.join(","))}" data-supplement-group-date="${esc(group.date)}" data-supplement-group-amount="${esc(displayTotals.amountMissing ? "" : String(displayTotals.amount))}" data-supplement-group-units="${esc(displayTotals.unitsMissing ? "" : String(displayTotals.units))}" data-supplement-group-all-amount="${esc(totals.amountMissing ? "" : String(totals.amount))}" data-supplement-group-all-units="${esc(totals.unitsMissing ? "" : String(totals.units))}" data-supplement-group-new-amount="${esc(newTotals.amountMissing ? "" : String(newTotals.amount))}" data-supplement-group-new-units="${esc(newTotals.unitsMissing ? "" : String(newTotals.units))}"${mixedAttrs}>
      <td class="supplement-cell-select" data-label="选择">
        <input type="checkbox" id="supplementRowSelect-${key}" class="supplement-row-check" data-supplement-row-select="${key}" aria-label="选择合并订单 ${esc(orderIds.join("、"))} 商品 ${esc(itemId)}"${selected ? " checked" : ""}${checkDisabled} />
      </td>
      <td class="supplement-cell-product" data-label="商品 / 规格">
        <div class="supplement-product-main">
          ${thumbHtml}
          <div class="supplement-product-info">
            <div class="supplement-product-name">${esc(leader.item?.title || "（标题缺失）")}</div>
            <div class="supplement-product-sku">${esc(leader.item?.sku || "（SKU 缺失）")}</div>
            <div class="supplement-product-id">ID ${esc(itemId)}</div>
            <span class="badge blue supplement-group-badge">同人同日同品 · 合并 ${count} 单</span>
            ${mixedBadge}
            ${infoHint}
          </div>
        </div>
        ${conflictHint}
        ${mixedHint}
      </td>
      <td class="supplement-cell-order" data-label="订单号 / 付款时间">
        <div class="supplement-order-id">${esc(leader.orderId)} 等 ${count} 单</div>
        <div class="supplement-order-time">${esc(supplementOrderTimeText(leader.paidAt))} 起</div>
        <div class="supplement-group-order-hint">同人同日同品合并 ${orderIds.length} 个原单，展开查看全部单号与时间</div>
        ${sourceBadge}
      </td>
      <td class="supplement-cell-amount" data-label="实付 / 件数">
        <div class="supplement-amount supplement-group-amount">${esc(amountText)}</div>
        <div class="supplement-units supplement-group-units">${esc(unitsText)}</div>
        <div class="supplement-group-total-hint">${esc(totalHint)}</div>
      </td>
      <td class="supplement-cell-channel" data-label="成交渠道">${channelCell}</td>
      <td class="supplement-cell-status" data-label="登记状态">${statusCell}</td>
    </tr>`;
  }

  function renderSupplementGroupDetailRow(group, groupState, ctx) {
    const key = group.key;
    const leaderDraft = supplementDraftFor(group.leader.entry, group.leader.itemIndex);
    const inherited = groupState.mixed || groupState.conflict;
    const buyersValue = inherited
      ? String(groupState.inheritedBuyers)
      : supplementDraftValue(leaderDraft, "buyers", "1");
    const uvValue = inherited
      ? String(groupState.inheritedUv)
      : supplementDraftValue(leaderDraft, "uv", "1");
    const groupSettingsDisabled = inherited ? " disabled" : "";
    const groupSettingsNote = groupState.conflict
      ? `检测到 ${groupState.registeredUnitCount} 个独立合并组，禁止自动合并；请先核对已登记记录。`
      : groupState.mixed
        ? `含已登记原单：追加时继承已登记渠道与买家/访客（买家 ${groupState.inheritedBuyers} / 访客 ${groupState.inheritedUv}），不重复计人；上方仅提交未登记原单。`
        : "默认买家、访客各 1，可整组修改；首单计入买家/访客，其余原单为 0；渠道在上方整组选择一次。";
    const memberRows = group.members.map((member) => {
      const memberKey = `${member.entryIndex}-${member.itemIndex}`;
      const memberDraft = supplementDraftFor(member.entry, member.itemIndex);
      const memberState = groupState.members.find((candidate) => (
        candidate.entryIndex === member.entryIndex && candidate.itemIndex === member.itemIndex
      )) || { registered: false };
      const paidValue = normalizeSupplementPaidAt(
        supplementDraftValue(memberDraft, "paid_at", member.item?.paidAt || ""),
      ) || normalizeSupplementPaidAt(member.item?.paidAt || "");
      const amountValue = supplementDraftValue(memberDraft, "amount", member.item?.amount == null ? "" : member.item.amount);
      const unitsValue = supplementDraftValue(memberDraft, "units", member.item?.units == null ? "" : member.item.units);
      const disabled = memberState.registered ? " disabled" : "";
      const amountNum = Number(amountValue);
      const unitsNum = Number(unitsValue);
      const memberAmountText = String(amountValue).trim() !== "" && Number.isFinite(amountNum) && amountNum >= 0
        ? fmtCny(amountNum, 2) : "—";
      const memberUnitsText = String(unitsValue).trim() !== "" && Number.isInteger(unitsNum) && unitsNum >= 1
        ? `${fmtInt(unitsNum)} 件` : "—";
      return `<div class="supplement-group-member" data-supplement-group-member="${memberKey}" data-supplement-group-member-order="${esc(member.orderId)}" data-supplement-group-member-state="${memberState.registered ? "registered" : "new"}">
        <div class="supplement-group-member-head">
          <strong class="supplement-group-member-order-id">${esc(member.orderId)}</strong>
          <span class="supplement-group-member-time">${esc(supplementOrderTimeText(paidValue))}</span>
          ${memberState.registered
            ? `<span class="badge supplement-group-member-badge">已登记，不重复扣</span>`
            : `<span class="badge blue supplement-group-member-badge">${groupState.mixed ? "未登记，将追加到已登记组（不重复计人）" : "未登记，将合并登记"}</span>`}
        </div>
        <div class="supplement-group-member-fields">
          <label class="supplement-field">成交金额（元）
            <input class="input" id="supplementDetail-${memberKey}-amount" data-supplement-field="amount" data-supplement-row="${memberKey}" type="number" min="0" step="0.01" value="${esc(amountValue)}"${disabled} />
          </label>
          <label class="supplement-field">件数
            <input class="input" id="supplementDetail-${memberKey}-units" data-supplement-field="units" data-supplement-row="${memberKey}" type="number" min="1" step="1" value="${esc(unitsValue)}"${disabled} />
          </label>
          <span class="supplement-group-member-amount">${esc(memberAmountText)}</span>
          <span class="supplement-group-member-units">${esc(memberUnitsText)}</span>
        </div>
      </div>`;
    }).join("");
    return `<tr class="supplement-detail-row supplement-group-detail-row" data-supplement-detail="${key}" data-supplement-group-detail="${key}">
      <td colspan="6">
        <div class="supplement-group-detail">
          <div class="supplement-group-settings">
            <label class="supplement-field">整组应扣买家数（0 或 1）
              <input class="input" id="supplementGroupBuyers-${key}" data-supplement-group-field="buyers" data-supplement-group-key="${key}" type="number" min="0" max="1" step="1" value="${esc(buyersValue)}"${groupSettingsDisabled} />
            </label>
            <label class="supplement-field">整组应扣访客数（0 或 1）
              <input class="input" id="supplementGroupUv-${key}" data-supplement-group-field="uv" data-supplement-group-key="${key}" type="number" min="0" max="1" step="1" value="${esc(uvValue)}"${groupSettingsDisabled} />
            </label>
            <span class="card-sub supplement-group-settings-note">${esc(groupSettingsNote)}</span>
          </div>
          <div class="supplement-group-members">${memberRows}</div>
        </div>
      </td>
    </tr>`;
  }

  function renderSupplementOrderStateRow(entry, entryIndex) {
    const orderId = String(entry?.orderId ?? "");
    const sourceBadge = entry?.source === "snapshot"
      ? `<span class="badge amber supplement-snapshot-badge">快照</span>` : "";
    if (!entry || entry.status === "pending" || entry.status === "loading") {
      const loading = entry?.status === "loading";
      return `<tr class="supplement-result-row ${loading ? "is-loading" : "is-pending"}" data-supplement-entry="${entryIndex}" data-supplement-order="${esc(orderId)}" data-supplement-row-state="${loading ? "loading" : "pending"}">
        <td class="supplement-cell-select" data-label="选择"><input type="checkbox" disabled aria-label="不可选择" /></td>
        <td class="supplement-cell-product" data-label="商品 / 规格" colspan="4">${loading ? `正在只读查询千牛订单 <code>${esc(orderId)}</code>…（不会自动登记补单）` : `等待查询 <code>${esc(orderId)}</code>…（不会自动登记补单）`}</td>
        <td class="supplement-cell-status" data-label="登记状态"><span class="supplement-status-text is-loading">${loading ? "查询中" : "待查询"}</span></td>
      </tr>`;
    }
    const failed = entry.status === "error";
    const message = failed
      ? (entry.error || "查询千牛订单失败")
      : `千牛未返回订单信息（未查询到订单 ${orderId} 的商品明细）`;
    return `<tr class="supplement-result-row ${failed ? "is-failed" : "is-empty"}" data-supplement-entry="${entryIndex}" data-supplement-order="${esc(orderId)}" data-supplement-row-state="${failed ? "error" : "empty"}">
      <td class="supplement-cell-select" data-label="选择"><input type="checkbox" disabled aria-label="不可选择" /></td>
      <td class="supplement-cell-product" data-label="商品 / 规格"><span class="supplement-failed-label">${failed ? "查询失败" : "无结果"}</span></td>
      <td class="supplement-cell-order" data-label="订单号 / 付款时间"><div class="supplement-order-id">${esc(orderId)}</div>${sourceBadge}</td>
      <td class="supplement-cell-amount" data-label="说明" colspan="2"><div class="supplement-failed-message">${esc(message)}</div></td>
      <td class="supplement-cell-status" data-label="登记状态">
        <button type="button" class="supplement-link-btn" id="supplementRetry-${entryIndex}" data-supplement-retry="${esc(orderId)}">重新查询</button>
      </td>
    </tr>`;
  }

  function renderSupplementSameBuyerNotice(groups, mergeGroups = null) {
    if (!groups || !Array.isArray(groups.groups) || !groups.groups.length) return "";
    const orderText = groups.groups.map((group) => group.orderIds.join("、")).join("；");
    const mergedCount = Array.isArray(mergeGroups?.groups) ? mergeGroups.groups.length : 0;
    const mergeHint = mergedCount
      ? ` 已识别 ${mergedCount} 组同人同日同商品订单，已折叠为一行一单，确认后才会按合并单写入。`
      : "";
    return `<div id="supplementSameBuyerNotice" class="supplement-same-buyer-notice" role="note">
      <strong class="supplement-same-buyer-title">疑似同一买家</strong>
      <span class="supplement-same-buyer-hint">订单 ${esc(orderText)} 的匿名买家标记相同，请核对同日同商品的买家/访客是否需要分别扣减（不会自动扣减或修改默认人数）。${mergeHint} 同一买家跨商品/多原单只计 1 个买家下单，商品明细、原单与金额件数分别累计。</span>
    </div>`;
  }

  function renderSupplementResultsHtml(batch) {
    const entries = Array.isArray(batch?.entries) ? batch.entries : [];
    if (!entries.length) return "";
    if (batch.error) {
      return `<div class="supplement-preview-empty supplement-preview-error" role="alert">${esc(batch.error)}</div>`;
    }
    const ctx = supplementRenderContext(batch);
    const counts = supplementBatchCounts(batch);
    let readyCount = 0;
    let registeredCount = 0;
    const rows = [];
    entries.forEach((entry, entryIndex) => {
      if (!entry || !entry.status || entry.status === "pending" || entry.status === "loading" || entry.status === "error" || entry.status === "empty") {
        rows.push(renderSupplementOrderStateRow(entry, entryIndex));
        return;
      }
      const items = Array.isArray(entry.items) ? entry.items : [];
      if (!items.length) {
        rows.push(renderSupplementOrderStateRow({ ...entry, status: "empty" }, entryIndex));
        return;
      }
      items.forEach((item, itemIndex) => {
        const key = `${entryIndex}-${itemIndex}`;
        const group = ctx.mergeGroups?.groupByEntryItem?.get(key);
        if (group) {
          if (group.leader.entryIndex !== entryIndex || group.leader.itemIndex !== itemIndex) return;
          const groupState = supplementGroupState(group, { ...ctx, submitting: false });
          if (groupState.allRegistered) registeredCount += 1;
          else if (groupState.selectable) readyCount += 1;
          rows.push(renderSupplementGroupRow(group, ctx));
          const leaderDraft = supplementDraftFor(group.leader.entry, group.leader.itemIndex);
          if (leaderDraft.expanded) {
            rows.push(renderSupplementGroupDetailRow(group, groupState, ctx));
          }
          return;
        }
        const elig = supplementRowEligibility(entry, item, { ...ctx, submitting: false });
        if (elig.registered) registeredCount += 1;
        else if (elig.eligible) readyCount += 1;
        rows.push(renderSupplementItemRow(entry, entryIndex, item, itemIndex, ctx));
        const draft = entry.drafts?.[itemIndex] || {};
        if (draft.expanded && elig.eligible) {
          rows.push(renderSupplementDetailRow(entry, entryIndex, item, itemIndex, draft));
        }
      });
    });
    const progress = supplementBatchProgressText(batch);
    const buyerStats = supplementBatchBuyerStats(batch);
    const sameBuyerNotice = renderSupplementSameBuyerNotice(ctx.buyerGroups, ctx.mergeGroups);
    const unidentifiedNotice = buyerStats.unidentifiedCount
      ? `<div id="supplementUnidentifiedNotice" class="supplement-unidentified-notice" role="note">
          <strong class="supplement-unidentified-title">未识别买家标识</strong>
          <span class="supplement-unidentified-text">另有 ${buyerStats.unidentifiedCount} 笔未识别，无法确认是否同一买家；按原单独立登记，不猜测合并。</span>
        </div>`
      : "";
    const snapshotEntry = entries.find((entry) => entry?.source === "snapshot");
    const snapshotNote = snapshotEntry
      ? `<div class="supplement-snapshot-note"><span class="badge amber">快照非实时</span> 快照解析结果仅用于预览，勾选并确认后才会写入补单${snapshotEntry.snapshotFileName ? `（${esc(snapshotEntry.snapshotFileName)}）` : ""}。</div>`
      : "";
    const loadingCount = counts.total - counts.done;
    return `
      <div class="supplement-results-head">
        <div class="supplement-results-title">本次查询 <strong id="supplementBatchTotal">${counts.total}</strong> 笔原单 · <strong id="supplementBuyerTotal">${buyerStats.buyerCount}</strong> 个买家下单${buyerStats.unidentifiedCount ? `（另有 ${buyerStats.unidentifiedCount} 笔未识别）` : ""} · <strong id="supplementDetailTotal">${buyerStats.detailCount}</strong> 个商品明细</div>
        <div class="supplement-status-pills">
          <span class="supplement-pill is-ready" id="supplementCountReady">可登记 ${readyCount}</span>
          <span class="supplement-pill is-registered" id="supplementCountRegistered">已登记 ${registeredCount}</span>
          <span class="supplement-pill is-failed" id="supplementCountFailed">查询失败 ${counts.failed}</span>
          ${counts.empty ? `<span class="supplement-pill is-empty" id="supplementCountEmpty">无结果 ${counts.empty}</span>` : ""}
          ${loadingCount > 0 ? `<span class="supplement-pill is-loading">查询中 ${loadingCount}</span>` : ""}
        </div>
        <div class="supplement-results-hint">点击商品图可放大 · 渠道单选</div>
      </div>
      ${progress ? `<div id="supplementBatchProgress" class="supplement-batch-progress" role="status">${esc(progress)}</div>` : ""}
      ${sameBuyerNotice}
      ${unidentifiedNotice}
      ${snapshotNote}
      <div class="supplement-results-table-wrap">
        <table class="supplement-results-table">
          <thead><tr>
            <th class="supplement-col-select"><input type="checkbox" id="supplementSelectAll" data-supplement-select-all aria-label="全选可登记项" /></th>
            <th>商品 / 规格</th>
            <th>订单号 / 付款时间</th>
            <th class="num">实付 / 件数</th>
            <th>成交渠道</th>
            <th>登记状态</th>
          </tr></thead>
          <tbody>
            ${rows.join("")}
          </tbody>
        </table>
      </div>
      <div class="supplement-batch-footer" id="supplementBatchFooter">
        <div class="supplement-footer-left">
          <strong id="supplementSelectedSummary" class="supplement-footer-selected" data-supplement-order-count="0" data-supplement-buyer-count="0" data-supplement-unidentified-count="0" data-supplement-original-count="0" data-supplement-row-count="0" data-supplement-detail-count="0">已选 0 个买家下单 / 0 个原单 / 0 个商品明细 / 0 件</strong>
          <span id="supplementSelectedChannels" class="supplement-footer-channels" title="渠道按商品行统计" data-supplement-count-basis="item"></span>
        </div>
        <div class="supplement-footer-right">
          <span class="supplement-footer-total">合计扣减 <strong id="supplementSelectedAmount">¥0.00</strong></span>
          <button type="button" id="supplementBatchConfirmBtn" class="btn btn-primary supplement-confirm-btn" data-supplement-batch-confirm disabled>确认登记所选 0 个买家下单</button>
        </div>
        <div id="supplementBatchConfirmError" class="supplement-footer-error" role="alert">${esc(batch.confirmError || "")}</div>
      </div>`;
  }

  function paintSupplementLookup() {
    ensureSupplementBatchShop();
    const batch = state.supplementsBatch;
    const preview = $("supplementLookupPreview");
    const statusEl = $("supplementLookupStatus");
    const errorEl = $("supplementLookupError");
    if (statusEl) statusEl.textContent = supplementBatchProgressText(batch);
    if (errorEl) errorEl.textContent = batch?.error || "";
    if (!preview) return;
    if (!batch || batch.error) {
      preview.innerHTML = batch?.error
        ? `<div class="supplement-preview-empty supplement-preview-error" role="alert">${esc(batch.error)}</div>`
        : "";
      return;
    }
    preview.innerHTML = renderSupplementResultsHtml(batch);
    if (preview.innerHTML) {
      bindSupplementPreviewEvents();
      updateSupplementSelectionSummary();
      // 测试环境不会从 innerHTML 反推 textContent；关键计数/错误同步写入节点，真实 DOM 等价。
      const counts = supplementBatchCounts(batch);
      const ctx = supplementRenderContext(batch);
      let readyCount = 0;
      let registeredCount = 0;
      (batch.entries || []).forEach((entry, entryIndex) => {
        if (!entry || entry.status !== "ready" || !Array.isArray(entry.items)) return;
        entry.items.forEach((item, itemIndex) => {
          const group = ctx.mergeGroups?.groupByEntryItem?.get(`${entryIndex}-${itemIndex}`);
          if (group) {
            if (group.leader.entryIndex !== entryIndex || group.leader.itemIndex !== itemIndex) return;
            const groupState = supplementGroupState(group, { ...ctx, submitting: false });
            if (groupState.allRegistered) registeredCount += 1;
            else if (groupState.selectable) readyCount += 1;
            return;
          }
          const elig = supplementRowEligibility(entry, item, { ...ctx, submitting: false });
          if (elig.registered) registeredCount += 1;
          else if (elig.eligible) readyCount += 1;
        });
      });
      const setText = (selector, text) => {
        const el = preview.querySelector(selector);
        if (el) el.textContent = text;
      };
      const buyerStats = supplementBatchBuyerStats(batch);
      setText("#supplementBatchTotal", String(counts.total));
      setText("#supplementBuyerTotal", String(buyerStats.buyerCount));
      setText("#supplementDetailTotal", String(buyerStats.detailCount));
      const unidentifiedText = preview.querySelector("#supplementUnidentifiedNotice .supplement-unidentified-text");
      if (unidentifiedText && buyerStats.unidentifiedCount) {
        unidentifiedText.textContent = `另有 ${buyerStats.unidentifiedCount} 笔未识别，无法确认是否同一买家；按原单独立登记，不猜测合并。`;
      }
      setText("#supplementCountReady", `可登记 ${readyCount}`);
      setText("#supplementCountRegistered", `已登记 ${registeredCount}`);
      setText("#supplementCountFailed", `查询失败 ${counts.failed}`);
      if (counts.empty) setText("#supplementCountEmpty", `无结果 ${counts.empty}`);
      setText("#supplementBatchProgress", supplementBatchProgressText(batch));
      setText("#supplementBatchConfirmError", batch.confirmError || "");
    }
  }

  function bindSupplementPreviewEvents() {
    const preview = $("supplementLookupPreview");
    const batch = state.supplementsBatch;
    if (!preview || !batch) return;
    const selectAll = preview.querySelector("#supplementSelectAll");
    if (selectAll) {
      selectAll.addEventListener("change", () => {
        captureLookupDrafts();
        const checked = Boolean(selectAll.checked);
        const ctx = supplementRenderContext(batch);
        const countCtx = { ...ctx, submitting: false };
        const merge = ctx.mergeGroups;
        (batch.entries || []).forEach((entry, entryIndex) => {
          if (!entry || entry.status !== "ready" || !Array.isArray(entry.items)) return;
          entry.items.forEach((item, itemIndex) => {
            const key = `${entryIndex}-${itemIndex}`;
            const group = merge.groupByEntryItem.get(key);
            if (group) {
              if (group.leader.entryIndex !== entryIndex || group.leader.itemIndex !== itemIndex) return;
              const groupState = supplementGroupState(group, countCtx);
              supplementDraftFor(entry, itemIndex).selected = Boolean(
                checked && groupState.selectable && groupState.newMembers.length,
              );
              return;
            }
            const elig = supplementRowEligibility(entry, item, countCtx);
            supplementDraftFor(entry, itemIndex).selected = elig.eligible ? checked : false;
          });
        });
        paintSupplementLookup();
      });
    }
    preview.querySelectorAll("[data-supplement-row-select]").forEach((box) => {
      box.addEventListener("change", () => {
        const key = box.dataset.supplementRowSelect || "";
        const pos = parseSupplementRowKey(key);
        if (!pos) return;
        const [entryIndex, itemIndex] = pos;
        const entry = batch.entries?.[entryIndex];
        const item = entry?.items?.[itemIndex];
        const ctx = supplementRenderContext(batch);
        const group = ctx.mergeGroups?.groupByKey?.get(key);
        if (group) {
          const groupState = supplementGroupState(group, { ...ctx, submitting: false });
          if (!groupState.selectable) {
            box.checked = false;
            updateSupplementSelectionSummary();
            return;
          }
          captureLookupDrafts();
          supplementDraftFor(group.leader.entry, group.leader.itemIndex).selected = Boolean(box.checked);
          paintSupplementLookup();
          return;
        }
        const elig = supplementRowEligibility(entry, item, ctx);
        if (!elig.eligible) {
          box.checked = false;
          updateSupplementSelectionSummary();
          return;
        }
        captureLookupDrafts();
        supplementDraftFor(entry, itemIndex).selected = Boolean(box.checked);
        paintSupplementLookup();
      });
    });
    preview.querySelectorAll("[data-supplement-channel-option]").forEach((btn) => {
      btn.addEventListener("click", () => handleSupplementChannelOptionClick(btn));
    });
    preview.querySelectorAll("[data-supplement-channel-edit]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const key = btn.dataset.supplementChannelEdit || "";
        if (!key) return;
        captureLookupDrafts();
        state.supplementsChannelEditKey = key;
        const record = supplementRecordOf(
          btn.dataset.supplementShop || "",
          btn.dataset.supplementItem || "",
          btn.dataset.supplementOrder || "",
        );
        state.supplementsChannelDraft = {
          ...(state.supplementsChannelDraft || {}),
          [key]: normalizeSupplementChannel(record?.channel),
        };
        paintSupplementLookup();
      });
    });
    preview.querySelectorAll("[data-supplement-channel-save]").forEach((btn) => {
      btn.addEventListener("click", async () => { await saveSupplementChannelFromButton(btn); });
    });
    preview.querySelectorAll("[data-supplement-channel-cancel]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const key = btn.dataset.supplementChannelCancel || "";
        if (key && state.supplementsChannelDraft) delete state.supplementsChannelDraft[key];
        state.supplementsChannelEditKey = "";
        paintSupplementLookup();
      });
    });
    preview.querySelectorAll("[data-supplement-row-edit-toggle]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const key = btn.dataset.supplementRowEditToggle || "";
        const pos = parseSupplementRowKey(key);
        if (!pos) return;
        const [entryIndex, itemIndex] = pos;
        const entry = batch.entries?.[entryIndex];
        if (!entry?.items?.[itemIndex]) return;
        captureLookupDrafts();
        const draft = supplementDraftFor(entry, itemIndex);
        draft.expanded = !draft.expanded;
        paintSupplementLookup();
      });
    });
    preview.querySelectorAll("[data-supplement-field]").forEach((input) => {
      const handler = () => {
        const key = input.dataset.supplementRow || "";
        const field = input.dataset.supplementField || "";
        const pos = parseSupplementRowKey(key);
        if (!pos || !field) return;
        const [entryIndex, itemIndex] = pos;
        const entry = batch.entries?.[entryIndex];
        if (!entry?.items?.[itemIndex]) return;
        const draft = supplementDraftFor(entry, itemIndex);
        draft[field] = String(input.value ?? "");
        updateSupplementSelectionSummary();
        updateSupplementRowDisplay(batch, entry, itemIndex, draft);
      };
      input.addEventListener("input", handler);
      input.addEventListener("change", handler);
    });
    preview.querySelectorAll("[data-supplement-group-field]").forEach((input) => {
      const handler = () => {
        const key = input.dataset.supplementGroupKey || "";
        const field = input.dataset.supplementGroupField || "";
        const pos = parseSupplementRowKey(key);
        if (!pos || !field) return;
        const [entryIndex, itemIndex] = pos;
        const entry = batch.entries?.[entryIndex];
        if (!entry?.items?.[itemIndex]) return;
        const draft = supplementDraftFor(entry, itemIndex);
        draft[field] = String(input.value ?? "");
        updateSupplementSelectionSummary();
        const group = supplementMergeGroups(batch).groupByKey.get(key);
        if (group) updateSupplementGroupDisplay(batch, group);
      };
      input.addEventListener("input", handler);
      input.addEventListener("change", handler);
    });
    preview.querySelectorAll("[data-supplement-watch-add]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await addSupplementWatchItem(btn.dataset.supplementWatchAdd || "");
      });
    });
    preview.querySelectorAll("[data-supplement-retry]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        await retrySupplementOrder(btn.dataset.supplementRetry || "");
      });
    });
    preview.querySelectorAll("[data-supplement-image-zoom]").forEach((btn) => {
      btn.addEventListener("click", () => {
        openSupplementImageDialog(btn.dataset.supplementImageZoom || "", btn.dataset.supplementImageTitle || "");
      });
    });
    const confirmBtn = preview.querySelector("#supplementBatchConfirmBtn");
    if (confirmBtn) confirmBtn.addEventListener("click", async () => { await confirmSupplementLookup(); });
  }

  function updateSupplementChannelGroupActive(btn, option) {
    const groupKey = btn.dataset.supplementChannelGroup || "";
    if (!groupKey) return;
    const root = $("viewRoot");
    const buttons = root && typeof root.querySelectorAll === "function"
      ? [...(root.querySelectorAll("[data-supplement-channel-option]") || [])]
      : [];
    buttons.forEach((candidate) => {
      if (candidate.dataset?.supplementChannelGroup !== groupKey) return;
      const active = normalizeSupplementChannel(candidate.dataset.supplementChannelOption) === option;
      candidate.classList?.toggle?.("is-active", active);
      if (typeof candidate.setAttribute === "function") candidate.setAttribute("aria-pressed", active ? "true" : "false");
    });
  }

  function handleSupplementChannelOptionClick(btn) {
    if (!btn || btn.disabled) return;
    const option = normalizeSupplementChannel(btn.dataset.supplementChannelOption);
    const rowKey = btn.dataset.supplementChannelRow || "";
    const target = btn.dataset.supplementChannelTarget || "";
    const scope = btn.dataset.supplementChannelScope || "";
    if (rowKey) {
      const batch = state.supplementsBatch;
      const pos = parseSupplementRowKey(rowKey);
      if (!batch || !pos) return;
      const [entryIndex, itemIndex] = pos;
      const entry = batch.entries?.[entryIndex];
      if (!entry?.items?.[itemIndex]) return;
      captureLookupDrafts();
      supplementDraftFor(entry, itemIndex).channel = option;
      paintSupplementLookup();
      return;
    }
    if (target === "registered") {
      const key = btn.dataset.supplementChannelKey || "";
      if (!key) return;
      state.supplementsChannelDraft = { ...(state.supplementsChannelDraft || {}), [key]: option };
      if (scope === "preview") paintSupplementLookup();
      else updateSupplementChannelGroupActive(btn, option);
      return;
    }
    if (target === "manual") {
      const hidden = $("supplementChannel");
      if (hidden) hidden.value = option;
      updateSupplementChannelGroupActive(btn, option);
    }
  }

  async function saveSupplementChannelFromButton(btn) {
    if (!resolveSupplementShop()) {
      showToast("当前没有可用店铺，无法修改成交渠道", "error");
      return;
    }
    const shop = btn.dataset.supplementShop || "";
    const itemId = btn.dataset.supplementItem || "";
    const orderId = btn.dataset.supplementOrder || "";
    const key = btn.dataset.supplementChannelKey || supplementRegisteredKey(shop, itemId, orderId);
    const effectiveShop = resolveSupplementShop(shop);
    if (!effectiveShop) {
      showToast("当前没有可用店铺，无法修改成交渠道", "error");
      return;
    }
    const record = supplementRecordOf(shop || effectiveShop, itemId, orderId);
    if (!record) {
      showToast("记录或店铺已变更，请刷新后重试", "error");
      return;
    }
    const originalChannel = normalizeSupplementChannel(record.channel);
    const nextChannel = normalizeSupplementChannel(state.supplementsChannelDraft?.[key] ?? originalChannel);
    if (nextChannel === originalChannel) {
      if (state.supplementsChannelDraft) delete state.supplementsChannelDraft[key];
      if (state.supplementsChannelEditKey === key) state.supplementsChannelEditKey = "";
      paintSupplementLookup();
      return;
    }
    const rowStillExists = () => (
      resolveSupplementShop() === String(shop || effectiveShop)
      && Boolean(supplementRecordOf(shop || effectiveShop, itemId, orderId))
    );
    const groupId = String(record.group_id ?? "").trim();
    const groupMembers = groupId
      ? (state.supplementsItems || []).filter((rec) => (
        String(rec.group_id ?? "").trim() === groupId
        && String(rec.shop ?? effectiveShop) === String(shop || effectiveShop)
      ))
      : [];
    const isGroup = groupMembers.length > 1;
    if (isGroup && typeof confirm === "function") {
      const orderText = groupMembers.map((rec) => String(rec.order_id ?? "")).join("、");
      if (!confirm(`确认修改整组合并订单（含 ${groupMembers.length} 个原单：${orderText}）的成交渠道为「${supplementChannelLabel(nextChannel)}」？`)) return;
    }
    btn.disabled = true;
    try {
      await setSupplementChannel(itemId, orderId, nextChannel, shop || effectiveShop, { stillCurrent: rowStillExists });
      if (rowStillExists()) {
        if (state.supplementsChannelDraft) delete state.supplementsChannelDraft[key];
        if (state.supplementsChannelEditKey === key) state.supplementsChannelEditKey = "";
        showToast(isGroup
          ? `已更新整组合并渠道：${supplementChannelLabel(nextChannel)}（${groupMembers.length} 个原单）`
          : `已更新成交渠道：${supplementChannelLabel(nextChannel)}`, "success");
        if ($("supplementLookupPreview")) paintSupplementLookup();
      }
    } catch (err) {
      const message = formatApiError(err, "保存成交渠道失败");
      if (resolveSupplementShop() === String(shop || effectiveShop)) {
        state.supplementsChannelDraft = { ...(state.supplementsChannelDraft || {}), [key]: originalChannel };
        showToast(message, "error");
        paintWatchedSupplements(state.supplementsItems || [], state.supplementsWatched || [], resolveSupplementShop());
      }
    }
  }

  function openSupplementImageDialog(url, title) {
    const safeUrl = supplementImageUrl(url);
    if (!safeUrl) return;
    const dialog = $("supplementImageDialog");
    const img = $("supplementImageDialogImg");
    const titleEl = $("supplementImageDialogTitle");
    if (!dialog || !img) return;
    img.src = safeUrl;
    img.alt = title ? `${title} 大图` : "商品大图";
    if (titleEl) titleEl.textContent = title || "商品图";
    dialog.classList?.remove?.("hidden");
    dialog.hidden = false;
  }

  function closeSupplementImageDialog() {
    const dialog = $("supplementImageDialog");
    const img = $("supplementImageDialogImg");
    const titleEl = $("supplementImageDialogTitle");
    if (dialog) {
      dialog.classList?.add?.("hidden");
      dialog.hidden = true;
    }
    if (img) img.src = "";
    if (titleEl) titleEl.textContent = "";
  }

  function setSupplementLookupError(message) {
    const rawInput = String($("supplementLookupOrderId")?.value ?? "");
    state.supplementsLookupInput = rawInput;
    const seq = ++state.supplementsLookupSeq;
    const shop = resolveSupplementShop();
    state.supplementsBatch = createSupplementBatch(shop, { seq, error: message });
    state.supplementsLookup = createSupplementLookupEntry("", shop, { seq, status: "idle" });
    paintSupplementLookup();
    return null;
  }

  async function lookupSupplementOrder() {
    const input = $("supplementLookupOrderId");
    const rawInput = String(input?.value ?? "");
    state.supplementsLookupInput = rawInput;
    updateSupplementOrderCount(rawInput);
    const requestedShop = resolveSupplementShop();
    if (!requestedShop) return setSupplementLookupError("当前没有可用店铺，无法查询千牛订单");
    const orderIds = parseSupplementOrderIds(rawInput);
    if (!orderIds.length) return setSupplementLookupError("请输入订单号");
    state.supplementsShop = requestedShop;
    const seq = ++state.supplementsLookupSeq;
    const batch = createSupplementBatch(requestedShop, { seq, input: rawInput });
    batch.entries = orderIds.map((orderId) => createSupplementLookupEntry(orderId, requestedShop, {
      seq,
      status: "pending",
      source: "live",
    }));
    batch.total = batch.entries.length;
    batch.running = true;
    state.supplementsBatch = batch;
    state.supplementsLookup = batch.entries[0];
    paintSupplementLookup();
    const results = [];
    let singleData = null;
    for (let index = 0; index < batch.entries.length; index += 1) {
      if (!batchStillCurrent(batch, seq)) {
        handleStaleSupplementBatch(batch);
        return null;
      }
      const currentRaw = String($("supplementLookupOrderId")?.value ?? "");
      if (currentRaw !== batch.input) {
        stopSupplementLookupTasks();
        paintSupplementLookup();
        return null;
      }
      const entry = batch.entries[index];
      entry.status = "loading";
      entry.error = "";
      entry.buyerTag = "";
      batch.currentOrderId = entry.orderId;
      paintSupplementLookup();
      try {
        const data = await postJson("/api/supplements/lookup", { shop: requestedShop, order_id: entry.orderId });
        if (!batchStillCurrent(batch, seq)) {
          handleStaleSupplementBatch(batch);
          return null;
        }
        if (String($("supplementLookupOrderId")?.value ?? "") !== batch.input) {
          stopSupplementLookupTasks();
          paintSupplementLookup();
          return null;
        }
        const items = normalizeSupplementLookupResponse(data, requestedShop, entry.orderId, "千牛");
        entry.items = items;
        entry.status = items.length ? "ready" : "empty";
        entry.error = "";
        entry.notice = "";
        entry.buyerTag = normalizeSupplementBuyerTag(data);
        singleData = supplementPublicLookupData(data);
        results.push({ orderId: entry.orderId, status: entry.status, items, data: supplementPublicLookupData(data) });
      } catch (err) {
        if (!batchStillCurrent(batch, seq)) {
          handleStaleSupplementBatch(batch);
          return null;
        }
        const message = formatApiError(err, "查询千牛订单失败");
        entry.items = [];
        entry.status = "error";
        entry.error = message;
        entry.notice = "";
        entry.buyerTag = "";
        results.push({ orderId: entry.orderId, status: "error", error: message });
      }
      batch.done = index + 1;
      paintSupplementLookup();
    }
    if (batchStillCurrent(batch, seq)) {
      batch.running = false;
      batch.currentOrderId = "";
      paintSupplementLookup();
    }
    if (orderIds.length === 1) return singleData;
    return results;
  }

  async function retrySupplementOrder(orderId) {
    const batch = state.supplementsBatch;
    const targetOrder = String(orderId ?? "").trim();
    if (!batch || !targetOrder) return null;
    const entry = (batch.entries || []).find((item) => item?.orderId === targetOrder);
    if (!entry) return null;
    if (batch.submitting || entry.status === "loading" || entry.status === "pending") return null;
    if (entry.source === "snapshot") return previewSupplementSnapshot();
    const effectiveShop = resolveSupplementShop(entry.shop || batch.shop || "");
    if (!effectiveShop) {
      entry.error = "当前没有可用店铺，无法查询千牛订单";
      paintSupplementLookup();
      return null;
    }
    if (!batchStillCurrent(batch, batch.seq)) return null;
    if (String($("supplementLookupOrderId")?.value ?? "") !== batch.input) {
      stopSupplementLookupTasks();
      paintSupplementLookup();
      return null;
    }
    captureLookupDrafts();
    entry.status = "loading";
    entry.error = "";
    entry.buyerTag = "";
    entry.rowErrors = {};
    batch.running = true;
    batch.currentOrderId = entry.orderId;
    paintSupplementLookup();
    const seq = batch.seq;
    try {
      const data = await postJson("/api/supplements/lookup", { shop: entry.shop || effectiveShop, order_id: entry.orderId });
      if (!batchStillCurrent(batch, seq)) {
        handleStaleSupplementBatch(batch);
        return null;
      }
      if (String($("supplementLookupOrderId")?.value ?? "") !== batch.input) {
        stopSupplementLookupTasks();
        paintSupplementLookup();
        return null;
      }
      const items = normalizeSupplementLookupResponse(data, entry.shop || effectiveShop, entry.orderId, "千牛");
      entry.items = items;
      entry.status = items.length ? "ready" : "empty";
      entry.error = "";
      entry.notice = "";
      entry.buyerTag = normalizeSupplementBuyerTag(data);
    } catch (err) {
      if (!batchStillCurrent(batch, seq)) {
        handleStaleSupplementBatch(batch);
        return null;
      }
      const message = formatApiError(err, "查询千牛订单失败");
      entry.items = [];
      entry.status = "error";
      entry.error = message;
      entry.notice = "";
      entry.buyerTag = "";
    }
    if (state.supplementsBatch === batch) {
      batch.running = false;
      batch.currentOrderId = "";
      paintSupplementLookup();
    }
    return entry.status;
  }

  function renderSupplementBookmarkletHtml() {
    const bookmarklet = state.supplementsBookmarklet || { status: "idle", value: "", error: "" };
    if (bookmarklet.status === "ready" && bookmarklet.value) {
      return `<div class="supplement-bookmarklet-head">
          <strong>千牛已卖出页面书签</strong>
          <button type="button" class="btn" id="supplementBookmarkletCopyBtn">复制书签脚本</button>
        </div>
        <textarea class="input supplement-bookmarklet-text" id="supplementBookmarkletText" readonly rows="3" aria-label="千牛页面导入书签脚本">${esc(bookmarklet.value)}</textarea>
        <div class="card-sub">复制整段 <code>javascript:</code> 脚本到浏览器书签网址；只在千牛已卖出订单页面点击时运行，本页不会执行。</div>`;
    }
    if (bookmarklet.status === "loading") {
      return `<div class="supplement-bookmarklet-head"><strong>千牛已卖出页面书签</strong><span class="card-sub">正在获取书签脚本…</span></div>`;
    }
    if (bookmarklet.status === "error") {
      return `<div class="supplement-bookmarklet-head"><strong>千牛已卖出页面书签</strong><button type="button" class="btn" id="supplementBookmarkletLoadBtn">重试获取</button></div>
        <div class="supplement-form-error" id="supplementBookmarkletError" role="alert">${esc(bookmarklet.error || "获取书签脚本失败")}</div>`;
    }
    return `<div class="supplement-bookmarklet-head"><strong>千牛已卖出页面书签</strong><button type="button" class="btn" id="supplementBookmarkletLoadBtn">获取书签脚本</button></div>`;
  }

  function paintSupplementBookmarklet() {
    const box = $("supplementBookmarkletBox");
    if (!box) return;
    box.innerHTML = renderSupplementBookmarkletHtml();
    box.querySelector("#supplementBookmarkletCopyBtn")?.addEventListener("click", async () => {
      const ok = await copyTextToClipboard(state.supplementsBookmarklet?.value || "");
      if (ok) showToast("书签脚本已复制，请粘贴到浏览器书签的网址栏", "success");
      else showToast("复制失败，请手动选中书签脚本文本复制", "error");
    });
    box.querySelector("#supplementBookmarkletLoadBtn")?.addEventListener("click", async () => {
      await loadSupplementBookmarklet(true);
    });
  }

  async function loadSupplementBookmarklet(force = false) {
    const current = state.supplementsBookmarklet || { status: "idle", value: "", error: "" };
    if (!force && (current.status === "ready" || current.status === "loading")) {
      return current.value || null;
    }
    const seq = ++state.supplementsBookmarkletSeq;
    state.supplementsBookmarklet = { ...current, status: "loading", error: "" };
    paintSupplementBookmarklet();
    try {
      const data = await api("/api/supplements/bookmarklet");
      if (seq !== state.supplementsBookmarkletSeq) return null;
      const value = typeof data?.bookmarklet === "string" ? data.bookmarklet.trim() : "";
      if (!value || !value.startsWith("javascript:")) {
        throw new Error("书签脚本格式异常，请稍后重试");
      }
      state.supplementsBookmarklet = { status: "ready", value, error: "" };
      paintSupplementBookmarklet();
      return value;
    } catch (err) {
      if (seq !== state.supplementsBookmarkletSeq) return null;
      state.supplementsBookmarklet = {
        status: "error",
        value: "",
        error: formatApiError(err, "获取书签脚本失败"),
      };
      paintSupplementBookmarklet();
      return null;
    }
  }

  async function previewSupplementSnapshot() {
    const orderInput = $("supplementImportOrderId");
    const mainInput = $("supplementLookupOrderId");
    const mainOrders = parseSupplementOrderIds(String(mainInput?.value ?? ""));
    const requestedOrder = String(orderInput?.value ?? "").trim()
      || (mainOrders.length === 1 ? mainOrders[0] : "");
    const fileInput = $("supplementImportFile");
    const file = fileInput?.files?.[0] || null;
    const errorEl = $("supplementImportError");
    const statusEl = $("supplementImportStatus");
    const setImportError = (message) => {
      if (errorEl) errorEl.textContent = message || "";
      if (statusEl) statusEl.textContent = "";
    };
    if (errorEl) errorEl.textContent = "";
    if (statusEl) statusEl.textContent = "";
    const requestedShop = resolveSupplementShop();
    if (!requestedShop) {
      setImportError("当前没有可用店铺，无法解析快照");
      return null;
    }
    if (!requestedOrder) {
      setImportError("请输入订单号");
      return null;
    }
    if (!file) {
      setImportError("请选择千牛导出的 JSON 快照文件");
      return null;
    }
    if (Number(file.size) > MAX_SUPPLEMENT_SNAPSHOT_BYTES) {
      setImportError("JSON 快照文件不能超过 1MB，请重新导出或选择正确文件");
      return null;
    }
    if (statusEl) statusEl.textContent = "正在读取 JSON 快照…";
    let rawText;
    try {
      rawText = await file.text();
    } catch (_) {
      setImportError("JSON 快照文件读取失败，请重新选择");
      return null;
    }
    let snapshot;
    try {
      snapshot = JSON.parse(String(rawText ?? "").replace(/^\uFEFF/, ""));
    } catch (_) {
      setImportError("JSON 快照文件格式无法识别，请重新导出");
      return null;
    }
    if (!snapshot || typeof snapshot !== "object" || Array.isArray(snapshot)) {
      setImportError("JSON 快照文件格式无法识别，请重新导出");
      return null;
    }
    const snapshotOrder = typeof snapshot.order_id === "string" ? snapshot.order_id.trim() : "";
    if (snapshotOrder && snapshotOrder !== requestedOrder) {
      setImportError("JSON 快照订单号与输入不一致，请确认订单号和文件");
      return null;
    }
    const snapshotShop = typeof snapshot.shop === "string" ? snapshot.shop.trim() : "";
    if (snapshotShop && snapshotShop !== requestedShop) {
      setImportError("JSON 快照属于其他店铺，与当前店铺不一致，请切换店铺后重试");
      return null;
    }
    const snapshotFileName = String(file.name || "");
    const snapshotCapturedAt = typeof snapshot.captured_at === "string" ? snapshot.captured_at : "";
    const mainOrdersBeforeSync = parseSupplementOrderIds(String(mainInput?.value ?? ""));
    const syncMain = mainOrdersBeforeSync.length <= 1;
    syncSupplementOrderInputs(requestedOrder, { syncMain });
    const seq = ++state.supplementsLookupSeq;
    const entry = createSupplementLookupEntry(requestedOrder, requestedShop, {
      seq,
      status: "loading",
      source: "snapshot",
      snapshotFileName,
      snapshotCapturedAt,
    });
    const batch = createSupplementBatch(requestedShop, { seq, input: requestedOrder });
    batch.entries = [entry];
    batch.total = 1;
    batch.running = true;
    batch.currentOrderId = requestedOrder;
    state.supplementsBatch = batch;
    state.supplementsLookup = entry;
    paintSupplementLookup();
    if (statusEl) statusEl.textContent = "正在解析快照（非实时）…";
    const snapshotStillCurrent = () => {
      if (state.supplementsBatch !== batch || batch.seq !== seq || state.supplementsLookupSeq !== seq || batch.stopped) return false;
      if (!supplementShopStillMatches(requestedShop)) return false;
      if (String(orderInput?.value ?? "").trim() !== requestedOrder) return false;
      if (syncMain && String(mainInput?.value ?? "").trim() !== requestedOrder) return false;
      return true;
    };
    try {
      const data = await postJson("/api/supplements/preview", {
        shop: requestedShop,
        order_id: requestedOrder,
        snapshot,
      });
      if (!snapshotStillCurrent()) {
        if (state.supplementsBatch === batch && !supplementShopStillMatches(requestedShop)) {
          stopSupplementLookupTasks();
          paintSupplementLookup();
        }
        return null;
      }
      const items = normalizeSupplementLookupResponse(data, requestedShop, requestedOrder, "快照");
      entry.items = items;
      entry.status = items.length ? "ready" : "empty";
      entry.error = "";
      entry.notice = items.length ? "已解析 JSON 快照（非实时）" : "";
      entry.buyerTag = "";
      batch.running = false;
      batch.currentOrderId = "";
      batch.done = 1;
      paintSupplementLookup();
      return data;
    } catch (err) {
      if (!snapshotStillCurrent()) {
        if (state.supplementsBatch === batch && !supplementShopStillMatches(requestedShop)) {
          stopSupplementLookupTasks();
          paintSupplementLookup();
        }
        return null;
      }
      const message = formatApiError(err, "解析千牛快照失败");
      entry.items = [];
      entry.status = "error";
      entry.error = message;
      entry.notice = "";
      entry.buyerTag = "";
      batch.running = false;
      batch.currentOrderId = "";
      batch.done = 1;
      paintSupplementLookup();
      return null;
    } finally {
      if (statusEl) statusEl.textContent = "";
    }
  }

  function supplementEntryStillCurrent(entry, batch) {
    if (!entry || !batch || batch.stopped) return false;
    if (!supplementShopStillMatches(batch.shop)) return false;
    if (entry.source === "snapshot") {
      const orderInput = String($("supplementImportOrderId")?.value ?? "").trim();
      return orderInput === entry.orderId;
    }
    const mainRaw = String($("supplementLookupOrderId")?.value ?? "");
    return mainRaw === batch.input && parseSupplementOrderIds(mainRaw).includes(entry.orderId);
  }

  async function addSupplementWatchItem(entryKey, itemIndexMaybe) {
    const batch = state.supplementsBatch;
    let entryIndex = NaN;
    let itemIndex = NaN;
    if (typeof entryKey === "string" && entryKey.includes("-")) {
      const pos = parseSupplementRowKey(entryKey);
      if (pos) [entryIndex, itemIndex] = pos;
    } else if (itemIndexMaybe === undefined) {
      entryIndex = 0;
      itemIndex = Number(entryKey);
    } else {
      entryIndex = Number(entryKey);
      itemIndex = Number(itemIndexMaybe);
    }
    const entry = batch?.entries?.[entryIndex];
    const item = entry?.items?.[itemIndex];
    if (!batch || !entry || !item) return false;
    const effectiveShop = resolveSupplementShop(entry.shop || batch.shop || "");
    if (!effectiveShop) {
      entry.watchErrors = { ...(entry.watchErrors || {}), [itemIndex]: "当前没有可用店铺，无法添加关注商品" };
      paintSupplementLookup();
      return false;
    }
    if (entry.watchSubmitting || batch.submitting) return false;
    if (!supplementEntryStillCurrent(entry, batch)) {
      entry.watchErrors = { ...(entry.watchErrors || {}), [itemIndex]: "订单号已变更，请重新查询后再添加关注" };
      paintSupplementLookup();
      return false;
    }
    const itemId = String(item.itemId ?? "").trim();
    if (!itemId || !/^[0-9]+$/.test(itemId)) {
      entry.watchErrors = { ...(entry.watchErrors || {}), [itemIndex]: "商品 ID 无效，无法添加关注（禁止按标题猜商品 ID）" };
      paintSupplementLookup();
      return false;
    }
    captureLookupDrafts();
    entry.watchSubmitting = true;
    entry.watchErrors = { ...(entry.watchErrors || {}), [itemIndex]: "" };
    paintSupplementLookup();
    const activeBatch = batch;
    const activeSeq = batch.seq;
    const stillCurrent = () => (
      state.supplementsBatch === activeBatch
      && activeBatch.seq === activeSeq
      && !activeBatch.stopped
      && supplementShopStillMatches(effectiveShop)
      && supplementEntryStillCurrent(entry, activeBatch)
    );
    try {
      const res = await postJson("/api/watched", { action: "add", shop: effectiveShop, item_id: itemId });
      if (!stillCurrent()) {
        entry.watchSubmitting = false;
        return false;
      }
      if (Array.isArray(res?.items)) state.supplementsWatched = res.items;
      else if (!(state.supplementsWatched || []).some((w) => String(w.item_id) === itemId)) {
        state.supplementsWatched = [...(state.supplementsWatched || []), { item_id: itemId, title: item.title || itemId }];
      }
      if (Array.isArray(res?.candidates)) state.supplementsCandidates = res.candidates;
      entry.watchSubmitting = false;
      entry.watchErrors = { ...(entry.watchErrors || {}), [itemIndex]: "" };
      if (stillCurrent()) paintSupplementLookup();
      showToast(`已添加关注商品 ${itemId}`, "success");
      return true;
    } catch (err) {
      if (!stillCurrent()) {
        entry.watchSubmitting = false;
        return false;
      }
      entry.watchSubmitting = false;
      const message = `添加关注失败：${formatApiError(err, "添加关注失败")}`;
      entry.watchErrors = { ...(entry.watchErrors || {}), [itemIndex]: message };
      paintSupplementLookup();
      showToast(message, "error");
      return false;
    }
  }

  async function confirmSupplementLookup() {
    const batch = state.supplementsBatch;
    const preview = $("supplementLookupPreview");
    const setConfirmError = (message) => {
      if (batch) batch.confirmError = message || "";
      const errorEl = preview?.querySelector?.("#supplementBatchConfirmError");
      if (errorEl) errorEl.textContent = message || "";
      const staticError = $("supplementLookupError");
      if (staticError) staticError.textContent = "";
    };
    if (!batch || !Array.isArray(batch.entries) || !batch.entries.length) {
      setConfirmError("请先查询千牛订单并查看预览");
      return null;
    }
    if (batch.submitting) return null;
    const effectiveShop = resolveSupplementShop(batch.shop || "");
    if (!effectiveShop) {
      setConfirmError("当前没有可用店铺，无法登记补单");
      return null;
    }
    if (!supplementShopStillMatches(batch.shop)) {
      setConfirmError("店铺已切换，请重新查询后再登记");
      return null;
    }
    if (batch.stopped) {
      setConfirmError("订单号已变更，请重新查询后再登记");
      return null;
    }
    captureLookupDrafts();
    const ctx = supplementRenderContext(batch);
    const countCtx = { ...ctx, submitting: false };
    const merge = ctx.mergeGroups;
    const tasks = [];
    const validationErrors = [];
    const conflictNotices = [];
    const seenKeys = new Set();
    const consumed = new Set();
    (batch.entries || []).forEach((entry, entryIndex) => {
      if (!entry || entry.status !== "ready" || !Array.isArray(entry.items)) return;
      entry.items.forEach((item, itemIndex) => {
        const memberKey = `${entryIndex}-${itemIndex}`;
        if (consumed.has(memberKey)) return;
        const group = merge.groupByEntryItem.get(memberKey);
        if (group) {
          group.members.forEach((member) => consumed.add(`${member.entryIndex}-${member.itemIndex}`));
          if (group.leader.entryIndex !== entryIndex || group.leader.itemIndex !== itemIndex) return;
          const leaderDraft = entry.drafts?.[itemIndex] || {};
          const groupState = supplementGroupState(group, countCtx);
          const itemId = group.itemId;
          const shop = String(group.shop || batch.shop || effectiveShop);
          const groupLabel = `合并订单 ${group.orderIds.join("、")} 商品 ${itemId}`;
          const conflictMessage = `${groupLabel}：同人同日同品已存在 ${groupState.registeredUnitCount} 个独立合并组，禁止自动合并，请核对已登记记录`;
          if (!leaderDraft.selected) {
            if (groupState.conflict) conflictNotices.push(conflictMessage);
            return;
          }
          if (!groupState.newMembers.length) {
            if (groupState.allRegistered) supplementDraftFor(entry, itemIndex).selected = false;
            return;
          }
          if (groupState.conflict) {
            validationErrors.push(conflictMessage);
            return;
          }
          const mixed = Boolean(groupState.mixed);
          const channel = mixed
            ? groupState.inheritedChannel
            : normalizeSupplementChannel(leaderDraft.channel);
          const buyersRaw = mixed
            ? String(groupState.inheritedBuyers)
            : String(supplementDraftValue(leaderDraft, "buyers", "1")).trim();
          const uvRaw = mixed
            ? String(groupState.inheritedUv)
            : String(supplementDraftValue(leaderDraft, "uv", "1")).trim();
          const buyers = Number(buyersRaw);
          const uv = Number(uvRaw);
          let groupValid = true;
          if (!mixed) {
            if (!buyersRaw || !Number.isInteger(buyers) || buyers < 0 || buyers > 1) {
              validationErrors.push(`${groupLabel}：应扣买家数需为 0 或 1`);
              groupValid = false;
            }
            if (!uvRaw || !Number.isInteger(uv) || uv < 0 || uv > 1) {
              validationErrors.push(`${groupLabel}：应扣访客数需为 0 或 1`);
              groupValid = false;
            }
          }
          if (mixed && !groupState.anchorMember) {
            validationErrors.push(`${groupLabel}：未找到可追加的已登记原单，请核对已登记记录`);
            groupValid = false;
          }
          const groupOrders = [];
          const newMembers = [];
          const dateSet = new Set();
          groupState.newMembers.forEach((member) => {
            if (!supplementEntryStillCurrent(member.entry, batch)) {
              validationErrors.push(member.entry.source === "snapshot"
                ? "快照订单号已变更，请重新解析后再登记"
                : "订单号已变更，请重新查询后再登记");
              groupValid = false;
              return;
            }
            const draft = member.entry.drafts?.[member.itemIndex] || {};
            const paidAt = normalizeSupplementPaidAt(supplementDraftValue(draft, "paid_at", member.item.paidAt || ""));
            const amountRaw = String(supplementDraftValue(draft, "amount", member.item.amount == null ? "" : member.item.amount)).trim();
            const unitsRaw = String(supplementDraftValue(draft, "units", member.item.units == null ? "" : member.item.units)).trim();
            const amount = Number(amountRaw);
            const units = Number(unitsRaw);
            const label = `订单 ${member.orderId} 商品 ${itemId}`;
            let memberValid = true;
            if (!paidAt) {
              validationErrors.push(`${label}：付款时间缺失或无效，请手填（不使用创建时间代替付款）`);
              memberValid = false;
            } else {
              dateSet.add(paidAt.slice(0, 10));
            }
            if (!amountRaw || !Number.isFinite(amount) || amount < 0) {
              validationErrors.push(`${label}：成交金额缺失或无效`);
              memberValid = false;
            }
            if (!unitsRaw || !Number.isInteger(units) || units < 1) {
              validationErrors.push(`${label}：件数缺失或无效`);
              memberValid = false;
            }
            if (!memberValid) {
              groupValid = false;
              return;
            }
            groupOrders.push({ order_id: member.orderId, paid_at: paidAt, amount, units });
            newMembers.push({ ...member, draft, paidAt, amount, units });
          });
          if (dateSet.size > 1) {
            validationErrors.push(`${groupLabel}：合并订单必须为同一北京时间付款日`);
            groupValid = false;
          }
          if (mixed) {
            const anchorDate = String(
              normalizeSupplementPaidAt(groupState.anchorRecord?.paid_at || group.date) || group.date
            ).slice(0, 10);
            if (anchorDate && [...dateSet].some((date) => date !== anchorDate)) {
              validationErrors.push(`${groupLabel}：追加订单必须与已登记原单同一北京时间付款日`);
              groupValid = false;
            }
          }
          if (!groupValid || groupOrders.length !== groupState.newMembers.length) return;
          const sortedOrders = [...groupOrders].sort((a, b) => (
            a.paid_at.localeCompare(b.paid_at) || a.order_id.localeCompare(b.order_id)
          ));
          if (mixed) {
            const anchorOrderId = String(groupState.anchorMember?.orderId ?? "").trim();
            tasks.push({
              kind: "group",
              group,
              members: newMembers,
              payload: {
                action: "append_group",
                shop,
                item_id: itemId,
                anchor_order_id: anchorOrderId,
                orders: sortedOrders,
              },
              draft: leaderDraft,
              entry: group.leader.entry,
              itemIndex: group.leader.itemIndex,
              orderKey: `group:${group.key}`,
              orderLabel: group.orderIds.join("、"),
              buyerTag: supplementBuyerTagOf(group.members[0]?.entry),
              inheritedChannel: groupState.inheritedChannel,
              inheritedBuyers: groupState.inheritedBuyers,
              inheritedUv: groupState.inheritedUv,
              anchorOrderId,
            });
          } else if (sortedOrders.length >= 2) {
            tasks.push({
              kind: "group",
              group,
              members: newMembers,
              payload: {
                action: "add_group",
                shop,
                item_id: itemId,
                channel,
                buyers,
                uv,
                orders: sortedOrders,
              },
              draft: leaderDraft,
              entry: group.leader.entry,
              itemIndex: group.leader.itemIndex,
              orderKey: `group:${group.key}`,
              orderLabel: group.orderIds.join("、"),
              buyerTag: supplementBuyerTagOf(group.members[0]?.entry),
            });
          } else {
            const only = newMembers[0];
            const order = sortedOrders[0];
            tasks.push({
              kind: "single",
              group,
              members: newMembers,
              payload: {
                action: "add",
                shop,
                item_id: itemId,
                order_id: order.order_id,
                paid_at: order.paid_at,
                amount: order.amount,
                units: order.units,
                buyers,
                uv,
                channel,
              },
              draft: only.draft,
              entry: only.entry,
              itemIndex: only.itemIndex,
              orderKey: order.order_id,
              orderLabel: order.order_id,
              buyerTag: supplementBuyerTagOf(only.entry),
            });
          }
          return;
        }
        const draft = entry.drafts?.[itemIndex] || {};
        if (!draft.selected) return;
        const elig = supplementRowEligibility(entry, item, countCtx);
        if (!elig.eligible) {
          if (!elig.registered) supplementDraftFor(entry, itemIndex).selected = false;
          return;
        }
        if (!supplementEntryStillCurrent(entry, batch)) {
          validationErrors.push(entry.source === "snapshot"
            ? "快照订单号已变更，请重新解析后再登记"
            : "订单号已变更，请重新查询后再登记");
          return;
        }
        const key = `${elig.key}`;
        if (seenKeys.has(key)) return;
        seenKeys.add(key);
        const paidAt = normalizeSupplementPaidAt(supplementDraftValue(draft, "paid_at", item.paidAt || ""));
        const amountRaw = String(supplementDraftValue(draft, "amount", item.amount == null ? "" : item.amount)).trim();
        const unitsRaw = String(supplementDraftValue(draft, "units", item.units == null ? "" : item.units)).trim();
        const buyersRaw = String(supplementDraftValue(draft, "buyers", "1")).trim();
        const uvRaw = String(supplementDraftValue(draft, "uv", "1")).trim();
        const amount = Number(amountRaw);
        const units = Number(unitsRaw);
        const buyers = Number(buyersRaw);
        const uv = Number(uvRaw);
        const rowLabel = `订单 ${entry.orderId} 商品 ${elig.itemId}`;
        if (!paidAt) validationErrors.push(`${rowLabel}：付款时间缺失或无效，请手填（不使用创建时间代替付款）`);
        if (!amountRaw || !Number.isFinite(amount) || amount < 0) validationErrors.push(`${rowLabel}：成交金额缺失或无效`);
        if (!unitsRaw || !Number.isInteger(units) || units < 1) validationErrors.push(`${rowLabel}：件数缺失或无效`);
        if (!buyersRaw || !Number.isInteger(buyers) || buyers < 0 || buyers > 1) validationErrors.push(`${rowLabel}：应扣买家数需为 0 或 1`);
        if (!uvRaw || !Number.isInteger(uv) || uv < 0 || uv > 1) validationErrors.push(`${rowLabel}：应扣访客数需为 0 或 1`);
        if (validationErrors.length) return;
        tasks.push({
          kind: "single",
          entry,
          entryIndex,
          item,
          itemIndex,
          draft,
          payload: {
            action: "add",
            shop: String(entry.shop || batch.shop || effectiveShop),
            item_id: elig.itemId,
            order_id: entry.orderId,
            paid_at: paidAt,
            amount,
            units,
            buyers,
            uv,
            channel: normalizeSupplementChannel(draft.channel),
          },
          orderKey: String(entry.orderId ?? "").trim(),
          orderLabel: String(entry.orderId ?? "").trim(),
          buyerTag: supplementBuyerTagOf(entry),
        });
      });
    });
    if (!tasks.length && !validationErrors.length) {
      setConfirmError(conflictNotices.length
        ? conflictNotices.join("；")
        : "请先勾选要登记的补单商品");
      return null;
    }
    if (validationErrors.length) {
      setConfirmError(validationErrors.join("；"));
      return null;
    }
    if (typeof confirm === "function") {
      const selectedBuyerTags = new Set();
      const selectedUnidentifiedOrders = new Set();
      const selectedOriginalOrders = new Set();
      tasks.forEach((task) => {
        if (task.buyerTag) selectedBuyerTags.add(task.buyerTag);
        if (task.kind === "group") {
          task.members.forEach((member) => {
            const orderId = String(member.orderId ?? "").trim();
            if (!orderId) return;
            selectedOriginalOrders.add(orderId);
            if (!task.buyerTag) selectedUnidentifiedOrders.add(orderId);
          });
        } else {
          const orderId = String(task.payload.order_id ?? "").trim();
          if (!orderId) return;
          selectedOriginalOrders.add(orderId);
          if (!task.buyerTag) selectedUnidentifiedOrders.add(orderId);
        }
      });
      const lines = tasks.map((task) => {
        if (task.kind === "group" && task.payload.action === "append_group") {
          const groupState = supplementGroupState(task.group, countCtx);
          const totals = supplementGroupTotals(task.group, task.members);
          return `合并订单 ${task.group.orderIds.join("、")} 商品 ${task.payload.item_id}：追加未登记原单 ${task.members.length} 个（含已登记原单 ${groupState.registeredMembers.length} 个，仅登记未登记原单 ${task.members.length} 个，请核对；追加到已登记组，不重复计人） · ${task.members.length} 个原单合计 ${fmtCny(totals.amount, 2)} × ${fmtInt(totals.units)} 件 · 渠道 继承「${supplementChannelLabel(task.inheritedChannel)}」 · 买家/访客 继承（${task.inheritedBuyers}/${task.inheritedUv}）`;
        }
        if (task.kind === "group") {
          const groupState = supplementGroupState(task.group, countCtx);
          const totals = supplementGroupTotals(task.group, task.members);
          const mixedNote = groupState.mixed
            ? `（含已登记原单 ${groupState.registeredMembers.length} 个，仅登记未登记原单 ${task.members.length} 个，请核对）`
            : "";
          return `合并订单 ${task.group.orderIds.join("、")} 商品 ${task.payload.item_id}：${task.members.length} 个原单合计 ${fmtCny(totals.amount, 2)} × ${fmtInt(totals.units)} 件 · 渠道 ${supplementChannelLabel(task.payload.channel)} · 买家 ${task.payload.buyers} / 访客 ${task.payload.uv}${mixedNote}`;
        }
        if (task.group) {
          const groupState = supplementGroupState(task.group, countCtx);
          const registeredCount = groupState.registeredMembers.length;
          const mixedText = registeredCount > 0
            ? `含已登记原单 ${registeredCount} 个，仅登记未登记原单 1 个，请核对`
            : "仅登记未登记原单 1 个";
          return `合并订单 ${task.group.orderIds.join("、")} 商品 ${task.payload.item_id}：${mixedText}（订单 ${task.payload.order_id}：¥${task.payload.amount} × ${task.payload.units} 件 · 渠道 ${supplementChannelLabel(task.payload.channel)} · 买家 ${task.payload.buyers} / 访客 ${task.payload.uv}）`;
        }
        return `订单 ${task.payload.order_id} 商品 ${task.payload.item_id}：¥${task.payload.amount} × ${task.payload.units} 件 · 渠道 ${supplementChannelLabel(task.payload.channel)}`;
      }).join("\n");
      if (!confirm(`确认登记所选 ${supplementBuyerCountText(selectedBuyerTags.size, selectedUnidentifiedOrders.size)}（${selectedOriginalOrders.size} 个原单 / ${tasks.length} 个商品明细）？\n${lines}`)) return null;
    }
    batch.submitting = true;
    batch.confirmError = "";
    paintSupplementLookup();
    let succeeded = 0;
    let mergedOriginals = 0;
    let appendedOriginals = 0;
    let succeededDetailRows = 0;
    const succeededBuyerTags = new Set();
    const succeededUnidentifiedOrderIds = new Set();
    const succeededOriginalOrderIds = new Set();
    const succeededOrderIds = new Set();
    const failedOrderIds = new Set();
    const failures = [];
    let stopped = false;
    const clearTaskSelection = (task) => {
      if (task.draft) task.draft.selected = false;
      (task.members || []).forEach((member) => {
        supplementDraftFor(member.entry, member.itemIndex).selected = false;
        member.entry.rowErrors = { ...(member.entry.rowErrors || {}), [member.itemIndex]: "" };
      });
      if (task.kind === "group") {
        task.group.members.forEach((member) => {
          supplementDraftFor(member.entry, member.itemIndex).selected = false;
          member.entry.rowErrors = { ...(member.entry.rowErrors || {}), [member.itemIndex]: "" };
        });
      } else if (task.entry && task.itemIndex != null) {
        supplementDraftFor(task.entry, task.itemIndex).selected = false;
        task.entry.rowErrors = { ...(task.entry.rowErrors || {}), [task.itemIndex]: "" };
      }
    };
    const recordSuccess = (task, payload, submittedMembers) => {
      const taskTag = task.buyerTag || supplementBuyerTagOf(submittedMembers?.[0]?.entry || task.entry || {});
      if (taskTag) succeededBuyerTags.add(taskTag);
      const submittedIds = [];
      if (submittedMembers && submittedMembers.length) {
        submittedMembers.forEach((member) => {
          const orderId = String(member.orderId ?? member.order_id ?? "").trim();
          if (orderId) submittedIds.push(orderId);
        });
      } else {
        const orderId = String(payload.order_id ?? payload.orders?.[0]?.order_id ?? "").trim();
        if (orderId) submittedIds.push(orderId);
      }
      submittedIds.forEach((orderId) => {
        succeededOriginalOrderIds.add(orderId);
        if (!taskTag) succeededUnidentifiedOrderIds.add(orderId);
      });
      succeededDetailRows += 1;
    };
    const batchStale = () => (
      state.supplementsBatch !== batch || batch.stopped || !supplementShopStillMatches(batch.shop)
    );
    for (const task of tasks) {
      const taskOrderId = String(task.orderKey || "").trim();
      if (batchStale() || (task.kind === "group"
        ? task.members.some((member) => !supplementEntryStillCurrent(member.entry, batch))
        : !supplementEntryStillCurrent(task.entry, batch))) {
        failures.push("订单号已变更，已停止后续登记");
        if (taskOrderId) failedOrderIds.add(taskOrderId);
        stopped = true;
        break;
      }
      const latestRegistered = supplementRegisteredKeySet(task.payload.shop);
      if (task.kind === "group") {
        const liveMembers = task.members.filter((member) => !latestRegistered.has(
          supplementRegisteredKey(task.payload.shop, task.payload.item_id, member.orderId),
        ));
        if (!liveMembers.length) {
          clearTaskSelection(task);
          continue;
        }
        let payload = task.payload;
        const ordersFor = (members) => members.map((member) => ({
          order_id: member.orderId,
          paid_at: member.paidAt,
          amount: member.amount,
          units: member.units,
        })).sort((a, b) => (
          a.paid_at.localeCompare(b.paid_at) || a.order_id.localeCompare(b.order_id)
        ));
        if (payload.action === "append_group") {
          if (liveMembers.length !== task.members.length) {
            payload = { ...payload, orders: ordersFor(liveMembers) };
          }
        } else if (payload.action === "add_group" && liveMembers.length !== task.members.length) {
          const orders = ordersFor(liveMembers);
          if (orders.length >= 2) {
            payload = { ...payload, orders };
          } else {
            const raced = task.members.find((member) => latestRegistered.has(
              supplementRegisteredKey(task.payload.shop, task.payload.item_id, member.orderId),
            ));
            if (raced) {
              payload = {
                action: "append_group",
                shop: task.payload.shop,
                item_id: task.payload.item_id,
                anchor_order_id: raced.orderId,
                orders,
              };
            } else {
              payload = {
                action: "add",
                shop: task.payload.shop,
                item_id: task.payload.item_id,
                order_id: orders[0].order_id,
                paid_at: orders[0].paid_at,
                amount: orders[0].amount,
                units: orders[0].units,
                buyers: task.payload.buyers,
                uv: task.payload.uv,
                channel: task.payload.channel,
              };
            }
          }
        }
        try {
          const data = payload.action === "add_group"
            ? await addSupplementGroup(payload, effectiveShop, { repaint: false, applyState: false })
            : (payload.action === "append_group"
              ? await appendSupplementGroup(payload, effectiveShop, { repaint: false, applyState: false })
              : await addSupplementRecord(payload, effectiveShop, { repaint: false, applyState: false }));
          if (batchStale()) {
            failures.push("订单号已变更，已停止后续登记");
            if (taskOrderId) failedOrderIds.add(taskOrderId);
            stopped = true;
            break;
          }
          const fallbackItems = payload.action === "add"
            ? [...(state.supplementsItems || []), payload]
            : (payload.action === "add_group"
              ? [
                ...(state.supplementsItems || []),
                ...payload.orders.map((order, index) => ({
                  ...order,
                  shop: payload.shop,
                  item_id: payload.item_id,
                  buyers: index === 0 ? payload.buyers : 0,
                  uv: index === 0 ? payload.uv : 0,
                  channel: payload.channel,
                })),
              ]
              : [
                ...(state.supplementsItems || []).map((rec) => {
                  const anchor = supplementRecordOf(payload.shop, payload.item_id, payload.anchor_order_id);
                  const anchorGroup = String(anchor?.group_id ?? "").trim();
                  return anchorGroup && String(rec.group_id ?? "").trim() === anchorGroup
                    ? { ...rec, buyers: 0, uv: 0 }
                    : rec;
                }),
                ...payload.orders.map((order) => {
                  const anchor = supplementRecordOf(payload.shop, payload.item_id, payload.anchor_order_id);
                  return {
                    ...order,
                    shop: payload.shop,
                    item_id: payload.item_id,
                    buyers: 0,
                    uv: 0,
                    channel: anchor?.channel || "none",
                    group_id: anchor?.group_id || "",
                  };
                }),
              ]);
          state.supplementsItems = Array.isArray(data?.items) ? data.items : fallbackItems;
          succeeded += 1;
          succeededOrderIds.add(taskOrderId);
          if (payload.action === "add_group") mergedOriginals += payload.orders.length;
          if (payload.action === "append_group") appendedOriginals += payload.orders.length;
          recordSuccess(task, payload, payload.action === "add" ? null : liveMembers);
          clearTaskSelection(task);
        } catch (err) {
          if (batchStale()) {
            failures.push("订单号已变更，已停止后续登记");
            if (taskOrderId) failedOrderIds.add(taskOrderId);
            stopped = true;
            break;
          }
          const message = formatApiError(err, "登记补单失败");
          const actionLabel = task.payload.action === "append_group" ? "追加合并订单" : "合并订单";
          failures.push(`${actionLabel} ${task.group.orderIds.join("、")} 商品 ${task.payload.item_id}：${message}`);
          failedOrderIds.add(taskOrderId);
          task.entry.rowErrors = { ...(task.entry.rowErrors || {}), [task.itemIndex]: message };
        }
      } else {
        const recOrderId = String(task.payload.order_id || "").trim();
        if (latestRegistered.has(supplementRegisteredKey(task.payload.shop, task.payload.item_id, task.payload.order_id))) {
          task.draft.selected = false;
          continue;
        }
        try {
          const data = await addSupplementRecord(task.payload, effectiveShop, { repaint: false, applyState: false });
          if (batchStale()) {
            failures.push("订单号已变更，已停止后续登记");
            if (recOrderId) failedOrderIds.add(recOrderId);
            stopped = true;
            break;
          }
          state.supplementsItems = Array.isArray(data?.items)
            ? data.items
            : [...(state.supplementsItems || []), task.payload];
          succeeded += 1;
          if (recOrderId) succeededOrderIds.add(recOrderId);
          recordSuccess(task, task.payload, null);
          task.draft.selected = false;
          task.entry.rowErrors = { ...(task.entry.rowErrors || {}), [task.itemIndex]: "" };
        } catch (err) {
          if (batchStale()) {
            failures.push("订单号已变更，已停止后续登记");
            if (recOrderId) failedOrderIds.add(recOrderId);
            stopped = true;
            break;
          }
          const message = formatApiError(err, "登记补单失败");
          failures.push(`订单 ${task.payload.order_id} 商品 ${task.payload.item_id}：${message}`);
          if (recOrderId) failedOrderIds.add(recOrderId);
          task.entry.rowErrors = { ...(task.entry.rowErrors || {}), [task.itemIndex]: message };
        }
      }
      if (batchStale()) {
        failures.push("订单号已变更，已停止后续登记");
        if (taskOrderId) failedOrderIds.add(taskOrderId);
        stopped = true;
        break;
      }
    }
    if (state.supplementsBatch === batch) {
      batch.submitting = false;
      batch.running = false;
      const succeededOrders = succeededBuyerTags.size;
      const succeededUnidentified = succeededUnidentifiedOrderIds.size;
      const succeededOriginal = succeededOriginalOrderIds.size;
      const failedOrders = failedOrderIds.size;
      const succeededLabel = `${supplementBuyerCountText(succeededOrders, succeededUnidentified)} / ${succeededOriginal} 个原单 / ${succeededDetailRows} 个商品明细`;
      const failedLabel = `${failedOrders} 笔${failures.length !== failedOrders ? `（${failures.length} 个商品行）` : ""}`;
      batch.confirmError = failures.length
        ? `已登记 ${succeededLabel}，${failedLabel}失败：${failures.join("；")}`
        : "";
      paintWatchedSupplements(state.supplementsItems || [], state.supplementsWatched || [], effectiveShop);
      if (succeeded > 0) {
        showToast(`已登记 ${supplementBuyerCountText(succeededOrders, succeededUnidentified)}补单（${succeededOriginal} 个原单 / ${succeededDetailRows} 个商品明细${mergedOriginals ? `，合并 ${mergedOriginals} 个原单` : ""}${appendedOriginals ? `，追加 ${appendedOriginals} 个原单` : ""}）`, "success");
      }
      if (failures.length) showToast(failures.length ? `部分补单登记失败：${failures[0]}` : "登记补单失败", "error");
    } else if (stopped) {
      showToast("订单号已变更，已停止后续登记", "error");
    }
    return {
      succeeded,
      succeededRows: succeededDetailRows,
      succeededOrders: succeededBuyerTags.size,
      succeededBuyers: succeededBuyerTags.size,
      succeededUnidentified: succeededUnidentifiedOrderIds.size,
      succeededOriginalOrders: succeededOriginalOrderIds.size,
      succeededDetails: succeededDetailRows,
      succeededBuyerCount: succeededBuyerTags.size,
      succeededUnidentifiedCount: succeededUnidentifiedOrderIds.size,
      succeededOriginalCount: succeededOriginalOrderIds.size,
      succeededDetailCount: succeededDetailRows,
      buyerCount: succeededBuyerTags.size,
      unidentifiedCount: succeededUnidentifiedOrderIds.size,
      originalCount: succeededOriginalOrderIds.size,
      detailCount: succeededDetailRows,
      mergedOriginals,
      appendedOriginals,
      failures,
      failedOrders: failedOrderIds.size,
      failedRows: failures.length,
      stopped,
    };
  }

  function paintWatchedSupplements(items, watchedItems, shop = "", options = {}) {
    if (options?.captureLookup !== false) captureLookupDrafts();
    const list = Array.isArray(items) ? items : [];
    const watched = Array.isArray(watchedItems) ? watchedItems : [];
    const effectiveShop = resolveSupplementShop(shop);
    const canWrite = Boolean(effectiveShop);
    const addDisabled = canWrite ? "" : ' disabled title="当前没有可用店铺"';
    const lookupDisabled = canWrite ? "" : ' disabled title="当前没有可用店铺"';
    const importDisabled = canWrite ? "" : ' disabled title="当前没有可用店铺"';
    const deleteDisabled = canWrite ? "" : ' disabled title="当前没有可用店铺"';
    const watchedById = new Map(watched.map((w) => [String(w.item_id), w]));
    const sorted = [...list].sort((a, b) => (
      String(b.paid_at || "").localeCompare(String(a.paid_at || ""))
      || String(b.order_id || "").localeCompare(String(a.order_id || ""))
    ));
    const totalAmount = sorted.reduce((sum, rec) => sum + (isNum(rec.amount) ? Number(rec.amount) : 0), 0);
    const totalUnits = sorted.reduce((sum, rec) => sum + (isNum(rec.units) ? Number(rec.units) : 0), 0);
    const totalBuyers = sorted.reduce((sum, rec) => sum + (isNum(rec.buyers) ? Number(rec.buyers) : 0), 0);
    const totalUv = sorted.reduce((sum, rec) => sum + (isNum(rec.uv) ? Number(rec.uv) : 0), 0);
    const itemOptions = watched.map((w) => (
      `<option value="${esc(w.item_id)}">${esc(w.alias || w.title || w.item_id)}</option>`
    )).join("");
    const lookupOrderValue = state.supplementsLookupInput || state.supplementsLookup?.orderId || "";
    const importOrderValue = state.supplementsImportInput || "";
    const historyGroups = new Map();
    sorted.forEach((rec) => {
      const groupId = String(rec.group_id ?? "").trim();
      if (!groupId) return;
      if (!historyGroups.has(groupId)) historyGroups.set(groupId, []);
      historyGroups.get(groupId).push(rec);
    });
    const displayUnits = [];
    const seenHistoryGroups = new Set();
    sorted.forEach((rec) => {
      const groupId = String(rec.group_id ?? "").trim();
      if (!groupId) {
        displayUnits.push({ kind: "single", rec });
        return;
      }
      if (seenHistoryGroups.has(groupId)) return;
      seenHistoryGroups.add(groupId);
      const members = [...(historyGroups.get(groupId) || [rec])].sort((a, b) => (
        String(a.paid_at || "").localeCompare(String(b.paid_at || ""))
        || String(a.order_id || "").localeCompare(String(b.order_id || ""))
      ));
      displayUnits.push({ kind: "group", groupId, members, rec: members[0] });
    });
    const historyGroupCount = displayUnits.filter((unit) => unit.kind === "group").length;
    const rowsHtml = displayUnits.map((unit, rowIndex) => {
      if (unit.kind === "group") {
        const members = unit.members;
        const leader = members[0];
        const itemId = String(leader.item_id ?? "");
        const orderId = String(leader.order_id ?? "");
        const recShop = String(leader.shop ?? effectiveShop);
        const channel = normalizeSupplementChannel(leader.channel);
        const channelKey = supplementRegisteredKey(recShop, itemId, orderId);
        const watchedItem = watchedById.get(itemId);
        const itemLabel = watchedItem ? (watchedItem.alias || watchedItem.title || itemId) : itemId;
        const itemSub = watchedItem ? `<span class="sub-code">${esc(itemId)}</span>` : "";
        const draftChannel = normalizeSupplementChannel((state.supplementsChannelDraft || {})[channelKey] ?? channel);
        const disabledAttr = canWrite ? "" : ' disabled title="当前没有可用店铺"';
        const groupAmount = members.reduce((sum, member) => sum + (isNum(member.amount) ? Number(member.amount) : 0), 0);
        const groupUnits = members.reduce((sum, member) => sum + (isNum(member.units) ? Number(member.units) : 0), 0);
        const groupBuyers = members.reduce((sum, member) => sum + (isNum(member.buyers) ? Number(member.buyers) : 0), 0);
        const groupUv = members.reduce((sum, member) => sum + (isNum(member.uv) ? Number(member.uv) : 0), 0);
        const firstTime = String(leader.paid_at || "").replace("T", " ");
        const lastTime = String(members[members.length - 1].paid_at || "").replace("T", " ");
        const orderLines = members.map((member) => (
          `<div class="supplement-group-history-item" data-supplement-group-member-order="${esc(member.order_id)}">
            <span class="supplement-group-history-order">订单 ${esc(member.order_id)}</span>
            <span class="supplement-group-history-time">${esc(String(member.paid_at || "").replace("T", " "))}</span>
            <span class="supplement-group-history-amount">${fmtCny(member.amount, 2)}</span>
            <span class="supplement-group-history-units">${fmtInt(member.units)} 件</span>
            <span class="supplement-group-history-buyers">买家 ${fmtInt(member.buyers)} / 访客 ${fmtInt(member.uv)}</span>
          </div>`
        )).join("");
        const orderChips = members.map((member) => (
          `<span class="supplement-group-history-order-chip">${esc(member.order_id)}</span>`
        )).join("、");
        const groupRow = `<tr class="supplement-group-history-row" data-supplement-history-group="${esc(unit.groupId)}" data-supplement-group-orders="${esc(members.map((member) => member.order_id).join(","))}" data-supplement-group-count="${members.length}">
        <td data-label="商品" class="supplement-item-cell"><strong>${esc(itemLabel)}</strong>${itemSub}<span class="badge blue supplement-group-badge">合并 ${members.length} 单</span></td>
        <td data-label="订单号" class="supplement-order-cell">
          <div class="supplement-group-history-head">合并订单（${members.length} 个原单）</div>
          <div class="supplement-group-history-orders">${orderChips}</div>
        </td>
        <td data-label="支付时间（北京时间）" class="supplement-time-cell">${esc(firstTime)}${members.length > 1 ? ` ~ ${esc(lastTime)}` : ""}</td>
        <td data-label="成交金额" class="num"><strong>${fmtCny(groupAmount, 2)}</strong></td>
        <td data-label="件数" class="num">${fmtInt(groupUnits)}</td>
        <td data-label="买家" class="num">${fmtInt(groupBuyers)}</td>
        <td data-label="访客" class="num">${fmtInt(groupUv)}</td>
        <td data-label="成交渠道" class="supplement-channel-cell">
          <div class="supplement-channel-editor">
            ${renderSupplementChannelButtons(draftChannel, { key: channelKey, target: "registered", scope: "history", disabled: !canWrite })}
            <button type="button" class="btn btn-ghost supplement-channel-save" id="supplementRowChannelSave-${rowIndex}" data-supplement-channel-save="1" data-supplement-channel-key="${esc(channelKey)}" data-supplement-shop="${esc(recShop)}" data-supplement-item="${esc(itemId)}" data-supplement-order="${esc(orderId)}" data-supplement-group-save="1"${disabledAttr}>保存整组渠道</button>
          </div>
        </td>
        <td data-label="操作" class="supplement-actions-cell"><button type="button" class="btn btn-ghost" data-supplement-remove="1" data-supplement-shop="${esc(effectiveShop)}" data-supplement-item="${esc(itemId)}" data-supplement-order="${esc(orderId)}" data-supplement-group-remove="1"${deleteDisabled}>删除整组</button></td>
      </tr>`;
        const detailRow = `<tr class="supplement-group-history-detail-row" data-supplement-history-group-detail="${esc(unit.groupId)}">
        <td colspan="9">
          <details class="supplement-group-history-details" data-supplement-group-history="${esc(unit.groupId)}">
            <summary>查看 ${members.length} 个原单号与时间</summary>
            <div class="supplement-group-history-list">${orderLines}</div>
          </details>
        </td>
      </tr>`;
        return `${groupRow}${detailRow}`;
      }
      const rec = unit.rec;
      const itemId = String(rec.item_id ?? "");
      const orderId = String(rec.order_id ?? "");
      const recShop = String(rec.shop ?? effectiveShop);
      const channel = normalizeSupplementChannel(rec.channel);
      const channelKey = supplementRegisteredKey(recShop, itemId, orderId);
      const watchedItem = watchedById.get(itemId);
      const itemLabel = watchedItem ? (watchedItem.alias || watchedItem.title || itemId) : itemId;
      const itemSub = watchedItem ? `<span class="sub-code">${esc(itemId)}</span>` : "";
      const draftChannel = normalizeSupplementChannel((state.supplementsChannelDraft || {})[channelKey] ?? channel);
      const disabledAttr = canWrite ? "" : ' disabled title="当前没有可用店铺"';
      return `<tr>
        <td data-label="商品" class="supplement-item-cell"><strong>${esc(itemLabel)}</strong>${itemSub}</td>
        <td data-label="订单号" class="supplement-order-cell">${esc(orderId)}</td>
        <td data-label="支付时间（北京时间）" class="supplement-time-cell">${esc(String(rec.paid_at || "").replace("T", " "))}</td>
        <td data-label="成交金额" class="num"><strong>${fmtCny(rec.amount, 2)}</strong></td>
        <td data-label="件数" class="num">${fmtInt(rec.units)}</td>
        <td data-label="买家" class="num">${fmtInt(rec.buyers)}</td>
        <td data-label="访客" class="num">${fmtInt(rec.uv)}</td>
        <td data-label="成交渠道" class="supplement-channel-cell">
          <div class="supplement-channel-editor">
            ${renderSupplementChannelButtons(draftChannel, { key: channelKey, target: "registered", scope: "history", disabled: !canWrite })}
            <button type="button" class="btn btn-ghost supplement-channel-save" id="supplementRowChannelSave-${rowIndex}" data-supplement-channel-save="1" data-supplement-channel-key="${esc(channelKey)}" data-supplement-shop="${esc(recShop)}" data-supplement-item="${esc(itemId)}" data-supplement-order="${esc(orderId)}"${disabledAttr}>保存渠道</button>
          </div>
        </td>
        <td data-label="操作" class="supplement-actions-cell"><button type="button" class="btn btn-ghost" data-supplement-remove="1" data-supplement-shop="${esc(effectiveShop)}" data-supplement-item="${esc(itemId)}" data-supplement-order="${esc(orderId)}"${deleteDisabled}>删除</button></td>
      </tr>`;
    }).join("");

    $("viewRoot").innerHTML = `
      <div id="supplementsView" class="supplement-page">
      <div class="supplement-page-head">
        <h2 class="supplement-page-title">关注商品 / 补单登记</h2>
        <span class="supplement-page-preview-tag">补单登记 · 交互稿 V1</span>
      </div>
      ${canWrite ? "" : `<div class="supplement-no-shop" role="alert"><strong>当前没有可用店铺</strong>，无法新增、修改或删除补单记录。请先在「账号与连接」绑定店铺或完成首次采集后再登记。</div>`}
      <section class="card supplement-batch-card" id="supplementBatchCard">
        <div class="card-header">
          <div>
            <div class="card-title">批量查单</div>
            <div class="card-sub">每行一个订单号，自动忽略空行和重复单号</div>
          </div>
        </div>
        <form id="supplementLookupForm" class="supplement-batch-form" autocomplete="off">
          <div class="supplement-batch-input-wrap">
            <textarea class="input supplement-batch-input" id="supplementLookupOrderId" rows="4" spellcheck="false" placeholder="每行输入一个千牛订单号，如 5127467979613004201&#10;支持粘贴多行与回车换行；自动去空行、去首尾空格、去重，保留长数字与前导零" required>${esc(lookupOrderValue)}</textarea>
            <span id="supplementOrderCount" class="supplement-order-count">共 0 单</span>
          </div>
          <div class="supplement-batch-actions">
            <button type="submit" class="btn btn-primary supplement-lookup-btn" id="supplementLookupBtn"${lookupDisabled}>查询千牛订单</button>
            <div class="supplement-batch-links">
              <button type="button" class="supplement-link-btn" id="supplementManualOpenBtn">手工登记</button>
              <button type="button" class="supplement-link-btn" id="supplementSnapshotOpenBtn">快照导入</button>
            </div>
          </div>
        </form>
        <div class="supplement-batch-status-row">
          <span class="supplement-lookup-status" id="supplementLookupStatus" role="status"></span>
          <span class="supplement-form-error" id="supplementLookupError" role="alert"></span>
        </div>
        <div class="card-sub supplement-lookup-hint">每行一单，支持粘贴多行与回车换行；自动去空行、去首尾空格、去重，保留长数字字符串和前导零；按行顺序只读查询，单号失败不影响其他单号；查询不会自动登记；缺少真实商品 ID 时禁止按标题猜商品 ID。</div>
      </section>
      <section class="card supplement-results-card" id="supplementResultsCard">
        <div id="supplementLookupPreview" class="supplement-results" aria-live="polite"></div>
      </section>
      <details id="supplementManualFallback" class="supplement-manual-fallback">
        <summary>手工登记</summary>
        <div class="card-header">
          <div>
            <div class="card-title">新增补单登记 <span class="badge">手工登记</span></div>
            <div class="card-sub">同一店铺 + 商品 + 订单号唯一；时间使用北京时间（YYYY-MM-DDTHH:mm）。无法从千牛查到明细时，可在此手动填写真实商品 ID 与订单信息。</div>
          </div>
        </div>
        <form id="supplementForm" class="supplement-form-grid" autocomplete="off">
          <label class="supplement-field">商品 ID
            <input class="input" id="supplementItemId" list="supplementItemOptions" placeholder="选择或输入关注商品 ID" required />
            <datalist id="supplementItemOptions">${itemOptions}</datalist>
          </label>
          <label class="supplement-field">订单号
            <input class="input" id="supplementOrderId" placeholder="如 1234567890123456789" required />
          </label>
          <label class="supplement-field">支付时间（北京时间）
            <input class="input" id="supplementPaidAt" type="datetime-local" step="60" value="${esc(beijingNowMinute())}" required />
          </label>
          <label class="supplement-field">成交金额（元）
            <input class="input" id="supplementAmount" type="number" min="0" step="0.01" placeholder="0.00" required />
          </label>
          <label class="supplement-field">件数
            <input class="input" id="supplementUnits" type="number" min="1" step="1" value="1" required />
          </label>
          <label class="supplement-field">应扣买家数（0 或 1）
            <input class="input" id="supplementBuyers" type="number" min="0" max="1" step="1" value="1" required />
          </label>
          <label class="supplement-field">应扣访客数（0 或 1）
            <input class="input" id="supplementUv" type="number" min="0" max="1" step="1" value="1" required />
          </label>
          <label class="supplement-field">成交渠道
            <input type="hidden" id="supplementChannel" value="none" />
            ${renderSupplementChannelButtons("none", { target: "manual", scope: "manual", disabled: !canWrite })}
          </label>
          <div class="supplement-form-actions">
            <button type="submit" class="btn btn-primary" id="supplementAddBtn"${addDisabled}>登记补单</button>
            <span class="supplement-form-error" id="supplementFormError" role="alert"></span>
          </div>
          <div class="card-sub supplement-channel-note">${esc(SUPPLEMENT_CHANNEL_RULE)}</div>
        </form>
        <div class="card-sub supplement-footnote">说明：优先用订单号只读查询千牛，查询结果不会自动登记；平台无订单明细或查询失败时需手填；默认件数、买家、访客均为 1，可按实际修改；买家/访客应扣人数只能填 0 或 1；商品成交金额、支付件数、支付人数、访客各扣一次；同日同品同买家合并后按组只扣 1 笔（直通车扣直接成交笔数、归因金额、归因订单并保留点击花费，搜索按应扣买家/访客扣搜索买家与访客）；已登记记录可直接修改成交渠道并保存。</div>
      </details>
      <details id="supplementImportFallback" class="supplement-import-fallback">
        <summary>快照导入 <span class="badge amber">JSON 快照 · 非实时</span></summary>
        <div class="supplement-import-body">
          <div class="card-sub">当实时查单不可用时，可在已登录千牛的「已卖出订单」页面用书签导出订单快照（千牛列表仅支持近三个月已卖出订单），再回到本页直接选择下载的 JSON 文件；无需移动、改名或放入特定目录。</div>
          <ol class="supplement-import-steps">
            <li>打开已登录千牛的「已卖出订单」页面（仅近三个月订单）。</li>
            <li>新建浏览器书签，把下方整段 <code>javascript:</code> 脚本复制到书签网址；本页不会执行该脚本。</li>
            <li>在千牛已卖出订单页面点击该书签并输入订单号，浏览器会下载 <code>qianniu-order-&lt;订单号&gt;.json</code>。</li>
            <li>回到本页，输入同一订单号并直接选择下载的 JSON 文件（≤1MB），点击「解析快照预览」。</li>
          </ol>
          <div id="supplementBookmarkletBox" class="supplement-bookmarklet-box"></div>
          <form id="supplementImportForm" class="supplement-import-form" autocomplete="off">
            <label class="supplement-field">订单号
              <input class="input" id="supplementImportOrderId" inputmode="numeric" value="${esc(importOrderValue)}" placeholder="与快照一致的订单号（独立单号）" required />
            </label>
            <label class="supplement-field">JSON 快照文件（≤1MB）
              <input class="input" id="supplementImportFile" type="file" accept=".json,application/json" required />
            </label>
            <div class="supplement-form-actions">
              <button type="submit" class="btn btn-primary" id="supplementImportBtn"${importDisabled}>解析快照预览</button>
              <span class="supplement-lookup-status" id="supplementImportStatus" role="status"></span>
              <span class="supplement-form-error" id="supplementImportError" role="alert"></span>
            </div>
          </form>
          <div class="card-sub supplement-import-hint" id="supplementImportFileHint"></div>
        </div>
      </details>
      <details id="supplementRegisteredFallback" class="supplement-registered-fallback">
        <summary>已登记记录（${displayUnits.length}）${historyGroupCount ? ` · 合并 ${historyGroupCount} 组` : ""}</summary>
        <div class="supplement-summary">
          <span>已登记 <strong>${displayUnits.length}</strong> 个商品明细${historyGroupCount ? `（${sorted.length} 个原单）` : ""}</span>
          <span>金额合计 <strong>${fmtCny(totalAmount, 2)}</strong></span>
          <span>件数 <strong>${fmtInt(totalUnits)}</strong></span>
          <span>买家 <strong>${fmtInt(totalBuyers)}</strong></span>
          <span>访客 <strong>${fmtInt(totalUv)}</strong></span>
        </div>
        <div class="table-wrap supplement-table-wrap">
          <table class="supplement-table">
            <thead><tr>
              <th>商品</th><th>订单号</th><th>支付时间（北京时间）</th>
              <th class="num">成交金额</th><th class="num">件数</th><th class="num">买家</th><th class="num">访客</th><th>成交渠道</th><th>操作</th>
            </tr></thead>
            <tbody>
              ${rowsHtml || `<tr><td colspan="9" class="empty-state">暂无补单记录。平台无订单明细，请在下方手动登记。</td></tr>`}
            </tbody>
          </table>
        </div>
      </details>
      <div id="supplementImageDialog" class="supplement-image-dialog hidden" role="dialog" aria-modal="true">
        <div class="supplement-image-dialog-body">
          <div id="supplementImageDialogTitle" class="supplement-image-dialog-title"></div>
          <img id="supplementImageDialogImg" class="supplement-image-dialog-img" alt="商品大图" />
          <button type="button" id="supplementImageDialogClose" class="btn" data-supplement-image-close>关闭</button>
        </div>
      </div>
      </div>`;

    const view = $("viewRoot");
    const mainLookupNode = $("supplementLookupOrderId");
    if (mainLookupNode) mainLookupNode.value = lookupOrderValue;
    const importOrderNode = $("supplementImportOrderId");
    if (importOrderNode) importOrderNode.value = importOrderValue;
    // 让 mock 节点与刚渲染出的表单默认值一致（真实 DOM 由 HTML value 属性提供）。
    const manualDefaults = {
      supplementUnits: "1",
      supplementBuyers: "1",
      supplementUv: "1",
      supplementPaidAt: beijingNowMinute(),
      supplementChannel: "none",
    };
    Object.entries(manualDefaults).forEach(([id, value]) => {
      const el = $(id);
      if (el) el.value = value;
    });
    updateSupplementOrderCount(lookupOrderValue);

    const manualOpenBtn = $("supplementManualOpenBtn");
    manualOpenBtn?.addEventListener("click", () => {
      const details = $("supplementManualFallback");
      if (details) {
        details.open = true;
        details.scrollIntoView?.({ behavior: "smooth", block: "start" });
      }
    });
    const snapshotOpenBtn = $("supplementSnapshotOpenBtn");
    snapshotOpenBtn?.addEventListener("click", async () => {
      const details = $("supplementImportFallback");
      if (details) {
        details.open = true;
        details.scrollIntoView?.({ behavior: "smooth", block: "start" });
      }
      await loadSupplementBookmarklet();
    });

    $("supplementForm")?.addEventListener("submit", async (ev) => {
      ev?.preventDefault?.();
      const errorEl = $("supplementFormError");
      if (!canWrite) {
        if (errorEl) errorEl.textContent = "当前没有可用店铺，无法登记补单";
        return;
      }
      const { errors, record } = readSupplementForm();
      if (errors.length) {
        if (errorEl) errorEl.textContent = errors.join("；");
        return;
      }
      if (errorEl) errorEl.textContent = "";
      const addBtn = $("supplementAddBtn");
      if (addBtn) addBtn.disabled = true;
      try {
        await addSupplementRecord(record, effectiveShop);
        showToast(`已登记补单 ${record.order_id}`, "success");
      } catch (err) {
        const message = formatApiError(err, "登记补单失败");
        if (errorEl) errorEl.textContent = message;
        showToast(message, "error");
      } finally {
        if (addBtn) addBtn.disabled = !canWrite;
      }
    });
    view?.querySelectorAll("[data-supplement-channel-option]").forEach((btn) => {
      btn.addEventListener("click", () => handleSupplementChannelOptionClick(btn));
    });
    view?.querySelectorAll("[data-supplement-remove]").forEach((btn) => btn.addEventListener("click", async () => {
      const shop = btn.dataset.supplementShop || effectiveShop || "";
      const itemId = btn.dataset.supplementItem || "";
      const orderId = btn.dataset.supplementOrder || "";
      if (!canWrite || !shop) {
        showToast("当前没有可用店铺，无法删除补单", "error");
        return;
      }
      if (!itemId || !orderId) return;
      const targetRecord = supplementRecordOf(shop, itemId, orderId);
      const targetGroupId = String(targetRecord?.group_id ?? "").trim();
      const groupMembers = targetGroupId
        ? (state.supplementsItems || []).filter((rec) => (
          String(rec.group_id ?? "").trim() === targetGroupId
          && String(rec.shop ?? shop) === String(shop)
        ))
        : [];
      const isGroup = groupMembers.length > 1;
      const deletePrompt = isGroup
        ? `确认删除整组合并订单（含 ${groupMembers.length} 个原单：${groupMembers.map((rec) => String(rec.order_id ?? "")).join("、")}）？`
        : `确认删除补单记录（商品 ${itemId} / 订单 ${orderId}）？`;
      if (typeof confirm === "function" && !confirm(deletePrompt)) return;
      try {
        await removeSupplementRecord(itemId, orderId, shop);
        showToast(isGroup
          ? `已删除整组合并订单（${groupMembers.length} 个原单）`
          : `已删除补单 ${orderId}`, "success");
      } catch (err) {
        showToast(formatApiError(err, "删除补单失败"), "error");
      }
    }));
    view?.querySelectorAll("[data-supplement-channel-save]").forEach((btn) => {
      btn.addEventListener("click", async () => { await saveSupplementChannelFromButton(btn); });
    });
    const lookupForm = $("supplementLookupForm");
    lookupForm?.addEventListener("submit", async (ev) => {
      ev?.preventDefault?.();
      await lookupSupplementOrder();
    });
    const lookupInput = $("supplementLookupOrderId");
    lookupInput?.addEventListener("input", () => handleSupplementOrderInput(lookupInput));
    const importInput = $("supplementImportOrderId");
    importInput?.addEventListener("input", () => handleSupplementOrderInput(importInput));
    const importForm = $("supplementImportForm");
    importForm?.addEventListener("submit", async (ev) => {
      ev?.preventDefault?.();
      await previewSupplementSnapshot();
    });
    const importFile = $("supplementImportFile");
    importFile?.addEventListener("change", () => {
      const file = importFile.files?.[0] || null;
      const errorEl = $("supplementImportError");
      const hintEl = $("supplementImportFileHint");
      const statusEl = $("supplementImportStatus");
      if (errorEl) errorEl.textContent = "";
      if (statusEl) statusEl.textContent = "";
      if (!file) {
        if (hintEl) hintEl.textContent = "";
        return;
      }
      if (Number(file.size) > MAX_SUPPLEMENT_SNAPSHOT_BYTES) {
        if (hintEl) hintEl.textContent = "";
        if (errorEl) errorEl.textContent = "JSON 快照文件不能超过 1MB，请重新导出或选择正确文件";
        return;
      }
      const size = Number(file.size) || 0;
      const sizeText = size >= 1024 * 1024
        ? `${(size / (1024 * 1024)).toFixed(1)} MB`
        : (size >= 1024 ? `${(size / 1024).toFixed(1)} KB` : `${size} B`);
      if (hintEl) hintEl.textContent = `已选择：${file.name || "快照文件"}（${sizeText}）`;
    });
    const importFallback = $("supplementImportFallback");
    importFallback?.addEventListener("toggle", async () => {
      if (importFallback.open) await loadSupplementBookmarklet();
    });
    const imageDialog = $("supplementImageDialog");
    imageDialog?.addEventListener("click", () => closeSupplementImageDialog());
    const imageClose = $("supplementImageDialogClose");
    imageClose?.addEventListener("click", (ev) => {
      ev?.stopPropagation?.();
      closeSupplementImageDialog();
    });
    paintSupplementLookup();
    paintSupplementBookmarklet();
  }

  async function renderWatchedSupplements() {
    stopSupplementLookupTasks();
    state.supplementsLookupSeq = Number(state.supplementsLookupSeq || 0) + 1;
    state.supplementsLookupInput = "";
    state.supplementsImportInput = "";
    state.supplementsChannelEditKey = "";
    state.supplementsChannelDraft = {};
    closeSupplementImageDialog();
    const seq = state.supplementsLookupSeq;
    state.supplementsBatch = createSupplementBatch("", { seq });
    state.supplementsLookup = createSupplementLookupEntry("", "", { seq, status: "idle" });
    const watchData = await api("/api/watched", { shop: state.shop }).catch(() => ({ items: [], candidates: [] }));
    const watched = Array.isArray(watchData?.items) ? watchData.items : [];
    const candidates = Array.isArray(watchData?.candidates) ? watchData.candidates : [];
    const effectiveShop = String(state.shop || watchData?.shop || "").trim();
    const data = await api("/api/supplements", { shop: effectiveShop });
    const items = Array.isArray(data?.items) ? data.items : [];
    state.supplementsShop = effectiveShop;
    state.supplementsItems = items;
    state.supplementsWatched = watched;
    state.supplementsCandidates = candidates;
    paintWatchedSupplements(items, watched, effectiveShop);
  }

  async function renderWatched() {
    const [data, watchData] = await Promise.all([
      api("/api/hourly", { shop: state.shop, date: state.hourlyDate, all_snapshots: state.hourlyAllSnapshots ? "1" : "0" }),
      api("/api/watched", { shop: state.shop }),
      fetchShopSources(),
    ]);
    state.hourlyDate = data.report_date || "";
    const board = data.link_hourly_board || [];
    const alerts = data.alerts || [];
    const thresholds = data.thresholds || {};
    const watchedList = watchData.items || [];
    const candidates = watchData.candidates || [];
    const flowRows = data.flow_hourly || [];
    const dates = data.available_dates || [];
    const isDelta = state.hourlyMode === "delta";
    const modeLabel = isDelta ? "小时增量" : "当日累计";

    if (!state.hourlyFocusItemId || !board.some((b) => b.item_id === state.hourlyFocusItemId)) {
      state.hourlyFocusItemId = board.length ? board[0].item_id : "";
    }
    const activeLink = board.find((b) => b.item_id === state.hourlyFocusItemId) || null;
    const sourceByHour = [data.item_hourly || [], data.ad_hourly || [], flowRows]
      .map((rows) => new Map(rows.map((row) => [row.hour, row])));
    const linkRows = (activeLink?.rows || []).map((row) => {
      const metrics = (isDelta ? row.delta : row.cumulative) || {};
      const supplementCount = supplementCountOf(
        metrics.supplement_count ?? row.supplement_count ?? row.metrics?.supplement_count,
      );
      const supplementFollowupCount = supplementCountOf(
        metrics.supplement_followup_count
        ?? row.supplement_followup_count
        ?? row.metrics?.supplement_followup_count,
      );
      const { label, comparablePayWindow } = hourlyReportWindows(
        row, isDelta, sourceByHour.map((slots) => slots.get(row.hour)),
      );
      const paid = calculateReportPaidMetrics(metrics, comparablePayWindow);
      const channels = Object.values(paid.channels);
      const sourceLabel = [
        label,
        !comparablePayWindow && isNum(metrics.pay_amt) && paid.spend !== null
          ? "商品与推广窗口不同，费比留空" : "",
        channels.some((channel) => channel.participates) && (paid.spend === null || paid.attributedAmount === null)
          ? "推广字段缺失" : "",
        supplementCount ? `已扣补单 ${supplementCount} 笔` : "",
        supplementFollowupCount
          ? `同买家追加购买已扣金额/件数 ${supplementFollowupCount} 笔，不额外增加下单数` : "",
        channels.some((channel) => channel.spend < 0 || channel.attributed < 0) ? "推广含负值" : "",
      ].filter(Boolean).join(" · ");
      return {
        ...row,
        metrics,
        paid,
        comparablePayWindow,
        sourceLabel,
        supplementCount,
        supplementFollowupCount,
      };
    });
    const hasSupplements = linkRows.some((r) => r.supplementCount > 0 || r.supplementFollowupCount > 0);

    const validPaidRows = linkRows.filter((r) => !r.missing);
    if (!state.hourlyPaidHour || !linkRows.some((r) => r.hour === state.hourlyPaidHour)) {
      state.hourlyPaidHour = validPaidRows.length
        ? validPaidRows[validPaidRows.length - 1].hour
        : (linkRows.length ? linkRows[linkRows.length - 1].hour : "");
    }
    const paidRow = linkRows.find((r) => r.hour === state.hourlyPaidHour)
      || (validPaidRows.length ? validPaidRows[validPaidRows.length - 1] : null);
    const { feeRatio: totalFeeRatio, roi: totalRoi, spend: totalPaidSpend, attributedAmount, channels } =
      paidRow?.paid || calculateReportPaidMetrics({});
    const linkPayAmt = paidRow?.metrics.pay_amt;
    const paidSlices = REPORT_AD_CHANNELS.map((channel) => ({ ...channel, value: channels[channel.key].spend }));

    if (!state.hourlySelectedFlow || !flowRows.some((r) => r.hour === state.hourlySelectedFlow)) {
      state.hourlySelectedFlow = flowRows.length ? flowRows[flowRows.length - 1].hour : "";
    }
    const focusFlowSeries = activeLink
      ? flowRows.filter((s) => s.items && s.items[activeLink.item_id]).map((s) => ({ ...s, ...s.items[activeLink.item_id] }))
      : [];
    const selFocusFlow = focusFlowSeries.find((r) => r.hour === state.hourlySelectedFlow)
      || (focusFlowSeries.length ? focusFlowSeries[focusFlowSeries.length - 1] : null);

    const uvChartRows = linkRows.filter((r) => isNum(r.metrics.uv)).map((r) => ({
      hour: r.hour.slice(0, 2), title: r.hour, val: Number(r.metrics.uv),
    }));
    const spendChartRows = linkRows.filter((r) => isNum(r.paid.channels.ztc.spend)).map((r) => ({
      hour: r.hour.slice(0, 2), title: r.hour, val: r.paid.channels.ztc.spend,
    }));

    const alertsHtml = alerts.length
      ? `<div class="alerts-strip">${alerts.map((a) => `
          <div class="alert-card ${esc(a.level)}">
            <div class="alert-title">${a.level === "danger" ? "🔴" : a.level === "warn" ? "🟡" : "🟢"} ${esc(a.title)}</div>
            <div class="alert-detail">${esc(a.detail)}</div>
          </div>`).join("")}</div>`
      : `<div class="card" style="padding:10px 14px;"><span class="card-sub">✅ 今日关注商品最新整点无触发异动预警（高花费零成交阈值 ¥${thresholds.high_spend_zero_dir_orders ?? 80}）</span></div>`;

    const watchManagerHtml = "";

    const thresholdHtml = state.showThresholdEditor ? `
      <div class="card" style="border-color:var(--accent-2);">
        <div class="card-header">
          <div class="card-title">小时异动预警阈值配置</div>
          <button class="btn btn-ghost" id="closeThBtn">收起</button>
        </div>
        <div class="toolbar">
          <label class="card-sub">高花费零成交(元) <input class="input" id="thHighSpend" type="number" style="width:80px;" value="${thresholds.high_spend_zero_dir_orders ?? 80}" /></label>
          <label class="card-sub">花费突增比例 <input class="input" id="thSpikeRatio" type="number" step="0.1" style="width:70px;" value="${thresholds.spend_spike_ratio ?? 0.8}" /></label>
          <label class="card-sub">搜索起量UV <input class="input" id="thSearchUv" type="number" style="width:70px;" value="${thresholds.search_uv_spike ?? 2}" /></label>
          <label class="card-sub">高访客零支付UV <input class="input" id="thLowCvrUv" type="number" style="width:70px;" value="${thresholds.low_cvr_min_uv ?? 50}" /></label>
          <button class="btn btn-primary" id="saveThBtn">保存阈值</button>
        </div>
      </div>` : "";

    $("viewRoot").innerHTML = `
      ${alertsHtml}
      ${watchManagerHtml}
      ${thresholdHtml}

      ${renderProductSwitcherCard({
        title: `选择关注商品（共 ${board.length} 款）`,
        subtitle: "点击商品卡片切换下方「小时经营表」与流量来源详情",
        items: board,
        activeId: state.hourlyFocusItemId,
        dataAttr: "data-hourly-pick-item",
        actionsHtml: `<button class="btn" id="gotoSyncWatchBtn">配置关注商品 (${watchedList.length})</button>`,
        contextHtml: shopSourceBannerHtml(watchData.shop || data.shop || state.shop, { compact: true }),
        renderSub: (b) => {
          const validRows = (b.rows || []).filter((r) => !r.missing);
          const latest = validRows.length ? validRows[validRows.length - 1] : null;
          const c = latest?.cumulative || {};
          return {
            left: latest ? `${esc(latest.hour)} 累计` : "暂无整点",
            right: latest ? `<strong>${fmtCny(c.pay_amt, 0)}</strong> · UV ${fmtInt(c.uv)}` : `ID ${esc(b.item_id)}`,
          };
        },
      })}

      <div class="card">
        <div class="card-header">
          <div class="item-head">
            ${activeLink?.pict_url ? `<img class="item-thumb item-thumb-lg" src="${esc(activeLink.pict_url)}" referrerpolicy="no-referrer" alt="" />` : ""}
            <div>
              <div class="card-title">关注商品 · 小时经营表 <span class="badge ${isDelta ? "amber" : "blue"}">${modeLabel}</span> <span class="badge ${state.hourlyAllSnapshots ? "amber" : ""}">${state.hourlyAllSnapshots ? "全量时间粒度" : "严格整点 ≤5m"}</span>${hasSupplements ? `<span class="badge amber supplement-deduct-badge" title="${esc(SUPPLEMENT_DEDUCT_HINT)}">含补单扣除</span>` : ""}</div>
              <div class="card-sub">${activeLink ? `${activeLink.watched ? "★ 关注中 · " : ""}${activeLink.alias ? `[${esc(activeLink.alias)}] ` : ""}${esc(activeLink.title)}（${esc(activeLink.item_id)}）` : "暂无关注商品数据"}</div>
              ${hasSupplements ? `<div class="card-sub supplement-deduct-note">补单扣除已计入本表：商品成交金额、支付件数、支付人数、访客各扣一次；同日同品同买家合并后按组只扣 1 笔（直通车扣直接成交笔数、归因金额、归因订单并保留点击花费，搜索按应扣买家/访客扣搜索买家与访客）；费比=推广花费÷扣减后商品成交金额，转化率按扣减后口径计算。</div>` : ""}
            </div>
          </div>
          <div class="toolbar">
            ${activeLink?.watched ? `<button class="btn" id="editFocusAliasBtn">改备注</button>` : ""}
            <button class="btn" id="toggleThBtn">预警阈值</button>
            <label class="toggle-chip ${state.hourlyAllSnapshots ? "active" : ""}" title="关闭时仅显示整点后 5 分钟内（:00~:05）采集的严格整点快照；开启后显示全部时间粒度的采集快照">
              <input type="checkbox" id="hourlyAllSnapToggle" ${state.hourlyAllSnapshots ? "checked" : ""} />
              <span>全量数据</span>
            </label>
            <div class="preset-group" id="hourlyModeToggle">
              <button class="pill ${!isDelta ? "active" : ""}" data-mode="cumulative">累计数据</button>
              <button class="pill ${isDelta ? "active" : ""}" data-mode="delta">增量模式</button>
            </div>
            ${renderCalendarTrigger("hourlyDateCal", data.report_date)}
            ${activeLink ? `<button class="btn" id="focusLinkDrawerBtn">30天/SKU</button>` : ""}
          </div>
        </div>

        <div class="table-wrap">
          <table class="hourly-main-table">
            <thead><tr>
              <th>${state.hourlyAllSnapshots ? "采集时间" : "整点"}</th>
              <th class="num col-group-start">成交金额</th>
              <th class="num">访客</th>
              <th class="num col-group-start">支付件数</th>
              <th class="num">支付人数</th><th class="num col-rate" title="支付率 = 补单扣减后支付人数 ÷ 补单扣减后访客">支付率</th>
              <th class="num col-group-start">加购</th><th class="num col-rate">加购率</th>
              <th class="num col-group-start">收藏</th><th class="num col-rate">收藏率</th>
              <th class="num col-group-start">搜索访客<span class="sub-code">商品及其他</span></th>
              <th class="num">搜索成交</th><th class="num col-rate" title="搜索转化率 = 补单扣减后搜索成交 ÷ 补单扣减后搜索访客">搜索转化率</th>
              <th class="num col-group-start" title="费比 = 推广花费 ÷ 补单扣减后商品成交金额；直通车补单保留点击花费">费比</th>
              <th class="num">ROI</th>
            </tr></thead>
            <tbody>
              ${[...linkRows].reverse().map((r) => {
                const m = r.metrics;
                const { feeRatio, roi } = r.paid;
                const warnParts = [
                  !r.comparablePayWindow && isNum(m.pay_amt) && r.paid.spend !== null ? "窗口不同" : "",
                  Object.values(r.paid.channels).some((ch) => ch.participates) && (r.paid.spend === null || r.paid.attributedAmount === null) ? "字段缺失" : "",
                  Object.values(r.paid.channels).some((ch) => ch.spend < 0 || ch.attributed < 0) ? "含负值" : "",
                ].filter(Boolean);
                return `<tr${r.missing ? ` style="opacity:0.55;"` : ""}>
                  <td title="${esc(r.sourceLabel)}"><strong>${esc(r.hour)}</strong>${!r.missing && isDelta && r.span_hours && r.span_hours > 1.35 ? `<span class="span-tag" title="距上一有效快照 ${r.span_hours.toFixed(1)} 小时">${r.span_hours.toFixed(1)}h</span>` : ""}${renderSupplementDeductHint(r.supplementCount, r.supplementFollowupCount)}${warnParts.length ? `<span class="sub-code">${esc(warnParts.join(" · "))}</span>` : ""}</td>
                  <td class="num col-group-start"><strong>${fmtCny(m.pay_amt, 2)}</strong></td>
                  <td class="num"><strong>${fmtInt(m.uv)}</strong></td>
                  <td class="num col-group-start"><strong>${fmtInt(m.pay_units)}</strong></td>
                  <td class="num"><strong>${fmtInt(m.pay_buyers)}</strong></td>
                  <td class="num col-rate">${fmtRate(m.pay_buyers, m.uv)}</td>
                  <td class="num col-group-start">${fmtInt(m.cart_cnt)}</td>
                  <td class="num col-rate">${fmtRate(m.cart_cnt, m.uv)}</td>
                  <td class="num col-group-start">${fmtInt(m.collect_cnt)}</td>
                  <td class="num col-rate">${fmtRate(m.collect_cnt, m.uv)}</td>
                  <td class="num col-group-start"><strong>${fmtInt(m.search_item_uv)}</strong></td>
                  <td class="num"><strong>${fmtInt(m.search_item_pay_buyers)}</strong></td>
                  <td class="num col-rate">${fmtRate(m.search_item_pay_buyers, m.search_item_uv)}</td>
                  <td class="num col-group-start"><strong>${fmtPct(feeRatio, 1)}</strong></td>
                  <td class="num"><strong>${isNum(roi) ? fmtNum(roi, 2) + "x" : "—"}</strong></td>
                </tr>`;
              }).join("") || `<tr><td colspan="15" class="empty-state">${state.hourlyAllSnapshots ? "该商品当日暂无采集数据，可点右上角「立即采集」抓取" : "当日暂无严格整点快照（仅显示 :00~:05 内采集的数据），可打开上方「全量数据」开关查看全部采集记录"}</td></tr>`}
            </tbody>
          </table>
        </div>

        <div style="margin-top:16px;">
          <div class="paid-header-bar">
            <div>
              <div class="card-title">付费统计 · ${esc(paidRow?.hour || "—")} <span class="badge ${isDelta ? "amber" : "blue"}">${modeLabel}</span></div>
              <div class="card-sub" style="margin-top:3px;">直通车 · 人群推广 · 全站推广（万相台口径 · 直接成交笔数 · 点击下方任意整点行切换时段）</div>
              <div class="card-sub" style="margin-top:2px;">付费合计 <strong>${fmtCny(totalPaidSpend, 2)}</strong> ｜ 归因成交 <strong>${fmtCny(attributedAmount, 2)}</strong> ｜ 单品成交 <strong>${fmtCny(linkPayAmt, 2)}</strong></div>
              ${hasSupplements ? `<div class="card-sub" style="margin-top:2px;">补单扣除：商品成交金额/件数/买家/访客各扣一次；同日同品同买家合并后按组只扣 1 笔（直通车扣直接成交笔数、归因金额、归因订单（保留点击花费）或搜索买家/访客）；费比=推广花费÷扣减后商品成交金额，转化率按扣减后口径计算。</div>` : ""}
            </div>
            <div class="paid-header-metrics">
              <div class="mini-kpi">
                <div class="mini-kpi-label">总费比</div>
                <div class="mini-kpi-val">${fmtPct(totalFeeRatio, 1)}</div>
              </div>
              <div class="mini-kpi">
                <div class="mini-kpi-label">综合 ROI</div>
                <div class="mini-kpi-val">${isNum(totalRoi) ? fmtNum(totalRoi, 2) + "x" : "—"}</div>
              </div>
              ${renderDonutChart(paidSlices, totalPaidSpend)}
            </div>
          </div>

          <div class="table-wrap">
            <table>
              <thead><tr>
                <th>整点</th>
                <th class="num">直通车花费</th><th class="num" title="直通车 ROI = 补单扣减后直通车归因成交金额 ÷ 直通车花费（点击花费保留）">直通车ROI</th><th class="num">直通车PPC</th><th class="num">直通车点击</th>
                <th class="num" title="直通车直接成交笔数：同日同品同买家合并后按组只扣 1 笔，不按原单逐笔扣">直通车成交</th><th class="num" title="直通车转化率 = 补单扣减后直通车直接成交笔数 ÷ 点击（点击花费保留）">直通车转化率</th>
                <th class="num">直通车加购</th><th class="num">直通车加购率</th>
                <th class="num">直通车收藏</th><th class="num">直通车收藏率</th>
                <th class="num">人群花费</th><th class="num">人群ROI</th><th class="num">人群PPC</th><th class="num">人群点击</th>
                <th class="num">人群成交</th><th class="num">人群转化率</th>
                <th class="num">人群加购</th><th class="num">人群加购率</th>
                <th class="num">人群收藏</th><th class="num">人群收藏率</th>
                <th class="num">全站花费</th><th class="num">全站ROI</th><th class="num">全站PPC</th><th class="num">全站点击</th>
                <th class="num">全站成交</th><th class="num">全站转化率</th>
                <th class="num">全站加购</th><th class="num">全站加购率</th>
                <th class="num">全站收藏</th><th class="num">全站收藏率</th>
              </tr></thead>
              <tbody>
                ${[...linkRows].reverse().map((r) => {
                  const m = r.metrics;
                  const active = paidRow && r.hour === paidRow.hour;
                  const { ztc, crowd, site } = r.paid.channels;
                  const threshold = thresholds.high_spend_zero_dir_orders ?? 80;
                  const badZtc = isDelta && ztc.spend !== null && ztc.spend >= threshold && isNum(m.ztc_dir_orders) && Number(m.ztc_dir_orders) === 0;
                  const badCrw = isDelta && crowd.spend !== null && crowd.spend >= threshold && isNum(m.crowd_dir_orders) && Number(m.crowd_dir_orders) === 0;
                  return `<tr class="clickable" data-paid-hour="${esc(r.hour)}" style="${active ? "background:var(--accent-soft);" : ""}">
                    <td><strong>${esc(r.hour)}</strong></td>
                    <td class="num" style="${badZtc ? "color:var(--red);font-weight:800;" : ""}"><strong>${fmtCny(ztc.spend, 2)}</strong></td>
                    <td class="num"><strong>${fmtNum(ztc.roi, 2)}</strong></td>
                    <td class="num">${fmtCny(calcPpc(ztc.spend, m.ztc_clicks), 2)}</td>
                    <td class="num"><strong>${fmtInt(m.ztc_clicks)}</strong></td>
                    <td class="num"><strong>${fmtInt(m.ztc_dir_orders)}</strong></td>
                    <td class="num" style="color:var(--muted);">${fmtRate(m.ztc_dir_orders, m.ztc_clicks)}</td>
                    <td class="num"><strong>${fmtInt(m.ztc_carts)}</strong></td>
                    <td class="num" style="color:var(--muted);">${fmtRate(m.ztc_carts, m.ztc_clicks)}</td>
                    <td class="num"><strong>${fmtInt(m.ztc_collects)}</strong></td>
                    <td class="num" style="color:var(--muted);">${fmtRate(m.ztc_collects, m.ztc_clicks)}</td>
                    <td class="num" style="${badCrw ? "color:var(--red);font-weight:800;" : ""}"><strong>${fmtCny(crowd.spend, 2)}</strong></td>
                    <td class="num"><strong>${fmtNum(crowd.roi, 2)}</strong></td>
                    <td class="num">${fmtCny(calcPpc(crowd.spend, m.crowd_clicks), 2)}</td>
                    <td class="num"><strong>${fmtInt(m.crowd_clicks)}</strong></td>
                    <td class="num"><strong>${fmtInt(m.crowd_dir_orders)}</strong></td>
                    <td class="num" style="color:var(--muted);">${fmtRate(m.crowd_dir_orders, m.crowd_clicks)}</td>
                    <td class="num"><strong>${fmtInt(m.crowd_carts)}</strong></td>
                    <td class="num" style="color:var(--muted);">${fmtRate(m.crowd_carts, m.crowd_clicks)}</td>
                    <td class="num"><strong>${fmtInt(m.crowd_collects)}</strong></td>
                    <td class="num" style="color:var(--muted);">${fmtRate(m.crowd_collects, m.crowd_clicks)}</td>
                    <td class="num">${fmtCny(site.spend, 2)}</td>
                    <td class="num">${fmtNum(site.roi, 2)}</td>
                    <td class="num">${fmtCny(calcPpc(site.spend, m.site_clicks), 2)}</td>
                    <td class="num">${fmtInt(m.site_clicks)}</td>
                    <td class="num">${fmtInt(m.site_dir_orders)}</td>
                    <td class="num" style="color:var(--muted);">${fmtRate(m.site_dir_orders, m.site_clicks)}</td>
                    <td class="num">${fmtInt(m.site_carts)}</td>
                    <td class="num" style="color:var(--muted);">${fmtRate(m.site_carts, m.site_clicks)}</td>
                    <td class="num">${fmtInt(m.site_collects)}</td>
                    <td class="num" style="color:var(--muted);">${fmtRate(m.site_collects, m.site_clicks)}</td>
                  </tr>`;
                }).join("") || `<tr><td colspan="31" class="empty-state">暂无数据</td></tr>`}
              </tbody>
            </table>
          </div>
        </div>

        <div class="grid-2" style="margin-top:14px;">
          <div>
            <div class="card-sub" style="margin-bottom:6px;">每整点${modeLabel}访客</div>
            ${renderSimpleBarChart(uvChartRows, "hour", "val", `${modeLabel}访客`, "var(--chart-1)", "时")}
          </div>
          <div>
            <div class="card-sub" style="margin-bottom:6px;">每整点${modeLabel}直通车花费</div>
            ${renderSimpleBarChart(spendChartRows, "hour", "val", `${modeLabel}直通车花费`, "var(--chart-2)", "时")}
          </div>
        </div>
      </div>

      ${selFocusFlow ? `<details class="card">
        <summary style="cursor:pointer;font-weight:700;font-size:13px;">展开三级流量来源明细（${esc(selFocusFlow.hour)} · ${modeLabel}）</summary>
        <div style="margin-top:10px;" class="table-wrap">
          <table>
            <thead><tr><th>流量来源</th><th class="num">层级</th><th class="num">${isDelta ? "小时UV" : "访客UV"}</th><th class="num">占比</th><th class="num">${isDelta ? "小时成交人数" : "成交人数"}</th><th class="num">支付金额</th></tr></thead>
            <tbody>
              ${(selFocusFlow.channels || []).map((ch) => {
                const indent = Math.max(0, (Number(ch.pageLevel) || 1) - 1) * 16;
                return `<tr>
                  <td style="padding-left:${10 + indent}px;">${esc(ch.pageName)}<span class="sub-code">${esc(ch.path)}</span></td>
                  <td class="num">L${esc(ch.pageLevel || "")}</td>
                  <td class="num"><strong>${fmtInt(isDelta ? ch.delta_uv : ch.cum_uv)}</strong></td>
                  <td class="num">${fmtPct(ch.cum_uvRatio, 2)}</td>
                  <td class="num"><strong>${fmtInt(isDelta ? ch.delta_payByrCnt : ch.cum_payByrCnt)}</strong></td>
                  <td class="num">${fmtCny(isDelta ? ch.delta_payAmt : ch.cum_payAmt, 2)}</td>
                </tr>`;
              }).join("")}
            </tbody>
          </table>
        </div>
      </details>` : ""}`;

    $("hourlyModeToggle").querySelectorAll("button[data-mode]").forEach((btn) => btn.addEventListener("click", () => { state.hourlyMode = btn.dataset.mode; renderWatched(); }));
    $("hourlyAllSnapToggle")?.addEventListener("change", (e) => { state.hourlyAllSnapshots = !!e.target.checked; state.hourlyPaidHour = ""; state.hourlySelectedFlow = ""; renderWatched(); });
    mountCalendarPicker("hourlyDateCal", {
      value: data.report_date,
      availableDates: dates,
      allowToday: true,
      onSelect: (iso) => {
        state.hourlyDate = iso;
        state.hourlyFocusItemId = "";
        renderWatched();
      },
      onMissing: (iso) => {
        if (iso === _localTodayIso()) {
          if (confirm("今日尚无实时快照，是否立即采集一次小时报数据？")) triggerSync("watched_hourly");
        } else if (confirm(`日期 ${iso} 暂无小时快照（平台不支持回补历史整点）。是否尝试补全 ${iso} 的正式日结数据？`)) {
          triggerDailyBackfillDates([iso]);
        }
      },
    });
    document.querySelectorAll("[data-hourly-pick-item]").forEach((btn) => btn.addEventListener("click", () => {
      const iid = btn.dataset.hourlyPickItem;
      if (!iid || iid === state.hourlyFocusItemId) return;
      state.hourlyFocusItemId = iid;
      state.watchedAdsItemId = iid;
      state.hourlyPaidHour = "";
      renderWatched();
    }));
    document.querySelectorAll("tr[data-paid-hour]").forEach((tr) => tr.addEventListener("click", () => { state.hourlyPaidHour = tr.dataset.paidHour; renderWatched(); }));
    $("focusLinkDrawerBtn")?.addEventListener("click", () => activeLink && openProductDrawer(activeLink.item_id, activeLink.title));
    $("editFocusAliasBtn")?.addEventListener("click", async () => {
      if (!activeLink) return;
      const next = prompt(`修改商品 ${activeLink.item_id} 的备注（留空可清除备注）：`, activeLink.alias || "");
      if (next === null) return;
      try {
        await postJson("/api/watched", { action: "update_alias", shop: state.shop, item_id: activeLink.item_id, alias: next.trim() });
        renderWatched();
      } catch (err) { alert(err.message); }
    });
    $("gotoSyncWatchBtn")?.addEventListener("click", gotoWatchedCards);
    $("toggleThBtn")?.addEventListener("click", () => { state.showThresholdEditor = !state.showThresholdEditor; renderWatched(); });
    $("closeThBtn")?.addEventListener("click", () => { state.showThresholdEditor = false; renderWatched(); });
    $("saveThBtn")?.addEventListener("click", async () => {
      await postJson("/api/alerts/thresholds", {
        high_spend_zero_dir_orders: Number($("thHighSpend").value),
        spend_spike_ratio: Number($("thSpikeRatio").value),
        search_uv_spike: Number($("thSearchUv").value),
        low_cvr_min_uv: Number($("thLowCvrUv").value),
      });
      state.showThresholdEditor = false;
      renderWatched();
    });
    bindShopSourceLinks($("viewRoot"));
  }

  function watchedCardsMarkup() {
    return `
      <section class="card watched-cards" id="watchedCards" aria-labelledby="watchedCardsTitle">
        <div class="card-header">
          <div>
            <div class="auth-heading">
              <h2 class="card-title" id="watchedCardsTitle"></h2>
              <span class="badge blue">拖拽调整顺序 · 全局看板与通知同步生效</span>
            </div>
            <div class="card-sub">拖动卡片或点击前移/后移即可排序，小时报、日报、SKU、标题、投流及 Bark、飞书、钉钉通知会同步更新。</div>
          </div>
          <button class="btn btn-primary" type="button" data-watch-action="add">+ 添加关注商品</button>
        </div>
        <div class="ss-banner-slot" id="watchedShopSourceBanner"></div>
        <div class="watched-card-grid"></div>
        <p class="watched-status" role="status"></p>
      </section>

      <dialog class="watch-dialog watch-add-dialog" id="watchAddDialog" aria-labelledby="watchAddTitle">
        <div class="watch-dialog-header">
          <h2 class="card-title" id="watchAddTitle">添加关注商品</h2>
          <form method="dialog"><button class="btn" aria-label="关闭添加关注商品">关闭</button></form>
        </div>
        <form class="watch-dialog-body watch-add-form" id="watchAddForm">
          <div class="ss-banner-slot" id="watchAddShopSourceBanner"></div>
          <label>从本店主档选择
            <select class="select" id="watchCandidateSel"></select>
          </label>
          <label>商品 ID
            <input class="input" id="watchItemIdInput" inputmode="numeric" pattern="[0-9]+" required placeholder="可直接输入数字商品 ID" />
          </label>
          <label>备注（可选）
            <input class="input" id="watchAliasInput" placeholder="如 188 主推" />
          </label>
          <div class="toolbar">
            <button class="btn btn-primary" type="submit">添加关注商品</button>
            <span class="watch-form-error" role="alert"></span>
          </div>
        </form>
      </dialog>`;
  }

  function bindWatchedCards(initialData, shop, renderSummary) {
    const section = $("watchedCards");
    const title = $("watchedCardsTitle");
    const grid = section?.querySelector(".watched-card-grid");
    const status = section?.querySelector(".watched-status");
    const dialog = $("watchAddDialog");
    const form = $("watchAddForm");
    const select = $("watchCandidateSel");
    const idInput = $("watchItemIdInput");
    const aliasInput = $("watchAliasInput");
    const formError = form?.querySelector(".watch-form-error");
    if (!section || !title || !grid) return null;

    let data = initialData || {};
    let items = data.items || [];
    let busy = false;
    let editing = null;
    let dragSource = null;
    let dragTarget = null;
    const resolveShop = () => (shop || data.shop || undefined);
    const watchedSourceBanner = $("watchedShopSourceBanner");
    const addSourceBanner = $("watchAddShopSourceBanner");

    function renderWatchedSourceBanners() {
      const currentShop = resolveShop() || state.shop || state.meta?.active_shop || "";
      if (watchedSourceBanner) {
        watchedSourceBanner.innerHTML = shopSourceBannerHtml(currentShop, { contextLabel: "添加和采集将按该店铺关联账号执行" });
        bindShopSourceLinks(watchedSourceBanner, () => dialog?.close?.());
      }
      if (addSourceBanner) {
        addSourceBanner.innerHTML = shopSourceBannerHtml(currentShop, { contextLabel: "新关注商品将归属此店铺" });
        bindShopSourceLinks(addSourceBanner, () => dialog?.close?.());
      }
    }

    function renderCards(focusId, focusAction) {
      title.textContent = `关注商品卡（${items.length} 款）`;
      renderSummary(items);
      renderWatchedSourceBanners();
      const cannotAdd = busy || editing !== null;
      const addHeaderBtn = section.querySelector('[data-watch-action="add"]');
      if (addHeaderBtn) addHeaderBtn.disabled = cannotAdd;
      grid.innerHTML = items.map((item, index) => {
        const id = esc(item.item_id);
        const fullTitle = esc(item.title || item.item_id);
        const isEditing = editing === item.item_id;
        const disabled = busy || editing !== null ? "disabled" : "";
        return `
          <article class="watched-product-card" data-watch-id="${id}" draggable="${!busy && editing === null}">
            <div class="watched-product-top">
              <span class="badge watched-rank${index === 0 ? " watched-rank-first" : ""}">#${index + 1}</span>
              <span class="watched-drag-handle" title="拖动排序" aria-hidden="true">⋮⋮</span>
              <span class="badge ${item.qn_state === "出售中" ? "green" : ""}">${esc(item.qn_state || "主档无状态")}</span>
            </div>
            <div class="watched-product-main">
              <div class="watched-product-thumb" aria-hidden="true">
                <span>无图</span>
                ${item.pict_url ? `<img src="${esc(item.pict_url)}" alt="" referrerpolicy="no-referrer" draggable="false" />` : ""}
              </div>
              <div class="watched-product-meta">
                ${isEditing ? `
                  <form class="watched-alias-form">
                    <input class="input" aria-label="商品备注" value="${esc(item.alias || "")}" placeholder="填写备注" ${busy ? "disabled" : ""} />
                    <button class="btn" type="submit" ${busy ? "disabled" : ""}>保存</button>
                    <button class="btn btn-ghost" type="button" data-watch-action="cancel" ${busy ? "disabled" : ""}>取消</button>
                  </form>` : `
                  <div class="watched-alias-line">
                    <strong title="${esc(item.alias || item.title || item.item_id)}">${esc(item.alias || item.title || item.item_id)}</strong>
                    <button class="btn btn-ghost" type="button" data-watch-action="edit" ${disabled}>编辑</button>
                  </div>`}
                <div class="watched-product-title" title="${fullTitle}">${fullTitle}</div>
                <div class="watched-product-id">ID: ${id}</div>
              </div>
            </div>
            <div class="watched-product-actions">
              <button class="btn" type="button" data-watch-action="previous" ${index === 0 ? "disabled" : disabled}>← 前移</button>
              <button class="btn" type="button" data-watch-action="next" ${index === items.length - 1 ? "disabled" : disabled}>后移 →</button>
              <button class="btn btn-ghost watched-remove" type="button" data-watch-action="remove" ${disabled}>移除</button>
            </div>
          </article>`;
      }).join("") + `<button class="watched-add-card" type="button" data-watch-action="add" ${cannotAdd ? "disabled" : ""}>+ 添加关注商品</button>`;

      if (focusId) {
        const card = [...(grid.querySelectorAll("[data-watch-id]") || [])].find((node) => node.dataset.watchId === focusId);
        const control = focusAction === "input" ? card?.querySelector("input") : card?.querySelector(`[data-watch-action="${focusAction}"]:enabled`);
        (control || card?.querySelector("[data-watch-action=edit]"))?.focus?.();
      }
    }

    grid.addEventListener("error", (event) => {
      if (typeof HTMLImageElement !== "undefined" && event.target instanceof HTMLImageElement) event.target.hidden = true;
    }, true);

    function updateData(result) {
      data = result || {};
      items = data.items || [];
    }

    async function reorder(from, to, focusId, focusAction) {
      if (busy || editing !== null || from === to || from < 0 || to < 0 || to >= items.length) return;
      const previous = items;
      items = [...previous];
      items.splice(to, 0, ...items.splice(from, 1));
      busy = true;
      if (status) status.textContent = "正在保存排序…";
      renderCards();
      try {
        const res = await postJson("/api/watched", {
          action: "reorder",
          shop: resolveShop(),
          item_ids: items.map((w) => w.item_id),
        });
        updateData(res);
        if (status) status.textContent = "✓ 排序已保存 · 全局看板与通知已同步";
        showToast("排序已保存 · 全局看板与通知已同步", "success");
      } catch (err) {
        items = previous;
        if (status) status.textContent = "";
        showToast("排序保存失败：" + formatApiError(err), "error");
      } finally {
        busy = false;
        renderCards(focusId, focusAction);
      }
    }

    section.addEventListener("click", async (event) => {
      const button = event.target?.closest?.("[data-watch-action]");
      if (!button || busy) return;
      const action = button.dataset.watchAction;
      if (action === "add") {
        form?.reset?.();
        if (formError) formError.textContent = "";
        const existing = new Set(items.map((item) => item.item_id));
        if (select) {
          select.innerHTML = `<option value="">选择商品或输入 ID</option>` + (data.candidates || [])
            .filter((item) => !existing.has(item.item_id))
            .map((item) => `<option value="${esc(item.item_id)}">${esc(item.state ? `[${item.state}] ` : "")}${esc(item.title || item.item_id)} (${esc(item.item_id)})</option>`)
            .join("");
        }
        dialog?.showModal?.();
        renderWatchedSourceBanners();
        fetchShopSources().then(() => {
          if (section.isConnected !== false) renderWatchedSourceBanners();
        });
        return;
      }
      const card = button.closest("[data-watch-id]");
      const iid = card?.dataset?.watchId;
      const index = items.findIndex((item) => item.item_id === iid);
      if (index < 0) return;
      if (action === "edit" || action === "cancel") {
        editing = action === "edit" ? iid : null;
        renderCards(iid, editing ? "input" : "edit");
      } else if (action === "previous" || action === "next") {
        await reorder(index, index + (action === "previous" ? -1 : 1), iid, action);
      } else if (action === "remove") {
        const label = items[index].alias || items[index].title || iid;
        if (!confirm(`确定移除关注商品「${label}」？`)) return;
        busy = true;
        renderCards();
        try {
          updateData(await postJson("/api/watched", { action: "remove", shop: resolveShop(), item_id: iid }));
          if (status) status.textContent = "已移除关注商品";
          showToast(`已移除关注商品「${label}」`, "info");
        } catch (err) {
          showToast("移除失败：" + formatApiError(err), "error");
        } finally {
          busy = false;
          renderCards();
        }
      }
    });

    grid.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (busy || editing === null) return;
      const input = event.target.querySelector("input");
      const button = event.target.querySelector("button[type=submit]");
      const iid = editing;
      busy = true;
      if (input) input.readOnly = true;
      if (button) button.disabled = true;
      try {
        updateData(await postJson("/api/watched", { action: "update_alias", shop: resolveShop(), item_id: iid, alias: (input?.value || "").trim() }));
        editing = null;
        if (status) status.textContent = "备注已保存";
        showToast("备注已保存", "success");
        busy = false;
        renderCards(iid, "edit");
      } catch (err) {
        showToast("保存备注失败：" + formatApiError(err), "error");
        if (input) input.readOnly = false;
        if (button) button.disabled = false;
      } finally {
        busy = false;
      }
    });

    select?.addEventListener("change", () => {
      if (select.value && idInput) idInput.value = select.value;
    });
    idInput?.addEventListener("input", () => {
      if (select && select.value !== idInput.value) select.value = "";
    });
    dialog?.addEventListener("cancel", (event) => {
      if (busy) event.preventDefault();
    });
    form?.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (busy) return;
      const iid = (idInput?.value || "").trim();
      if (!/^[0-9]+$/.test(iid) || items.some((item) => item.item_id === iid)) {
        if (formError) formError.textContent = /^[0-9]+$/.test(iid) ? "该商品已在关注列表中" : "请输入纯数字商品 ID";
        return;
      }
      const controls = [...(dialog?.querySelectorAll("input, select, button") || [])];
      busy = true;
      controls.forEach((node) => { node.disabled = true; });
      if (formError) formError.textContent = "正在校验商品…";
      try {
        const res = await postJson("/api/watched", {
          action: "add",
          shop: resolveShop(),
          item_id: iid,
          alias: (aliasInput?.value || "").trim(),
        });
        if (!state.shop && res?.added?.shop) state.shop = res.added.shop;
        updateData(res);
        if (section.isConnected !== false) state.hourlyFocusItemId = iid;
        dialog?.close?.();
        if (status) status.textContent = "已添加关注商品";
        showToast("已添加关注商品", "success");
      } catch (err) {
        if (formError) formError.textContent = formatApiError(err);
      } finally {
        busy = false;
        controls.forEach((node) => { node.disabled = false; });
        if (!dialog?.open) renderCards(iid, "edit");
      }
    });

    function clearDrag() {
      dragSource?.classList?.remove("is-drag-source");
      dragTarget?.classList?.remove("is-drop-target");
      dragSource = dragTarget = null;
    }

    grid.addEventListener("dragstart", (event) => {
      const card = event.target?.closest?.("[data-watch-id]");
      if (!card || busy || editing !== null || event.target?.closest?.("input, button")) {
        event.preventDefault();
        return;
      }
      dragSource = card;
      if (event.dataTransfer) {
        event.dataTransfer.effectAllowed = "move";
        event.dataTransfer.setData("text/plain", card.dataset.watchId);
      }
      card.classList.add("is-drag-source");
    });
    grid.addEventListener("dragover", (event) => {
      const target = event.target?.closest?.("[data-watch-id]");
      if (!dragSource) return;
      if (target !== dragTarget) {
        dragTarget?.classList?.remove("is-drop-target");
        dragTarget = target !== dragSource ? target : null;
        dragTarget?.classList?.add("is-drop-target");
      }
      if (dragTarget) {
        event.preventDefault();
        if (event.dataTransfer) event.dataTransfer.dropEffect = "move";
      }
    });
    grid.addEventListener("dragleave", (event) => {
      if (dragTarget?.contains?.(event.target) && !dragTarget.contains(event.relatedTarget)) {
        dragTarget.classList.remove("is-drop-target");
        dragTarget = null;
      }
    });
    grid.addEventListener("drop", (event) => {
      const target = event.target?.closest?.("[data-watch-id]");
      if (!dragSource || !target || target === dragSource) return;
      event.preventDefault();
      const from = items.findIndex((item) => item.item_id === dragSource.dataset.watchId);
      const to = items.findIndex((item) => item.item_id === target.dataset.watchId);
      clearDrag();
      void reorder(from, to);
    });
    grid.addEventListener("dragend", clearDrag);
    renderCards();
    return { reorder, getItems: () => items };
  }

  let syncRenderSeq = 0;

  async function renderSyncCenter() {
    const seq = ++syncRenderSeq;
    const shop = state.shop;
    const startTab = state.tab;
    const [jobsData, statusData, watchData] = await Promise.all([
      api("/api/jobs"),
      api("/api/sync/status"),
      api("/api/watched", { shop }),
      fetchShopSources(),
    ]);
    if (seq !== syncRenderSeq || state.tab !== startTab || state.shop !== shop) return;
    const jobs = jobsData.jobs || [];
    const caps = jobsData.capabilities || [];
    const scheduler = jobsData.scheduler || {};
    const runs = statusData.runs || [];
    const watchedCount = (watchData.items || []).length;

    const capById = Object.fromEntries(caps.map((c) => [c.id, c]));
    const displayJobName = (job) => (
      job.job_id === "watched_hourly" && (!job.name || job.name === "关注商品整点核心监控")
        ? "关注商品-小时报"
        : job.name
    );
    const jobNameById = Object.fromEntries(jobs.map((j) => [j.job_id, displayJobName(j)]));
    const displayJobDesc = (job) => {
      const raw = String(job.description || "").trim();
      if (job.job_id === "watched_hourly" && (!raw || raw.includes("不开浏览器"))) {
        return "每整点自动抓取关注商品的单品总览、实时流量来源与万相台计划实时数据";
      }
      return raw.replace(/（[^）]*不开浏览器[^）]*）/g, "").trim();
    };
    jobNameById.daily_backfill = "关注商品-日报";

    const lastRunByJob = {};
    for (const r of runs) {
      if (!lastRunByJob[r.job_id]) lastRunByJob[r.job_id] = r;
    }

    const platformTag = (plat) => plat === "alimama"
      ? `<span class="badge amber">万相台</span>`
      : `<span class="badge blue">生意参谋</span>`;

    const statusBadge = (st) => {
      if (st === "ok") return `<span class="badge green">成功</span>`;
      if (st === "running") return `<span class="badge blue">运行中</span>`;
      if (st === "partial") return `<span class="badge amber">部分成功</span>`;
      if (st === "error") return `<span class="badge red">失败</span>`;
      return `<span class="badge">${esc(st || "—")}</span>`;
    };

    const triggerLabel = (t) => ({
      ui: "手动点击",
      schedule: "定时自动",
      cron: "定时自动",
      cli: "命令行",
    }[t] || t || "—");

    const estimateSecondsPerLink = (job, count) => {
      const itemCnt = job.target_mode === "watched"
        ? Math.max(1, count)
        : (job.target_mode === "custom" ? Math.max(1, (job.custom_items || "").split(",").filter((x) => x.trim()).length) : 1);
      let totalSec = 0;
      for (const cid of (job.capabilities || [])) {
        const c = capById[cid];
        if (!c) continue;
        totalSec += (c.scope === "per_item" ? itemCnt : 1) * Number(c.est_seconds || 1.5);
      }
      return Math.max(1, Math.round(totalSec / itemCnt));
    };

    const targetLabel = (job, count) => {
      if (job.target_mode === "watched") return `全部关注商品（${count} 款）`;
      if (job.target_mode === "custom") {
        const ids = (job.custom_items || "").split(",").map((x) => x.trim()).filter(Boolean);
        return `指定商品（${ids.length} 款）`;
      }
      return "全店";
    };
    const targetSummary = (job, count) => `${targetLabel(job, count)} · 约 ${estimateSecondsPerLink(job, count)} 秒/链接`;

    const renderJobCard = (job) => {
      const isHourly = !!job.schedule_hourly;
      const last = lastRunByJob[job.job_id];
      const shownName = displayJobName(job);
      const shownDesc = displayJobDesc(job);
      const capRows = (job.capabilities || []).map((cid) => {
        const c = capById[cid];
        if (!c) {
          return `<div class="sync-cap-row"><span class="badge">${esc(cid)}</span></div>`;
        }
        const scopeNote = c.scope === "per_item" ? "按每款关注商品抓取" : "全店拉取 1 次后自动归属";
        return `
          <div class="sync-cap-row">
            ${platformTag(c.platform)}
            <div class="sync-cap-row-main">
              <div class="sync-cap-row-title">${esc(c.name)} <span class="muted" style="font-weight:400;font-size:11px;">· ${scopeNote}</span></div>
              <div class="sync-cap-row-fields">${esc(c.fields)}</div>
            </div>
          </div>`;
      }).join("");

      const scheduleDesc = isHourly
        ? "每天 01:00–23:00 整点"
        : "仅手动执行";

      return `
        <div class="sync-task-card ${isHourly ? "auto-hourly" : "manual"}" data-job-id="${esc(job.job_id)}">
          <div class="sync-task-head">
            <div>
              <div class="sync-task-name">${esc(shownName)}</div>
              ${shownDesc ? `<div class="sync-task-desc">${esc(shownDesc)}</div>` : ""}
            </div>
            ${isHourly
              ? `<span class="badge green">每小时整点</span>`
              : `<span class="badge">仅手动触发</span>`}
          </div>
          <div class="sync-task-meta">
            <div class="sync-meta-item">
              <span class="sync-meta-label">运行时间</span>
              <span class="sync-meta-val">${scheduleDesc}</span>
            </div>
            <div class="sync-meta-item">
              <span class="sync-meta-label">范围与耗时</span>
              <span class="sync-meta-val" ${job.target_mode === "watched" ? `data-watched-job-target="${esc(job.job_id)}"` : ""}>${esc(targetSummary(job, watchedCount))}</span>
            </div>
          </div>
          <div class="sync-cap-list">
            <div class="sync-cap-list-title">会执行的数据抓取（${(job.capabilities || []).length} 项）</div>
            ${capRows}
          </div>
          <div class="sync-task-foot">
            <div class="sync-task-last">
              ${last
                ? `最近运行：${esc(shortTs(last.started_at))} ${statusBadge(last.status)}`
                : `最近运行：暂无记录`}
            </div>
            <div class="sync-task-actions">
              <button class="btn btn-primary" data-run-job="${esc(job.job_id)}">立即执行</button>
              <button class="btn" data-edit-job="${esc(job.job_id)}">编辑</button>
              ${job.job_id !== "watched_hourly" ? `<button class="btn" data-del-job="${esc(job.job_id)}">删除</button>` : ""}
            </div>
          </div>
        </div>`;
    };

    const dailyLast = lastRunByJob.daily_backfill;
    const dailyTimesStr = (scheduler.daily_times || ["09:05", "12:05"]).join(" / ");
    const hourlyJobs = jobs.filter((j) => j.schedule_hourly);
    const manualJobs = jobs.filter((j) => !j.schedule_hourly);

    $("viewRoot").innerHTML = `
      <div class="card">
        <div class="card-header">
          <div>
            <div class="card-title">关注商品 · 采集任务</div>
            <div class="card-sub">区分自动整点调度任务与仅手动触发任务；SKU、标题词根等按需数据也可在对应页面点击按钮拉取</div>
          </div>
          <div class="toolbar">
            ${scheduler.hourly_builtin_enabled
              ? `<span class="badge green">自动整点调度已开启</span>`
              : scheduler.hourly_scheduler_source === "launchd"
                ? `<span class="badge green">系统 launchd 整点调度已启用</span>`
                : `<span class="badge">整点调度已手动关闭</span>`}
            <button class="btn" id="openNewJobBtn">+ 新建采集任务</button>
            <button type="button" class="btn" id="openTaskQueueBtn" data-open-task-detail>查看队列</button>
            <button class="btn btn-primary" id="syncWatchedNowBtn">立即采集关注商品</button>
          </div>
        </div>

        <div class="sync-watch-chips" id="syncWatchChips"></div>

        <div class="sync-group-block" id="syncAutoJobsGroup">
          <div class="sync-group-head">
            <div class="sync-group-title">
              <span>自动整点调度任务</span>
              <span class="badge green">${hourlyJobs.length + 1} 项</span>
            </div>
            <span class="card-sub">按整点与每日定时自动执行</span>
          </div>
          <div class="sync-plan-grid">
            ${hourlyJobs.map(renderJobCard).join("")}

            <div class="sync-task-card auto-daily">
              <div class="sync-task-head">
                <div>
                  <div class="sync-task-name">关注商品-日报</div>
                  <div class="sync-task-desc">自动抓取昨日及近 ${scheduler.daily_lookback_days || 7} 天已结算日结数据，供「关注商品 · 日报」查看</div>
                </div>
                <span class="badge blue">每天 ${esc(dailyTimesStr)}</span>
              </div>
              <div class="sync-task-meta">
                <div class="sync-meta-item">
                  <span class="sync-meta-label">运行时间</span>
                  <span class="sync-meta-val">每天 09:05（缺失 12:05 补抓）</span>
                </div>
                <div class="sync-meta-item">
                  <span class="sync-meta-label">抓取范围</span>
                  <span class="sync-meta-val">全店日结单品与推广计划</span>
                </div>
              </div>
              <div class="sync-cap-list">
                <div class="sync-cap-list-title">会执行的数据抓取（3 项）</div>
                <div class="sync-cap-row">
                  <span class="badge blue">生意参谋</span>
                  <div class="sync-cap-row-main">
                    <div class="sync-cap-row-title">商品日结核心指标</div>
                    <div class="sync-cap-row-fields">已结算访客、支付金额、支付人数、加购、收藏、转化率、客单价</div>
                  </div>
                </div>
                <div class="sync-cap-row">
                  <span class="badge blue">生意参谋</span>
                  <div class="sync-cap-row-main">
                    <div class="sync-cap-row-title">单品日结流量来源（手淘搜索-商品及其他）</div>
                    <div class="sync-cap-row-fields">无线端「手淘搜索-商品及其他」已结算访客与支付人数，与小时报完全同口径</div>
                  </div>
                </div>
                <div class="sync-cap-row">
                  <span class="badge amber">万相台</span>
                  <div class="sync-cap-row-main">
                    <div class="sync-cap-row-title">推广计划日结汇总</div>
                    <div class="sync-cap-row-fields">直通车 / 人群 / 全站推广的已结算花费、点击、成交额、费比、ROI</div>
                  </div>
                </div>
              </div>
              <div class="sync-task-foot">
                <div class="sync-task-last">
                  ${dailyLast
                    ? `最近运行：${esc(shortTs(dailyLast.started_at))} ${statusBadge(dailyLast.status)}`
                    : `最近运行：暂无记录`}
                </div>
                <div class="sync-task-actions">
                  <button class="btn btn-primary" id="syncBackfillDailyBtn">补全近 30 天日结</button>
                  <button class="btn" data-jump-tab="watched_daily">查看日报</button>
                </div>
              </div>
            </div>
          </div>
        </div>

        <div class="sync-group-block" id="syncManualJobsGroup">
          <div class="sync-group-head">
            <div class="sync-group-title">
              <span>仅手动触发任务</span>
              <span class="badge">${manualJobs.length} 项</span>
            </div>
            <span class="card-sub">不参与整点自动调度，随时可点「立即执行」按需抓取或编辑调整</span>
          </div>
          ${manualJobs.length
            ? `<div class="sync-plan-grid">${manualJobs.map(renderJobCard).join("")}</div>`
            : `<div class="sync-group-empty">暂无仅手动触发的任务，点击上方「+ 新建采集任务」并取消勾选「参与整点自动调度」即可创建。</div>`}
        </div>
      </div>

      <div class="card hidden" id="jobEditorCard">
        <div class="card-header">
          <div>
            <div class="card-title" id="jobFormTitle">新建自定义采集任务</div>
            <div class="card-sub">自由组合下方只读 API 采集能力；勾选「参与整点自动调度」后会随每小时整点自动执行，不勾选则归入「仅手动触发任务」</div>
          </div>
          <button class="btn btn-ghost" id="closeJobEditorBtn">收起</button>
        </div>
        <div class="toolbar" style="margin-bottom:12px;">
          <input type="hidden" id="jobIdInput" value="" />
          <input class="input" id="jobNameInput" placeholder="任务名称（如：早晚SKU与分时核对）" style="width:240px;" />
          <select class="select" id="jobTargetMode">
            <option value="watched">目标：全部关注商品</option>
            <option value="custom">目标：自定义商品 ID</option>
          </select>
          <input class="input" id="jobCustomItems" placeholder="自定义商品ID，逗号分隔" style="width:200px;" />
          <label class="card-sub"><input type="checkbox" id="jobSchedCheck" /> 参与整点自动调度</label>
          <button class="btn btn-primary" id="saveJobBtn">保存任务</button>
        </div>
        <div class="grid-caps" id="capCheckboxGrid">
          ${caps.map((c) => `
            <label class="cap-card cap-check">
              <input type="checkbox" value="${esc(c.id)}" />
              <div>
                <div><strong>${esc(c.name)}</strong> ${platformTag(c.platform)} <span class="badge">~${c.est_seconds}s</span></div>
                <div class="card-sub" style="margin-top:3px;">字段：${esc(c.fields)}</div>
                <div class="card-sub" style="margin-top:2px;">说明：${esc(c.boundary)}</div>
              </div>
            </label>`).join("")}
        </div>
      </div>

      ${watchedCardsMarkup()}

      <div class="card">
        <div class="card-header">
          <div class="card-title">最近采集运行记录（${runs.length} 条）</div>
          <button class="btn" id="reloadRunsBtn">刷新日志</button>
        </div>
        <div class="table-wrap" style="max-height:320px;">
          <table>
            <thead><tr><th>开始时间</th><th>任务</th><th>触发方式</th><th>状态</th><th>结果摘要</th></tr></thead>
            <tbody>
              ${runs.map((r) => `<tr>
                <td>${esc(shortTs(r.started_at))}</td>
                <td><strong>${esc(jobNameById[r.job_id] || r.job_id)}</strong></td>
                <td>${esc(triggerLabel(r.trigger))}</td>
                <td>${statusBadge(r.status)}</td>
                <td>${esc(r.summary)}</td>
              </tr>`).join("") || `<tr><td colspan="5" class="empty-state">暂无运行记录</td></tr>`}
            </tbody>
          </table>
        </div>
        ${runs.length && runs[0].log_text ? `<div style="margin-top:10px;"><div class="card-sub" style="margin-bottom:4px;">最近一次详细日志（${esc(runs[0].run_id)}）：</div><div class="code-block">${esc(runs[0].log_text)}</div></div>` : ""}
      </div>`;

    const chips = $("syncWatchChips");
    const watchedTargets = [...($("viewRoot").querySelectorAll("[data-watched-job-target]") || [])]
      .map((node) => ({ node, job: jobs.find((job) => job.job_id === node.dataset.watchedJobTarget) }))
      .filter((entry) => entry.job);
    const renderWatchSummary = (items) => {
      if (chips) {
        chips.innerHTML = `
          <span class="muted">当前关注商品（${items.length} 款）：</span>
          ${items.length ? items.map((w) => `
            <span class="sync-watch-chip" title="${esc(w.title)}">
              <span>${esc(w.alias || (w.title || w.item_id).slice(0, 14))}</span>
              <span class="sync-watch-chip-id">${esc(w.item_id)}</span>
            </span>`).join("") : `<span class="muted">暂未添加关注商品</span>`}`;
      }
      for (const { node, job } of watchedTargets) {
        node.textContent = targetSummary(job, items.length);
      }
    };
    const watchedCardsApi = bindWatchedCards(watchData, shop, renderWatchSummary);
    if (!watchedCardsApi) renderWatchSummary(watchData.items || []);

    const openEditor = (job = null) => {
      const card = $("jobEditorCard");
      if (!card) return;
      card.classList.remove("hidden");
      if (job) {
        $("jobFormTitle").textContent = `编辑采集任务：${job.name}`;
        $("jobIdInput").value = job.job_id;
        $("jobNameInput").value = job.name;
        $("jobTargetMode").value = job.target_mode;
        $("jobCustomItems").value = job.custom_items || "";
        $("jobSchedCheck").checked = !!job.schedule_hourly;
        $("capCheckboxGrid").querySelectorAll("input[type=checkbox]").forEach((cb) => {
          cb.checked = (job.capabilities || []).includes(cb.value);
        });
      } else {
        $("jobFormTitle").textContent = "新建自定义采集任务";
        $("jobIdInput").value = "";
        $("jobNameInput").value = "";
        $("jobTargetMode").value = "watched";
        $("jobCustomItems").value = "";
        $("jobSchedCheck").checked = true;
        $("capCheckboxGrid").querySelectorAll("input[type=checkbox]").forEach((cb) => { cb.checked = false; });
      }
      card.scrollIntoView({ behavior: "smooth", block: "nearest" });
    };

    $("openNewJobBtn")?.addEventListener("click", () => openEditor(null));
    $("closeJobEditorBtn")?.addEventListener("click", () => $("jobEditorCard")?.classList.add("hidden"));
    $("openTaskQueueBtn")?.addEventListener("click", (event) => {
      event.currentTarget.focus();
      globalThis.window?.MiaoTasks?.open();
    });
    $("syncWatchedNowBtn")?.addEventListener("click", () => triggerSync("watched_hourly"));
    $("syncBackfillDailyBtn")?.addEventListener("click", async () => {
      try {
        const payload = { lookback_days: 30 };
        if (state.shop) payload.shop = state.shop;
        await submitTask("/api/sync/backfill_daily", payload);
      } catch (err) {
        reportTaskError("触发补全失败", err);
      }
    });
    document.querySelectorAll("button[data-jump-tab]").forEach((btn) => btn.addEventListener("click", () => {
      const tab = btn.dataset.jumpTab;
      if (tab) {
        document.querySelector(`.nav-item[data-tab="${tab}"]`)?.click();
      }
    }));

    document.querySelectorAll("button[data-run-job]").forEach((btn) => btn.addEventListener("click", () => triggerSync(btn.dataset.runJob)));
    document.querySelectorAll("button[data-del-job]").forEach((btn) => btn.addEventListener("click", async () => {
      if (!confirm("确认删除该采集任务？")) return;
      try {
        await postJson("/api/jobs", { action: "delete", job_id: btn.dataset.delJob });
        showToast("采集任务已删除", "info");
        renderSyncCenter();
      } catch (err) {
        showToast("删除任务失败：" + formatApiError(err), "error");
      }
    }));
    document.querySelectorAll("button[data-edit-job]").forEach((btn) => btn.addEventListener("click", () => {
      const j = jobs.find((x) => x.job_id === btn.dataset.editJob);
      if (j) openEditor(j);
    }));
    $("saveJobBtn")?.addEventListener("click", async () => {
      const selectedCaps = [...($("capCheckboxGrid")?.querySelectorAll("input[type=checkbox]:checked") || [])].map((cb) => cb.value);
      try {
        await postJson("/api/jobs", {
          job_id: $("jobIdInput").value.trim() || undefined,
          name: $("jobNameInput").value.trim(),
          target_mode: $("jobTargetMode").value,
          custom_items: $("jobCustomItems").value.trim(),
          schedule_hourly: $("jobSchedCheck").checked,
          capabilities: selectedCaps,
        });
        showToast("采集任务已保存", "success");
        renderSyncCenter();
      } catch (err) {
        showToast("保存任务失败：" + formatApiError(err), "error");
      }
    });
    $("reloadRunsBtn")?.addEventListener("click", renderSyncCenter);
    return watchedCardsApi;
  }

  async function renderOverview() {
    const data = await api("/api/overview", { shop: state.shop, start: state.start, end: state.end });
    const s = data.summary || {}, p = data.previous_summary || {};
    const maxChan = Math.max(...(data.channels || []).map((c) => Number(c.spend) || 0), 1);
    $("viewRoot").innerHTML = `
      <div class="kpi-grid">
        <div class="kpi-card"><div class="kpi-label"><span>全店支付额</span>${fmtDelta(s.revenue, p.revenue)}</div><div class="kpi-value">${fmtCny(s.revenue, 0)}</div><div class="kpi-sub">${s.days || 0} 天</div></div>
        <div class="kpi-card"><div class="kpi-label"><span>万相台总花费</span>${fmtDelta(s.ad_spend, p.ad_spend)}</div><div class="kpi-value">${fmtCny(s.ad_spend, 0)}</div><div class="kpi-sub">费比 ${isNum(s.ad_spend) && Number(s.ad_spend) > 0 ? fmtPct(s.ad_ratio, 1) : "—"}</div></div>
        <div class="kpi-card"><div class="kpi-label"><span>综合 ROAS</span>${fmtDelta(s.roas, p.roas)}</div><div class="kpi-value">${isNum(s.roas) && (!isNum(s.ad_spend) || Number(s.ad_spend) > 0) ? fmtNum(s.roas, 2) + "x" : "—"}</div><div class="kpi-sub">全店支付 ÷ 总花费</div></div>
        <div class="kpi-card"><div class="kpi-label"><span>成交订单 / 件数</span>${fmtDelta(s.orders, p.orders)}</div><div class="kpi-value">${fmtInt(s.orders)} / ${fmtInt(s.units)}</div><div class="kpi-sub">客单 ${fmtCny(s.avg_order_value, 1)}</div></div>
        <div class="kpi-card"><div class="kpi-label"><span>成功退款额</span>${fmtDelta(s.refund_amt, p.refund_amt)}</div><div class="kpi-value">${fmtCny(s.refund_amt, 0)}</div><div class="kpi-sub">退款占比 ${fmtPct(s.refund_ratio, 1)}</div></div>
      </div>
      <div class="grid-2" style="grid-template-columns:2fr 1fr;">
        <div class="card"><div class="card-header"><div class="card-title">每日支付额 vs 万相台花费</div><div class="card-sub">${esc(data.period.start_date)} ~ ${esc(data.period.end_date)}</div></div>${renderComboChart(data.daily, "report_date", "revenue", "ad_spend", "全店支付额", "万相台花费")}</div>
        <div class="card"><div class="card-header"><div class="card-title">万相台渠道花费</div></div><div class="bar-list">${(data.channels || []).map((c) => `<div class="bar-row"><div class="bar-row-top"><span>${esc(c.label)}</span><strong>${fmtCny(c.spend, 2)}</strong></div><div class="bar-track"><div class="bar-fill" style="width:${(c.spend / maxChan * 100).toFixed(1)}%"></div></div></div>`).join("")}</div></div>
      </div>`;
  }

  async function renderAnalysis() {
    const isProd = state.analysisSub === "products";
    if (isProd) {
      const data = await api("/api/products", { shop: state.shop, start: state.start, end: state.end });
      $("viewRoot").innerHTML = `
        <div class="card">
          <div class="card-header">
            <div class="preset-group" id="anaSubToggle">
              <button class="pill active" data-sub="products">商品全览 (${data.count})</button>
              <button class="pill" data-sub="campaigns">广告计划</button>
            </div>
            <div class="card-sub">点击任意商品查看 30 天趋势与 SKU</div>
          </div>
          <div class="table-wrap">
            <table>
              <thead><tr><th>商品</th><th>状态</th><th class="num">库存</th><th class="num">区间支付额</th><th class="num">件数</th><th class="num">推广花费</th><th class="num">归因成交</th><th class="num">广告ROI</th><th class="num">退款额</th></tr></thead>
              <tbody>${data.rows.map((r) => `<tr class="clickable" data-item-id="${esc(r.item_id)}" data-item-title="${esc(r.title)}">
                <td><span class="cell-title" title="${esc(r.title)}">${esc(r.title)}</span><span class="sub-code">${esc(r.item_id)}</span></td>
                <td><span class="badge ${r.state === "出售中" ? "green" : ""}">${esc(r.state)}</span></td>
                <td class="num">${fmtInt(r.stock)}</td>
                <td class="num"><strong>${fmtCny(r.revenue, 2)}</strong></td>
                <td class="num">${fmtInt(r.units)}</td>
                <td class="num">${fmtCny(r.ad_spend, 2)}</td>
                <td class="num">${fmtCny(r.ad_revenue, 2)}</td>
                <td class="num">${isNum(validRoi(r.ad_roi, r.ad_spend, r.ad_revenue)) ? fmtNum(validRoi(r.ad_roi, r.ad_spend, r.ad_revenue), 2) : "—"}</td>
                <td class="num">${fmtCny(r.refund_amt, 2)}</td>
              </tr>`).join("")}</tbody>
            </table>
          </div>
        </div>`;
      document.querySelectorAll("tr[data-item-id]").forEach((tr) => tr.addEventListener("click", () => openProductDrawer(tr.dataset.itemId, tr.dataset.itemTitle)));
    } else {
      const data = await api("/api/campaigns", { shop: state.shop, start: state.start, end: state.end });
      $("viewRoot").innerHTML = `
        <div class="card">
          <div class="card-header">
            <div class="preset-group" id="anaSubToggle">
              <button class="pill" data-sub="products">商品全览</button>
              <button class="pill active" data-sub="campaigns">广告计划 (${data.count})</button>
            </div>
            <div class="card-sub">历史 15 天归因 + 今日实时花费</div>
          </div>
          <div class="table-wrap">
            <table>
              <thead><tr><th>计划名称</th><th>场景</th><th>状态</th><th class="num">区间花费</th><th class="num">点击</th><th class="num">CPC</th><th class="num">归因成交</th><th class="num">ROI</th><th class="num">今日实时花费</th></tr></thead>
              <tbody>${data.rows.map((r) => `<tr>
                <td><span class="cell-title" title="${esc(r.title)}">${esc(r.title)}</span><span class="sub-code">${esc(r.campaign_id)}</span></td>
                <td>${esc(r.scene || "—")}</td>
                <td><span class="badge ${r.display_status === "start" ? "green" : ""}">${esc(r.display_status || "—")}</span></td>
                <td class="num"><strong>${fmtCny(r.spend, 2)}</strong></td>
                <td class="num">${fmtInt(r.clicks)}</td>
                <td class="num">${fmtCny(r.cpc, 2)}</td>
                <td class="num">${fmtCny(r.attributed_amount, 2)}</td>
                <td class="num">${isNum(validRoi(r.roi, r.spend, r.attributed_amount)) ? fmtNum(validRoi(r.roi, r.spend, r.attributed_amount), 2) : "—"}</td>
                <td class="num">${fmtCny(r.live_spend, 2)}</td>
              </tr>`).join("")}</tbody>
            </table>
          </div>
        </div>`;
    }
    $("anaSubToggle").querySelectorAll("button[data-sub]").forEach((b) => b.addEventListener("click", () => { state.analysisSub = b.dataset.sub; renderAnalysis(); }));
  }

  async function renderExplorer() {
    const datasets = state.meta?.datasets || [];
    if (!state.explorerDataset && datasets.length) {
      state.explorerDataset = (datasets.find((d) => d.row_count > 0) || datasets[0]).dataset;
    }
    $("viewRoot").innerHTML = `
      <div class="explorer-layout">
        <div class="card"><div class="card-header"><div class="card-title">全部数据集 (${datasets.length})</div></div>
          <div class="dataset-list" id="dsList">${datasets.map((d) => `
            <button class="dataset-item ${d.dataset === state.explorerDataset ? "active" : ""}" data-ds="${esc(d.dataset)}">
              <span class="dataset-name">${esc(d.dataset)}</span>
              <span class="dataset-meta"><span>${esc(d.source || "")}</span><strong>${fmtInt(d.row_count)} 行</strong></span>
            </button>`).join("")}</div>
        </div>
        <div class="card" id="dsDetail"><div class="empty-state">加载中...</div></div>
      </div>`;
    $("dsList").querySelectorAll("button[data-ds]").forEach((btn) => btn.addEventListener("click", () => {
      state.explorerDataset = btn.dataset.ds; state.explorerScope = ""; state.explorerOffset = 0; renderExplorer();
    }));
    const ds = state.explorerDataset;
    const isHist = ds.includes("daily") || ds === "alimama.campaigns";
    const data = await api("/api/dataset", { dataset: ds, shop: state.shop, start: isHist ? state.start : "", end: isHist ? state.end : "", scope: state.explorerScope, q: state.explorerSearch, limit: state.explorerLimit, offset: state.explorerOffset });
    const cols = data.columns || [], rows = data.rows || [];
    const csvQs = new URLSearchParams({ dataset: ds, shop: state.shop, ...(state.explorerScope ? { scope: state.explorerScope } : {}), ...(state.explorerSearch ? { q: state.explorerSearch } : {}) });
    $("dsDetail").innerHTML = `
      <div class="card-header">
        <div><div class="card-title">${esc(ds)}</div><div class="card-sub">共 ${fmtInt(data.total)} 行 · ${cols.length} 列</div></div>
        <div class="toolbar">
          <input class="input" id="expSearch" value="${esc(state.explorerSearch)}" placeholder="回车搜索..." />
          <a class="btn btn-primary" href="/api/dataset.csv?${csvQs}" download>导出 CSV</a>
        </div>
      </div>
      <div class="table-wrap"><table>
        <thead><tr>${cols.map((c) => `<th class="${c.kind === "metric" || c.fmt === "int" ? "num" : ""}">${esc(c.label)}</th>`).join("")}</tr></thead>
        <tbody>${rows.map((r) => `<tr>${cols.map((c) => `<td class="${c.kind === "metric" || c.fmt === "int" ? "num" : ""}">${fmtCell(r[c.key], c.fmt)}</td>`).join("")}</tr>`).join("") || `<tr><td colspan="${Math.max(cols.length, 1)}" class="empty-state">无数据</td></tr>`}</tbody>
      </table></div>`;
    $("expSearch").addEventListener("keydown", (e) => { if (e.key === "Enter") { state.explorerSearch = e.target.value.trim(); state.explorerOffset = 0; renderExplorer(); } });
  }

  async function openProductDrawer(itemId, title) {
    $("drawerTitle").textContent = title || itemId;
    $("drawerSub").textContent = `商品 ID: ${itemId} · ${state.start} ~ ${state.end}`;
    $("drawerBody").innerHTML = `<div class="empty-state">加载中...</div>`;
    $("drawerBackdrop").classList.remove("hidden");
    $("detailDrawer").classList.remove("hidden");
    const d = await api("/api/product_detail", { shop: state.shop, item_id: itemId, start: state.start, end: state.end });
    $("drawerBody").innerHTML = `
      <div class="card"><div class="card-title" style="margin-bottom:8px;">每日支付额 vs 单品广告花费</div>${renderComboChart(d.daily, "report_date", "revenue", "ad_spend", "商品支付额", "单品广告花费")}</div>
      <div class="card"><div class="card-title" style="margin-bottom:8px;">关联 SKU（${d.skus.length}）</div>${d.skus.length ? `<div class="table-wrap" style="max-height:220px;"><table><thead><tr><th>SKU ID</th><th>标题</th></tr></thead><tbody>${d.skus.map((s) => `<tr><td>${esc(s.sku_id)}</td><td>${esc(s.title)}</td></tr>`).join("")}</tbody></table></div>` : `<div class="card-sub">无 SKU 记录</div>`}</div>`;
  }

  function resolveBuiltinBrowserUrl(browserInfo, ignoreCustom = false) {
    if (!browserInfo || !browserInfo.enabled) return "";
    if (!ignoreCustom) {
      const custom = String(browserInfo.url || "").trim();
      if (custom) return custom;
    }
    const scheme = String(browserInfo.scheme || "https").replace(/:\/?\/?$/, "") || "https";
    const port = Number(browserInfo.port) || 4321;
    const host = window.location.hostname || "127.0.0.1";
    return `${scheme}://${host}:${port}/`;
  }

  const authLabels = { alimama: "万相台", sycm: "生意参谋" };
  let authPlatform = null;
  let openShopSourcesOnEntry = false;
  let renderedAuthConnections = "";
  let renderedRecovery = "";
  let authRenderId = 0;

  function authTime(value) {
    const match = shortTs(value).match(/^(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2})/);
    if (!match) return "";
    const today = new Date().toLocaleDateString("sv-SE", { timeZone: "Asia/Shanghai" });
    return match[1] === today ? match[2] : match[1].slice(5) + " " + match[2];
  }

  function authLink(value, fallback = "") {
    try {
      const parsed = new URL(value);
      return ["https:", "http:"].includes(parsed.protocol) && !parsed.username && !parsed.password
        ? parsed.href : fallback;
    } catch {
      return fallback;
    }
  }

  function platformEvidence(snapshot, key, live) {
    const entry = snapshot?.platforms?.[key];
    return !entry || (live?.checked_at && live.checked_at > (entry.checked_at || snapshot.checked_at || ""))
      ? live : entry;
  }

  function authIssueHint(key, status) {
    if (!status || status.ok !== false || status.status === "skipped") return "";
    const code = status.status || status.category;
    const label = { ...authLabels, qianniu: "千牛", taobao: "淘宝官网" }[key];
    const action = {
      login: "请重新登录后检测",
      risk: "请在浏览器完成人工验证",
      identity_unverified: "请核对当前店铺与登录账号",
      bridge_upgrade_required: "请更新取数桥后重新检测",
      bridge_unavailable: "请打开对应浏览器并确认取数桥已启用",
      bridge: "请打开对应浏览器并确认取数桥已启用",
      no_item: "请先启用一款关注商品",
      unbound: "请先配置千牛并绑定当前店铺",
      fetch_failed: "请检查网络和访问权限后重试",
    }[code];
    return `<div class="auth-issue"><strong>${esc(label)}</strong><span>${esc(action || status.summary || "连接异常，请重新检测")}</span></div>`;
  }

  function shopCardHealth(account, snapshot, recovery) {
    const keys = snapshot ? ["alimama", "sycm", "qianniu", "taobao"] : Object.keys(authLabels);
    const evidence = keys.map(key => platformEvidence(snapshot, key, account[key]));
    const failures = evidence.filter(row => row?.ok === false && row.status !== "skipped");
    const codes = failures.map(row => row.status || row.category);
    const paused = account.active && recovery?.paused;
    const reason = paused && recovery.reason;
    const time = evidence.map(row => row?.checked_at || snapshot?.checked_at).filter(Boolean).sort().at(-1);
    const probe = !time || (account.checked_at && account.checked_at >= time);
    const issue = (label, relogin = false) => ({ label, relogin, unhealthy: true });
    if (reason === "identity" || codes.includes("identity_unverified")) return issue("账号不符");
    if (["challenge", "risk"].includes(reason) || codes.includes("risk")) return issue("需人工验证");
    if (reason === "verifying") return { label: "核验中" };
    if (reason === "bridge" || codes.some(code => ["bridge", "bridge_unavailable"].includes(code))) return issue("取数桥未连接");
    if (["manual", "cooldown"].includes(reason)) return issue("需登录", true);
    if (paused) return issue("采集已暂停");
    if (probe && account.expired && account.alive !== true) return issue("缓存已过期", true);
    if (probe && account.checked_at && account.alive == null && account.how) return { label: "查活结果未知" };
    if (probe && account.alive === false) {
      if (account.how?.includes("还在")) return issue("部分平台需登录", true);
      const expired = /掉线|登录失效|重新登录/.test(account.how || "");
      return issue(expired ? "需登录" : "查活未通过", expired);
    }
    if (codes.includes("login")) return issue(evidence.some(row => row?.ok) ? "部分平台需登录" : "需登录", true);
    if (codes.some(code => ["unbound", "no_item"].includes(code)) && codes.every(code => ["unbound", "no_item"].includes(code))) return { label: "待配置" };
    if (failures.length) return issue("连接异常");
    if (evidence.every(row => row?.ok === true) || (!snapshot && probe && account.alive === true && account.checked_at)) {
      return { label: account.active ? "上次检测正常" : "上次查活正常", healthy: true };
    }
    return { label: account.active ? "待检测" : "待查活" };
  }

  function platformCheckPanel(snapshot, shop, links, statuses = {}) {
    const check = (!shop || snapshot?.shop === shop) ? snapshot : null;
    const names = { ...authLabels, qianniu: "千牛", taobao: "淘宝官网" };
    const entries = Object.entries(names).map(([key, label]) => {
      const entry = check?.platforms?.[key];
      const live = statuses[key];
      const status = platformEvidence(check, key, live);
      const newer = Boolean(status && status !== entry);
      const browser = entry?.browser && [entry.browser, entry.method].filter(Boolean).join(" · ");
      return { key, label, entry, status, browser, newer };
    });
    const checked = authTime([check?.checked_at, ...entries.map(({ status }) => status?.checked_at)]
      .filter(Boolean).sort().at(-1));
    const shared = entries[0].browser && entries.every(row => row.browser === entries[0].browser)
      ? entries[0].browser : "";
    const rows = entries.map(({ key, label, entry, status, browser, newer }) => {
      const tone = status?.ok ? "green" : !status || status.status === "skipped" ? "" :
        ["unbound", "no_item", "fetch_failed", "bridge_unavailable"].includes(status.status) ? "amber" : "red";
      const summary = newer ? (status.ok ? "登录有效" : ({ login: "登录失效", risk: "需人工验证", bridge: "取数桥未连接" }[status.category] || "连接异常"))
        : entry?.summary || "待检测";
      const detail = [newer ? status.summary : entry?.detail, entry?.uid_masked && ("账号 " + entry.uid_masked),
        status?.checked_at && shortTs(status.checked_at)].filter(Boolean).join(" · ");
      const icon = key === "taobao" ? "taobao.ico" : key + ".png";
      const tag = links ? "a" : "div";
      const target = links ? `target="_blank" rel="noopener noreferrer" href="${esc(links[key])}"` : "";
      return `<${tag} class="auth-platform" data-platform-check="${key}" ${target}
          title="${esc(detail || (links ? "打开" + label : label))}">
        <span class="auth-platform-icon"><img src="/icons/${icon}" width="24" height="24" alt="" /></span>
        <span class="auth-platform-info">
          <strong>${label}</strong>
          <span class="auth-platform-state ${tone}">${esc(summary)}</span>
        </span>
        ${links ? '<span class="auth-platform-arrow" aria-hidden="true">↗</span>' : ""}
        ${!shared && entry ? `<span class="card-sub">${esc(browser || entry.method || "浏览器未确认")}</span>` : ""}
      </${tag}>`;
    }).join("");
    return `<section class="auth-platform-panel" aria-label="平台登录检测">
      <div class="auth-platform-meta" title="千牛和淘宝官网各只读一页评价，不写入看板">
        <span>${esc(shared || "平台登录检测")}</span>
        <span>${esc(checked ? "上次检测 " + checked : "尚未检测")}</span>
      </div>
      <div class="auth-platform-grid">${rows}</div>
      ${entries.map(({key, status}) => authIssueHint(key, status)).join("")}
    </section>`;
  }

  function wireQianniuBinding(shop) {
    const dialog = $("reviewBindDialog");
    const selectedShop = state.shop;
    let probing = false;
    let saving = false;
    let probeData = null;
    const current = () => state.tab === "auth" && state.shop === selectedShop
      && $("reviewBindDialog") === dialog;

    function closeReviewBindDialog() {
      if (saving) return;
      if (typeof dialog.close === "function") dialog.close();
      else dialog.open = false;
    }

    function renderReviewBindDialogContent({ loading = false, probe = null, errorCode = "", errorMessage = "" } = {}) {
      const bodyEl = $("reviewBindDialogBody");
      const confirmBtn = $("reviewBindConfirmBtn");
      const reprobeBtn = $("reviewBindReprobeBtn");
      if (reprobeBtn) reprobeBtn.disabled = Boolean(loading || saving);
      if (!bodyEl) return;

      if (loading) {
        if (confirmBtn) {
          confirmBtn.disabled = true;
          confirmBtn.textContent = "确认绑定";
        }
        bodyEl.innerHTML = `
          <div class="review-bind-status-box is-loading">
            <span class="badge blue">检测中</span>
            <span>正在检测取数桥（最长约 30 秒），核验店铺「${esc(shop || "当前店铺")}」的千牛登录状态。</span>
          </div>`;
        return;
      }

      const version = probe?.bridge_version || probe?.extension_version || probe?.version || "";
      const detectedShop = probe?.detected_shop || probe?.shop_name || probe?.qianniu_shop || probe?.login_shop || probe?.binding?.shop_name || "";
      const detectedAccount = String(probe?.detected_account || "").trim();
      const uidMasked = probe?.uid_masked || probe?.account_masked || probe?.binding?.uid_masked || "";
      const matched = Boolean(probe?.matched);

      let guideText = "";
      if (!matched) {
        const code = String(errorCode || probe?.code || probe?.reason || "").trim();
        const rawMsg = String(errorMessage || probe?.message || probe?.error || "").trim();
        const translatedCode = code ? reviewStatusMessage(code, "") : "";
        const translatedRaw = rawMsg ? reviewStatusMessage(rawMsg, "") : "";
        if (translatedCode && translatedRaw && translatedRaw !== translatedCode && !/^[a-z0-9_.-]+$/i.test(rawMsg)) {
          guideText = `${translatedCode}（${translatedRaw}）`;
        } else {
          guideText = translatedCode || translatedRaw || reviewStatusMessage("probe_failed");
        }
      }

      if (confirmBtn) {
        confirmBtn.disabled = !matched || saving;
        confirmBtn.textContent = saving ? "绑定中..." : "确认绑定";
      }

      bodyEl.innerHTML = `
        <div class="review-bind-kv">
          <div class="review-bind-kv-row"><span>看板目标店铺</span><strong>${esc(shop || "—")}</strong></div>
          <div class="review-bind-kv-row"><span>取数桥扩展版本</span><strong>${esc(version || "未检测到")}</strong></div>
          <div class="review-bind-kv-row"><span>检测到登录店铺</span><strong>${esc(detectedShop || "未检测到")}</strong></div>
          ${detectedAccount && detectedAccount !== detectedShop
            ? `<div class="review-bind-kv-row"><span>检测到登录账号</span><strong>${esc(detectedAccount)}</strong></div>`
            : ""}
          <div class="review-bind-kv-row"><span>脱敏账号</span><strong>${esc(uidMasked || "—")}</strong></div>
        </div>
        ${matched
          ? `<div class="review-bind-status-box is-matched">
               <span class="badge green">校验通过</span>
               <span>已匹配当前店铺「${esc(detectedShop || shop || "目标店铺")}」，确认后会保存当前浏览器的账号绑定。</span>
             </div>`
          : `<div class="review-bind-status-box is-error">
               <span class="badge red">未就绪</span>
               <span>${esc(guideText)}</span>
             </div>`}`;
    }

    async function probeReviewBinding() {
      if (!current() || probing || saving) return;
      probing = true;
      probeData = null;
      renderReviewBindDialogContent({ loading: true });
      try {
        const res = await postJson("/api/reviews/bind/probe", { shop });
        if (!current()) return;
        probeData = res || {};
        renderReviewBindDialogContent({ probe: probeData });
      } catch (err) {
        if (!current()) return;
        const fallbackProbe = err?.data && typeof err.data === "object" ? err.data : {};
        probeData = { ...fallbackProbe, matched: false };
        renderReviewBindDialogContent({
          probe: probeData,
          errorCode: err?.code || fallbackProbe.code || fallbackProbe.reason || "probe_failed",
          errorMessage: fallbackProbe.message || fallbackProbe.error || err?.message || "",
        });
      } finally {
        if (current()) {
          probing = false;
          const reprobeBtn = $("reviewBindReprobeBtn");
          if (reprobeBtn) reprobeBtn.disabled = saving;
        }
      }
    }

    async function openReviewBindDialog() {
      if (!current()) return;
      if (typeof dialog.showModal === "function") {
        if (!dialog.open) dialog.showModal();
      } else dialog.open = true;
      await probeReviewBinding();
    }

    async function confirmReviewBinding() {
      if (!current() || !dialog.open || saving || !probeData?.matched) return;
      saving = true;
      renderReviewBindDialogContent({ probe: probeData });
      try {
        await postJson("/api/reviews/bind", { shop });
      } catch (err) {
        if (!current()) return;
        saving = false;
        const code = err?.code || err?.data?.code || "probe_failed";
        const msg = reviewStatusMessage(code, reviewStatusMessage(err?.data?.error || err?.message || "", "绑定失败，请稍后重试"));
        probeData = { ...probeData, ...err?.data, matched: false };
        renderReviewBindDialogContent({
          probe: probeData,
          errorCode: code,
          errorMessage: err?.data?.message || err?.data?.error || "",
        });
        showToast("绑定千牛店铺失败：" + msg, "error");
        return;
      }
      if (!current()) return;
      saving = false;
      closeReviewBindDialog();
      showToast("千牛店铺绑定成功，可点击一键检测核对登录状态", "success");
      await renderAuth();
    }

    $("authQianniuBtn").addEventListener("click", openReviewBindDialog);
    $("reviewBindCancelBtn").addEventListener("click", closeReviewBindDialog);
    $("reviewBindCancelTop").addEventListener("click", closeReviewBindDialog);
    dialog.addEventListener("cancel", (event) => { if (saving) event.preventDefault(); });
    dialog.addEventListener("click", (event) => {
      if (event.target === dialog) closeReviewBindDialog();
    });
    $("reviewBindReprobeBtn").addEventListener("click", probeReviewBinding);
    $("reviewBindConfirmBtn").addEventListener("click", confirmReviewBinding);
  }

  function sharedLoginControl(recovery) {
    if (!recovery) return "";
    const hint = recovery.enabled ? "共享店铺" + (recovery.shop ? "「" + recovery.shop + "」" : "") + "登录失效时尝试自动登录一次" : "先点击「配置千牛」核对店铺，需取数桥 0.10.3 或更高版本";
    return `<div class="shared-login">
      <span title="${esc(hint)}">四平台共享登录 · ${recovery.enabled ? "已开启" : "未开启"}</span>
      <button class="btn btn-ghost" type="button" data-auth-action="shared" aria-pressed="${Boolean(recovery.enabled)}"
        title="${esc(hint)}">${recovery.enabled ? "关闭共享登录" : "开启共享登录"}</button>
      <div class="card-sub">${esc(hint)}</div>
    </div>`;
  }

  function authStatusText(key, connection) {
    const failed = connection?.category === "login" ? "登录失效" : connection?.category === "risk" ? "需人工验证" : "异常";
    return authLabels[key] + " · " + (connection?.ok === true ? "正常" : connection?.ok === false ? failed : "待检");
  }

  function authEvidenceTitle(connection) {
    return [connection?.summary, connection?.checked_at && shortTs(connection.checked_at)].filter(Boolean).join(" · ");
  }

  function latestAuthEvidence(recorded, live, recordedAt = recorded?.checked_at) {
    return live && (!recorded || live.checked_at > (recordedAt || "")) ? live : recorded;
  }

  function updateAuthConnections(connections, buyer, recovery) {
    const warning = $("authNavWarning");
    const failures = Object.values(connections).filter((connection) => connection.ok === false);
    const messages = failures.map(authEvidenceTitle);
    if (recovery?.paused) messages.push("店铺账号 · " + (recovery.message || "采集已暂停"));
    if (buyer?.instance_id) {
      const status = competitorBuyerStatusInfo(buyer);
      if (["amber", "red"].includes(status.tone)) messages.push("个人账号 · " + status.label);
    }
    warning?.classList.toggle("hidden", !messages.length);
    if (warning) warning.title = messages.join("；");
  }

  function canRefreshAuthView() {
    const view = $("viewRoot");
    return state.tab === "auth" && Boolean(view?.querySelector("#authView"))
      && !competitorBuyerState.saving && !competitorBuyerState.reading && !competitorBuyerState.clearing
      && !competitorBuyerState.browserBusy
      && !competitorBuyerState.discover.loading && !shopSourcesState.saving && !shopSourcesState.disablingShop
      && !view.querySelector(".cb-settings input:focus")
      && !view.querySelector("dialog[open]") && !view.querySelector("[data-auth-busy]");
  }

  async function refreshAuthConnections() {
    const renderId = authRenderId;
    try {
      const info = await api("/api/auth/status");
      if (renderId !== authRenderId) return;
      const connections = info.connections || {};
      updateAuthConnections(connections, info.buyer, info.login_recovery);
      const browserBefore = JSON.stringify(competitorBuyerState.buyerBrowser);
      const buyerBrowser = info.buyer_browser || info.buyer?.buyer_browser;
      if (buyerBrowser && typeof buyerBrowser === "object" && Object.keys(buyerBrowser).length) {
        applyCompetitorBuyerBrowserData(buyerBrowser);
      }
      const browserChanged = JSON.stringify(competitorBuyerState.buyerBrowser) !== browserBefore;
      const changed = JSON.stringify(connections) !== renderedAuthConnections
        || (info.login_recovery && JSON.stringify(info.login_recovery) !== renderedRecovery)
        || (info.buyer && competitorBuyerState.isLocal && (competitorBuyerState.error ||
          JSON.stringify(normalizeCompetitorBuyerData({ binding: info.buyer }).binding) !== JSON.stringify(competitorBuyerState.binding)))
        || browserChanged;
      if (changed && canRefreshAuthView()) await renderAuth(true);
    } catch {
      // Retain the last known connection state until the next refresh.
    }
  }

  function openAuthModal(title) {
    const dialog = document.createElement("dialog");
    dialog.className = "notify-modal auth-modal";
    dialog.setAttribute("aria-labelledby", "authModalTitle");
    dialog.innerHTML = `
      <div class="notify-modal-head">
        <div class="card-title" id="authModalTitle">${esc(title)}</div>
        <button type="button" class="btn btn-ghost" data-auth-close>关闭</button>
      </div>
      <div class="notify-modal-body"></div>`;
    const content = dialog.querySelector(".notify-modal-body");
    const close = dialog.querySelector("[data-auth-close]");
    close.onclick = () => dialog.close();
    dialog.addEventListener("click", (event) => {
      if (event.target === dialog) dialog.close();
    });
    dialog.addEventListener("close", () => dialog.remove(), { once: true });
    $("viewRoot").append(dialog);
    dialog.showModal();
    return { dialog, content, close: () => dialog.close() };
  }

  async function authCopy(value, button) {
    try {
      await navigator.clipboard.writeText(value);
      button.textContent = "已复制 ✓";
    } catch {
      prompt("复制以下地址或目录", value);
    }
  }

  function authModalTask(content, work) {
    const buttons = [...content.querySelectorAll("button:not(:disabled)")];
    buttons.forEach((button) => { button.disabled = true; });
    const feedback = content.querySelector("[data-auth-feedback]");
    if (feedback) feedback.textContent = "正在处理…";
    return work().catch((error) => {
      const msg = formatApiError(error);
      if (feedback) feedback.textContent = msg;
      if (isCollectionBusyError(error)) showToast(msg, "error");
    }).finally(() => buttons.forEach((button) => { button.disabled = false; }));
  }

  const shopSourcesState = {
    loaded: false,
    unavailable: false,
    error: "",
    platform: "",
    shops: [],
    saving: false,
    disablingShop: "",
    feedback: "",
    feedbackTone: "",
  };
  let shopSourcesSeq = 0;

  function normalizeShopSourceRecord(raw) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
    const shop = String(raw.shop || "").trim();
    if (!shop) return null;
    const shopUid = String(raw.shop_uid || "").trim();
    const operatorUid = String(raw.operator_uid || "").trim();
    const instanceId = String(raw.instance_id || "").trim();
    const accountSourceId = String(raw.account_source_id || "").trim();
    const rawVersion = Number(raw.version);
    const version = Number.isInteger(rawVersion) && rawVersion > 0 ? rawVersion : 0;
    const rawWatched = Number(raw.watched_count);
    const watchedCount = Number.isFinite(rawWatched) && rawWatched >= 0 ? Math.trunc(rawWatched) : 0;
    const egressProfileId = String(raw.egress_profile_id || "default").trim() || "default";
    const enabled = raw.enabled === true;
    const verifiedAt = String(raw.verified_at || "").trim();
    const nickname = String(raw.nickname || "").trim();
    const safeShopUid = /^\d{1,32}$/.test(shopUid) ? shopUid : "";
    const avatarUrl = safeShopUid && raw.avatar_url === "/api/auth/avatar?uid=" + safeShopUid
      ? raw.avatar_url
      : "";
    return {
      shop,
      shop_uid: shopUid,
      operator_uid: operatorUid,
      instance_id: instanceId,
      account_source_id: accountSourceId,
      version,
      egress_profile_id: egressProfileId,
      enabled,
      verified_at: verifiedAt,
      nickname,
      watched_count: watchedCount,
      avatar_url: avatarUrl,
    };
  }

  function normalizeShopSourcesResponse(raw) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw) || !Array.isArray(raw.shops)) {
      return { valid: false, platform: "", shops: [] };
    }
    return {
      valid: true,
      platform: String(raw.platform || "").trim(),
      shops: raw.shops.map(normalizeShopSourceRecord).filter(Boolean),
    };
  }

  function applyShopSourcesData(raw) {
    const parsed = normalizeShopSourcesResponse(raw);
    if (!parsed.valid) return false;
    shopSourcesSeq += 1;
    shopSourcesState.loaded = true;
    shopSourcesState.unavailable = false;
    shopSourcesState.error = "";
    shopSourcesState.platform = parsed.platform;
    shopSourcesState.shops = parsed.shops;
    return true;
  }

  async function fetchShopSources() {
    const seq = ++shopSourcesSeq;
    try {
      const res = await api("/api/auth/sources");
      if (seq !== shopSourcesSeq) return shopSourcesState;
      const parsed = normalizeShopSourcesResponse(res);
      if (!parsed.valid) {
        shopSourcesState.loaded = false;
        shopSourcesState.unavailable = false;
        shopSourcesState.shops = [];
        shopSourcesState.platform = "";
        shopSourcesState.error = "多店授权接口返回格式异常，无法确认绑定状态（不视为未绑定）";
        return shopSourcesState;
      }
      shopSourcesState.loaded = true;
      shopSourcesState.unavailable = false;
      shopSourcesState.error = "";
      shopSourcesState.platform = parsed.platform;
      shopSourcesState.shops = parsed.shops;
    } catch (err) {
      if (seq !== shopSourcesSeq) return shopSourcesState;
      const status = Number(err?.status || 0);
      const isUnavailable = status === 404 || status === 405 || status === 501 || !status;
      shopSourcesState.loaded = false;
      shopSourcesState.unavailable = isUnavailable;
      shopSourcesState.shops = [];
      shopSourcesState.platform = "";
      shopSourcesState.error = isUnavailable
        ? "多店授权接口暂不可用，无法确认绑定状态（不视为未绑定，保留原页面与原配置）"
        : formatApiError(err, "读取多店授权列表失败（不视为未绑定）");
    }
    return shopSourcesState;
  }

  function findShopSource(shop) {
    const name = String(shop || "").trim();
    if (!name || !shopSourcesState.loaded || shopSourcesState.unavailable) return null;
    return shopSourcesState.shops.find((row) => row.shop === name) || null;
  }

  function resolveShopSourceAvatar(source, savedAccounts = []) {
    const shopUid = String(source?.shop_uid || "").trim();
    if (!/^\d{1,32}$/.test(shopUid)) return "";
    const expected = "/api/auth/avatar?uid=" + shopUid;
    if (source.avatar_url === expected) return expected;
    if (!Array.isArray(savedAccounts)) return "";
    const match = savedAccounts.find((row) => {
      if (!row || row.avatar_uid !== shopUid || row.avatar_url !== expected) return false;
      const mainUid = String(row.main_user_id || "").trim();
      const loginUid = String(row.uid || "").trim();
      return mainUid === shopUid || (!mainUid && loginUid === shopUid);
    });
    return match ? expected : "";
  }

  function formatShopSourceUidText(uid) {
    const raw = String(uid || "").trim();
    if (!raw) return "未记录";
    return maskedAccountId(raw) || raw;
  }

  function shopSourceAccountSummary(shop, sourceState = shopSourcesState) {
    const name = String(shop || "").trim();
    const shopLabel = name || "当前默认店铺";
    const row = name && sourceState.loaded && !sourceState.unavailable
      ? sourceState.shops.find((item) => item.shop === name) || null
      : null;
    if (row && row.enabled) {
      const masterText = formatShopSourceUidText(row.shop_uid);
      const opDistinct = Boolean(row.operator_uid && row.operator_uid !== row.shop_uid);
      const opText = !row.operator_uid
        ? "操作员未记录"
        : opDistinct
          ? `操作员 ${formatShopSourceUidText(row.operator_uid)}`
          : "操作员同主账号";
      const nick = row.nickname && row.nickname !== row.shop ? `${row.nickname} · ` : "";
      const verified = row.verified_at ? shortTs(row.verified_at) : "尚无记录";
      return {
        state: "bound",
        tone: "green",
        badge: "已授权",
        shopLabel,
        accountText: `${nick}主账号 ${masterText} · ${opText}`,
        detailText: `最近核验 ${verified}（非实时在线）`,
      };
    }
    if (row && !row.enabled) {
      return {
        state: "disabled",
        tone: "red",
        badge: "授权已停用",
        shopLabel,
        accountText: "原账号已停用，不会自动改用其他账号",
        detailText: "请前往「账号与连接」重新启用。",
      };
    }
    if (!sourceState.loaded && sourceState.error && !sourceState.unavailable) {
      return {
        state: "error",
        tone: "red",
        badge: "授权查询失败",
        shopLabel,
        accountText: "暂无法读取授权状态，不能视为未绑定",
        detailText: sourceState.error,
      };
    }
    if (!sourceState.loaded && sourceState.unavailable) {
      return {
        state: "unavailable",
        tone: "",
        badge: "授权状态未知",
        shopLabel,
        accountText: "暂无法连接授权接口，无法确认是否已绑定",
        detailText: "",
      };
    }
    if (!sourceState.loaded) {
      return {
        state: "loading",
        tone: "",
        badge: "读取中",
        shopLabel,
        accountText: "正在确认店铺授权状态",
        detailText: "",
      };
    }
    return {
      state: "legacy",
      tone: "amber",
      badge: "未绑定",
      shopLabel,
      accountText: "沿用原店铺配置，尚未完成独立授权",
      detailText: "",
    };
  }

  function shopSourceBannerHtml(shop, { compact = false, showAction = true, contextLabel = "" } = {}) {
    const info = shopSourceAccountSummary(shop);
    const metaParts = [info.accountText, compact ? "" : info.detailText].filter(Boolean);
    const tipParts = [info.accountText, info.detailText, contextLabel].filter(Boolean);
    return `<div class="ss-banner is-${info.state}${compact ? " is-compact" : ""}" data-ss-banner="${info.state}" title="${esc(tipParts.join(" · "))}">
      <div class="ss-banner-main">
        <span class="ss-banner-shop">所属店铺：<strong>${esc(info.shopLabel)}</strong></span>
        <span class="badge ${info.tone}">${esc(info.badge)}</span>
        <span class="ss-banner-account">${esc(metaParts.join(" · "))}</span>
        ${compact && info.state === "bound" ? `<span class="ss-banner-caveat">非实时在线</span>` : ""}
        ${contextLabel && !compact ? `<span class="ss-banner-caveat">${esc(contextLabel)}</span>` : ""}
      </div>
      ${showAction ? `<button type="button" class="btn btn-ghost ss-banner-action" data-goto-auth>管理账号</button>` : ""}
    </div>`;
  }

  function bindShopSourceLinks(root, beforeNavigate = null) {
    if (!root || typeof root.querySelectorAll !== "function") return;
    root.querySelectorAll("[data-goto-auth]").forEach((btn) => {
      btn.onclick = () => {
        if (typeof beforeNavigate === "function") beforeNavigate();
        authPlatform = null;
        openShopSourcesOnEntry = true;
        switchToTab("auth");
      };
    });
  }

  function shopSourceUidControl(label, rawUid, rowIndex, fieldName) {
    const value = String(rawUid || "").trim();
    if (!value) return `<span class="ss-id-empty">${esc(label)}：未记录</span>`;
    const masked = maskedAccountId(value);
    if (!masked) return `<span class="account-id">${esc(label)} <span class="account-id-value">${esc(value)}</span></span>`;
    return `<span class="account-id">${esc(label)} <span class="account-id-value" data-masked="${esc(masked)}">${esc(masked)}</span>
      <button class="account-id-toggle" type="button" data-ss-uid-toggle="${esc(fieldName)}" data-ss-row="${rowIndex}"
        data-label="${esc(label)}" aria-label="查看完整${esc(label)}" aria-expanded="false">查看</button></span>`;
  }

  function shopSourcesCardContent(isLocal, platformName, savedAccounts = []) {
    if (!isLocal) {
      return `<header class="card-header">
          <div>
            <div class="auth-heading">
              <div class="card-title" id="shopSourcesTitle">多店授权列表</div>
              <span class="badge">仅本机管理</span>
            </div>
            <div class="card-sub">多店授权绑定仅保存在各自运行系统本机。当前预览「${esc(platformName)}」时不会读取或修改本机授权，也不可编辑。</div>
          </div>
        </header>`;
    }
    const st = shopSourcesState;
    if (!st.loaded) {
      const msg = st.error || (st.unavailable
        ? "暂无法连接授权接口，无法确认是否已绑定，已保留原页面。"
        : "读取授权列表失败，不能视为未绑定，请稍后重试。");
      return `<header class="card-header">
          <div>
            <div class="auth-heading">
              <div class="card-title" id="shopSourcesTitle">多店授权列表</div>
              <span class="badge ${st.unavailable ? "" : "red"}">${st.unavailable ? "接口不可用" : "授权查询失败"}</span>
            </div>
            <div class="card-sub">查询异常不会视为未绑定，原账号页与配置保持不变。</div>
          </div>
          <div class="toolbar">
            <button type="button" class="btn" data-ss-retry>重试</button>
          </div>
        </header>
        <div class="auth-note${st.unavailable ? "" : " is-error"}" role="${st.unavailable ? "status" : "alert"}">${esc(msg)}</div>`;
    }
    const rows = st.shops;
    const busy = st.saving || Boolean(st.disablingShop);
    const itemsHtml = rows.length
      ? `<div class="ss-list">${rows.map((row, index) => {
          const opDistinct = Boolean(row.operator_uid && row.operator_uid !== row.shop_uid);
          const avatarUrl = resolveShopSourceAvatar(row, savedAccounts);
          const verifiedLabel = row.verified_at ? shortTs(row.verified_at) : "尚无记录";
          const nick = row.nickname && row.nickname !== row.shop ? row.nickname : "";
          const disabling = st.disablingShop === row.shop;
          const techItems = [
            row.instance_id ? `<span class="cb-mono">实例 ${esc(row.instance_id)}</span>` : "",
            row.account_source_id ? `<span class="cb-mono">来源 ID ${esc(row.account_source_id)}</span>` : "",
            row.version ? `<span>版本 v${row.version}</span>` : "",
            `<span>出口 ${esc(row.egress_profile_id || "default")}</span>`,
          ].filter(Boolean).join("");
          return `<article class="ss-item${row.enabled ? "" : " is-disabled"}" data-ss-shop="${esc(row.shop)}">
            <div class="ss-item-head">
              ${accountAvatar(row.shop || nick || "店", row.enabled ? "blue" : "red", avatarUrl)}
              <div class="ss-item-title-block">
                <div class="ss-item-title-row">
                  <strong class="ss-item-name">${esc(row.shop)}</strong>
                  ${nick ? `<span class="ss-item-nick" title="账号昵称">${esc(nick)}</span>` : ""}
                  <span class="badge ${row.enabled ? "green" : "red"}">${row.enabled ? "已启用" : "已停用"}</span>
                  <span class="badge blue">关注 ${row.watched_count} 款</span>
                </div>
                <div class="ss-item-meta">
                  <span>最近核验 ${esc(verifiedLabel)}<span class="ss-nowrap">（非实时在线）</span></span>
                </div>
              </div>
            </div>
            <div class="ss-id-grid">
              <div class="ss-id-cell">
                <span class="ss-role-tag is-master">主号</span>
                ${shopSourceUidControl("主账号 UID", row.shop_uid, index, "shop_uid")}
              </div>
              <div class="ss-id-cell">
                <span class="ss-role-tag${opDistinct ? " is-operator" : ""}">操作员</span>
                ${!row.operator_uid
                  ? `<span class="ss-id-empty">未记录</span>`
                  : opDistinct
                    ? `${shopSourceUidControl("操作员 UID", row.operator_uid, index, "operator_uid")}<span class="badge amber ss-diff-badge">子账号</span>`
                    : `<span class="ss-id-same">同主账号</span>`}
              </div>
            </div>
            ${!row.enabled ? `<div class="ss-disabled-warn" role="status">已停用，不会自动改用其他账号。</div>` : ""}
            <div class="ss-item-foot">
              <details class="ss-tech-details">
                <summary>连接详情</summary>
                <div class="ss-tech-body">${techItems}</div>
              </details>
              <div class="ss-item-actions">
                <button type="button" class="btn ${row.enabled ? "" : "btn-primary"}" data-ss-reverify="${index}" ${busy ? "disabled" : ""}>${row.enabled ? "重新核验" : "重新启用"}</button>
                ${row.enabled ? `<button type="button" class="btn btn-ghost ss-disable-btn" data-ss-disable="${index}" ${busy ? "disabled" : ""}>${disabling ? "停用中..." : "停用"}</button>` : ""}
              </div>
            </div>
          </article>`;
        }).join("")}</div>`
      : `<div class="cb-empty" data-ss-empty>暂无多店授权记录。点击右上角「添加店铺授权」即可绑定。</div>`;

    return `<header class="card-header">
        <div>
          <div class="auth-heading">
            <div class="card-title" id="shopSourcesTitle">多店授权列表</div>
            <span class="badge ${rows.length ? "blue" : ""}">${rows.length} 家</span>
            <span class="badge">${esc(platformName || st.platform || "本机")}</span>
          </div>
          <div class="card-sub">各店铺独立绑定主账号与操作员；核验时间不代表实时在线，绑定不会切换当前账号。</div>
        </div>
        <div class="toolbar">
          <button type="button" class="btn btn-primary" data-ss-add ${busy ? "disabled" : ""}>+ 添加店铺授权</button>
        </div>
      </header>
      <div class="cb-feedback ${st.feedbackTone ? "is-" + st.feedbackTone : ""}" data-ss-feedback
        role="${st.feedbackTone === "error" ? "alert" : "status"}" ${st.feedback ? "" : "hidden"}>${esc(st.feedback)}</div>
      ${itemsHtml}`;
  }

  function formatShopSourceError(err, fallback = "操作失败，请稍后重试") {
    if (isCollectionBusyError(err)) return COLLECTION_BUSY_MSG;
    if (err?.status === 404 || err?.status === 405 || err?.status === 501) {
      return "多店授权接口暂不可用，请确认服务版本后重试";
    }
    return formatApiError(err, fallback);
  }

  const COMPETITOR_BUYER_ERRORS = {
    invalid_buyer_instance: "请选择或填写有效的浏览器实例 ID（不含空格，最长 128 个字符）",
    buyer_instance_required: "请先选择或填写独立买家浏览器实例 ID",
    buyer_identity_required: "请重新保存并核验买家账号",
    buyer_changed: "当前登录的个人账号与绑定不符，请登录原账号后重新核验。",
    buyer_identity_conflict: "该 Chrome 已用于店铺账号或店铺取数，请换用只登录淘宝买家账号的独立 Chrome",
    identity_conflict: "该 Chrome 已用于店铺账号或店铺取数，请换用只登录淘宝买家账号的独立 Chrome",
    conflict: "该 Chrome 已用于店铺账号或店铺取数，请换用只登录淘宝买家账号的独立 Chrome",
    shop_account_conflict: "该 Chrome 已用于店铺账号或店铺取数，请换用只登录淘宝买家账号的独立 Chrome",
    identity_unverified: "买家身份未通过核验，请确认独立 Chrome 已登录淘宝买家账号",
    login: "该 Chrome 尚未登录淘宝买家账号，请先登录后重新发现或核验",
    login_required: "该 Chrome 尚未登录淘宝买家账号，请先登录后重新发现或核验",
    not_logged_in: "该 Chrome 尚未登录淘宝买家账号，请先登录后重新发现或核验",
    risk: "独立 Chrome 遇到平台验证，请先在浏览器中人工完成验证",
    permission_denied: "该买家账号无权访问，请检查账号权限后重试",
    not_found: "未找到对应的浏览器实例，请确认独立 Chrome 和取数桥已启动",
    bridge_unavailable: "未检测到取数桥，请先安装并启动独立 Chrome 的取数桥后重试",
    bridge_not_installed: "未检测到取数桥，请先安装并启动独立 Chrome 的取数桥后重试",
    bridge_missing: "未检测到取数桥，请先安装并启动独立 Chrome 的取数桥后重试",
    extension_missing: "未检测到取数桥，请先安装并启动独立 Chrome 的取数桥后重试",
    not_installed: "未检测到取数桥，请先安装并启动独立 Chrome 的取数桥后重试",
    browser_missing: "未检测到可用的独立 Chrome，请先安装并启动浏览器后重试",
    bridge_upgrade_required: "取数桥版本过低，请更新取数桥后重试",
    source_unavailable: "竞品采集组件暂不可用，请确认本机服务已更新并重启",
    fetch_failed: "读取失败，请稍后重试；持续失败请检查独立 Chrome 与取数桥连接",
    parse_failed: "页面解析失败，请稍后重试",
    source_conflict: "页面跳转到了其他商品，请确认商品链接后重试",
    config_changed: "配置已变更，请刷新后重试",
    collection_busy: "当前正在采集中，请等待采集结束后再操作",
    network_error: "无法连接本机服务，请确认喵助理正在运行",
  };
  const competitorBuyerState = {
    loaded: false,
    isLocal: true,
    error: "",
    pendingRead: false,
    reading: false,
    binding: { instance_id: "", label: "", status: "", verified_at: "", last_error: "" },
    coverage: null,
    discover: { loading: false, loaded: false, error: "", instances: [] },
    selected: "",
    manual: "",
    note: "",
    noteTouched: false,
    saving: false,
    checking: false,
    clearing: false,
    buyerBrowser: {
      loaded: false,
      supported: false,
      config: { enabled: false, idle_release: true, idle_minutes: 10, bind_instance: "" },
      extension_installed: false,
      extension_enabled: false,
      extension_auto_loaded: false,
      cft: null,
      detected_instance_id: "",
      effective_binding: "",
      running: false,
      visible: false,
      last_error: "",
    },
    browserBusy: false,
    cftAutoLoginPending: false,
    feedback: "",
    feedbackTone: "",
  };
  const COMPETITOR_BUYER_BRIDGE_CODES = new Set([
    "bridge_unavailable", "bridge_not_installed", "bridge_missing", "extension_missing", "not_installed",
  ]);
  const BUYER_SILENT_BRIDGE_HINT = "后台买家浏览器尚未唤醒或未完成登录，请点击「重新核验」自动唤醒，或打开买家登录窗确认买家号";
  const BUYER_SILENT_PLUGIN_HINT = "隔离买家 Profile 尚未加载取数桥插件，请点击「打开买家登录/配置窗」加载后再切回后台";
  const BUYER_CFT_POLL_MS = 1500;
  let competitorBuyerCftPollTimer = null;
  let competitorBuyerCftPollSeq = 0;

  function competitorBuyerCft(browser = competitorBuyerState.buyerBrowser) {
    const cft = browser && typeof browser === "object" ? browser.cft : null;
    return cft && typeof cft === "object" && !Array.isArray(cft) ? cft : null;
  }

  function competitorBuyerCftReady(browser = competitorBuyerState.buyerBrowser) {
    const cft = competitorBuyerCft(browser);
    return Boolean(cft && cft.installed === true && browser?.extension_auto_loaded === true);
  }

  function competitorBuyerBrowserSupported(browser = competitorBuyerState.buyerBrowser) {
    const b = browser && typeof browser === "object" ? browser : {};
    return b.supported === true || Boolean(competitorBuyerCft(b));
  }

  function competitorBuyerCftPercent(cft) {
    const n = Number(cft?.percent);
    return Number.isFinite(n) ? Math.max(0, Math.min(100, Math.round(n))) : 0;
  }

  function competitorBuyerCftMb(value) {
    const n = Number(value);
    return Number.isFinite(n) && n > 0 ? n.toFixed(1) : "0.0";
  }

  function competitorBuyerCftDownloadText(cft) {
    const downloaded = competitorBuyerCftMb(cft?.downloaded_mb);
    const totalNumber = Number(cft?.total_mb);
    if (Number.isFinite(totalNumber) && totalNumber > 0) {
      return `正在自动下载内置浏览器（${downloaded} / ${competitorBuyerCftMb(totalNumber)} MB），完成后将自动打开买家登录窗`;
    }
    return `正在自动下载内置浏览器（已下载 ${downloaded} MB），完成后将自动打开买家登录窗`;
  }

  function competitorBuyerBrowserReady(browser = competitorBuyerState.buyerBrowser) {
    const b = browser && typeof browser === "object" ? browser : {};
    if (competitorBuyerCftReady(b)) return true;
    return b.extension_installed === true && b.extension_enabled !== false;
  }

  function competitorBuyerSilentBridgeText() {
    const browser = competitorBuyerState.buyerBrowser;
    if (!browser?.config?.enabled) return COMPETITOR_BUYER_ERRORS.bridge_unavailable;
    return competitorBuyerBrowserReady(browser) ? BUYER_SILENT_BRIDGE_HINT : BUYER_SILENT_PLUGIN_HINT;
  }

  function competitorBuyerErrorText(err, fallback = "操作失败") {
    const code = String(err?.code || "").trim();
    if (code && COMPETITOR_BUYER_BRIDGE_CODES.has(code) && competitorBuyerState.buyerBrowser?.config?.enabled) {
      return competitorBuyerSilentBridgeText();
    }
    if (code && COMPETITOR_BUYER_ERRORS[code]) return COMPETITOR_BUYER_ERRORS[code];
    if (isCollectionBusyError(err)) return COLLECTION_BUSY_MSG;
    const msg = String(err?.message || "").trim();
    if (msg && /[\u4e00-\u9fff]/.test(msg)) return msg.length > 160 ? msg.slice(0, 160) + "…" : msg;
    return fallback;
  }

  function competitorBuyerLastErrorText(value) {
    const raw = String(value || "").trim();
    if (!raw) return "";
    if (COMPETITOR_BUYER_BRIDGE_CODES.has(raw) && competitorBuyerState.buyerBrowser?.config?.enabled) {
      return competitorBuyerSilentBridgeText();
    }
    if (Object.hasOwn(COMPETITOR_BUYER_ERRORS, raw)) return COMPETITOR_BUYER_ERRORS[raw];
    if (/[\u4e00-\u9fff]/.test(raw)) return raw.length > 160 ? raw.slice(0, 160) + "…" : raw;
    return "上次核验未通过，请重新保存并核验";
  }

  function accountAvatar(title, tone, url) {
    const src = /^\/api\/auth\/avatar\?(?:uid=\d{1,32}|buyer=[a-f0-9]{32})$/.test(url) ? url : "";
    return `<div class="notify-ch-icon auth-avatar ${tone}${src ? " has-img" : ""}" aria-hidden="true">
      ${src ? `<img src="${esc(src)}" alt="" class="auth-avatar-img" loading="lazy" />` : ""}
      <span class="auth-avatar-fallback">${esc(Array.from(title)[0])}</span>
    </div>`;
  }

  function bindAvatarFallbacks(root) {
    root.querySelectorAll(".auth-avatar-img").forEach(img => {
      const fallback = () => {
        img.closest(".auth-avatar")?.classList.remove("has-img");
        img.remove();
      };
      if (img.complete && !img.naturalWidth) fallback();
      else img.addEventListener("error", fallback, { once: true });
    });
  }

  function maskedAccountId(value) {
    const id = String(value || "");
    if (!/^\d{1,32}$/.test(id)) return "";
    return id.length > 6 ? id.slice(0, 2) + "…" + id.slice(-4) : id.length > 2 ? "…" + id.slice(-2) : "…";
  }

  function accountIdControl(label, masked, kind) {
    if (!masked) return "";
    return `<span class="account-id">${label} <span class="account-id-value" data-masked="${esc(masked)}">${esc(masked)}</span>
      <button class="account-id-toggle" type="button" data-account-id="${kind}" data-label="${label}"
        aria-label="查看完整${label}" aria-expanded="false">查看</button></span>`;
  }

  function bindAccountId(button, resolveId) {
    button.onclick = async () => {
      const value = button.closest(".account-id").querySelector(".account-id-value");
      const masked = value.dataset.masked;
      const label = button.dataset.label;
      const hide = () => {
        value.textContent = masked;
        button.textContent = "查看";
        button.setAttribute("aria-label", "查看完整" + label);
        button.setAttribute("aria-expanded", "false");
      };
      if (button.getAttribute("aria-expanded") === "true") return hide();
      button.disabled = true;
      button.textContent = "读取中";
      try {
        const id = String(await resolveId());
        if (!button.isConnected) return;
        if (maskedAccountId(id) !== masked) throw new Error("账号已变更，请重新核验");
        value.textContent = id;
        button.textContent = "隐藏";
        button.setAttribute("aria-label", "隐藏" + label);
        button.setAttribute("aria-expanded", "true");
      } catch (error) {
        hide();
        showToast(competitorBuyerErrorText(error, "暂时无法读取 ID，请重新核验"), "error");
      } finally {
        button.disabled = false;
      }
    };
  }

  function normalizeCompetitorBuyerData(raw) {
    const data = raw && typeof raw === "object" ? raw : {};
    const b = data.binding && typeof data.binding === "object" ? data.binding : {};
    const instance = String(b.instance_id || "").trim();
    const rawLabel = String(b.label || "").trim();
    const profileKey = instance && /^[a-f0-9]{32}$/.test(b.profile_key) ? b.profile_key : "";
    return {
      binding: {
        instance_id: instance,
        label: rawLabel === instance ? "" : rawLabel,
        profile_key: profileKey,
        uid_masked: profileKey && /^([0-9]{2}…[0-9]{4}|…([0-9]{2})?)$/.test(b.uid_masked) ? b.uid_masked : "",
        avatar_url: profileKey && b.avatar_url === "/api/auth/avatar?buyer=" + profileKey ? b.avatar_url : "",
        status: String(b.status || "").trim(),
        verified_at: String(b.verified_at || "").trim(),
        last_error: String(b.last_error || "").trim(),
      },
      coverage: data.coverage && typeof data.coverage === "object" ? data.coverage : null,
    };
  }

  function normalizeCompetitorBuyerCft(raw) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
    if (raw.enabled === false) return null;
    const keys = ["installed", "version", "installing", "stage", "percent", "downloaded_mb", "total_mb", "error"];
    if (!keys.some((key) => Object.hasOwn(raw, key))) return null;
    const numberOrZero = (value) => {
      const n = Number(value);
      return Number.isFinite(n) && n >= 0 ? n : 0;
    };
    return {
      installed: raw.installed === true,
      version: String(raw.version || "").trim(),
      installing: raw.installing === true,
      stage: String(raw.stage || "").trim(),
      percent: competitorBuyerCftPercent(raw),
      downloaded_mb: numberOrZero(raw.downloaded_mb),
      total_mb: numberOrZero(raw.total_mb),
      error: String(raw.error || "").trim(),
    };
  }

  function normalizeCompetitorBuyerBrowserData(raw) {
    const data = raw && typeof raw === "object" && !Array.isArray(raw) ? raw : {};
    const config = data.config && typeof data.config === "object" && !Array.isArray(data.config) ? data.config : {};
    const idle = Number(config.idle_minutes);
    return {
      loaded: Boolean(raw && typeof raw === "object" && !Array.isArray(raw)),
      supported: data.supported === true,
      has_display: data.has_display !== false,
      virtual_display_available: data.virtual_display_available === true,
      config: {
        enabled: config.enabled === true,
        idle_release: config.idle_release !== false,
        idle_minutes: Number.isFinite(idle) && idle >= 0 ? idle : 10,
        bind_instance: String(config.bind_instance || "").trim(),
      },
      extension_installed: data.extension_installed === true,
      extension_enabled: data.extension_enabled === undefined
        ? data.extension_installed === true
        : data.extension_enabled === true,
      extension_auto_loaded: data.extension_auto_loaded === true,
      cft: normalizeCompetitorBuyerCft(data.cft),
      detected_instance_id: String(data.detected_instance_id || "").trim(),
      effective_binding: String(data.effective_binding || "").trim(),
      running: data.running === true,
      visible: data.visible === true,
      last_error: String(data.last_error || "").trim(),
    };
  }

  function applyCompetitorBuyerBrowserData(raw) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
    const parsed = normalizeCompetitorBuyerBrowserData(raw);
    competitorBuyerState.buyerBrowser = parsed;
    return parsed;
  }

  function applyCompetitorBuyerCftData(raw) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
    const current = competitorBuyerState.buyerBrowser || {};
    competitorBuyerState.buyerBrowser = normalizeCompetitorBuyerBrowserData({ ...current, cft: raw });
    return competitorBuyerState.buyerBrowser.cft;
  }

  function applyCompetitorBuyerBrowserActionResult(res) {
    if (res?.status && typeof res.status === "object" && !Array.isArray(res.status)) {
      applyCompetitorBuyerBrowserData(res.status);
    }
    if (res?.cft && typeof res.cft === "object" && !Array.isArray(res.cft)) {
      applyCompetitorBuyerCftData(res.cft);
    }
  }

  function stopCompetitorBuyerCftPolling() {
    competitorBuyerCftPollSeq += 1;
    if (competitorBuyerCftPollTimer !== null) {
      clearTimeout(competitorBuyerCftPollTimer);
      competitorBuyerCftPollTimer = null;
    }
  }

  function startCompetitorBuyerCftPolling() {
    if (competitorBuyerCftPollTimer !== null) return;
    if (state.tab !== "auth" || !competitorBuyerState.isLocal) return;
    const seq = ++competitorBuyerCftPollSeq;
    const pollOnce = async () => {
      competitorBuyerCftPollTimer = null;
      if (seq !== competitorBuyerCftPollSeq) return;
      if (state.tab !== "auth" || !competitorBuyerState.isLocal) return;
      let status = null;
      try {
        status = await api("/api/browser/status", { role: "buyer" });
      } catch {
        status = null;
      }
      if (seq !== competitorBuyerCftPollSeq) return;
      if (state.tab !== "auth" || !competitorBuyerState.isLocal) return;
      if (status && typeof status === "object" && !Array.isArray(status) && Object.keys(status).length) {
        applyCompetitorBuyerBrowserData(status);
      }
      const cft = competitorBuyerCft(competitorBuyerState.buyerBrowser);
      if (!cft) {
        stopCompetitorBuyerCftPolling();
        competitorBuyerState.cftAutoLoginPending = false;
        paintCompetitorBuyerCard();
        return;
      }
      if (cft.installed === true && cft.installing !== true) {
        stopCompetitorBuyerCftPolling();
        competitorBuyerState.cftAutoLoginPending = false;
        await runCompetitorBuyerBrowserAction("login", { forceLogin: true });
        return;
      }
      if (cft.installing !== true) {
        stopCompetitorBuyerCftPolling();
        competitorBuyerState.cftAutoLoginPending = false;
        if (cft.error) {
          competitorBuyerState.feedback = `内置浏览器自动准备失败：${cft.error}`;
          competitorBuyerState.feedbackTone = "error";
        }
        paintCompetitorBuyerCard();
        return;
      }
      paintCompetitorBuyerCard();
      competitorBuyerCftPollTimer = setTimeout(pollOnce, BUYER_CFT_POLL_MS);
    };
    competitorBuyerCftPollTimer = setTimeout(pollOnce, BUYER_CFT_POLL_MS);
  }

  function syncCompetitorBuyerCftPolling() {
    const st = competitorBuyerState;
    if (state.tab !== "auth" || !st.isLocal || !competitorBuyerBrowserSupported(st.buyerBrowser)) {
      stopCompetitorBuyerCftPolling();
      return;
    }
    const cft = competitorBuyerCft(st.buyerBrowser);
    if (cft?.installing) {
      st.cftAutoLoginPending = true;
      startCompetitorBuyerCftPolling();
      return;
    }
    stopCompetitorBuyerCftPolling();
    if (!cft || cft.installed !== true) st.cftAutoLoginPending = false;
  }

  function competitorBuyerAuthoritative(raw, expectedInstance = null) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return false;
    const binding = raw.binding;
    if (!binding || typeof binding !== "object" || Array.isArray(binding)) return false;
    if (!Object.prototype.hasOwnProperty.call(raw, "coverage") || raw.coverage === undefined) return false;
    const coverage = raw.coverage;
    if (coverage !== null && coverage !== undefined
        && (typeof coverage !== "object" || Array.isArray(coverage))) return false;
    if (expectedInstance !== null) {
      const instance = String(binding.instance_id || "").trim();
      if (instance !== String(expectedInstance || "").trim()) return false;
    }
    return true;
  }

  function competitorBuyerPayloadValid(raw) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return false;
    const binding = raw.binding;
    return Boolean(binding && typeof binding === "object" && !Array.isArray(binding));
  }

  function competitorBuyerBindingSyncErrorText(error) {
    const raw = error && typeof error === "object"
      ? String(error.code || error.message || "").trim()
      : String(error || "").trim();
    const key = raw.toLowerCase();
    if (["not_logged_in", "login_required", "login", "unauthenticated", "no_login"].includes(key)) {
      return "已切回后台，但买家账号尚未登录，请打开买家登录窗扫码登录";
    }
    if (["identity_unverified", "buyer_identity_required", "unverified"].includes(key)) {
      return "已切回后台，但买家身份尚未核验通过，请打开买家登录窗确认买家账号后重试";
    }
    if (key && Object.hasOwn(COMPETITOR_BUYER_ERRORS, key)) {
      return `已切回后台，但自动切换绑定未完成：${COMPETITOR_BUYER_ERRORS[key]}`;
    }
    if (raw && /[\u4e00-\u9fff]/.test(raw)) {
      return raw.startsWith("已切回后台") ? raw : `已切回后台，但自动切换绑定未完成：${raw}`;
    }
    return "已切回后台，但自动切换绑定未完成，请打开买家登录窗确认登录后重试";
  }

  function applyCompetitorBuyerData(raw, { syncDraft = false } = {}) {
    const parsed = normalizeCompetitorBuyerData(raw);
    if (raw && typeof raw === "object" && raw.buyer_browser && typeof raw.buyer_browser === "object"
        && Object.keys(raw.buyer_browser).length) {
      const current = competitorBuyerState.buyerBrowser;
      const embedded = raw.buyer_browser;
      const merged = current?.cft && !Object.hasOwn(embedded, "cft")
        ? {
          ...embedded,
          cft: current.cft,
          extension_auto_loaded: embedded.extension_auto_loaded ?? current.extension_auto_loaded,
        }
        : embedded;
      applyCompetitorBuyerBrowserData(merged);
    }
    if (parsed.binding.instance_id !== competitorBuyerState.binding.instance_id) syncDraft = true;
    if (parsed.binding.last_error || syncDraft) {
      competitorBuyerState.feedback = "";
      competitorBuyerState.feedbackTone = "";
    }
    competitorBuyerState.binding = parsed.binding;
    competitorBuyerState.coverage = parsed.coverage;
    competitorBuyerState.loaded = true;
    competitorBuyerState.error = "";
    competitorBuyerState.pendingRead = false;
    if (syncDraft) {
      competitorBuyerState.selected = "";
      competitorBuyerState.manual = "";
      competitorBuyerState.note = parsed.binding.label || "";
      competitorBuyerState.noteTouched = false;
    }
  }

  function competitorBuyerStatusInfo(binding) {
    const id = String(binding?.instance_id || "").trim();
    if (!id) return { label: "未绑定", tone: "" };
    const raw = String(binding?.status || "").trim();
    const key = raw.toLowerCase();
    const map = {
      verified: ["已核验", "green"],
      ok: ["已核验", "green"],
      ready: ["已核验", "green"],
      valid: ["已核验", "green"],
      pending_read: ["待读取", "amber"],
      read_pending: ["待读取", "amber"],
      awaiting_read: ["待读取", "amber"],
      unverified: ["待核验", "amber"],
      pending: ["待核验", "amber"],
      buyer_identity_required: ["待核验", "amber"],
      login: ["需登录", "red"],
      login_required: ["需登录", "red"],
      not_logged_in: ["需登录", "red"],
      expired: ["登录失效", "red"],
      buyer_changed: ["账号不符", "red"],
      identity_unverified: ["身份待确认", "amber"],
      fetch_failed: ["连接异常", "amber"],
      buyer_identity_conflict: ["账号冲突", "red"],
      identity_conflict: ["账号冲突", "red"],
      conflict: ["账号冲突", "red"],
      paused: ["已暂停", "amber"],
      unconfigured: ["未绑定", ""],
      risk: ["需人工验证", "amber"],
      bridge_unavailable: ["取数桥未连接", "red"],
      bridge_upgrade_required: ["取数桥需更新", "amber"],
      source_unavailable: ["组件不可用", "red"],
      error: ["核验失败", "red"],
      failed: ["核验失败", "red"],
    };
    const reason = String(binding?.last_error || "").trim().toLowerCase();
    if (reason && Object.hasOwn(map, reason) && !["verified", "ready", "valid", "ok"].includes(reason)) {
      return { label: map[reason][0], tone: map[reason][1] };
    }
    if (reason && !["permission_denied", "not_found", "parse_failed", "source_conflict"].includes(reason)) {
      return { label: "待核验", tone: "amber" };
    }
    if (["verified", "ok", "ready", "valid"].includes(key) && !binding.verified_at) return { label: "待核验", tone: "amber" };
    if (Object.hasOwn(map, key)) return { label: map[key][0], tone: map[key][1] };
    if (raw && /[\u4e00-\u9fff]/.test(raw)) return { label: raw.slice(0, 24), tone: "amber" };
    if (binding?.last_error) return { label: "待核验", tone: "amber" };
    return { label: "已绑定", tone: "" };
  }

  function competitorBuyerCoverageValue(value, unit = "") {
    if (value === null || value === undefined || value === "") return "—";
    if (typeof value === "boolean") return value ? "有" : "无";
    if (Array.isArray(value)) return unit ? `${value.length} ${unit}` : String(value.length);
    const n = Number(value);
    if (Number.isFinite(n)) return unit ? `${n} ${unit}` : String(n);
    return String(value);
  }

  function competitorBuyerCoverageBrief(coverage) {
    if (!coverage || typeof coverage !== "object") return "暂无实测记录";
    const item = String(coverage.item_id || "").trim() || "—";
    const time = coverage.captured_at ? shortTs(coverage.captured_at) : "时间未记录";
    return [
      `最近实测 ${time}`,
      `商品 ${item}`,
      `1:1 ${competitorBuyerCoverageValue(coverage.main_images_1x1, "张")}`,
      `3:4 ${competitorBuyerCoverageValue(coverage.main_images_3x4, "张")}`,
      `视频 ${competitorBuyerCoverageValue(coverage.main_video)}`,
      `SKU ${competitorBuyerCoverageValue(coverage.skus, "个")}`,
      `SKU 图 ${competitorBuyerCoverageValue(coverage.sku_images, "张")}`,
      `优惠前 ${competitorBuyerCoverageValue(coverage.sku_prices, "项")}`,
      `券后 ${competitorBuyerCoverageValue(coverage.sku_sale_prices, "项")}`,
    ].join(" · ");
  }

  function competitorBuyerCoverageHtml(coverage) {
    if (!coverage || typeof coverage !== "object") {
      return `<div class="cb-empty" data-cb-coverage-empty>暂无竞品实测记录。保存并核验只确认登录身份，不会自动抓取商品。</div>`;
    }
    const itemId = String(coverage.item_id || "").trim();
    const captured = String(coverage.captured_at || "").trim();
    const cells = [
      ["1:1 主图", competitorBuyerCoverageValue(coverage.main_images_1x1, "张")],
      ["3:4 主图", competitorBuyerCoverageValue(coverage.main_images_3x4, "张")],
      ["主视频", competitorBuyerCoverageValue(coverage.main_video)],
      ["SKU", competitorBuyerCoverageValue(coverage.skus, "个")],
      ["SKU 图", competitorBuyerCoverageValue(coverage.sku_images, "张")],
      ["优惠前价", competitorBuyerCoverageValue(coverage.sku_prices, "项")],
      ["券后价", competitorBuyerCoverageValue(coverage.sku_sale_prices, "项")],
    ];
    return `<div class="cb-coverage-meta" data-cb-coverage>商品 ${esc(itemId || "—")} · 实测 ${esc(captured ? shortTs(captured) : "时间未记录")}</div>
      <ul class="cb-coverage-grid">${cells.map(([label, value]) =>
        `<li><span>${esc(label)}</span><strong>${esc(value)}</strong></li>`).join("")}</ul>
      <div class="cb-hint">核验通过只确认登录身份；实际字段以这次实测为准。</div>`;
  }

  // 新渠道在这里登记。按实际读数入口分组，权限条件与账号健康状态分开。
  const accountChannels = [
    { id: "sycm", name: "生意参谋", role: "店铺账号", data: "商品流量、成交、SKU 销量、标题词、市场搜索排名",
      requirement: "需有对应店铺和数据模块的权限" },
    { id: "alimama", name: "万相台", role: "店铺账号", data: "推广计划与单元、花费、曝光、点击、直接成交与总归因成交",
      requirement: "需有该店推广账户的访问权限" },
    { id: "qianniu", name: "千牛后台", role: "店铺账号", data: "本店评价、追评、图片和视频",
      requirement: "需绑定千牛店铺，仅保存关注商品的评价" },
    { id: "taobao", name: "淘宝官网", role: "官网登录", data: "关注商品的公开评价",
      requirement: "需验证官网登录，仅补查已启用商品的最新一页" },
    { id: "orders", name: "千牛订单", role: "店铺账号", tab: "watched_supplements",
      data: "按订单号查询商品、SKU、付款时间、金额与件数",
      requirement: "补单查单使用 Chrome 登录或本地导出记录" },
    { id: "buyer", name: "淘宝商品页", role: "个人账号", data: "竞品标题、1:1 方图、3:4 长图、主视频、SKU 名称与图片、优惠前价格、券后价、详情图变化",
      requirement: "价格以页面标签为准，需完整采集才能比较详情图" },
  ];

  function accountCapabilityTableHtml(isLocal) {
    const channels = accountChannels.filter(row => !row.tab || document.querySelector(`[data-tab="${row.tab}"]`));
    return `<section class="card auth-section auth-capability" id="accountCapabilityTable" aria-labelledby="capabilityTitle">
      <header class="card-header">
        <div class="card-title" id="capabilityTitle">各渠道可取数据</div>
        <span class="card-sub">实际可取字段取决于账号权限和页面返回</span>
      </header>
      <div class="capability-table-wrap">
        <table class="capability-table">
          <thead><tr>
            <th scope="col">渠道</th><th scope="col">使用账号</th><th scope="col">可取数据</th><th scope="col">使用条件</th>
          </tr></thead>
          <tbody>${channels.map(row => `<tr data-capability="${esc(row.id)}">
            <th scope="row" data-label="渠道">${esc(row.name)}</th>
            <td data-label="使用账号">${esc(row.role)}</td>
            <td data-label="可取数据">${esc(row.data)}</td>
            <td data-label="使用条件">${esc(row.requirement)}</td>
          </tr>`).join("")}</tbody>
        </table>
      </div>
      ${isLocal ? `<div class="capability-foot">竞品商品页 · <span data-capability-live>${esc(competitorBuyerCoverageBrief(competitorBuyerState.coverage))}</span></div>` : ""}
    </section>`;
  }

  function competitorBuyerBrowserStatusInfo(browser = competitorBuyerState.buyerBrowser) {
    const b = browser && typeof browser === "object" ? browser : {};
    const cfg = b.config || {};
    const cft = competitorBuyerCft(b);
    if (cft?.installing) return { label: `正在准备内置浏览器 ${competitorBuyerCftPercent(cft)}%`, tone: "blue" };
    if (cft && !cft.installing && cft.error && cft.installed !== true) {
      return { label: "内置浏览器准备失败", tone: "red" };
    }
    if (!cfg.enabled) {
      return {
        label: competitorBuyerCftReady(b) ? "未启用无感后台" : "未启用无感后台（需手动保持独立 Chrome 开启）",
        tone: "",
      };
    }
    if (!competitorBuyerBrowserReady(b)) return { label: "待加载取数桥插件", tone: "amber" };
    if (b.running) return { label: "无感后台运行中", tone: "green" };
    return { label: "无感待命（采集时自动后台唤醒）", tone: "blue" };
  }

  function buyerBrowserSectionHtml(st) {
    if (!st.isLocal || !competitorBuyerBrowserSupported(st.buyerBrowser)) return "";
    const browser = st.buyerBrowser;
    const info = competitorBuyerBrowserStatusInfo(browser);
    const cfg = browser.config || {};
    const ready = competitorBuyerBrowserReady(browser);
    const cft = competitorBuyerCft(browser);
    const cftReady = competitorBuyerCftReady(browser);
    const cftInstalling = Boolean(cft?.installing);
    const cftError = cft && !cft.installing && cft.error ? cft.error : "";
    const cftPercent = competitorBuyerCftPercent(cft);
    const busy = st.browserBusy || st.saving || st.clearing || st.reading || st.discover.loading;
    const idle = cfg.idle_release ? `空闲 ${cfg.idle_minutes} 分钟自动休眠` : "保持后台常驻";
    const headlessLinux = browser.has_display === false && browser.virtual_display_available !== true;
    let note;
    if (cftInstalling) note = competitorBuyerCftDownloadText(cft);
    else if (cftError && cft?.installed !== true) {
      note = `内置浏览器自动准备失败：${cftError}。可点击重试，或仍用系统 Chrome 打开。`;
    } else if (headlessLinux) {
      note = "当前为无桌面 Linux/NAS 环境，请先在 4321 端口网页版 Chrome 登录买家号，再点「同步登录态并启用无感」交由内置无头浏览器接管（同步后可停掉 4321 释放内存）。";
    } else if (cftReady) {
      note = `已内置自动加载取数桥，打开登录窗后只需扫码登录买家号，无需手动添加插件${browser.running ? `；隔离 Profile 正在后台运行，${idle}` : ""}。`;
    } else if (!cfg.enabled) note = "启用后采集时自动后台唤醒隔离买家 Profile，无需手动保持独立 Chrome 开启。";
    else if (!ready) note = "隔离 Profile 尚未加载取数桥插件，打开登录/配置窗加载后再切回后台即可启用无感。";
    else if (browser.running) note = `隔离 Profile 正在后台运行，${idle}；采集时直接复用买家登录态。`;
    else note = `采集时自动后台唤醒，${idle}；需要登录或加载插件时再打开登录窗。`;
    const effective = browser.effective_binding || browser.detected_instance_id;
    const meta = [`<span>${esc(note)}</span>`];
    if (effective) meta.push(`<span style="white-space:nowrap">已识别实例 ${esc(effective)}</span>`);
    else if (cfg.bind_instance) meta.push(`<span style="white-space:nowrap">固定绑定 ${esc(cfg.bind_instance)}</span>`);
    if (browser.last_error) {
      meta.push(`<span>${esc(competitorBuyerErrorText({ code: browser.last_error }, browser.last_error))}</span>`);
    }
    let loginLabel;
    if (cftInstalling) loginLabel = `正在准备内置浏览器 ${cftPercent}%...`;
    else if (st.browserBusy) loginLabel = "处理中...";
    else if (headlessLinux && cftReady) loginLabel = "打开网页浏览器登录 ↗";
    else if (cftReady) loginLabel = "打开买家登录窗";
    else if (cft && !cft.installed && cftError) loginLabel = "重试准备内置浏览器";
    else loginLabel = "打开买家登录/配置窗";
    const loginAction = headlessLinux && cftReady ? "open_web_chrome" : "login";
    const hideLabel = headlessLinux ? "同步登录态并启用无感" : "切回后台并启用无感";
    const loginDisabled = busy || cftInstalling;
    const cftBadge = cftReady
      ? `<span class="badge green" data-cb-cft-ready>已内置自动加载取数桥</span>` : "";
    const systemChromeButton = cft && !cft.installed && cftError
      ? `<button type="button" class="btn" data-buyer-browser-action="system_chrome" ${busy ? "disabled" : ""}>仍用系统 Chrome 打开</button>`
      : "";
    return `<section class="cb-current" data-cb-browser aria-label="无感后台浏览器（隔离 Profile）">
        <div class="cb-current-main">
          <div class="cb-current-head">
            <strong>无感后台浏览器（隔离 Profile）</strong>
            <span class="badge ${info.tone}" data-cb-browser-status>${esc(info.label)}</span>
            ${cftBadge}
          </div>
          <div class="cb-current-meta" data-cb-browser-note style="display:flex;flex-wrap:wrap;gap:2px 8px">${meta.join("")}</div>
        </div>
        <div class="cb-current-actions">
          <button type="button" class="btn btn-primary" data-buyer-browser-action="${loginAction}" ${loginDisabled ? "disabled" : ""}>${esc(loginLabel)}</button>
          ${systemChromeButton}
          <button type="button" class="btn" data-buyer-browser-action="hide" ${busy || cftInstalling ? "disabled" : ""}>${esc(hideLabel)}</button>
        </div>
        ${cfg.enabled ? `<details class="cb-browser-advanced" style="flex:0 0 100%;margin-top:4px"><summary style="cursor:pointer;font-size:12px;color:var(--muted)">高级选项（实例识别 / 停用无感）</summary><div style="display:flex;flex-wrap:wrap;gap:8px;margin-top:6px">
          <button type="button" class="btn" data-buyer-browser-config="disable" style="padding:4px 10px;font-size:12px;line-height:1.3" ${busy ? "disabled" : ""}>停用无感后台</button>
          <button type="button" class="btn" data-buyer-browser-action="refresh_binding" style="padding:4px 10px;font-size:12px;line-height:1.3" ${busy ? "disabled" : ""}>识别实例</button>
        </div></details>` : ""}
      </section>`;
  }

  function buyerCardContent(isLocal, editing = false) {
    if (!isLocal) {
      return `<header class="card-header">
          <div class="auth-heading">
            <div class="card-title" id="competitorBuyerTitle">个人账号</div>
            <span class="badge">仅本机配置</span>
          </div>
        </header>
        <div class="card-sub">竞品买家账号使用独立 Chrome 登录，仅在本机「账号与连接」配置；切换系统预览不会读取或修改本机配置。</div>
      `;
    }
    const st = competitorBuyerState;
    if (st.error && !st.loaded) {
      return `<header class="card-header">
          <div class="auth-heading">
            <div class="card-title" id="competitorBuyerTitle">个人账号</div>
            <span class="badge red">读取失败</span>
          </div>
        </header>
        <div class="auth-note is-error" role="alert">${esc(st.error)}</div>
        <div class="toolbar"><button type="button" class="btn" data-cb-retry>重试</button></div>
      `;
    }
    const binding = st.binding;
    const bound = Boolean(binding.instance_id);
    const status = st.error ? { label: "状态未知", tone: "amber" }
      : st.checking ? { label: "核验中", tone: "blue" } : competitorBuyerStatusInfo(binding);
    const itemErrors = { permission_denied: "商品访问受限", not_found: "商品不存在或已下架",
      parse_failed: "商品页面解析失败", source_conflict: "商品页面发生跳转" };
    const itemError = Object.hasOwn(itemErrors, binding.last_error) && itemErrors[binding.last_error];
    const silentBridge = st.buyerBrowser?.config?.enabled === true && binding.status === "bridge_unavailable";
    const statusHint = Object.hasOwn(COMPETITOR_BUYER_ERRORS, binding.status)
      ? (silentBridge ? competitorBuyerSilentBridgeText() : COMPETITOR_BUYER_ERRORS[binding.status]) : "";
    const lastError = st.error
      || (silentBridge && bound ? competitorBuyerSilentBridgeText()
        : (bound && !itemError ? competitorBuyerLastErrorText(binding.last_error) || statusHint : ""));
    const busy = st.saving || st.clearing || st.reading;
    const verifiedText = st.pendingRead
      ? (bound ? "核验时间待读取" : "")
      : (binding.verified_at
        ? `上次核验 ${shortTs(binding.verified_at)}`
        : (bound ? "尚无核验时间" : ""));
    const discover = st.discover;
    const instanceList = discover.loading
      ? `<div class="cb-loading" role="status">正在查找已登录的独立 Chrome…</div>`
      : discover.error
        ? `<div class="cb-inline-error" role="alert">${esc(discover.error)}</div>`
        : discover.loaded && !discover.instances.length
          ? `<div class="cb-empty">未发现可用实例。请确认独立 Chrome 已安装并启用取数桥，或在下方手动填写实例 ID。</div>`
          : discover.loaded
            ? `<div class="cb-instance-list" role="radiogroup" aria-label="发现的买家账号">${discover.instances.map((inst) => {
              const loggedIn = inst.logged_in === true;
              return `<label class="cb-instance${loggedIn ? "" : " is-offline"}">
                <input type="radio" name="cbBuyerInstance" value="${esc(inst.instance_id)}"
                  data-cb-instance="${esc(inst.instance_id)}" ${loggedIn ? "" : "disabled"} ${busy ? "disabled" : ""}${competitorBuyerState.selected === inst.instance_id ? " checked" : ""} />
                <span class="cb-instance-main">
                  <strong>${esc(inst.label || "未命名 Chrome")}</strong>
                  <span class="cb-mono">实例 ${esc(inst.instance_id)}</span>
                </span>
                <span class="badge ${loggedIn ? "green" : "amber"}">${loggedIn ? "已登录" : "未登录"}</span>
              </label>`;
            }).join("")}</div>
            ${discover.instances.some((inst) => inst.logged_in !== true)
              ? `<div class="cb-hint">未登录的实例请先在该 Chrome 中登录淘宝买家账号，再重新发现；也可手动填写实例 ID。</div>`
              : ""}`
            : `<div class="cb-hint">点击「发现买家账号」读取已打开取数桥的独立 Chrome；不会自动接管任何账号。</div>`;
    return `<header class="card-header">
        <div class="auth-heading">
          <div class="card-title" id="competitorBuyerTitle">个人账号</div>
          <span class="badge ${status.tone}" data-cb-status>${esc(status.label)}</span>
        </div>
        <span class="card-sub">竞品监控 · 淘宝商品页</span>
      </header>
      <div class="cb-current${bound ? " is-bound" : ""}">
        ${accountAvatar(binding.label || "买", "blue", binding.avatar_url)}
        <div class="cb-current-main">
          <div class="cb-current-head">
            <strong>${esc(bound ? (binding.label || "独立买家账号") : "尚未绑定买家账号")}</strong>
          </div>
          ${bound ? `<div class="account-ids">
            ${accountIdControl("淘宝 ID", binding.uid_masked, "buyer") || '<span>淘宝 ID 待核验</span>'}
            <span class="cb-mono">取数桥 · 浏览器实例 ${esc(binding.instance_id)}</span>
          </div>` : ""}
          <div class="cb-current-meta">${bound
            ? esc(verifiedText)
            : "请在独立的 Chrome 用户资料中登录个人淘宝账号，再点「发现买家账号」。"}</div>
          ${st.pendingRead ? `<div class="cb-hint" data-cb-pending role="status">账号已保存，但未读取到完整状态；旧实测与核验时间已清除，请重试读取。</div>` : ""}
          ${lastError ? `<div class="cb-inline-error" role="alert">${esc(lastError)}</div>` : ""}
          ${itemError ? `<div class="cb-hint">上次采集 · ${esc(itemError)}</div>` : ""}
        </div>
        ${bound ? `<div class="cb-current-actions">
          ${st.pendingRead ? `<button type="button" class="btn btn-primary" data-cb-read-retry ${busy ? "disabled" : ""}>${st.reading ? "读取中..." : "重试读取"}</button>` : ""}
          <button type="button" class="btn btn-primary" data-cb-reverify ${busy || discover.loading ? "disabled" : ""}>${st.checking ? "核验中..." : "重新核验"}</button>
        </div>` : ""}
      </div>

      ${buyerBrowserSectionHtml(st)}
      <div class="cb-feedback ${st.feedbackTone ? "is-" + st.feedbackTone : ""}" data-cb-feedback
        role="${st.feedbackTone === "error" ? "alert" : "status"}" ${st.feedback ? "" : "hidden"}>${esc(st.feedback)}</div>
      <details class="cb-settings" ${!bound || editing ? "open" : ""}>
        <summary>${bound ? "管理个人账号" : "绑定个人账号"}</summary>
        <div class="toolbar">
          <button type="button" class="btn" data-cb-discover ${discover.loading || busy ? "disabled" : ""}>${discover.loading ? "发现中..." : "发现买家账号"}</button>
          ${bound ? `<button type="button" class="btn btn-ghost" data-cb-clear ${busy ? "disabled" : ""}>${st.clearing ? "清空中..." : "清空绑定"}</button>` : ""}
        </div>
      <div class="cb-discover">${instanceList}</div>
      <div class="cb-form">
        <label class="auth-field cb-field" for="cbManualInstance">手动填写实例 ID（可选）
          <input id="cbManualInstance" class="input" type="text" maxlength="128" autocomplete="off"
            placeholder="例如 2" value="${esc(st.manual)}" data-cb-manual ${busy ? "disabled" : ""} />
          <span class="cb-hint">已选账号可留空。手动输入时请使用取数桥显示的实例 ID。</span>
        </label>
        <label class="auth-field cb-field" for="cbBuyerLabel">账号备注（可选）
          <input id="cbBuyerLabel" class="input" type="text" maxlength="80" autocomplete="off"
            placeholder="例如：买家小号 A，便于区分" value="${esc(st.note)}" data-cb-label ${busy ? "disabled" : ""} />
          <span class="cb-hint">只保存在本机，用于辨认账号，不会作为登录凭据。</span>
        </label>
        <div class="cb-actions">
          <button type="button" class="btn btn-primary" data-cb-save ${busy ? "disabled" : ""}>${st.saving ? "正在核验..." : "保存并核验"}</button>
          <span class="cb-hint">保存只核验登录与角色冲突，不会自动抓取商品。</span>
        </div>
      </div>
      </details>
      ${bound ? `<details class="cb-coverage">
        <summary class="cb-section-title">最近实测</summary>
        ${competitorBuyerCoverageHtml(st.coverage)}
      </details>` : ""}
    `;
  }

  function bindCompetitorBuyerCard(card) {
    if (!card) return;
    bindAvatarFallbacks(card);
    const buyerId = card.querySelector('[data-account-id="buyer"]');
    if (buyerId) {
      const profile_key = competitorBuyerState.binding.profile_key;
      bindAccountId(buyerId, async () => (await postJson("/api/auth/competitor-buyer/id", { profile_key })).uid);
    }
    const clearFeedback = () => {
      if (!competitorBuyerState.feedback && !competitorBuyerState.feedbackTone) return;
      competitorBuyerState.feedback = "";
      competitorBuyerState.feedbackTone = "";
      const el = card.querySelector("[data-cb-feedback]");
      if (el) { el.textContent = ""; el.hidden = true; }
    };
    card.querySelectorAll("[data-cb-discover]").forEach((btn) => {
      btn.onclick = () => discoverCompetitorBuyer();
    });
    card.querySelectorAll("[data-cb-instance]").forEach((input) => {
      input.onchange = () => {
        if (!input.checked) return;
        competitorBuyerState.selected = input.value;
        competitorBuyerState.manual = "";
        const manual = card.querySelector("[data-cb-manual]");
        if (manual) manual.value = "";
        clearFeedback();
      };
    });
    const manual = card.querySelector("[data-cb-manual]");
    if (manual) manual.oninput = () => {
      competitorBuyerState.manual = manual.value;
      if (manual.value.trim()) {
        competitorBuyerState.selected = "";
        card.querySelectorAll("[data-cb-instance]").forEach((input) => { input.checked = false; });
      }
      clearFeedback();
    };
    const note = card.querySelector("[data-cb-label]");
    if (note) note.oninput = () => {
      competitorBuyerState.note = note.value;
      competitorBuyerState.noteTouched = true;
      clearFeedback();
    };
    const save = card.querySelector("[data-cb-save]");
    if (save) save.onclick = () => saveCompetitorBuyer();
    const reverify = card.querySelector("[data-cb-reverify]");
    if (reverify) reverify.onclick = () => reverifyCompetitorBuyer();
    const readRetry = card.querySelector("[data-cb-read-retry]");
    if (readRetry) readRetry.onclick = () => retryReadCompetitorBuyer();
    const clear = card.querySelector("[data-cb-clear]");
    if (clear) clear.onclick = () => clearCompetitorBuyer();
    card.querySelectorAll("[data-buyer-browser-action]").forEach((btn) => {
      btn.onclick = () => runCompetitorBuyerBrowserAction(btn.dataset.buyerBrowserAction);
    });
    const disableBrowser = card.querySelector("[data-buyer-browser-config]");
    if (disableBrowser) disableBrowser.onclick = () => disableCompetitorBuyerBrowser();
    const retry = card.querySelector("[data-cb-retry]");
    if (retry) retry.onclick = () => { competitorBuyerState.loaded = false; return renderAuth(); };
  }

  function paintCompetitorBuyerCard(focusSelector = "") {
    const card = $("viewRoot")?.querySelector("#competitorBuyerCard");
    if (!card) return;
    card.innerHTML = buyerCardContent(competitorBuyerState.isLocal, card.querySelector(".cb-settings")?.open);
    bindCompetitorBuyerCard(card);
    const live = $("viewRoot")?.querySelector("[data-capability-live]");
    if (live && competitorBuyerState.isLocal) {
      live.textContent = competitorBuyerCoverageBrief(competitorBuyerState.coverage);
    }
    if (focusSelector) {
      const target = card.querySelector(focusSelector);
      try { target?.focus?.({ preventScroll: true }); } catch { target?.focus?.(); }
    }
  }

  async function discoverCompetitorBuyer() {
    if (competitorBuyerState.discover.loading || competitorBuyerState.saving || competitorBuyerState.clearing || competitorBuyerState.reading) return;
    competitorBuyerState.discover.loading = true;
    competitorBuyerState.discover.loaded = false;
    competitorBuyerState.discover.error = "";
    competitorBuyerState.feedback = "";
    competitorBuyerState.feedbackTone = "";
    paintCompetitorBuyerCard("[data-cb-discover]");
    try {
      const res = await postJson("/api/auth/competitor-buyer/discover", {});
      if (res && res.ok === false) {
        const err = new Error(String(res.message || res.error || ""));
        err.code = String(res.code || "");
        throw err;
      }
      const list = Array.isArray(res?.instances) ? res.instances : [];
      competitorBuyerState.discover.instances = list.map((item) => ({
        instance_id: String(item?.instance_id || "").trim(),
        label: String(item?.label || "").trim(),
        logged_in: item?.logged_in === true,
      })).filter((item) => item.instance_id);
      competitorBuyerState.discover.loaded = true;
      competitorBuyerState.discover.error = "";
    } catch (err) {
      competitorBuyerState.discover.error = competitorBuyerErrorText(err, "发现买家账号失败，请确认独立 Chrome 已安装并启动取数桥");
      competitorBuyerState.discover.loaded = false;
    } finally {
      competitorBuyerState.discover.loading = false;
      paintCompetitorBuyerCard("[data-cb-discover]");
    }
  }

  async function saveCompetitorBuyer() {
    if (competitorBuyerState.saving || competitorBuyerState.clearing || competitorBuyerState.reading) return;
    const rawInstance = competitorBuyerState.manual.trim() || competitorBuyerState.selected;
    const instance = String(rawInstance || "").trim();
    if (!instance) {
      competitorBuyerState.feedback = "请先从「发现买家账号」中选择，或手动填写浏览器实例 ID";
      competitorBuyerState.feedbackTone = "error";
      paintCompetitorBuyerCard("[data-cb-manual]");
      return;
    }
    if (/\s/.test(instance) || instance.length > 128) {
      competitorBuyerState.feedback = "浏览器实例 ID 不能包含空白字符，且不超过 128 个字符";
      competitorBuyerState.feedbackTone = "error";
      paintCompetitorBuyerCard("[data-cb-manual]");
      return;
    }
    const rawLabel = competitorBuyerState.note;
    const label = String(rawLabel || "").trim();
    if (label.length > 80) {
      competitorBuyerState.feedback = "账号备注不超过 80 个字符";
      competitorBuyerState.feedbackTone = "error";
      paintCompetitorBuyerCard("[data-cb-label]");
      return;
    }
    const payload = { buyer_instance: instance };
    if (label) payload.buyer_label = label;
    else if (competitorBuyerState.binding.label) payload.buyer_label = "";
    competitorBuyerState.saving = true;
    competitorBuyerState.feedback = "";
    competitorBuyerState.feedbackTone = "";
    paintCompetitorBuyerCard("[data-cb-save]");
    try {
      const res = await postJson("/api/auth/competitor-buyer", payload);
      let fresh = null;
      try { fresh = await api("/api/auth/competitor-buyer"); } catch { fresh = null; }
      if (competitorBuyerAuthoritative(fresh, instance)) {
        applyCompetitorBuyerData(fresh, { syncDraft: true });
        competitorBuyerState.feedback = "已保存并核验买家账号";
        competitorBuyerState.feedbackTone = "success";
      } else if (competitorBuyerAuthoritative(res, instance)) {
        applyCompetitorBuyerData(res, { syncDraft: true });
        competitorBuyerState.feedback = "已保存并核验买家账号";
        competitorBuyerState.feedbackTone = "success";
      } else {
        // 兼容保存响应只回实例，或 GET 失败时不能把旧账号的实测/核验时间
        // 当成新绑定的证据；同一实例也可能已换号，必须清空证据并待重新读取。
        applyCompetitorBuyerData({
          binding: {
            instance_id: instance,
            label: label,
            status: "pending_read",
            verified_at: "",
            last_error: "",
          },
          coverage: null,
        }, { syncDraft: true });
        competitorBuyerState.pendingRead = true;
        competitorBuyerState.feedback = "已保存买家账号，状态待读取；请重试读取";
        competitorBuyerState.feedbackTone = "info";
      }
    } catch (err) {
      competitorBuyerState.feedback = competitorBuyerErrorText(err, "保存并核验失败，请稍后重试");
      competitorBuyerState.feedbackTone = "error";
      try {
        const fresh = await api("/api/auth/competitor-buyer");
        if (competitorBuyerAuthoritative(fresh)) applyCompetitorBuyerData(fresh, { syncDraft: false });
      } catch { /* 保留当前状态与错误提示 */ }
    } finally {
      competitorBuyerState.saving = false;
      paintCompetitorBuyerCard("[data-cb-save]");
    }
  }

  async function retryReadCompetitorBuyer() {
    if (competitorBuyerState.reading || competitorBuyerState.saving || competitorBuyerState.clearing) return;
    competitorBuyerState.reading = true;
    competitorBuyerState.feedback = "";
    competitorBuyerState.feedbackTone = "";
    paintCompetitorBuyerCard("[data-cb-read-retry]");
    try {
      const fresh = await api("/api/auth/competitor-buyer");
      if (!competitorBuyerAuthoritative(fresh)) {
        throw new Error("账号状态返回不完整，请稍后重试");
      }
      applyCompetitorBuyerData(fresh, { syncDraft: false });
      competitorBuyerState.feedback = "已读取买家账号状态";
      competitorBuyerState.feedbackTone = "success";
    } catch (err) {
      competitorBuyerState.feedback = competitorBuyerErrorText(err, "读取买家账号状态失败，请稍后重试");
      competitorBuyerState.feedbackTone = "error";
    } finally {
      competitorBuyerState.reading = false;
      paintCompetitorBuyerCard(competitorBuyerState.pendingRead ? "[data-cb-read-retry]" : "[data-cb-save]");
    }
  }

  async function reverifyCompetitorBuyer() {
    if (!competitorBuyerState.binding.instance_id) return;
    const st = competitorBuyerState;
    if (st.saving || st.reading || st.clearing || st.discover.loading) return;
    st.checking = st.saving = true;
    st.feedback = st.feedbackTone = "";
    paintCompetitorBuyerCard();
    try {
      const instance = st.binding.instance_id;
      const data = await postJson("/api/auth/competitor-buyer/check", { buyer_instance: instance });
      if (!competitorBuyerAuthoritative(data, instance) || typeof data.ok !== "boolean") {
        throw new Error("未能读取核验结果，请刷新后重试");
      }
      applyCompetitorBuyerData(data);
      if (data.ok) {
        st.feedback = "个人账号核验通过";
        st.feedbackTone = "success";
      } else if (data.code !== st.binding.last_error) {
        st.feedback = competitorBuyerLastErrorText(data.code);
        st.feedbackTone = "error";
      }
    } catch (error) {
      st.error = competitorBuyerErrorText(error, "个人账号核验失败，请重试");
    } finally {
      st.checking = st.saving = false;
      paintCompetitorBuyerCard("[data-cb-reverify]");
    }
  }

  async function clearCompetitorBuyer() {
    if (competitorBuyerState.clearing || competitorBuyerState.saving || competitorBuyerState.reading) return;
    if (!competitorBuyerState.binding.instance_id) {
      competitorBuyerState.feedback = "当前未绑定买家账号";
      competitorBuyerState.feedbackTone = "info";
      paintCompetitorBuyerCard();
      return;
    }
    if (typeof confirm === "function" && !confirm("清空竞品买家账号绑定？清空后竞品采集将无法抓取，需重新选择并核验。")) return;
    competitorBuyerState.clearing = true;
    competitorBuyerState.feedback = "";
    competitorBuyerState.feedbackTone = "";
    paintCompetitorBuyerCard("[data-cb-clear]");
    try {
      const res = await postJson("/api/auth/competitor-buyer", { buyer_instance: "" });
      let fresh = null;
      try { fresh = await api("/api/auth/competitor-buyer"); } catch { fresh = null; }
      if (competitorBuyerAuthoritative(fresh, "")) {
        applyCompetitorBuyerData(fresh, { syncDraft: true });
      } else if (competitorBuyerAuthoritative(res, "")) {
        applyCompetitorBuyerData(res, { syncDraft: true });
      } else {
        applyCompetitorBuyerData({ binding: { instance_id: "", label: "", status: "", verified_at: "", last_error: "" }, coverage: null }, { syncDraft: true });
      }
      competitorBuyerState.feedback = "已清空买家账号绑定";
      competitorBuyerState.feedbackTone = "success";
    } catch (err) {
      competitorBuyerState.feedback = competitorBuyerErrorText(err, "清空失败，请稍后重试");
      competitorBuyerState.feedbackTone = "error";
    } finally {
      competitorBuyerState.clearing = false;
      paintCompetitorBuyerCard("[data-cb-save]");
    }
  }

  function fillCompetitorBuyerInstance(instance, message) {
    const id = String(instance || "").trim();
    if (!id) return false;
    const st = competitorBuyerState;
    if (id === String(st.binding?.instance_id || "").trim()) return false;
    if (st.discover.instances.some((item) => item.instance_id === id)) {
      st.selected = id;
      st.manual = "";
    } else {
      st.selected = "";
      st.manual = id;
    }
    st.feedback = message || `已识别买家实例 ${id}，请点击「保存并核验」完成绑定`;
    st.feedbackTone = "info";
    return true;
  }

  function competitorBuyerCftUnsupportedError(err) {
    const status = Number(err?.status || 0);
    if ([400, 404, 405, 501].includes(status)) return true;
    const code = String(err?.code || "").trim().toLowerCase();
    if (["invalid_request", "unsupported", "not_supported", "unknown_action"].includes(code)) return true;
    return /不支持|unsupported|unknown action|not supported/i.test(String(err?.message || ""));
  }

  async function startCompetitorBuyerCftInstall() {
    const st = competitorBuyerState;
    st.browserBusy = true;
    st.feedback = "";
    st.feedbackTone = "";
    st.cftAutoLoginPending = true;
    paintCompetitorBuyerCard('[data-buyer-browser-action="login"]');
    let fallbackLegacy = false;
    let continueLogin = false;
    const failCft = (message) => {
      const text = String(message || "未知错误");
      st.cftAutoLoginPending = false;
      stopCompetitorBuyerCftPolling();
      const cft = competitorBuyerCft(st.buyerBrowser);
      if (cft && cft.installed !== true) {
        st.buyerBrowser = normalizeCompetitorBuyerBrowserData({
          ...st.buyerBrowser,
          cft: { ...cft, installing: false, error: text },
        });
      }
      st.feedback = `内置浏览器自动准备失败：${text}`;
      st.feedbackTone = "error";
    };
    try {
      const res = await postJson("/api/browser/action", { role: "buyer", action: "install_cft" });
      if (res && res.ok === false) {
        const resCft = normalizeCompetitorBuyerCft(res.cft)
          || normalizeCompetitorBuyerCft(res.status && typeof res.status === "object" ? res.status.cft : null);
        if (resCft) {
          applyCompetitorBuyerBrowserActionResult(res);
          const fresh = competitorBuyerCft(st.buyerBrowser) || resCft;
          if (fresh.installed === true && fresh.installing !== true) {
            st.cftAutoLoginPending = false;
            continueLogin = true;
          } else {
            failCft(fresh.error || res.message || res.error);
          }
        } else {
          const err = new Error(String(res.message || res.error || ""));
          err.code = String(res.code || "");
          throw err;
        }
      } else {
        applyCompetitorBuyerBrowserActionResult(res);
        const fresh = competitorBuyerCft(st.buyerBrowser);
        if (!fresh) {
          fallbackLegacy = true;
        } else if (fresh.installed === true && fresh.installing !== true) {
          st.cftAutoLoginPending = false;
          continueLogin = true;
        } else if (fresh.installing) {
          st.feedback = competitorBuyerCftDownloadText(fresh);
          st.feedbackTone = "info";
          startCompetitorBuyerCftPolling();
        } else if (fresh.error) {
          failCft(fresh.error);
        } else {
          fallbackLegacy = true;
        }
      }
    } catch (err) {
      const data = err?.data && typeof err.data === "object" ? err.data : null;
      const dataCft = data
        ? (normalizeCompetitorBuyerCft(data.cft)
          || normalizeCompetitorBuyerCft(data.status && typeof data.status === "object" ? data.status.cft : null))
        : null;
      if (dataCft) {
        applyCompetitorBuyerBrowserActionResult(data);
        failCft(dataCft.error || err?.message);
      } else if (competitorBuyerCftUnsupportedError(err)) {
        fallbackLegacy = true;
      } else {
        failCft(err?.message || "请稍后重试");
      }
    } finally {
      st.browserBusy = false;
    }
    if (fallbackLegacy) {
      st.cftAutoLoginPending = false;
      await runCompetitorBuyerBrowserAction("login", { skipCft: true });
      return;
    }
    if (continueLogin) {
      await runCompetitorBuyerBrowserAction("login", { skipCft: true, forceLogin: true });
      return;
    }
    syncCompetitorBuyerCftPolling();
    paintCompetitorBuyerCard('[data-buyer-browser-action="login"]');
  }

  async function runCompetitorBuyerBrowserAction(action, options = {}) {
    const st = competitorBuyerState;
    if (!st.isLocal || !competitorBuyerBrowserSupported(st.buyerBrowser) || st.browserBusy) return;
    const key = String(action || "").trim();
    if (key === "open_web_chrome") {
      const host = (typeof window !== "undefined" && window.location && window.location.hostname) || "127.0.0.1";
      const webUrl = `https://${host}:4321/`;
      if (typeof window !== "undefined" && typeof window.open === "function") {
        window.open(webUrl, "_blank", "noopener");
      }
      st.feedback = `已打开网页版 Chrome（${webUrl}）。若打不开，请先在 NAS 运行 docker compose --profile vnc up -d miao-chromium；登录买家号后回到本页点击「同步登录态并启用无感」。`;
      st.feedbackTone = "info";
      paintCompetitorBuyerCard('[data-buyer-browser-action="open_web_chrome"]');
      return;
    }
    if (!["login", "hide", "refresh_binding", "system_chrome"].includes(key)) return;
    const skipCft = options.skipCft === true;
    const forceLogin = options.forceLogin === true;
    if (key === "login" && !skipCft) {
      const cft = competitorBuyerCft(st.buyerBrowser);
      if (cft?.installing) {
        st.cftAutoLoginPending = true;
        startCompetitorBuyerCftPolling();
        paintCompetitorBuyerCard('[data-buyer-browser-action="login"]');
        return;
      }
      if (cft && cft.installed !== true) {
        await startCompetitorBuyerCftInstall();
        return;
      }
    }
    st.browserBusy = true;
    st.feedback = "";
    st.feedbackTone = "";
    paintCompetitorBuyerCard('[data-buyer-browser-action="login"]');
    try {
      const payload = { role: "buyer", action: key };
      if (key === "login") {
        if (!forceLogin && !competitorBuyerBrowserReady(st.buyerBrowser)) payload.action = "setup";
      } else if (key === "system_chrome") {
        payload.action = competitorBuyerBrowserReady(st.buyerBrowser) ? "login" : "setup";
      } else if (key === "hide") {
        payload.enable = true;
        payload.sync_binding = true;
      }
      const res = await postJson("/api/browser/action", payload);
      if (res && res.ok === false) {
        const err = new Error(String(res.message || res.error || ""));
        err.code = String(res.code || "");
        err.status = 400;
        err.data = res;
        throw err;
      }
      applyCompetitorBuyerBrowserActionResult(res);
      if (key === "hide") {
        if (!res?.status) st.buyerBrowser.config.enabled = true;
        if (res?.binding_synced === true && competitorBuyerPayloadValid(res.buyer)) {
          applyCompetitorBuyerData(res.buyer, { syncDraft: true });
          st.feedback = "已切回后台启用无感，并自动切换绑定且核验通过";
          st.feedbackTone = "success";
        } else if (res?.binding_synced === false && res.binding_error) {
          const effective = String(res?.status?.effective_binding || res?.instance_id
            || res?.buyer?.binding?.instance_id || st.buyerBrowser.effective_binding || "").trim();
          const message = competitorBuyerBindingSyncErrorText(res.binding_error);
          fillCompetitorBuyerInstance(effective, message);
          st.feedback = message;
          st.feedbackTone = "error";
        } else {
          const effective = String(res?.status?.effective_binding || res?.instance_id
            || st.buyerBrowser.effective_binding || "").trim();
          const filled = fillCompetitorBuyerInstance(effective,
            `已切回后台并启用无感；识别到买家实例 ${effective}，请点击「保存并核验」完成绑定`);
          if (!filled) {
            st.feedback = res?.message || "已切回后台并启用无感后台";
            st.feedbackTone = "success";
          }
        }
      } else if (key === "refresh_binding") {
        const instance = String(res?.instance_id || res?.status?.effective_binding || "").trim();
        const filled = fillCompetitorBuyerInstance(instance,
          `已识别买家实例 ${instance}，请点击「保存并核验」完成绑定`);
        if (!filled) {
          st.feedback = res?.message
            || (instance ? `已识别实例 ${instance}` : "暂未识别到买家浏览器实例，请先打开登录/配置窗并加载取数桥插件");
          st.feedbackTone = instance ? "success" : "info";
        }
      } else {
        if (res?.remote_display_port && res?.remote_display_url_path && typeof window !== "undefined") {
          const host = (window.location && window.location.hostname) || "127.0.0.1";
          const vdUrl = `http://${host}:${res.remote_display_port}${res.remote_display_url_path}`;
          if (typeof window.open === "function") window.open(vdUrl, "_blank", "noopener");
          st.feedback = `${res.message || "已按需拉起远程买家登录窗"}（远程画面：${vdUrl}）`;
        } else {
          st.feedback = res?.message
            || (payload.action === "setup" ? "已打开买家浏览器配置窗，请加载取数桥插件" : "已打开买家登录窗，请在该窗口完成淘宝买家登录");
        }
        st.feedbackTone = "success";
      }
    } catch (err) {
      st.feedback = competitorBuyerErrorText(err, "无感后台浏览器操作失败，请稍后重试");
      st.feedbackTone = "error";
    } finally {
      st.browserBusy = false;
      syncCompetitorBuyerCftPolling();
      paintCompetitorBuyerCard(key === "refresh_binding"
        ? '[data-buyer-browser-action="refresh_binding"]'
        : key === "system_chrome" ? '[data-buyer-browser-action="system_chrome"]' : '[data-buyer-browser-action="login"]');
    }
  }

  async function disableCompetitorBuyerBrowser() {
    const st = competitorBuyerState;
    if (!st.isLocal || !competitorBuyerBrowserSupported(st.buyerBrowser) || st.browserBusy) return;
    st.browserBusy = true;
    st.feedback = "";
    st.feedbackTone = "";
    paintCompetitorBuyerCard('[data-buyer-browser-config="disable"]');
    try {
      const res = await postJson("/api/browser/config", { role: "buyer", enabled: false });
      if (res?.status && typeof res.status === "object") {
        applyCompetitorBuyerBrowserData(res.status);
      } else {
        if (res?.config && typeof res.config === "object") {
          st.buyerBrowser.config = normalizeCompetitorBuyerBrowserData({ config: res.config, supported: true }).config;
        }
        st.buyerBrowser.config.enabled = false;
      }
      st.feedback = res?.message || "已停用无感后台，将不再自动唤醒后台买家浏览器";
      st.feedbackTone = "success";
    } catch (err) {
      st.feedback = competitorBuyerErrorText(err, "停用无感后台失败，请稍后重试");
      st.feedbackTone = "error";
    } finally {
      st.browserBusy = false;
      paintCompetitorBuyerCard('[data-buyer-browser-action="login"]');
    }
  }

  const SHOP_CFT_POLL_MS = 1500;
  let shopBrowserCftPollTimer = null;
  let shopBrowserCftPollSeq = 0;
  const shopBrowserState = {
    loaded: false,
    isLocal: false,
    supported: false,
    config: { enabled: false, idle_release: true, idle_minutes: 10, bind_instance: "" },
    extension_installed: false,
    extension_enabled: false,
    extension_auto_loaded: false,
    cft: null,
    detected_instance_id: "",
    effective_binding: "",
    running: false,
    visible: false,
    last_error: "",
    vault_account: null,
    busy: false,
    feedback: "",
    feedbackTone: "",
    cftAutoLoginPending: false,
  };

  function normalizeShopBrowserVaultAccount(raw) {
    if (raw === true) return { ready: true };
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
    if (raw.ready === false || raw.ok === false) return null;
    return raw;
  }

  function applyShopBrowserData(raw) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
    const parsed = normalizeCompetitorBuyerBrowserData(raw);
    shopBrowserState.loaded = true;
    shopBrowserState.supported = parsed.supported;
    shopBrowserState.has_display = parsed.has_display;
    shopBrowserState.virtual_display_available = parsed.virtual_display_available;
    shopBrowserState.config = parsed.config;
    shopBrowserState.extension_installed = parsed.extension_installed;
    shopBrowserState.extension_enabled = parsed.extension_enabled;
    shopBrowserState.extension_auto_loaded = parsed.extension_auto_loaded;
    shopBrowserState.cft = parsed.cft;
    shopBrowserState.detected_instance_id = parsed.detected_instance_id;
    shopBrowserState.effective_binding = parsed.effective_binding;
    shopBrowserState.running = parsed.running;
    shopBrowserState.visible = parsed.visible;
    shopBrowserState.last_error = parsed.last_error;
    if (Object.hasOwn(raw, "vault_account")) {
      shopBrowserState.vault_account = normalizeShopBrowserVaultAccount(raw.vault_account);
    }
    return shopBrowserState;
  }

  function applyShopBrowserActionResult(res) {
    if (!res || typeof res !== "object" || Array.isArray(res)) return;
    if (res.status && typeof res.status === "object" && !Array.isArray(res.status)) {
      applyShopBrowserData(res.status);
    }
    if (res.cft && typeof res.cft === "object" && !Array.isArray(res.cft)) {
      shopBrowserState.cft = normalizeCompetitorBuyerCft(res.cft);
    }
    if (Object.hasOwn(res, "vault_account")) {
      shopBrowserState.vault_account = normalizeShopBrowserVaultAccount(res.vault_account);
    }
  }

  function stopShopBrowserCftPolling() {
    shopBrowserCftPollSeq += 1;
    if (shopBrowserCftPollTimer !== null) {
      clearTimeout(shopBrowserCftPollTimer);
      shopBrowserCftPollTimer = null;
    }
  }

  function shopBrowserCft() {
    return competitorBuyerCft(shopBrowserState);
  }

  function shopBrowserVaultHint() {
    const vault = shopBrowserState.vault_account;
    if (!vault) return "";
    const obj = vault && typeof vault === "object" ? vault : {};
    const parts = ["vault_account 快照已就绪"];
    const at = String(obj.saved_at || obj.captured_at || obj.updated_at || "").trim();
    if (at) parts.push(shortTs(at));
    const label = String(obj.label || obj.account || obj.nick || obj.uid_masked || "").trim();
    if (label) parts.push(label);
    return parts.join(" · ");
  }

  function shopBrowserSectionHtml() {
    const st = shopBrowserState;
    if (!st.isLocal || !st.loaded || !st.supported) return "";
    const cft = shopBrowserCft();
    if (!cft) return "";
    const cfg = st.config || {};
    const installing = Boolean(cft.installing);
    const installed = cft.installed === true;
    const error = !installing && cft.error ? cft.error : "";
    const percent = competitorBuyerCftPercent(cft);
    const busy = st.busy;
    let statusLabel;
    let statusTone = "";
    if (installing) {
      statusLabel = `正在准备内置浏览器 ${percent}%`;
      statusTone = "blue";
    } else if (error && !installed) {
      statusLabel = "内置浏览器准备失败";
      statusTone = "red";
    } else if (!installed) {
      statusLabel = "未准备内置浏览器";
    } else if (!cfg.enabled) {
      statusLabel = "未启用无感后台";
    } else if (st.running) {
      statusLabel = "无感后台运行中";
      statusTone = "green";
    } else {
      statusLabel = "无感待命（采集时自动后台唤醒）";
      statusTone = "blue";
    }
    const badge = installing
      ? `<span class="badge blue" data-shop-cft-progress>正在准备内置浏览器 ${percent}%</span>`
      : installed
        ? `<span class="badge green" data-shop-cft-ready>已内置自动加载取数桥</span>`
        : "";
    const headlessLinux = st.has_display === false && st.virtual_display_available !== true;
    const notes = [];
    if (installing) {
      const downloaded = competitorBuyerCftMb(cft.downloaded_mb);
      const totalNumber = Number(cft.total_mb);
      const progress = Number.isFinite(totalNumber) && totalNumber > 0
        ? `${downloaded} / ${competitorBuyerCftMb(totalNumber)} MB`
        : `已下载 ${downloaded} MB`;
      notes.push(`正在自动下载内置浏览器（${progress}），完成后将自动打开店铺登录窗`);
    } else if (error && !installed) {
      notes.push(`内置浏览器自动准备失败：${error}`);
    } else if (headlessLinux && installed) {
      notes.push("当前为无桌面 Linux/NAS 环境，请先在 4321 端口网页版 Chrome 完成登录或过滑块，再点「同步登录态并启用无感」，同步后可停掉 4321 释放内存。");
    } else if (installed) {
      notes.push("已内置自动加载取数桥，打开店铺登录窗扫码登录后切回后台即可无感待命。");
    } else {
      notes.push("尚未准备内置浏览器，点击「打开店铺登录窗」会自动下载并加载取数桥。");
    }
    const vaultText = shopBrowserVaultHint();
    if (vaultText) notes.push(vaultText);
    if (st.effective_binding) notes.push(`已识别实例 ${st.effective_binding}`);
    if (st.last_error) notes.push(st.last_error);
    const loginLabel = installing
      ? `正在准备内置浏览器 ${percent}%...`
      : (headlessLinux && installed ? "打开网页浏览器登录 ↗" : "打开店铺登录窗");
    const loginAction = headlessLinux && installed ? "open_web_chrome" : "login";
    const hideLabel = headlessLinux ? "同步登录态并启用无感" : "切回后台并启用无感";
    const loginDisabled = busy || installing;
    const hideDisabled = busy || installing;
    return `<section class="cb-current" data-shop-browser aria-label="店铺无感后台浏览器">
        <div class="cb-current-main">
          <div class="cb-current-head">
            <strong>店铺无感后台浏览器</strong>
            <span class="badge ${statusTone}" data-shop-browser-status>${esc(statusLabel)}</span>
            ${badge}
          </div>
          <div class="cb-current-meta" data-shop-browser-note style="display:flex;flex-wrap:wrap;gap:2px 8px">${notes.map((note) => `<span>${esc(note)}</span>`).join("")}</div>
        </div>
        <div class="cb-current-actions">
          <button type="button" class="btn btn-primary" data-shop-browser-action="${loginAction}" ${loginDisabled ? "disabled" : ""}>${esc(loginLabel)}</button>
          <button type="button" class="btn" data-shop-browser-action="hide" ${hideDisabled ? "disabled" : ""}>${esc(hideLabel)}</button>
        </div>
      </section>
      <div class="cb-feedback ${st.feedbackTone ? "is-" + st.feedbackTone : ""}" data-shop-browser-feedback
        role="${st.feedbackTone === "error" ? "alert" : "status"}" ${st.feedback ? "" : "hidden"}>${esc(st.feedback)}</div>`;
  }

  function bindShopBrowserSection(root = $("viewRoot")) {
    if (!root) return;
    root.querySelectorAll("[data-shop-browser-action]").forEach((btn) => {
      btn.onclick = () => runShopBrowserAction(btn.dataset.shopBrowserAction);
    });
  }

  function paintShopBrowserSection() {
    const mount = $("viewRoot")?.querySelector("#shopBrowserMount");
    if (!mount) return;
    mount.innerHTML = shopBrowserSectionHtml();
    bindShopBrowserSection(mount);
  }

  function shopBrowserErrorText(err, fallback = "店铺无感后台浏览器操作失败，请稍后重试") {
    const code = String(err?.code || "").trim().toLowerCase();
    if (code && Object.hasOwn(COMPETITOR_BUYER_ERRORS, code)) return COMPETITOR_BUYER_ERRORS[code];
    const msg = String(err?.message || "").trim();
    if (msg && /[\u4e00-\u9fff]/.test(msg)) return msg.length > 160 ? msg.slice(0, 160) + "…" : msg;
    return fallback;
  }

  function startShopBrowserCftPolling() {
    if (shopBrowserCftPollTimer !== null) return;
    if (state.tab !== "auth" || !shopBrowserState.isLocal) return;
    const seq = ++shopBrowserCftPollSeq;
    const pollOnce = async () => {
      shopBrowserCftPollTimer = null;
      if (seq !== shopBrowserCftPollSeq) return;
      if (state.tab !== "auth" || !shopBrowserState.isLocal) return;
      let status = null;
      try {
        status = await api("/api/browser/status", { role: "shop" });
      } catch {
        status = null;
      }
      if (seq !== shopBrowserCftPollSeq) return;
      if (state.tab !== "auth" || !shopBrowserState.isLocal) return;
      if (status && typeof status === "object" && !Array.isArray(status) && Object.keys(status).length) {
        applyShopBrowserData(status);
      }
      const cft = shopBrowserCft();
      if (!cft) {
        stopShopBrowserCftPolling();
        shopBrowserState.cftAutoLoginPending = false;
        paintShopBrowserSection();
        return;
      }
      if (cft.installed === true && cft.installing !== true) {
        stopShopBrowserCftPolling();
        const autoLogin = shopBrowserState.cftAutoLoginPending;
        shopBrowserState.cftAutoLoginPending = false;
        paintShopBrowserSection();
        if (autoLogin) await runShopBrowserAction("login");
        return;
      }
      if (cft.installing !== true) {
        stopShopBrowserCftPolling();
        shopBrowserState.cftAutoLoginPending = false;
        if (cft.error) {
          shopBrowserState.feedback = `内置浏览器自动准备失败：${cft.error}`;
          shopBrowserState.feedbackTone = "error";
        }
        paintShopBrowserSection();
        return;
      }
      paintShopBrowserSection();
      shopBrowserCftPollTimer = setTimeout(pollOnce, SHOP_CFT_POLL_MS);
    };
    shopBrowserCftPollTimer = setTimeout(pollOnce, SHOP_CFT_POLL_MS);
  }

  async function startShopBrowserCftInstall() {
    const st = shopBrowserState;
    if (st.busy) return;
    st.busy = true;
    st.feedback = "";
    st.feedbackTone = "";
    st.cftAutoLoginPending = true;
    paintShopBrowserSection();
    let continueLogin = false;
    const failCft = (message) => {
      const text = String(message || "未知错误");
      st.cftAutoLoginPending = false;
      stopShopBrowserCftPolling();
      const cft = shopBrowserCft();
      if (cft && cft.installed !== true) {
        st.cft = { ...cft, installing: false, error: text };
      }
      st.feedback = `内置浏览器自动准备失败：${text}`;
      st.feedbackTone = "error";
    };
    try {
      const res = await postJson("/api/browser/action", { role: "shop", action: "install_cft" });
      if (res && res.ok === false) {
        const resCft = normalizeCompetitorBuyerCft(res.cft)
          || normalizeCompetitorBuyerCft(res.status && typeof res.status === "object" ? res.status.cft : null);
        if (resCft) {
          applyShopBrowserActionResult(res);
          const fresh = shopBrowserCft() || resCft;
          if (fresh.installed === true && fresh.installing !== true) {
            st.cftAutoLoginPending = false;
            continueLogin = true;
          } else {
            failCft(fresh.error || res.message || res.error);
          }
        } else {
          const err = new Error(String(res.message || res.error || ""));
          err.code = String(res.code || "");
          err.status = 400;
          err.data = res;
          throw err;
        }
      } else {
        applyShopBrowserActionResult(res);
        const fresh = shopBrowserCft();
        if (fresh?.installed === true && fresh.installing !== true) {
          st.cftAutoLoginPending = false;
          continueLogin = true;
        } else if (fresh?.installing) {
          st.feedback = "正在准备内置浏览器，完成后将自动打开店铺登录窗";
          st.feedbackTone = "info";
          startShopBrowserCftPolling();
        } else if (fresh?.error) {
          failCft(fresh.error);
        } else {
          st.feedback = res?.message || "正在准备内置浏览器，完成后将自动打开店铺登录窗";
          st.feedbackTone = "info";
          startShopBrowserCftPolling();
        }
      }
    } catch (err) {
      const data = err?.data && typeof err.data === "object" ? err.data : null;
      const dataCft = data
        ? (normalizeCompetitorBuyerCft(data.cft)
          || normalizeCompetitorBuyerCft(data.status && typeof data.status === "object" ? data.status.cft : null))
        : null;
      if (dataCft) {
        applyShopBrowserActionResult(data);
        failCft(dataCft.error || err?.message);
      } else {
        failCft(err?.message || "请稍后重试");
      }
    } finally {
      st.busy = false;
    }
    if (continueLogin) {
      st.cftAutoLoginPending = false;
      await runShopBrowserAction("login");
      return;
    }
    paintShopBrowserSection();
  }

  async function runShopBrowserAction(action) {
    const st = shopBrowserState;
    if (!st.isLocal || !st.supported || st.busy) return;
    const key = String(action || "").trim();
    if (key === "open_web_chrome") {
      const host = (typeof window !== "undefined" && window.location && window.location.hostname) || "127.0.0.1";
      const webUrl = `https://${host}:4321/`;
      if (typeof window !== "undefined" && typeof window.open === "function") {
        window.open(webUrl, "_blank", "noopener");
      }
      st.feedback = `已打开网页版 Chrome（${webUrl}）。若打不开，请先在 NAS 运行 docker compose --profile vnc up -d miao-chromium；登录店铺号后回到本页点击「同步登录态并启用无感」。`;
      st.feedbackTone = "info";
      paintShopBrowserSection();
      return;
    }
    if (key === "login") {
      const cft = shopBrowserCft();
      if (cft?.installing) {
        st.cftAutoLoginPending = true;
        startShopBrowserCftPolling();
        paintShopBrowserSection();
        return;
      }
      if (!cft || cft.installed !== true) {
        await startShopBrowserCftInstall();
        return;
      }
    }
    if (!["login", "hide"].includes(key)) return;
    st.busy = true;
    st.feedback = "";
    st.feedbackTone = "";
    paintShopBrowserSection();
    try {
      const payload = key === "hide"
        ? { role: "shop", action: "hide", enable: true, idle_release: true }
        : { role: "shop", action: "login" };
      const res = await postJson("/api/browser/action", payload);
      if (res && res.ok === false) {
        const err = new Error(String(res.message || res.error || ""));
        err.code = String(res.code || "");
        err.status = 400;
        err.data = res;
        throw err;
      }
      applyShopBrowserActionResult(res);
      if (key === "hide") {
        if (!res?.status) st.config.enabled = true;
        st.feedback = res?.message || "已切回后台并启用无感，已自动存档会话 Cookie 快照并待命";
        st.feedbackTone = "success";
      } else {
        if (res?.remote_display_port && res?.remote_display_url_path && typeof window !== "undefined") {
          const host = (window.location && window.location.hostname) || "127.0.0.1";
          const vdUrl = `http://${host}:${res.remote_display_port}${res.remote_display_url_path}`;
          if (typeof window.open === "function") window.open(vdUrl, "_blank", "noopener");
          st.feedback = `${res.message || "已按需拉起远程店铺登录窗"}（远程画面：${vdUrl}）`;
        } else {
          st.feedback = res?.message || "已打开店铺登录窗，请扫码登录店铺账号";
        }
        st.feedbackTone = "success";
      }
    } catch (err) {
      st.feedback = shopBrowserErrorText(err);
      st.feedbackTone = "error";
    } finally {
      st.busy = false;
      paintShopBrowserSection();
    }
  }

  async function renderAuth(background = false) {
    const renderId = ++authRenderId;
    const [info, sys] = await Promise.all([
      api("/api/auth/config"),
      api("/api/system/status").catch(() => null),
    ]);
    if (state.tab !== "auth" || renderId !== authRenderId || (background && !canRefreshAuthView())) return;
    const local = info.current_platform;
    authPlatform ||= local;
    const platform = authPlatform;
    const isLocal = local === platform;
    competitorBuyerState.isLocal = isLocal;
    shopBrowserState.isLocal = isLocal;
    if (!isLocal) {
      stopCompetitorBuyerCftPolling();
      stopShopBrowserCftPolling();
    }
    if (isLocal) {
      const [buyerResult, browserStatus, shopBrowserStatus] = await Promise.all([
        api("/api/auth/competitor-buyer").catch((error) => ({ __error: error })),
        api("/api/browser/status", { role: "buyer" }).catch(() => null),
        api("/api/browser/status", { role: "shop" }).catch(() => null),
        fetchShopSources(),
      ]);
      if (state.tab !== "auth" || renderId !== authRenderId || (background && !canRefreshAuthView())) return;
      const embeddedBrowser = buyerResult && !buyerResult.__error && buyerResult.buyer_browser
        && typeof buyerResult.buyer_browser === "object" && Object.keys(buyerResult.buyer_browser).length
        ? buyerResult.buyer_browser : null;
      if (embeddedBrowser) {
        const mergedBrowser = browserStatus && typeof browserStatus === "object"
          && browserStatus.cft && !Object.hasOwn(embeddedBrowser, "cft")
          ? {
            ...embeddedBrowser,
            cft: browserStatus.cft,
            extension_auto_loaded: embeddedBrowser.extension_auto_loaded ?? browserStatus.extension_auto_loaded,
          }
          : embeddedBrowser;
        applyCompetitorBuyerBrowserData(mergedBrowser);
      } else if (browserStatus && typeof browserStatus === "object" && Object.keys(browserStatus).length) {
        applyCompetitorBuyerBrowserData(browserStatus);
      }
      if (shopBrowserStatus && typeof shopBrowserStatus === "object"
          && !Array.isArray(shopBrowserStatus) && Object.keys(shopBrowserStatus).length) {
        applyShopBrowserData(shopBrowserStatus);
      }
      syncCompetitorBuyerCftPolling();
      const cftNow = competitorBuyerCft(competitorBuyerState.buyerBrowser);
      if (cftNow?.installed === true && cftNow.installing !== true
          && competitorBuyerState.cftAutoLoginPending && !competitorBuyerState.browserBusy) {
        competitorBuyerState.cftAutoLoginPending = false;
        await runCompetitorBuyerBrowserAction("login", { forceLogin: true });
        if (state.tab !== "auth" || renderId !== authRenderId || (background && !canRefreshAuthView())) return;
      }
      if (buyerResult && !buyerResult.__error && competitorBuyerAuthoritative(buyerResult)) {
        const wasPendingRead = competitorBuyerState.pendingRead;
        applyCompetitorBuyerData(buyerResult, { syncDraft: !competitorBuyerState.loaded });
        if (wasPendingRead) {
          competitorBuyerState.feedback = "已读取买家账号状态";
          competitorBuyerState.feedbackTone = "success";
        }
      } else {
        competitorBuyerState.feedback = "";
        competitorBuyerState.error = competitorBuyerErrorText(buyerResult?.__error, "读取竞品买家账号配置失败");
      }
    }
    paintAuth(info, sys, platform, background);
  }

  function paintAuth(info, sys, platform, background) {
    const local = info.current_platform;
    const meta = info.platforms_meta;
    const isLocal = local === platform;
    const cfg = info.profiles[platform];
    const chromeOnly = cfg.mode === "cookies";
    const last = isLocal ? info.last_check : null;
    const connections = info.connections || {};
    const live = isLocal ? connections : {};
    const mb = isLocal && platform === "windows" ? info.managed_browser || {} : {};
    const mbCfg = mb.config || {};
    const extensionPath = info.extension_path;
    const binLabel = { edge: "Microsoft Edge", chrome: "Google Chrome", custom: "自定义浏览器" };
    const defaultNasUrl = resolveBuiltinBrowserUrl({ ...info.builtin_browser, enabled: true }, true);
    const nasUrl = authLink(cfg.browser_url || (local === "linux" ? info.builtin_browser.url : ""), defaultNasUrl);
    const links = platform === "linux" ? { alimama: nasUrl, sycm: nasUrl, qianniu: nasUrl, taobao: nasUrl }
      : { alimama: "https://one.alimama.com/", sycm: "https://sycm.taobao.com/",
          qianniu: "https://qn.taobao.com/", taobao: "https://www.taobao.com/" };
    const snapshot = isLocal ? last?.platform_checks : info.platform_history?.[platform];
    const checkShop = String((isLocal && (state.shop || state.meta?.active_shop)) || cfg.shop || snapshot?.shop || "").trim();
    const recovery = isLocal ? info.login_recovery : null;
    const canConfigureQianniu = isLocal && checkShop && !recovery?.enabled;
    const checkPlatforms = () => postJson("/api/auth/check", { shop: checkShop });
    const loginUrl = "https://login.taobao.com/";
    const disabled = isLocal ? "" : ' disabled title="仅在本机运行系统生效"';
    const modeNames = { auto: "自动", cookies: "直读 Chrome", extension: "浏览器取数桥" };

    const link = (url, label) => `<a class="btn" href="${esc(url)}" target="_blank" rel="noreferrer">${esc(label)} ↗</a>`;
    const button = (action, label, style = "", live = false) => `<button type="button"
      class="btn ${style}" data-auth-action="${action}"${live ? disabled : ""}>${label}</button>`;
    const settingsButton = (label, live = false) => button("settings", label, "", live);
    const options = (values, selected) => Object.entries(values).map(([key, label]) =>
      `<option value="${esc(key)}"${key === selected ? " selected" : ""}>${esc(label)}</option>`).join("");
    const savedAccounts = last?.saved_accounts || [];
    const currentUid = last?.current?.uid || last?.current_uid;
    const currentName = last?.current?.name || last?.current_account;
    const loggedOut = last?.current_logged_in === false || last?.current?.loggedIn === false;
    const active = loggedOut ? null : savedAccounts.find((row) =>
      currentUid && row.uid ? row.uid === currentUid : currentName && row.name === currentName)
      || savedAccounts.find((row) => row.active && (!currentUid || !row.uid));
    const rows = savedAccounts.map((row) => ({ ...row, active: row === active }))
      .filter((row) => !chromeOnly || (row.active && row.saved === false));
    if (last?.current_account && !rows.some((row) => row.active) && !loggedOut) {
      rows.unshift({ name: last.current_account, uid: currentUid, nick: last.current_nick, active: true, saved: false });
    }

    // Platform probes belong to the tested shop and account, never to every saved login.
    const shopMatches = !snapshot || !checkShop || snapshot.shop === checkShop;
    const owner = rows.find(account => account.active);
    const uid = owner?.uid || last?.current_uid;
    const accountMatches = !last?.tested_account?.uid || uid === last.tested_account.uid;
    const showChecks = snapshot && shopMatches && accountMatches && !loggedOut;
    if (owner && shopMatches && accountMatches) {
      for (const key of Object.keys(authLabels)) owner[key] = latestAuthEvidence(owner[key], live[key]);
    }
    const sharedHere = recovery?.enabled && (!recovery.shop || !checkShop || recovery.shop === checkShop);
    const sharedControl = sharedLoginControl(recovery);
    const openBefore = selector => $("viewRoot").querySelector(selector)?.open ? " open" : "";
    const activeSource = isLocal && findShopSource(checkShop);
    // 默认连接检测不一定来自当前店铺指定的浏览器，不能把结果套到另一个实例。
    const sourceMatches = !activeSource || (activeSource.enabled && owner && shopMatches && accountMatches
      && last?.browser_binding === activeSource.instance_id
      && String(uid || "") === (activeSource.operator_uid || activeSource.shop_uid)
      && (!owner.main_user_id || String(owner.main_user_id) === activeSource.shop_uid));
    const sourceOnly = activeSource && !sourceMatches;
    const ownerHealth = owner && (!accountMatches || !shopMatches ? { label: "当前店铺待检测" }
      : shopCardHealth(owner, showChecks ? snapshot : null, sharedHere || !recovery?.shop ? recovery : null));
    const defaultForOtherShop = !activeSource && recovery?.enabled && !sharedHere;
    const primaryHealth = defaultForOtherShop ? { label: "共享登录店铺不符", unhealthy: true }
      : sourceOnly ? (activeSource.enabled
      ? { label: "已授权 · 未检测" } : { label: "授权已停用", unhealthy: true })
      : loggedOut ? { label: "未检测到登录", unhealthy: true }
      : ownerHealth?.healthy && !shopSourcesState.loaded ? { label: "店铺授权待确认" }
      : ownerHealth || (isLocal ? { label: "待检测" } : null);
    const accountCards = rows.map((account, index) => {
      const autoTitle = account.shop_title && (!account.name || account.name === account.nick)
        ? account.shop_title
        : (account.name || account.shop_title || account.nick || "店铺账号");
      const title = (account.active && !sourceOnly && !defaultForOtherShop && shopMatches && accountMatches && (checkShop || cfg.shop)) || autoTitle;
      const nickname = account.nick && account.nick !== title ? account.nick : "";
      const statuses = Object.fromEntries(Object.keys(authLabels).map((key) => [key, account[key]]));
      const failed = Object.keys(authLabels).filter((key) => statuses[key]?.ok === false);
      const hasChecks = account.active && showChecks && sourceMatches && !defaultForOtherShop;
      const health = account === owner && !sourceOnly ? ownerHealth : shopCardHealth(account, null, null);
      const { unhealthy, label: status } = health;
      const cacheLabel = account.active && !chromeOnly && shopMatches && accountMatches && info.shop_cache_label;
      const cache = chromeOnly ? "Chrome 直读" : cacheLabel ? "已配置缓存 · " + cacheLabel
        : account.saved === false ? "未缓存" : "已缓存";
      const updated = (failed.length ? failed.map((key) => statuses[key].checked_at)
        : [account.checked_at, ...Object.values(statuses).map((entry) => entry?.checked_at)])
        .filter(Boolean).sort().at(-1);
      const time = authTime(updated || account.checked_at);
      const detail = !hasChecks && time && (unhealthy
        ? [time, failed.length === 1 ? authStatusText(failed[0], statuses[failed[0]]) : status].join(" ")
        : time + (health.healthy ? " 有效" : " 已检测"));
      const subtitle = [nickname, cache, detail].filter(Boolean).join(" · ");
      const badgeTone = unhealthy ? "red" : health.healthy ? "on" : "blue";
      const avatarUrl = account.avatar_url === "/api/auth/avatar?uid=" + account.avatar_uid ? account.avatar_url : "";
      const mainId = maskedAccountId(account.main_user_id);
      const loginId = maskedAccountId(account.uid);
      const ids = accountIdControl("主账号 ID", mainId, "main_user_id") +
        (mainId && account.main_user_id === account.uid ? "" : accountIdControl(mainId ? "操作员 ID" : "淘宝 ID", loginId, "uid"));
      return `
        <article class="notify-ch-card auth-account${account.active ? " is-current" : ""}${account.active && account.saved === false ? " is-live" : ""}${unhealthy ? " is-unhealthy" : ""}">
          <div class="notify-ch-top">
            ${accountAvatar(title, unhealthy ? "red" : account.active ? "amber" : "blue", avatarUrl)}
            <div class="notify-ch-meta">
              <div class="notify-ch-name" title="${esc(title)}">${esc(title)}</div>
              ${ids ? `<div class="account-ids" data-shop-row="${index}">${ids}</div>` : ""}
              ${subtitle ? `<div class="notify-ch-type" title="${esc(subtitle)}">${esc(subtitle)}</div>` : ""}
            </div>
          </div>
          ${hasChecks ? platformCheckPanel(snapshot, checkShop, links, statuses) : `<div class="auth-account-platforms">${Object.keys(authLabels).map((key) => {
            const connection = statuses[key];
            return `<span class="badge auth-status ${connection?.ok === true ? "green" : connection?.ok === false ? "red" : ""}"
              title="${esc(authEvidenceTitle(connection))}">${authStatusText(key, connection)}</span>`;
          }).join("")}</div>${failed.map(key => authIssueHint(key, statuses[key])).join("")}`}
          ${rows.length === 1 && account.active && !health.relogin && (cacheLabel || account.saved !== false || chromeOnly)
            ? "" : `<div class="notify-ch-foot" data-auth-index="${index}">
            <span class="notify-status-dot ${badgeTone}"><i></i>${account.active && rows.length === 1 ? "当前店铺" : status}</span>
            <div class="auth-account-controls">
              ${!account.active ? button("probe", "查活", "btn-ghost", true) : ""}
              ${health.relogin ? button("relogin", "重登 ›", "btn-ghost", true) : account.active
                ? (account.saved === false && !chromeOnly && !cacheLabel ? button("add", "缓存", "btn-ghost", true)
                  : rows.length > 1 ? '<span class="badge amber">当前</span>' : "")
                : recovery?.enabled ? "" : button("use", "切换 ›", "btn-ghost", true)}
            </div>
          </div>`}
        </article>`;
    });
    const cached = accountCards.filter((_, i) => !rows[i].active || sourceOnly || defaultForOtherShop);
    const sourceStatus = sourceOnly ? shopSourceAccountSummary(checkShop) : null;
    const currentCard = defaultForOtherShop
      ? `<div class="auth-issue">共享登录用于「${esc(recovery.shop)}」。请在「多店授权」中为「${esc(checkShop)}」单独指定账号。</div>`
      : sourceOnly ? `<div class="auth-bound-shop">
        ${accountAvatar(checkShop, "blue", resolveShopSourceAvatar(activeSource, rows))}
        <div><strong>${esc(checkShop)}</strong><div class="card-sub">${esc(sourceStatus.accountText)}</div>
        <div class="card-sub">${esc(sourceStatus.detailText)}</div></div>
      </div><div class="auth-issue">${activeSource.enabled
        ? "暂无该账号的平台检测结果。可在「多店授权」中核验店铺身份。"
        : "请在「多店授权」中重新启用这家店。"}</div>`
      : owner ? accountCards[rows.indexOf(owner)] : "";

    let connectionCard;
    if (platform === "macos") {
      const descriptions = { auto: "通常先读 Chrome，必要时尝试取数桥", cookies: "只读一个 Chrome 用户资料，不切换缓存账号",
        extension: "需启用取数桥，可切换已缓存的账号" };
      connectionCard = `
        <section class="card auth-section">
          <header class="card-header"><div><div class="card-title">店铺默认方式</div>
            <div class="card-sub">${recovery?.enabled ? "共享登录期间使用取数桥" : "点击即保存。单独授权的店铺始终使用指定取数桥。"}</div></div>
            ${settingsButton("⚙ 高级设置")}
          </header>
          <div class="auth-choice-grid">
            ${Object.entries(modeNames).map(([key, name]) => `
              <button class="notify-scene-card auth-mode${cfg.mode === key ? " is-selected" : ""}"
                type="button" data-auth-action="mode" data-mode="${key}"${recovery?.enabled ? " disabled" : ""} aria-pressed="${cfg.mode === key}">
                <span class="auth-mode-check" aria-hidden="true">${cfg.mode === key ? "✓" : ""}</span>
                <span class="notify-scene-info"><span class="notify-scene-title">${name}</span>
                  <span class="notify-scene-sub">${descriptions[key]}</span></span>
              </button>`).join("")}
          </div>
        </section>`;
    } else if (platform === "windows") {
      const installed = mb.extension_installed && mb.extension_enabled;
      const windowsBadge = mb.running ? "运行中" + (mb.memory_mb != null ? " · " + mb.memory_mb + " MB" : "")
        : mbCfg.enabled ? (mbCfg.idle_release ? "省内存待命" : "已启用 · 未启动") : isLocal ? "未启用" : "仅本机可检测状态";
      connectionCard = `
        <section class="card auth-section">
          <header class="card-header">
            <div class="auth-heading"><div class="card-title">后台专用浏览器</div>
              <span class="badge ${mb.running ? "green" : ""}">${esc(windowsBadge)}</span></div>
            <div class="toolbar">
              ${button("show", "打开登录窗口", "btn-primary", true)}
              ${mb.running ? button("hide", "隐藏后台", "", true) : ""}
              ${settingsButton("⚙ 设置", true)}
              ${isLocal ? "" : button("profile", "取数桥设置")}
            </div>
          </header>
          <div class="auth-preset-grid">
            <div class="auth-preset">
              <div class="auth-panel-title">接管采集与运行策略</div>
              <label class="auth-toggle"><input type="checkbox" data-auth-browser="enabled"
                ${mbCfg.enabled ? "checked" : ""}${disabled}>启用专用后台浏览器</label>
              <label class="auth-field">运行策略<select data-auth-browser="idle_release"${disabled}>
                ${options({ resident: "常驻后台（推荐）", idle: "省内存按需关闭" }, mbCfg.idle_release ? "idle" : "resident")}
              </select></label>
              <div class="card-sub">与日常浏览器使用独立资料目录，关闭日常浏览器后仍可采集。</div>
            </div>
            <div class="auth-preset">
              <div class="auth-panel-title">浏览器内核与取数桥</div>
              <div class="auth-heading">${esc(binLabel[mb.resolved_browser] || (isLocal ? "未检测到浏览器" : "Microsoft Edge / Google Chrome"))} · 独立目录</div>
              <div class="auth-heading"><span class="badge ${installed ? "green" : ""}">${installed ? "取数桥就绪" : isLocal ? "取数桥待配置" : "状态待检测"}</span></div>
              <div class="toolbar">
                ${button("wizard", "首次配置向导 ›", "", true)}
                ${mb.running ? button("stop", "优雅关闭", "", true) : installed ? button("start_hidden", "后台启动", "", true) : ""}
              </div>
            </div>
          </div>
        </section>`;
    } else {
      connectionCard = `
        <section class="card auth-section">
          <header class="card-header">
            <div class="auth-heading"><div class="card-title">Linux / NAS 浏览器</div>
              ${!isLocal || info.in_docker ? '<span class="badge">Docker 容器</span>' : ""}</div>
            <div class="toolbar">${link(nasUrl, "打开网页浏览器扫码")}${settingsButton("⚙ 设置")}</div>
          </header>
          <div class="auth-address"><span>${esc(nasUrl)}</span>${button("copy-nas", "复制")}</div>
          <ol class="auth-choice-grid auth-steps">
            <li>使用 NAS 时打开内置浏览器，确认已启用取数桥</li><li>扫码登录万相台与生意参谋</li><li>返回后点「一键检测」。本机 Chrome 可在设置中选择直读。</li>
          </ol>
        </section>`;
    }

    let keepAwakeCard = "";
    if (platform === "macos" || platform === "windows") {
      const ka = isLocal ? (sys?.keep_awake || {}) : {};
      const isWinPlat = platform === "windows";
      const fmtMin = (v) => (v === null || v === undefined ? "未知" : Number(v) === 0 ? "从不休眠" : `${v} 分钟`);
      if (isLocal && (ka.modes || []).length) {
        const activeMode = ka.mode || "off";
        const riskBadge = ka.risk_level === "safe"
          ? `<span class="badge green">已保活</span>`
          : ka.risk_level === "warning"
            ? `<span class="badge amber">存在休眠断采风险</span>`
            : `<span class="badge">状态未知</span>`;
        const modeCards = (ka.modes || []).map((m) => {
          const isActive = activeMode === m.id;
          const statusBadge = isActive
            ? `<span class="badge green">已启用</span>`
            : `<span class="badge blue">${esc(m.badge)}</span>`;
          const btnText = isActive ? "当前已启用" : (isWinPlat ? `一键启用方案 ${esc(m.code)}` : "一键开启保活");
          return `<div class="mode-card ${isActive ? "active" : ""}">
            <div class="mode-card-head">
              <div class="mode-card-title">${esc(m.name)}</div>
              ${statusBadge}
            </div>
            <div class="mode-card-desc">${esc(m.summary)}</div>
            <div class="mode-card-meta"><strong>特点：</strong>${esc(m.pros)}</div>
            <div class="mode-card-warn"><strong>提示：</strong>${esc(m.warning)}</div>
            <div class="mode-card-footer">
              <span class="card-sub">${isActive ? "当前正在生效" : "点击立即生效"}</span>
              <button type="button" class="btn ${isActive ? "" : "btn-primary"} keep-awake-mode-btn" data-mode="${esc(m.id)}" ${isActive ? "disabled" : ""}>
                ${btnText}
              </button>
            </div>
          </div>`;
        }).join("");
        keepAwakeCard = `
          <section class="card auth-section" id="authKeepAwakeCard">
            <header class="card-header">
              <div>
                <div class="auth-heading">
                  <div class="card-title">系统保活 · 防自动休眠</div>
                  ${riskBadge}
                </div>
                <div class="card-sub">防止电脑长时间无人操作后自动休眠导致定时采集与小时监控中断</div>
              </div>
              <div class="toolbar">
                <button type="button" class="btn" id="recheckSleepBtn">检测休眠状态</button>
                ${activeMode !== "off" ? `<button type="button" class="btn" id="disableKeepAwakeBtn">${isWinPlat ? "关闭保活并恢复原设置" : "关闭保活"}</button>` : ""}
              </div>
            </header>
            <div class="status-strip ${ka.risk_level === "safe" ? "safe" : (ka.risk_level === "warning" ? "warning" : "")}">
              <span>${esc(ka.summary || "")}</span>
            </div>
            <div class="settings-kv">
              ${isWinPlat
                ? `<span>插电自动睡眠：<strong>${esc(fmtMin(ka.standby_ac_minutes))}</strong></span>
                   <span>插电自动休眠：<strong>${esc(fmtMin(ka.hibernate_ac_minutes))}</strong></span>`
                : `${ka.display_sleep_minutes != null ? `<span>显示器熄屏：<strong>${ka.display_sleep_minutes === 0 ? "从不熄屏" : `${esc(ka.display_sleep_minutes)} 分钟`}</strong></span>` : ""}
                   <span>系统睡眠：<strong>${ka.standby_ac_minutes === 0 ? "从不休眠" : (ka.display_sleep_minutes > 0 && ka.standby_ac_minutes != null ? `熄屏后 ${esc(ka.standby_ac_minutes)} 分钟` : esc(fmtMin(ka.standby_ac_minutes)))}</strong></span>`}
              <span>进程级保活：<strong>${ka.process_active ? "运行中" : "未运行"}</strong></span>
              ${isWinPlat ? `<span>当前方案：<strong>${activeMode === "off" ? "未开启" : activeMode === "process" ? "方案 A（进程级）" : activeMode === "power_plan" ? "方案 B（系统电源）" : "方案 C（双保险）"}</strong></span>` : ""}
            </div>
            <div class="mode-grid">${modeCards}</div>
          </section>`;
      } else if (!isLocal) {
        const previewHint = isWinPlat
          ? "Windows 支持进程级、系统电源与双保险三种防休眠方案，请在 Windows 实机打开此页面开启。"
          : "macOS 支持进程级防休眠（caffeinate），主机不休眠且屏幕可正常熄屏省电，请在 macOS 实机打开此页面开启。";
        keepAwakeCard = `
          <section class="card auth-section" id="authKeepAwakeCard">
            <header class="card-header">
              <div class="auth-heading">
                <div class="card-title">系统保活 · 防自动休眠</div>
                <span class="badge">仅在 ${esc(meta[platform].name)} 本机生效</span>
              </div>
            </header>
            <div class="card-sub">${previewHint}</div>
          </section>`;
      }
    }

    const record = Object.fromEntries(Object.keys(authLabels).map((key) => {
      const current = latestAuthEvidence(last?.[key], live[key], last?.[key]?.checked_at || last?.checked_at);
      return [key, showChecks && isLocal ? platformEvidence(snapshot, key, current) : current];
    }));
    const checkTime = authTime([last?.checked_at, ...Object.values(record).map((entry) => entry?.checked_at)]
      .filter(Boolean).sort().at(-1));
    const recordFailed = Object.values(record).some((entry) => entry?.ok === false);
    const recordReady = !loggedOut && Object.values(record).every((entry) => entry?.ok === true);
    const recordTitle = defaultForOtherShop || sourceOnly || !shopMatches || !accountMatches ? "默认连接记录（不代表当前店铺）" : "万相台与生意参谋连接记录";
    const recordOpen = background && $("viewRoot").querySelector(".auth-record-summary")?.parentElement?.open;
    const editing = background && $("viewRoot").querySelector(".cb-settings")?.open;
    const buyerCard = `<section class="card auth-section cb-card" id="competitorBuyerCard" aria-labelledby="competitorBuyerTitle">
      ${buyerCardContent(isLocal, editing)}</section>`;
    const shopSourcesCard = `<section class="card auth-section ss-card" id="shopSourcesCard" aria-labelledby="shopSourcesTitle">
      ${shopSourcesCardContent(isLocal, meta[platform]?.name || platform, rows)}</section>`;
    const shopBrowserHtml = shopBrowserSectionHtml();
    const shopBrowserMount = shopBrowserHtml ? `<div id="shopBrowserMount">${shopBrowserHtml}</div>` : "";
    const capabilityTable = accountCapabilityTableHtml(isLocal);
    const sourceRows = isLocal ? shopSourcesState.shops : [];
    const enabledCount = sourceRows.filter(row => row.enabled).length;
    const sourcesLabel = !isLocal ? "仅本机管理" : !shopSourcesState.loaded ? "无法确认授权，请重试"
      : sourceRows.length ? `已启用 ${enabledCount} 家 · 停用 ${sourceRows.length - enabledCount} 家` : "为不同店铺指定账号";
    const mode = modeNames[cfg.mode] || "待配置";
    const route = !isLocal ? `预设 · ${mode}` : !shopSourcesState.loaded ? "店铺授权待确认"
      : activeSource ? activeSource.enabled ? `取数桥 · 指定实例 ${activeSource.instance_id}` : "店铺授权已停用"
      : sharedHere ? "取数桥 · 四平台共享登录"
      : recovery?.enabled ? "共享登录属于其他店铺"
      : mbCfg.enabled ? "取数桥 · Windows 专用浏览器" : mode;
    const methods = showChecks && sourceMatches && !defaultForOtherShop ? [...new Set(Object.keys(authLabels)
      .map(key => snapshot.platforms?.[key]?.method).filter(Boolean))] : [];
    const routeNote = [
      recovery?.enabled ? "共享登录已接管店铺连接，以下默认方式暂不生效"
        : activeSource ? "默认方式仅适用于没有单独授权的店铺"
        : platform === "windows" ? "通过浏览器扩展连接，可启用独立后台浏览器"
        : platform === "linux" && cfg.mode === "extension" ? "NAS 需在内置浏览器登录并启用取数桥"
        : chromeOnly ? `读取 Chrome 用户资料 ${cfg.chrome_profile || "Default"}`
        : cfg.mode === "auto" ? "通常先读 Chrome，必要时尝试取数桥" : "在店铺浏览器中启用取数桥",
      cfg.account && !chromeOnly && "已设置固定采集账号",
    ].filter(Boolean).join(" · ");
    $("viewRoot").innerHTML = `
      <section class="auth-section" id="authView">
        <header class="card-header">
          <div class="auth-heading"><div class="card-title">采集账号</div><span class="card-sub">${isLocal ? "以最近检测为准，缓存不代表在线" : "系统预览"}</span></div>
          <div class="auth-tabs" role="group" aria-label="查看系统配置">
            ${Object.entries(meta).map(([key, data]) => `<button type="button" aria-pressed="${key === platform}"
              data-auth-action="platform" data-platform="${key}">${esc(data.name)}${key === local ? '<small>本机</small>' : ""}</button>`).join("")}
          </div>
        </header>
        ${isLocal ? "" : `<div class="auth-note">预览「${esc(meta[platform].name)}」配置。这里仅显示本数据库保存的检测记录，请在目标系统登录或重新检测。</div>`}
        <div class="auth-roles">
        <section class="card auth-section auth-shop" aria-label="店铺账号">
          <header class="card-header">
            <div class="auth-heading"><div class="card-title">店铺账号</div>
              ${primaryHealth ? `<span data-shop-status class="badge ${primaryHealth.unhealthy ? "red" : primaryHealth.healthy ? "green" : "amber"}">${primaryHealth.label}</span>`
                : ""}</div>
            <span class="card-sub">店铺经营与评价</span>
          </header>
        ${shopBrowserMount}
        ${currentCard || showChecks ? `<div class="auth-account-grid">${currentCard || `<article class="notify-ch-card auth-account">
            <div class="notify-ch-top"><strong>${esc(snapshot.shop || "当前店铺")}</strong></div>
            ${platformCheckPanel(snapshot, checkShop, isLocal ? links : null)}
          </article>`}</div>`
          : `<div class="auth-empty"><strong>${isLocal ? "还没有检测到店铺账号" : "账号状态在目标系统上检测"}</strong>
             ${isLocal ? "<span>请先登录店铺后台，再点「一键检测」。</span>" : ""}
             ${isLocal && shopMatches && accountMatches ? Object.keys(authLabels).map(key => authIssueHint(key, record[key])).join("") : ""}
             ${button("guide", "查看首次使用指南", "btn-ghost")}</div>`}
        ${isLocal && !shopSourcesState.loaded ? '<div class="auth-issue">多店授权读取失败，无法确认当前店铺的采集账号。请展开「多店授权」重试。</div>' : ""}
        ${recovery?.paused ? `<div class="auth-issue" role="alert">${esc(recovery.shop || "店铺")} · ${esc(recovery.platform || "共享登录")} · ${esc(recovery.message || "采集已暂停")}。处理后点「一键检测」。</div>` : ""}
        <div class="toolbar auth-card-actions">
          <div class="toolbar">${sourceOnly || defaultForOtherShop
            ? '<button class="btn btn-primary" type="button" data-current-source>管理当前店铺授权</button>'
            : button("check", "一键检测", "btn-primary", true)}
            <button data-auth-action="add" class="btn" type="button" aria-label="添加店铺账号"${disabled}>+ 添加账号</button>
            ${canConfigureQianniu ? '<button class="btn" type="button" id="authQianniuBtn" aria-haspopup="dialog" aria-controls="reviewBindDialog">配置千牛</button>' : ""}
            ${!chromeOnly && rows.filter(row => row.saved !== false).length > 1 ? button("probe", "批量查活", "", true) : ""}</div>
          ${isLocal ? "" : `<div class="toolbar">${link(links.alimama, "万相台")}${link(links.sycm, "生意参谋")}</div>`}
        </div>
        <div class="auth-feedback" id="authFeedback" role="status"></div>
        ${cached.length ? `<details class="auth-cached"${openBefore(".auth-cached")}>
          <summary>${sourceOnly || defaultForOtherShop ? "默认连接与缓存账号" : "其他缓存账号"} · ${cached.length}</summary>
          <div class="auth-account-grid">${cached.join("")}</div>
          ${sourceOnly ? button("check", "检测默认连接", "", true) : ""}
        </details>` : ""}
        ${canConfigureQianniu ? `
      <dialog class="review-confirm-dialog review-bind-dialog" id="reviewBindDialog" aria-labelledby="reviewBindDialogTitle">
        <div class="review-confirm-dialog-head">
          <div class="review-confirm-dialog-title" id="reviewBindDialogTitle">连接并绑定当前千牛店铺</div>
          <button type="button" class="btn btn-ghost" id="reviewBindCancelTop" aria-label="关闭">关闭</button>
        </div>
        <div class="review-confirm-dialog-body" id="reviewBindDialogBody">
          <div class="review-bind-status-box is-loading">准备检测当前 Chrome 千牛取数桥状态...</div>
        </div>
        <div class="review-confirm-dialog-foot">
          <button type="button" class="btn btn-ghost" id="reviewBindCancelBtn">取消</button>
          <button type="button" class="btn" id="reviewBindReprobeBtn">重新检测</button>
          <button type="button" class="btn btn-primary" id="reviewBindConfirmBtn" disabled>确认绑定</button>
        </div>
      </dialog>` : ""}
        </section>
        ${buyerCard}
        </div>
      </section>
      <section class="card auth-section auth-routing">
        <header class="card-header"><div class="card-title">连接方式</div>
          <span class="card-sub">${esc(meta[platform].name)} · ${isLocal ? "本机" : "预览"}</span>
        </header>
        <div class="auth-route-list">
          <div><span>店铺经营</span><strong data-shop-route>${esc(route)}</strong>
            <span>${methods.length && !activeSource && !sharedHere && cfg.mode === "auto"
              ? "最近检测 · " + esc(methods.join(" / ")) : "万相台、生意参谋"}</span></div>
          <div><span>店铺评价</span><strong>${sharedHere ? "取数桥 · 共享店铺登录" : "取数桥 · 千牛店铺绑定"}</strong>
            <span>${sharedHere ? "千牛、淘宝官网共用店铺登录" : "千牛需单独绑定，官网需验证登录"}</span></div>
          <div><span>个人账号</span><strong>取数桥 · 独立浏览器实例</strong>
            <span>与店铺账号分开登录</span></div>
        </div>
        <details class="auth-config"${openBefore(".auth-config")}>
          <summary>连接设置<span>默认 · ${esc(mode)}${recovery?.enabled ? "（共享登录期间不生效）" : ""}</span></summary>
          <p class="card-sub">${esc(routeNote)}。缓存可供取数桥按需调用，失效后需重新登录。</p>
          ${sharedControl}
          ${recovery?.enabled ? '<div class="auth-note">如需更换默认方式、扩展或固定账号，请先关闭共享登录。</div>' : ""}
          ${connectionCard}
          ${keepAwakeCard}
        </details>
        <details class="auth-sources"${openShopSourcesOnEntry ? " open" : openBefore(".auth-sources")}>
          <summary>多店授权<span${isLocal && !shopSourcesState.loaded ? ' class="auth-route-error"' : ""}>${esc(sourcesLabel)}</span></summary>
          ${shopSourcesCard}
        </details>
        <div class="auth-check-record">
        <details${recordOpen ? " open" : ""}><summary class="ai-details-summary auth-record-summary">
          <strong>${recordTitle}</strong>
          ${checkTime ? `<span class="card-sub">${esc(checkTime)}</span>` : ""}
          <span class="badge ${recordFailed ? "red" : recordReady ? "green" : ""}">
            ${recordFailed ? "部分异常" : recordReady ? "已连通" : "待检测"}</span>
        </summary>
        <div class="auth-preset-grid">
          ${Object.entries(authLabels).map(([key, label]) => `<div class="auth-preset">
            <strong>${label}</strong><div class="card-sub">${esc(record[key]?.summary || "尚未检测")}</div>
            ${record[key]?.detail ? `<pre>${esc(record[key].detail)}</pre>` : ""}</div>`).join("")}
        </div></details>
        </div>
      </section>
      ${capabilityTable}`;
    openShopSourcesOnEntry = false;
    renderedAuthConnections = JSON.stringify(connections);
    renderedRecovery = JSON.stringify(info.login_recovery);
    updateAuthConnections(connections, competitorBuyerState.binding, info.login_recovery);

    const view = $("viewRoot");
    bindCompetitorBuyerCard(view.querySelector("#competitorBuyerCard"));
    bindShopBrowserSection(view);
    if (canConfigureQianniu) wireQianniuBinding(checkShop);

    const knownShopNames = [...new Set([
      checkShop,
      cfg.shop,
      state.shop,
      state.meta?.active_shop,
      ...(Array.isArray(state.meta?.shops) ? state.meta.shops : []),
      ...shopSourcesState.shops.map((row) => row.shop),
    ].map((name) => String(name || "").trim()).filter(Boolean))];

    const buyerInstanceId = String(competitorBuyerState.binding?.instance_id || "").trim();
    const knownSellerInstances = [...new Set([
      mb.effective_binding,
      ...shopSourcesState.shops.map((row) => row.instance_id),
    ].map((id) => String(id || "").trim()).filter((id) => id && id !== buyerInstanceId))];

    function paintShopSourcesCard() {
      // 授权更改同时影响当前账号、连接方式和授权列表。
      if (state.tab === "auth" && platform === authPlatform) paintAuth(info, sys, platform, true);
    }

    function openShopSourceModal(existing = null) {
      if (!isLocal) return;
      const isEdit = Boolean(existing);
      const expectedVersion = isEdit ? Number(existing.version || 0) : 0;
      const boundNames = new Set(shopSourcesState.shops.map((row) => row.shop));
      const canPrefillShop = !isEdit && Boolean(checkShop) && !boundNames.has(checkShop);
      const prefillShop = isEdit ? String(existing.shop || "") : (canPrefillShop ? checkShop : "");
      const ownerMainUid = canPrefillShop && owner && shopMatches && accountMatches && !loggedOut
        ? String(owner.main_user_id || "").trim()
        : "";
      const prefillUid = isEdit
        ? String(existing.shop_uid || "")
        : (/^\d{1,32}$/.test(ownerMainUid) ? ownerMainUid : "");
      const { content, close } = openAuthModal(
        isEdit
          ? (existing.enabled ? `重新核验 · ${existing.shop}` : `重新启用 · ${existing.shop}`)
          : "添加店铺授权"
      );
      const datalistId = "ssShopDatalist";
      const unboundChoices = knownShopNames.filter((name) => !boundNames.has(name));
      const shopOptionsHtml = !isEdit && unboundChoices.length
        ? `<datalist id="${datalistId}">${unboundChoices.map((s) => `<option value="${esc(s)}"></option>`).join("")}</datalist>`
        : "";
      const instanceQuickHtml = knownSellerInstances.length
        ? `<div class="ss-instance-picks">
            <span class="cb-hint">点选已有店铺实例（非实时在线状态）：</span>
            <div class="ss-pick-chips">${knownSellerInstances.map((id) =>
              `<button type="button" class="btn btn-ghost ss-pick-chip" data-ss-pick-instance="${esc(id)}">${esc(id)}</button>`
            ).join("")}</div>
          </div>`
        : "";

      content.innerHTML = `
        <div class="auth-note">保存时会实时连接指定浏览器核对账号与店铺，不会切换全局当前账号。</div>
        <form class="auth-form" id="shopSourceBindForm">
          <label class="auth-field" for="ssFormShop">店铺全名
            <input id="ssFormShop" name="shop" type="text" maxlength="128" autocomplete="off"
              ${isEdit ? "readonly" : `list="${datalistId}"`}
              placeholder="${isEdit ? "店铺全名" : "填写后台真实店铺全名，勿填昵称"}" value="${esc(prefillShop)}" required />
            ${isEdit ? "" : `<span class="cb-hint">请填写与后台一致的真实店铺全名，不要填操作员或备注昵称。</span>`}
            ${shopOptionsHtml}
          </label>
          <label class="auth-field" for="ssFormShopUid">主账号 UID
            <input id="ssFormShopUid" name="shop_uid" type="text" inputmode="numeric" maxlength="32" autocomplete="off"
              placeholder="生意参谋主账号数字 ID" value="${esc(prefillUid)}" required />
            <span class="cb-hint">${!isEdit && prefillUid ? "已从当前检测记录预填，请核对是否为真实主账号。" : "填写经营主体主账号，不要填子账号。"}</span>
          </label>
          <label class="auth-field" for="ssFormInstance">取数桥实例 ID
            <input id="ssFormInstance" name="instance_id" type="text" maxlength="128" autocomplete="off"
              placeholder="例如 1 或 bridge.instance" value="${esc(isEdit ? (existing.instance_id || "") : "")}" required />
            <span class="cb-hint">支持字母、数字、点号、连字符与下划线，不含空格；勿填买家号实例。</span>
            ${instanceQuickHtml}
          </label>
          <div class="auth-feedback" data-auth-feedback role="alert"></div>
          <div class="auth-dialog-actions">
            <button type="button" class="btn btn-ghost" data-ss-modal-cancel>取消</button>
            <button type="submit" class="btn btn-primary" data-ss-modal-submit>${isEdit ? "核验并保存" : "核验并绑定"}</button>
          </div>
        </form>`;

      const form = content.querySelector("#shopSourceBindForm");
      const getField = (name) => form?.elements?.[name] || form?.querySelector?.(`[name="${name}"]`);
      const feedback = content.querySelector("[data-auth-feedback]");
      const cancelBtn = content.querySelector("[data-ss-modal-cancel]");
      const submitBtn = content.querySelector("[data-ss-modal-submit]");
      if (cancelBtn) cancelBtn.onclick = close;
      content.querySelectorAll("[data-ss-pick-instance]").forEach((chip) => {
        chip.onclick = () => {
          const input = getField("instance_id");
          if (input) {
            input.value = chip.dataset.ssPickInstance;
            input.focus?.();
          }
        };
      });
      form.onsubmit = async (event) => {
        event.preventDefault();
        if (shopSourcesState.saving) return;
        const shopVal = String(getField("shop")?.value || "").trim();
        const shopUidVal = String(getField("shop_uid")?.value || "").trim();
        const instanceVal = String(getField("instance_id")?.value || "").trim();
        if (!shopVal) {
          if (feedback) feedback.textContent = "请填写店铺名称";
          return;
        }
        if (!/^\d{1,32}$/.test(shopUidVal)) {
          if (feedback) feedback.textContent = "主账号 UID 必须是 1 至 32 位纯数字";
          return;
        }
        if (!instanceVal || /\s/.test(instanceVal) || instanceVal.length > 128) {
          if (feedback) feedback.textContent = "请明确填写有效的取数桥实例 ID（不含空格，最长 128 个字符）";
          return;
        }
        shopSourcesState.saving = true;
        if (submitBtn) { submitBtn.disabled = true; submitBtn.textContent = "正在实时核验…"; }
        if (cancelBtn) cancelBtn.disabled = true;
        if (feedback) feedback.textContent = "正在连接指定取数桥实例核对身份…";
        try {
          const res = await postJson("/api/auth/sources", {
            action: "bind",
            shop: shopVal,
            shop_uid: shopUidVal,
            instance_id: instanceVal,
            expected_version: expectedVersion,
          });
          if (!applyShopSourcesData(res)) {
            await fetchShopSources();
          }
          shopSourcesState.feedback = isEdit ? `已重新核验并更新「${shopVal}」授权` : `已完成「${shopVal}」授权绑定`;
          shopSourcesState.feedbackTone = "success";
          showToast(shopSourcesState.feedback, "success");
          close();
          shopSourcesState.saving = false;
          paintShopSourcesCard();
        } catch (err) {
          const msg = formatShopSourceError(err, "核验并绑定失败，请检查指定实例与账号归属后重试");
          if (feedback) feedback.textContent = msg;
          if (isCollectionBusyError(err)) showToast(msg, "error");
        } finally {
          shopSourcesState.saving = false;
          if (submitBtn) { submitBtn.disabled = false; submitBtn.textContent = isEdit ? "核验并保存" : "核验并绑定"; }
          if (cancelBtn) cancelBtn.disabled = false;
        }
      };
      (isEdit ? getField("instance_id") : getField("shop"))?.focus?.();
    }

    async function disableShopSource(row) {
      if (!isLocal || !row || shopSourcesState.saving || shopSourcesState.disablingShop) return;
      if (typeof confirm === "function"
        && !confirm(`确定停用「${row.shop}」？停用后不会自动改用其他账号，重新启用需再次核验。`)) {
        return;
      }
      shopSourcesState.disablingShop = row.shop;
      shopSourcesState.feedback = "";
      shopSourcesState.feedbackTone = "";
      paintShopSourcesCard();
      try {
        const res = await postJson("/api/auth/sources", {
          action: "disable",
          shop: row.shop,
          expected_version: Number(row.version || 0),
        });
        if (!applyShopSourcesData(res)) {
          await fetchShopSources();
        }
        shopSourcesState.feedback = `已停用「${row.shop}」的授权绑定`;
        shopSourcesState.feedbackTone = "success";
        showToast(shopSourcesState.feedback, "info");
      } catch (err) {
        const msg = formatShopSourceError(err, "停用授权失败，请稍后重试");
        shopSourcesState.feedback = msg;
        shopSourcesState.feedbackTone = "error";
        showToast(msg, "error");
      } finally {
        shopSourcesState.disablingShop = "";
        paintShopSourcesCard();
      }
    }

    function bindShopSourcesCard(card) {
      if (!card) return;
      bindAvatarFallbacks(card);
      const retryBtn = card.querySelector("[data-ss-retry]");
      if (retryBtn) {
        retryBtn.onclick = async () => {
          retryBtn.disabled = true;
          await fetchShopSources();
          paintShopSourcesCard();
        };
      }
      if (!isLocal) return;
      const addBtn = card.querySelector("[data-ss-add]");
      if (addBtn) addBtn.onclick = () => openShopSourceModal(null);
      card.querySelectorAll("[data-ss-reverify]").forEach((btn) => {
        btn.onclick = () => {
          const row = shopSourcesState.shops[Number(btn.dataset.ssReverify)];
          if (row) openShopSourceModal(row);
        };
      });
      card.querySelectorAll("[data-ss-disable]").forEach((btn) => {
        btn.onclick = () => {
          const row = shopSourcesState.shops[Number(btn.dataset.ssDisable)];
          if (row) return disableShopSource(row);
        };
      });
      card.querySelectorAll("[data-ss-uid-toggle]").forEach((btn) => {
        bindAccountId(btn, () => {
          const row = shopSourcesState.shops[Number(btn.dataset.ssRow)];
          return row ? row[btn.dataset.ssUidToggle] : "";
        });
      });
    }

    bindShopSourcesCard(view.querySelector("#shopSourcesCard"));
    const sourceButton = view.querySelector("[data-current-source]");
    if (sourceButton) sourceButton.onclick = () => {
      const group = view.querySelector(".auth-sources");
      group.open = true;
      const selector = activeSource ? `[data-ss-reverify="${sourceRows.indexOf(activeSource)}"]`
        : shopSourcesState.loaded ? "[data-ss-add]" : "[data-ss-retry]";
      group.querySelector(selector)?.focus();
    };
    const shopCard = view.querySelector(".auth-shop");
    if (shopCard) {
      bindAvatarFallbacks(shopCard);
      shopCard.querySelectorAll("[data-account-id]").forEach(button => {
        bindAccountId(button, () => rows[button.closest("[data-shop-row]").dataset.shopRow][button.dataset.accountId]);
      });
    }
    const renderFeedback = async (message) => {
      await renderAuth();
      if ($("authFeedback")) $("authFeedback").textContent = message || "";
    };
    const accountOp = async (action, name = "") => {
      const result = await postJson("/api/auth/account", { action, name });
      if (!result.ok) throw new Error(result.output || "账号操作失败，请重试。");
      return result;
    };
    const saveConfig = (values) => postJson("/api/auth/config", { platform, ...values });
    const browserAction = (action) => postJson("/api/browser/action", { action });
    const modalFeedback = '<div class="auth-feedback" data-auth-feedback role="status"></div>';
    const copyPlugin = '<button class="btn" type="button" data-copy-plugin>复制插件目录</button>';
    const bindCopyPlugin = (content) => {
      const copy = content.querySelector("[data-copy-plugin]");
      if (copy) copy.onclick = () => authCopy(extensionPath, copy);
    };
    const field = (label, name, value, placeholder = "", type = "text") => `<label class="auth-field">${label}
      <input name="${name}" type="${type}" value="${esc(value)}" placeholder="${esc(placeholder)}"></label>`;

    function showSettings(profileOnly = false) {
      const managed = platform === "windows" && isLocal && !profileOnly;
      const { content, close } = openAuthModal(platform === "macos" ? "高级设置" : meta[platform].name + " 设置");
      content.innerHTML = `
        <form class="auth-form">
          ${platform === "macos" ? field("Chrome 资料目录", "chrome_profile", cfg.chrome_profile, "留空读取 Default") : ""}
          ${platform === "linux" ? `
            ${field("自定义内置浏览器地址", "browser_url", cfg.browser_url, defaultNasUrl, "url")}
            <label class="auth-field">取数方式<select name="mode">${options(modeNames, cfg.mode)}</select></label>` : ""}
          ${managed ? `
            <label class="auth-field">浏览器选择<select name="browser">${options({ auto: "自动", ...binLabel }, mbCfg.browser)}</select></label>
            <div data-custom-path${mbCfg.browser !== "custom" ? " hidden" : ""}>${field("浏览器路径", "binary_path", mbCfg.binary_path)}</div>
            <label class="auth-toggle"><input name="auto_start" type="checkbox"${mbCfg.auto_start ? " checked" : ""}>随软件自启</label>
            ${field("闲置释放分钟", "idle_minutes", mbCfg.idle_minutes || 10, "", "number")}
            <div class="auth-setting-row">${field("专属实例绑定", "bind_instance", mb.effective_binding, "自动识别")}
              <button class="btn" type="button" data-auth-rebind>重新识别绑定</button></div>` : ""}
          ${field("取数桥扩展 ID", "extension_id", cfg.extension_id)}
          <div class="card-sub">用于筛选浏览器扩展。通常保留默认值，这里不要填账号或浏览器实例 ID。</div>
          ${field("固定采集账号", "account", cfg.account, "留空跟随当前")}
          <div class="card-sub">使用取数桥时填写已缓存的店铺账号名称。留空跟随当前登录。个人账号在上方单独绑定。</div>
          ${modalFeedback}
          <div class="auth-dialog-actions">${copyPlugin}<button type="submit" class="btn btn-primary">保存设置</button></div>
        </form>`;
      bindCopyPlugin(content);
      const form = content.querySelector("form");
      if (recovery?.enabled) {
        form.querySelectorAll('[name="mode"], [name="chrome_profile"], [name="browser_url"], [name="extension_id"], [name="account"]')
          .forEach(input => { input.disabled = true; });
        content.querySelector("[data-auth-feedback]").textContent = "共享登录已开启。请先关闭共享登录，再更换默认连接设置。";
        if (!managed) form.querySelector('[type="submit"]').disabled = true;
      }
      if (managed) {
        form.elements.browser.onchange = () => {
          content.querySelector("[data-custom-path]").hidden = form.elements.browser.value !== "custom";
        };
        content.querySelector("[data-auth-rebind]").onclick = () => authModalTask(content, async () => {
          const res = await browserAction("refresh_binding");
          if (res.instance_id) form.elements.bind_instance.value = res.instance_id;
          content.querySelector("[data-auth-feedback]").textContent = res.message || "已刷新绑定";
        });
      }
      form.onsubmit = (event) => {
        event.preventDefault();
        const values = Object.fromEntries(new FormData(form));
        authModalTask(content, async () => {
          if (managed) {
            const { browser, binary_path, idle_minutes, bind_instance } = values;
            await postJson("/api/browser/config", { browser, binary_path: browser === "custom" ? binary_path : "",
              idle_minutes: Number(idle_minutes), bind_instance, auto_start: form.elements.auto_start.checked });
          }
          await saveConfig(values);
          close();
          await renderFeedback("配置已保存");
        });
      };
      form.querySelector("input, select")?.focus();
    }

    function showWizard() {
      const { content } = openAuthModal("首次配置向导");
      content.innerHTML = `<p class="auth-note">后台专用浏览器使用独立的浏览器资料目录，取数桥借它的登录态只读采集，关闭日常浏览器也能继续取数。</p>
        <ol class="auth-wizard">
        <li>打开专用浏览器的配置窗口。</li>
        <li>在扩展管理页开启「开发人员模式」，选择「加载解压缩的扩展」，粘贴取数桥目录。</li>
        <li>扫码登录后返回喵助理，点击「隐藏后台」并执行一键检测。</li>
        </ol><p class="auth-note">配置完成后请点喵助理的「隐藏后台」，避免点击浏览器右上角 × 关闭进程。以后登录过期时，点「打开登录窗口」补扫即可。</p>
        ${modalFeedback}<div class="auth-dialog-actions">${copyPlugin}
        <button type="button" class="btn btn-primary" data-open-setup>打开配置窗口</button></div>`;
      bindCopyPlugin(content);
      content.querySelector("[data-open-setup]").onclick = () => authModalTask(content, async () => {
        const res = await browserAction("setup");
        content.querySelector("[data-auth-feedback]").textContent = res.message || "配置窗口已打开";
      });
    }

    function showAdd(relogin = null) {
      const { dialog, content, close } = openAuthModal(relogin ? "扫码重登店铺账号" : "添加店铺账号");
      let saved = false;
      if (chromeOnly) {
        content.innerHTML = `<div class="auth-note">仅读 Chrome 模式直接读取 Chrome 当前单个登录态，不支持多账号缓存切换。如需管理多个店铺账号，请先切到「自动（推荐）」或「浏览器插件」模式。</div>
          ${modalFeedback}<div class="auth-dialog-actions">
          <button type="button" class="btn btn-primary" data-auto>切换到自动模式</button></div>`;
        content.querySelector("[data-auto]").onclick = () => authModalTask(content, async () => {
          await saveConfig({ mode: "auto" });
          close();
          await renderFeedback("已切换到自动模式");
        });
        return;
      }

      const useManagedLogin = platform === "windows" && mbCfg.enabled;
      const managedLogin = useManagedLogin ? '<button type="button" class="btn" data-managed-login>打开专用浏览器登录窗口</button>' : "";
      const alias = field("给这个账号起个名字（选填）", "name", relogin?.name || "", "留空自动使用淘宝昵称");
      const busy = (message) => { content.innerHTML = `<div class="auth-note" role="status">${message}</div>`; };
      const error = (reason, retry) => {
        const msg = formatApiError(reason);
        if (isCollectionBusyError(reason)) showToast(msg, "error");
        if (!dialog.open) return;
        content.innerHTML = `<div class="auth-note is-error">${esc(msg)}</div>
          <p class="card-sub">请在取数用的浏览器开启取数桥。首次配置时，在扩展管理页开启开发人员模式并加载插件目录。</p>
          <div class="auth-dialog-actions">${copyPlugin}<button type="button" data-retry class="btn btn-primary">重试</button></div>`;
        bindCopyPlugin(content);
        content.querySelector("[data-retry]").onclick = retry;
      };
      const form = (message, scanning = false, url = loginUrl) => {
        const scanLink = platform === "linux" ? nasUrl : authLink(url, loginUrl);
        content.innerHTML = `<div class="auth-note ${scanning && !message.startsWith("已自动") ? "" : "is-success"}">${esc(message)}</div>
          ${scanning ? `<div class="toolbar">${link(scanLink, "打开淘宝扫码登录页")}${managedLogin}</div>` : ""}
          <form class="auth-form">${alias}${modalFeedback}<div class="auth-dialog-actions">
            <button class="btn btn-primary" type="submit">${scanning ? "已完成登录，保存账号" : "直接读取并保存为账号"}</button>
          </div></form>`
          + (scanning ? "" : '<button class="btn btn-ghost auth-other-account" type="button" data-fresh>不是这个号？收起当前号并扫码登录新账号 ›</button>');
        const save = content.querySelector("form");
        save.onsubmit = (event) => {
          event.preventDefault();
          authModalTask(content, async () => {
            const result = await accountOp("save", save.elements.name.value.trim());
            saved = true;
            close();
            await renderFeedback(scanning ? "账号已保存，正在检测…" : result.output);
            if (scanning) {
              try {
                await checkPlatforms();
                await renderFeedback("账号已保存，检测已完成");
              } catch {
                await renderFeedback("账号已保存，当前无法完成检测，请重试一键检测。");
              }
            }
          });
        };
        save.elements.name.focus();
        return content;
      };

      const prepare = async (current) => {
        busy("正在准备扫码环境…");
        try {
          const result = await accountOp("fresh");
          if (!dialog.open) {
            await renderFeedback(result.output);
            return;
          }
          dialog.addEventListener("close", () => {
            if (!saved && state.tab === "auth" && authPlatform === platform) {
              renderFeedback(result.output).catch(() => {});
            }
          }, { once: true });
          const name = current?.nick || current?.name || current?.uid || "";
          form(current?.loggedIn ? `已自动保留当前账号「${name}」，扫码新号不会顶掉原号`
            : "请直接扫码登录店铺账号", true, result.login_url);
          const login = content.querySelector("[data-managed-login]");
          if (login) login.onclick = () => authModalTask(content, async () => {
            await browserAction("show");
            content.querySelector("[data-auth-feedback]").textContent = "专用浏览器登录窗口已打开";
          });
        } catch (reason) {
          error(reason, () => prepare(current));
        }
      };
      const detect = async () => {
        busy("正在检测浏览器当前登录态…");
        try {
          const result = await accountOp("list");
          if (!dialog.open) return;
          const current = result.current;
          if (!relogin && current?.loggedIn && !result.current_is_saved) {
            form(`已检测到浏览器当前登录：${current.nick || current.uid}`);
            content.querySelector("[data-fresh]").onclick = () => prepare(current);
          } else {
            await prepare(current);
          }
        } catch (reason) {
          error(reason, detect);
        }
      };
      detect();
    }

    function showRelogin(account) {
      const { content, close } = openAuthModal("重新登录店铺账号");
      const knownFailed = Object.keys(authLabels).filter((key) => account[key]?.ok === false);
      content.innerHTML = `
        <div class="auth-note">${esc(account.name)} · ${account.active ? "请在取数用的浏览器打开相应平台并完成登录。" : "请先切换到这个账号，再在取数用的浏览器扫码重登。"}</div>
        <div class="toolbar">${(knownFailed.length ? knownFailed : Object.keys(authLabels)).map((key) => link(links[key], authLabels[key])).join("")}
        ${platform === "windows" && mbCfg.enabled ? '<button class="btn" type="button" data-relogin-window>打开专用浏览器</button>' : ""}</div>
        ${modalFeedback}<div class="auth-dialog-actions">
        ${account.active ? "" : '<button class="btn" type="button" data-relogin-scan>扫码重登</button>'}
        <button class="btn btn-primary" type="button" data-relogin-next>
        ${account.active ? "已完成登录，重新检测" : "先切换到此账号"}</button></div>`;
      const scan = content.querySelector("[data-relogin-scan]");
      if (scan) scan.onclick = () => { close(); showAdd(account); };
      const open = content.querySelector("[data-relogin-window]");
      if (open) open.onclick = () => authModalTask(content, async () => {
        await browserAction("show");
        content.querySelector("[data-auth-feedback]").textContent = "专用浏览器已打开";
      });
      content.querySelector("[data-relogin-next]").onclick = () => authModalTask(content, async () => {
        if (!account.active) {
          await accountOp("use", account.name);
          close();
          showRelogin({ ...account, active: true });
          return;
        }
        await checkPlatforms();
        close();
        await renderFeedback("检测已完成");
      });
    }

    const handlers = {
      platform: (btn) => { authPlatform = btn.dataset.platform; return renderAuth(); },
      mode: async (btn) => { await saveConfig({ mode: btn.dataset.mode }); await renderFeedback("取数方式已保存"); },
      settings: () => showSettings(),
      profile: () => showSettings(true),
      wizard: showWizard,
      guide: () => openGuideModal(0),
      "copy-nas": (btn) => authCopy(nasUrl, btn),
      shared: async () => {
        await postJson("/api/auth/shared-login", {shop: checkShop, enabled: !recovery.enabled});
        await renderFeedback(recovery.enabled ? "已关闭共享登录" : "已启用共享登录，可点击一键检测核对四个平台");
      },
      check: async () => {
        try {
          const result = await checkPlatforms();
          const ready = result.platform_checks?.ready ?? result.ready;
          await renderFeedback(ready ? "店铺平台检测通过" : "部分平台未通过，请查看店铺账号的检测结果");
        } catch (error) {
          await renderFeedback("店铺检测未完成，仍显示上次结果。" + formatApiError(error));
          const badge = $("viewRoot").querySelector("[data-shop-status]");
          if (badge && !isCollectionBusyError(error)) {
            badge.textContent = "检测未完成";
            badge.className = "badge amber";
          }
        }
      },
      add: () => showAdd(),
      probe: async (_, account) => { const res = await accountOp("check", account?.name); await renderFeedback(res.output); },
      use: async (_, account) => { const res = await accountOp("use", account.name); await renderFeedback(res.output); },
      relogin: (_, account) => showRelogin(account),
    };
    for (const action of ["show", "hide", "start_hidden", "stop"]) {
      handlers[action] = async () => {
        const res = await browserAction(action);
        await renderFeedback(res.message);
      };
    }
    view.querySelectorAll("[data-auth-action]").forEach((btn) => {
      btn.onclick = async () => {
        const index = btn.closest("[data-auth-index]")?.dataset.authIndex;
        const feedback = $("authFeedback");
        const action = btn.dataset.authAction;
        const pending = ["mode", "check", "shared", "probe", "use", "show", "hide", "start_hidden", "stop"].includes(action);
        if (pending) {
          if (feedback) feedback.textContent = "正在处理…";
          view.querySelectorAll("[data-auth-action]:not(:disabled)").forEach((item) => { item.dataset.authBusy = ""; item.disabled = true; });
        }
        try {
          await handlers[action](btn, rows[index]);
        } catch (error) {
          const msg = formatApiError(error);
          if (feedback) feedback.textContent = msg;
          if (isCollectionBusyError(error)) showToast(msg, "error");
        } finally {
          if (pending) view.querySelectorAll("[data-auth-busy]").forEach((item) => {
            item.disabled = false;
            delete item.dataset.authBusy;
          });
        }
      };
    });
    view.querySelectorAll("[data-auth-browser]").forEach((input) => {
      input.onchange = async () => {
        const key = input.dataset.authBrowser;
        const value = key === "enabled" ? input.checked : input.value === "idle";
        input.disabled = true;
        try {
          await postJson("/api/browser/config", { [key]: value,
            start_now: key === "enabled" ? value && !mbCfg.idle_release : mbCfg.enabled && !value });
          await renderFeedback("运行策略已保存");
        } catch (error) {
          if (key === "enabled") input.checked = Boolean(mbCfg.enabled);
          else input.value = mbCfg.idle_release ? "idle" : "resident";
          const msg = formatApiError(error);
          if ($("authFeedback")) $("authFeedback").textContent = msg;
          if (isCollectionBusyError(error)) showToast(msg, "error");
        } finally {
          input.disabled = false;
        }
      };
    });
    $("recheckSleepBtn")?.addEventListener("click", () => renderAuth());
    view.querySelectorAll(".keep-awake-mode-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const mode = btn.dataset.mode;
        btn.disabled = true;
        btn.textContent = "正在启用...";
        try {
          const res = await postJson("/api/system/keep_awake", { mode });
          showToast(res.message || "已启用系统保活", "success");
          await renderAuth();
        } catch (err) {
          showToast("启用保活失败：" + formatApiError(err), "error");
          await renderAuth();
        }
      });
    });
    $("disableKeepAwakeBtn")?.addEventListener("click", async (e) => {
      e.target.disabled = true;
      try {
        const res = await postJson("/api/system/keep_awake", { mode: "off" });
        showToast(res.message || "已关闭系统保活", "info");
        await renderAuth();
      } catch (err) {
        showToast("关闭保活失败：" + formatApiError(err), "error");
        await renderAuth();
      }
    });
  }

  const FALLBACK_NOTIFY_SCENES = {
    negative_review: {
      id: "negative_review",
      name: "评价待审提醒",
      short: "带图评价 / AI 判定非正面即时推送",
      description: "监控到关注商品产生带图/视频评价或 AI 严格判定为非正面的评价/追评时，立即推送买家原文、附图数量、评价时间与脱敏订单号，按评价 ID 精准去重。",
      tone: "red",
    },
  };

  function normalizeNotifyScenesMeta(rawScenesMeta) {
    const list = Array.isArray(rawScenesMeta)
      ? rawScenesMeta.filter((s) => s && s.id).map((s) => {
          const fb = FALLBACK_NOTIFY_SCENES[s.id];
          if (!fb) return s;
          return {
            ...fb,
            ...s,
            name: s.name || fb.name,
            short: s.short || fb.short,
            description: s.description || fb.description,
            tone: s.tone || fb.tone,
          };
        })
      : [];
    for (const [sceneId, fb] of Object.entries(FALLBACK_NOTIFY_SCENES)) {
      if (!list.some((s) => s.id === sceneId)) {
        list.push({ ...fb });
      }
    }
    return list;
  }

  async function renderNotify() {
    const info = await api("/api/notify/config");
    const cfg = info.config || {};
    const hr = cfg.hourly_report || {};
    const instances = Array.isArray(cfg.channel_instances) ? [...cfg.channel_instances] : [];
    const scenesMeta = normalizeNotifyScenesMeta(info.scenes_meta);
    const last = info.last_result;

    const CHANNEL_ICONS = {
      bark: `<img src="/icons/bark.png" alt="Bark" />`,
      feishu: `<img src="/icons/feishu.png" alt="飞书" />`,
      dingtalk: `<img src="/icons/dingtalk.png" alt="钉钉" />`,
    };
    const SCENE_ICONS = {
      hourly_report: "📊",
      daily_summary: "📅",
      hourly_alert: "🚨",
      sync_failure: "⚠️",
      negative_review: "💬",
    };

    const channelTypeLabel = (inst) => {
      if (inst.type === "bark") return "Bark";
      if (inst.type === "feishu") return (inst.config?.mode === "webhook") ? "飞书群机器人" : "飞书自建应用";
      if (inst.type === "dingtalk") return "钉钉机器人";
      return inst.type || "";
    };

    const lastBadge = !last
      ? `<span class="badge">尚未推送</span>`
      : last.skipped
        ? `<span class="badge amber">已跳过</span>`
        : last.ok
          ? `<span class="badge green">推送成功</span>`
          : `<span class="badge red">推送失败</span>`;

    const persistConfig = async (nextInstances, extra = {}) => {
      const payload = {
        enabled: extra.enabled !== undefined ? extra.enabled : Boolean($("notifyGlobalChk")?.checked ?? cfg.enabled),
        hourly_report: {
          ...hr,
          only_scheduled: extra.only_scheduled !== undefined ? extra.only_scheduled : Boolean($("hrOnlySchedChk")?.checked ?? hr.only_scheduled),
        },
        channel_instances: nextInstances,
      };
      return postJson("/api/notify/config", payload);
    };

    const closeModal = () => {
      const m = $("notifyModalRoot");
      if (m) m.innerHTML = "";
    };

    const openAddChannelModal = () => {
      const root = $("notifyModalRoot");
      if (!root) return;
      root.innerHTML = `
        <div class="notify-modal-backdrop" id="notifyModalBackdrop">
          <div class="notify-modal" style="width:min(440px,94vw);">
            <div class="notify-modal-head">
              <div>
                <div class="card-title">添加通知渠道</div>
                <div class="card-sub">支持同类型添加多个实例（如多个手机或群聊）</div>
              </div>
              <button type="button" class="btn btn-ghost" id="notifyModalClose">关闭</button>
            </div>
            <div class="notify-modal-body">
              <button type="button" class="notify-scene-card" data-add-type="bark">
                <span class="notify-ch-icon bark">${CHANNEL_ICONS.bark}</span>
                <div class="notify-scene-info">
                  <div class="notify-scene-title">Bark</div>
                  <div class="notify-scene-sub">iPhone / Mac 秒级弹窗，支持官方与自建服务端</div>
                </div>
                <span class="notify-scene-arrow">›</span>
              </button>
              <button type="button" class="notify-scene-card" data-add-type="feishu">
                <span class="notify-ch-icon feishu">${CHANNEL_ICONS.feishu}</span>
                <div class="notify-scene-info">
                  <div class="notify-scene-title">飞书</div>
                  <div class="notify-scene-sub">自建应用私聊直推 / 群机器人 Webhook（安卓必达）</div>
                </div>
                <span class="notify-scene-arrow">›</span>
              </button>
              <button type="button" class="notify-scene-card" data-add-type="dingtalk">
                <span class="notify-ch-icon dingtalk">${CHANNEL_ICONS.dingtalk}</span>
                <div class="notify-scene-info">
                  <div class="notify-scene-title">钉钉机器人</div>
                  <div class="notify-scene-sub">群自定义 Webhook，支持加签与关键词，免企业认证</div>
                </div>
                <span class="notify-scene-arrow">›</span>
              </button>
            </div>
          </div>
        </div>`;
      $("notifyModalClose")?.addEventListener("click", closeModal);
      $("notifyModalBackdrop")?.addEventListener("click", (e) => { if (e.target.id === "notifyModalBackdrop") closeModal(); });
      root.querySelectorAll("button[data-add-type]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const t = btn.dataset.addType;
          const defaults = {
            bark: { name: "Bark 推送", config: { server_url: "https://api.day.app", device_key: "", group: "喵助理", level: "active", sound: "", url: "", icon: "" } },
            feishu: { name: "飞书通知", config: { mode: "app", app_id: "", app_secret: "", receive_id: "", receive_id_type: "auto", webhook_url: "", secret: "", url: "" } },
            dingtalk: { name: "钉钉机器人", config: { webhook_url: "", secret: "", keyword: "", url: "" } },
          }[t];
          const defaultScenes = Array.isArray(info.default_scenes)
            ? info.default_scenes.filter((id) => scenesMeta.some((s) => s.id === id))
            : scenesMeta.map((s) => s.id).filter((id) => id !== "hourly_alert");
          openChannelEditModal({
            id: `${t}_${Date.now().toString(36)}`,
            name: defaults.name,
            type: t,
            enabled: true,
            scenes: defaultScenes,
            config: { ...defaults.config },
          }, true);
        });
      });
    };

    const openChannelEditModal = (inst, isNew = false) => {
      const root = $("notifyModalRoot");
      if (!root) return;
      const c = inst.config || {};
      let curFeishuMode = c.mode === "webhook" ? "webhook" : "app";
      const selectedScenes = new Set(inst.scenes || []);

      let fieldsHtml = "";
      if (inst.type === "bark") {
        fieldsHtml = `
          <label class="card-sub">Device Key（支持直接粘贴完整 Bark 链接自动识别）
            <input class="input" id="mBarkKey" style="width:100%;margin-top:4px;" value="${esc(c.device_key || "")}" placeholder="粘贴 Bark Device Key 或完整推送 URL" />
          </label>
          <label class="card-sub">Bark 服务器地址
            <input class="input" id="mBarkServer" style="width:100%;margin-top:4px;" value="${esc(c.server_url || "https://api.day.app")}" placeholder="https://api.day.app" />
          </label>
          <div class="grid-2" style="gap:10px;">
            <label class="card-sub">消息分组（group）
              <input class="input" id="mBarkGroup" style="width:100%;margin-top:4px;" value="${esc(c.group || "喵助理")}" />
            </label>
            <label class="card-sub">提醒级别
              <select class="select" id="mBarkLevel" style="width:100%;margin-top:4px;">
                <option value="active" ${(c.level || "active") === "active" ? "selected" : ""}>active（标准亮屏）</option>
                <option value="timeSensitive" ${c.level === "timeSensitive" ? "selected" : ""}>timeSensitive（时效性）</option>
                <option value="passive" ${c.level === "passive" ? "selected" : ""}>passive（静默）</option>
              </select>
            </label>
          </div>
          <div class="grid-2" style="gap:10px;">
            <label class="card-sub">提示音（可选）
              <input class="input" id="mBarkSound" style="width:100%;margin-top:4px;" value="${esc(c.sound || "")}" placeholder="留空使用默认铃声" />
            </label>
            <label class="card-sub">点击跳转链接（可选）
              <input class="input" id="mBarkUrl" style="width:100%;margin-top:4px;" value="${esc(c.url || "")}" placeholder="http://127.0.0.1:4320/" />
            </label>
          </div>
          <label class="card-sub">通知图标 URL（可选 HTTPS 图片链接）
            <input class="input" id="mBarkIcon" style="width:100%;margin-top:4px;" value="${esc(c.icon || "")}" placeholder="https://..." />
          </label>`;
      } else if (inst.type === "feishu") {
        fieldsHtml = `
          <div class="toolbar">
            <div class="preset-group" id="mFeishuModeToggle">
              <button type="button" class="pill ${curFeishuMode === "app" ? "active" : ""}" data-fmode="app">个人/自建应用（私聊直推）</button>
              <button type="button" class="pill ${curFeishuMode === "webhook" ? "active" : ""}" data-fmode="webhook">群机器人（Webhook）</button>
            </div>
          </div>
          <div id="mFeishuAppBox" class="${curFeishuMode === "app" ? "" : "hidden"}" style="display:flex;flex-direction:column;gap:10px;">
            <div class="grid-2" style="gap:10px;">
              <label class="card-sub">App ID
                <input class="input" id="mFsAppId" style="width:100%;margin-top:4px;" value="${esc(c.app_id || "")}" placeholder="cli_xxxxxxxxxxxxxxxx" />
              </label>
              <label class="card-sub">App Secret
                <input class="input" type="password" id="mFsAppSecret" style="width:100%;margin-top:4px;" value="${esc(c.app_secret || "")}" placeholder="粘贴应用 App Secret" />
              </label>
            </div>
            <div class="grid-2" style="gap:10px;">
              <label class="card-sub">接收者 ID（open_id / user_id / 企业邮箱 / 群 chat_id）
                <input class="input" id="mFsReceiveId" style="width:100%;margin-top:4px;" value="${esc(c.receive_id || "")}" placeholder="ou_xxxx 或 user_id" />
              </label>
              <label class="card-sub">ID 类型
                <select class="select" id="mFsReceiveType" style="width:100%;margin-top:4px;">
                  <option value="auto" ${(c.receive_id_type || "auto") === "auto" ? "selected" : ""}>自动识别</option>
                  <option value="open_id" ${c.receive_id_type === "open_id" ? "selected" : ""}>open_id</option>
                  <option value="user_id" ${c.receive_id_type === "user_id" ? "selected" : ""}>user_id</option>
                  <option value="email" ${c.receive_id_type === "email" ? "selected" : ""}>email</option>
                  <option value="chat_id" ${c.receive_id_type === "chat_id" ? "selected" : ""}>chat_id</option>
                </select>
              </label>
            </div>
          </div>
          <div id="mFeishuWhBox" class="${curFeishuMode === "webhook" ? "" : "hidden"}" style="display:flex;flex-direction:column;gap:10px;">
            <label class="card-sub">飞书群机器人 Webhook 地址
              <input class="input" id="mFsWebhook" style="width:100%;margin-top:4px;" value="${esc(c.webhook_url || "")}" placeholder="https://open.feishu.cn/open-apis/bot/v2/hook/..." />
            </label>
            <label class="card-sub">签名校验密钥 Secret（可选）
              <input class="input" type="password" id="mFsSecret" style="width:100%;margin-top:4px;" value="${esc(c.secret || "")}" placeholder="留空不启用签名校验" />
            </label>
          </div>
          <label class="card-sub">卡片底部跳转链接（可选）
            <input class="input" id="mFsUrl" style="width:100%;margin-top:4px;" value="${esc(c.url || "")}" placeholder="http://10.10.10.3:4320/" />
          </label>`;
      } else {
        fieldsHtml = `
          <label class="card-sub">钉钉群机器人 Webhook 地址
            <input class="input" id="mDtWebhook" style="width:100%;margin-top:4px;" value="${esc(c.webhook_url || "")}" placeholder="https://oapi.dingtalk.com/robot/send?access_token=..." />
          </label>
          <div class="grid-2" style="gap:10px;">
            <label class="card-sub">加签密钥 Secret（推荐，SEC...）
              <input class="input" type="password" id="mDtSecret" style="width:100%;margin-top:4px;" value="${esc(c.secret || "")}" placeholder="SECxxxxxxxxxxxxxxxx（可选）" />
            </label>
            <label class="card-sub">自定义关键词（可选）
              <input class="input" id="mDtKeyword" style="width:100%;margin-top:4px;" value="${esc(c.keyword || "")}" placeholder="如：喵助理" />
            </label>
          </div>
          <label class="card-sub">卡片底部跳转链接（可选）
            <input class="input" id="mDtUrl" style="width:100%;margin-top:4px;" value="${esc(c.url || "")}" placeholder="http://10.10.10.3:4320/" />
          </label>`;
      }

      root.innerHTML = `
        <div class="notify-modal-backdrop" id="notifyModalBackdrop">
          <div class="notify-modal">
            <div class="notify-modal-head">
              <div style="display:flex;align-items:center;gap:10px;">
                <span class="notify-ch-icon ${esc(inst.type)}">${CHANNEL_ICONS[inst.type] || "🔔"}</span>
                <div>
                  <div class="card-title">${isNew ? "新建" : "配置"}${esc(channelTypeLabel(inst))}</div>
                  <div class="card-sub">可自定义名称、参数及该渠道接收的通知类型</div>
                </div>
              </div>
              <button type="button" class="btn btn-ghost" id="notifyModalClose">关闭</button>
            </div>
            <div class="notify-modal-body">
              <div class="grid-2" style="gap:10px;align-items:end;">
                <label class="card-sub">渠道显示名称
                  <input class="input" id="mChName" style="width:100%;margin-top:4px;" value="${esc(inst.name || "")}" placeholder="如：我的手机 / 运营群" />
                </label>
                <label style="display:flex;align-items:center;gap:8px;font-size:13px;font-weight:600;cursor:pointer;padding-bottom:6px;">
                  <input type="checkbox" id="mChEnabled" ${inst.enabled ? "checked" : ""} /> 启用此渠道
                </label>
              </div>
              ${fieldsHtml}
              <div>
                <div class="card-sub" style="margin-bottom:6px;font-weight:600;color:var(--text);">订阅的通知类型（勾选此渠道要接收的消息）</div>
                <div class="notify-scene-check-grid">
                  ${scenesMeta.map((sc) => `
                    <label class="notify-scene-check">
                      <input type="checkbox" name="mChScene" value="${esc(sc.id)}" ${selectedScenes.has(sc.id) ? "checked" : ""} />
                      <div>
                        <div style="font-weight:600;">${SCENE_ICONS[sc.id] || "🔔"} ${esc(sc.name)}</div>
                        <div style="font-size:11px;color:var(--muted);">${esc(sc.short)}</div>
                      </div>
                    </label>`).join("")}
                </div>
              </div>
            </div>
            <div class="notify-modal-foot">
              <button type="button" class="btn" id="mChTestBtn">保存并测试此渠道</button>
              <button type="button" class="btn btn-primary" id="mChSaveBtn">保存</button>
            </div>
          </div>
        </div>`;

      $("notifyModalClose")?.addEventListener("click", closeModal);
      $("notifyModalBackdrop")?.addEventListener("click", (e) => { if (e.target.id === "notifyModalBackdrop") closeModal(); });
      $("mFeishuModeToggle")?.querySelectorAll("button[data-fmode]").forEach((btn) => {
        btn.addEventListener("click", () => {
          curFeishuMode = btn.dataset.fmode;
          $("mFeishuModeToggle").querySelectorAll("button[data-fmode]").forEach((b) => b.classList.toggle("active", b.dataset.fmode === curFeishuMode));
          $("mFeishuAppBox")?.classList.toggle("hidden", curFeishuMode !== "app");
          $("mFeishuWhBox")?.classList.toggle("hidden", curFeishuMode !== "webhook");
        });
      });

      const readModalInstance = () => {
        const scenes = [...root.querySelectorAll('input[name="mChScene"]:checked')].map((el) => el.value);
        let nextCfg = {};
        if (inst.type === "bark") {
          nextCfg = {
            device_key: $("mBarkKey").value.trim(),
            server_url: $("mBarkServer").value.trim() || "https://api.day.app",
            group: $("mBarkGroup").value.trim() || "喵助理",
            level: $("mBarkLevel").value,
            sound: $("mBarkSound").value.trim(),
            url: $("mBarkUrl").value.trim(),
            icon: $("mBarkIcon").value.trim(),
          };
        } else if (inst.type === "feishu") {
          nextCfg = {
            mode: curFeishuMode,
            app_id: $("mFsAppId").value.trim(),
            app_secret: $("mFsAppSecret").value.trim(),
            receive_id: $("mFsReceiveId").value.trim(),
            receive_id_type: $("mFsReceiveType").value,
            webhook_url: $("mFsWebhook").value.trim(),
            secret: $("mFsSecret").value.trim(),
            url: $("mFsUrl").value.trim(),
          };
        } else {
          nextCfg = {
            webhook_url: $("mDtWebhook").value.trim(),
            secret: $("mDtSecret").value.trim(),
            keyword: $("mDtKeyword").value.trim(),
            url: $("mDtUrl").value.trim(),
          };
        }
        return {
          id: inst.id,
          name: $("mChName").value.trim() || inst.name,
          type: inst.type,
          enabled: $("mChEnabled").checked,
          scenes,
          config: nextCfg,
        };
      };

      const saveOne = async () => {
        const updated = readModalInstance();
        const nextList = isNew
          ? [...instances, updated]
          : instances.map((x) => (x.id === updated.id ? updated : x));
        await persistConfig(nextList);
        return updated;
      };

      $("mChSaveBtn")?.addEventListener("click", async () => {
        await saveOne();
        closeModal();
        await renderNotify();
      });

      $("mChTestBtn")?.addEventListener("click", async () => {
        const btn = $("mChTestBtn");
        btn.disabled = true; btn.textContent = "测试中...";
        try {
          const updated = await saveOne();
          const r = await postJson("/api/notify/test", { mode: "ping", channel_id: updated.id });
          const first = (r.results || [])[0];
          if (r.ok) alert(`渠道「${updated.name}」测试推送成功！请查收消息。`);
          else alert(`测试失败：${(first && first.error) || r.reason || "请检查配置"}`);
          closeModal();
          await renderNotify();
        } catch (err) {
          alert("测试失败：" + err.message);
          btn.disabled = false; btn.textContent = "保存并测试此渠道";
        }
      });
    };

    const openScenePreviewModal = async (sceneId) => {
      const root = $("notifyModalRoot");
      if (!root) return;
      root.innerHTML = `
        <div class="notify-modal-backdrop" id="notifyModalBackdrop">
          <div class="notify-modal">
            <div class="notify-modal-head"><div class="card-title">加载预览中...</div></div>
            <div class="notify-modal-body"><div class="empty-state">正在用本地真实数据生成推送预览...</div></div>
          </div>
        </div>`;
      try {
        const reviewShop = sceneId === "negative_review" ? resolveReviewsShop() : "";
        const sceneScope = reviewShop ? { scene: sceneId, shop: reviewShop } : { scene: sceneId };
        const prev = await api("/api/notify/preview", sceneScope);
        const fallbackMeta = scenesMeta.find((s) => s.id === sceneId) || FALLBACK_NOTIFY_SCENES[sceneId] || {};
        const meta = { ...fallbackMeta, ...(prev.meta || {}) };
        const subs = prev.subscribers || [];
        root.innerHTML = `
          <div class="notify-modal-backdrop" id="notifyModalBackdrop">
            <div class="notify-modal">
              <div class="notify-modal-head">
                <div style="display:flex;align-items:center;gap:10px;">
                  <span class="notify-scene-icon ${esc(meta.tone || "blue")}">${SCENE_ICONS[sceneId] || "🔔"}</span>
                  <div>
                    <div class="card-title">${esc(meta.name || sceneId)} · 实时推送预览</div>
                    <div class="card-sub">${esc(meta.description || "")}</div>
                  </div>
                </div>
                <button type="button" class="btn btn-ghost" id="notifyModalClose">关闭</button>
              </div>
              <div class="notify-modal-body">
                <div class="card-sub">
                  已订阅此类型的启用渠道：
                  ${subs.length
                    ? subs.map((s) => `<span class="badge green">${esc(s.name)} (${esc(s.type)})</span>`).join(" ")
                    : `<span class="badge amber">暂无启用渠道订阅此类型（点击上方渠道卡片勾选即可）</span>`}
                </div>
                <div style="border:1px solid var(--border);border-radius:10px;padding:12px 14px;background:var(--bg);">
                  <div style="font-size:14px;font-weight:700;margin-bottom:4px;">${esc(prev.title || "—")}</div>
                  ${prev.subtitle ? `<div style="font-size:12.5px;font-weight:600;color:var(--accent);margin-bottom:8px;">${esc(prev.subtitle)}</div>` : ""}
                  <div class="code-block" style="max-height:300px;overflow:auto;margin:0;white-space:pre-wrap;">${esc(prev.body || "—")}</div>
                </div>
              </div>
              <div class="notify-modal-foot">
                <button type="button" class="btn btn-primary" id="mSceneSendBtn" ${subs.length ? "" : "disabled"}>立即试推到订阅渠道 (${subs.length})</button>
                <button type="button" class="btn" id="mSceneCloseBtn">关闭</button>
              </div>
            </div>
          </div>`;
        $("notifyModalClose")?.addEventListener("click", closeModal);
        $("mSceneCloseBtn")?.addEventListener("click", closeModal);
        $("notifyModalBackdrop")?.addEventListener("click", (e) => { if (e.target.id === "notifyModalBackdrop") closeModal(); });
        $("mSceneSendBtn")?.addEventListener("click", async () => {
          const btn = $("mSceneSendBtn");
          btn.disabled = true; btn.textContent = "推送中...";
          try {
            const r = await postJson("/api/notify/test", sceneScope);
            const okNames = (r.results || []).filter((x) => x.ok).map((x) => x.channel_name || x.channel).join("、");
            if (r.ok) alert(`「${meta.name}」试推成功（${okNames}）！`);
            else if (r.partial) alert(`部分成功（${okNames}），详情请看下方回执。`);
            else alert(`试推未成功：${r.reason || (r.results || []).map((x) => `${x.channel_name}: ${x.error}`).join("; ")}`);
            closeModal();
            await renderNotify();
          } catch (err) {
            alert("试推失败：" + err.message);
            btn.disabled = false; btn.textContent = `立即试推到订阅渠道 (${subs.length})`;
          }
        });
      } catch (err) {
        root.innerHTML = `<div class="notify-modal-backdrop" id="notifyModalBackdrop"><div class="notify-modal"><div class="notify-modal-body"><div class="empty-state">加载预览失败：${esc(err.message)}</div></div></div></div>`;
        $("notifyModalBackdrop")?.addEventListener("click", closeModal);
      }
    };

    $("viewRoot").innerHTML = `
      <div class="card">
        <div class="card-header">
          <div>
            <div class="card-title">通知渠道</div>
            <div class="card-sub">设置消息发送渠道与订阅的通知类型（点击卡片编辑参数或单独测试，支持同类型多实例）</div>
          </div>
          <div class="toolbar">
            <label class="toggle-chip ${cfg.enabled ? "active" : ""}" title="总开关：关闭后不会触发任何自动推送，仍可手动测试">
              <input type="checkbox" id="notifyGlobalChk" ${cfg.enabled ? "checked" : ""} />
              <span>${cfg.enabled ? "全局自动推送：开" : "全局自动推送：关"}</span>
            </label>
            <label class="toggle-chip ${hr.only_scheduled ? "active" : ""}" title="勾选后仅整点自动调度时推送，手动点「立即采集」不推送">
              <input type="checkbox" id="hrOnlySchedChk" ${hr.only_scheduled ? "checked" : ""} />
              <span>仅定时采集推送</span>
            </label>
          </div>
        </div>

        <div class="notify-channel-grid">
          ${instances.map((inst) => `
            <div class="notify-ch-card" data-edit-ch="${esc(inst.id)}">
              <div class="notify-ch-top">
                <span class="notify-ch-icon ${esc(inst.type)}">${CHANNEL_ICONS[inst.type] || "🔔"}</span>
                <div class="notify-ch-meta">
                  <div class="notify-ch-name" title="${esc(inst.name)}">${esc(inst.name)}</div>
                  <div class="notify-ch-type">${esc(channelTypeLabel(inst))}</div>
                </div>
                <button type="button" class="notify-ch-del" data-del-ch="${esc(inst.id)}" title="删除此渠道">×</button>
              </div>
              <div class="notify-ch-foot">
                <span class="notify-status-dot ${inst.enabled ? "on" : ""}"><i></i>${inst.enabled ? "已启用" : "已停用"}</span>
                <span class="notify-scene-pill">🔔 ${(inst.scenes || []).length} 个类型 ›</span>
              </div>
            </div>`).join("") || `<div class="empty-state" style="grid-column:1/-1;padding:24px;">尚未添加通知渠道，点击下方「+」添加 Bark、飞书或钉钉。</div>`}
        </div>

        <div class="toolbar" style="margin-top:14px;">
          <button type="button" class="btn btn-primary" id="notifySaveGlobalBtn">保存</button>
          <button type="button" class="btn notify-add-btn" id="notifyAddChBtn" title="添加通知渠道">+</button>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <div>
            <div class="card-title">通知类型</div>
            <div class="card-sub">目前支持推送的消息类型，点击任意卡片查看基于当前数据的实时预览并可一键试推</div>
          </div>
        </div>
        <div class="notify-scene-grid">
          ${scenesMeta.map((sc) => {
            const subCnt = instances.filter((x) => x.enabled && (x.scenes || []).includes(sc.id)).length;
            return `
              <button type="button" class="notify-scene-card" data-preview-scene="${esc(sc.id)}">
                <span class="notify-scene-icon ${esc(sc.tone || "blue")}">${SCENE_ICONS[sc.id] || "🔔"}</span>
                <div class="notify-scene-info">
                  <div class="notify-scene-title">${esc(sc.name)}</div>
                  <div class="notify-scene-sub">${esc(sc.short)} · ${subCnt} 个渠道</div>
                </div>
                <span class="notify-scene-arrow">›</span>
              </button>`;
          }).join("")}
        </div>
      </div>

      <details class="card">
        <summary style="cursor:pointer;display:flex;align-items:center;justify-content:space-between;gap:10px;list-style:none;">
          <span style="font-weight:700;font-size:13px;">最近一次推送回执 ${last ? `（${shortTs(last.sent_at)} · ${esc(last.title || last.reason || "")}）` : "（暂无记录）"}</span>
          ${lastBadge}
        </summary>
        <div style="margin-top:12px;">
          ${last ? `
            <div style="font-weight:700;margin-bottom:2px;">${esc(last.title || "—")}</div>
            ${last.subtitle ? `<div style="font-size:12.5px;font-weight:600;color:var(--accent);margin-bottom:6px;">${esc(last.subtitle)}</div>` : ""}
            <div class="code-block" style="max-height:220px;overflow:auto;white-space:pre-wrap;">${esc(last.body || last.reason || "—")}</div>
            ${(last.results || []).length ? `<div class="card-sub" style="margin-top:8px;">渠道回执：${last.results.map((r) => `${r.channel_name || r.channel}: ${r.ok ? "成功" : "失败(" + (r.error || "未知错误") + ")"}`).join(" | ")}</div>` : ""}
          ` : `<div class="empty-state" style="padding:18px;">尚未产生推送记录</div>`}
        </div>
      </details>

      <div id="notifyModalRoot"></div>`;

    $("notifyAddChBtn")?.addEventListener("click", openAddChannelModal);
    $("notifySaveGlobalBtn")?.addEventListener("click", async () => {
      await persistConfig(instances);
      alert("通知配置已保存");
      await renderNotify();
    });
    $("notifyGlobalChk")?.addEventListener("change", async (e) => {
      await persistConfig(instances, { enabled: e.target.checked });
      await renderNotify();
    });
    $("hrOnlySchedChk")?.addEventListener("change", async (e) => {
      await persistConfig(instances, { only_scheduled: e.target.checked });
      await renderNotify();
    });

    const viewRoot = $("viewRoot") || document;
    viewRoot.querySelectorAll("div[data-edit-ch]").forEach((card) => {
      card.addEventListener("click", (e) => {
        if (e.target?.closest?.("button[data-del-ch]")) return;
        const found = instances.find((x) => x.id === card.dataset.editCh);
        if (found) openChannelEditModal(found, false);
      });
    });
    viewRoot.querySelectorAll("button[data-del-ch]").forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation?.();
        const target = instances.find((x) => x.id === btn.dataset.delCh);
        if (!target || !confirm(`确定删除渠道「${target.name}」吗？`)) return;
        const nextList = instances.filter((x) => x.id !== target.id);
        await persistConfig(nextList);
        await renderNotify();
      });
    });
    viewRoot.querySelectorAll("button[data-preview-scene]").forEach((btn) => {
      btn.addEventListener("click", () => openScenePreviewModal(btn.dataset.previewScene));
    });
  }

  function normalizeProviderModels(config = {}) {
    const rawList = Array.isArray(config?.models) ? config.models : [];
    const seen = new Set();
    const models = [];
    for (const item of rawList) {
      const m = String(item ?? "").trim();
      if (!m || seen.has(m)) continue;
      seen.add(m);
      models.push(m);
    }
    const rawDefault = String(config?.model ?? "").trim();
    if (rawDefault && !seen.has(rawDefault)) {
      models.unshift(rawDefault);
      seen.add(rawDefault);
    }
    const defaultModel = rawDefault || models[0] || "";
    return { models, defaultModel };
  }

  function formatAiFallbackReason(reason) {
    const raw = String(reason ?? "").trim();
    if (!raw) return "";
    const map = {
      model_not_in_provider: "原指定模型已不在渠道模型列表中，已自动回退至渠道默认模型",
      model_removed: "原指定模型已被移除，已自动回退至渠道默认模型",
      model_unavailable: "原指定模型当前不可用，已自动回退至渠道默认模型",
      override_not_found: "原指定模型不存在，已自动回退至渠道默认模型",
      invalid_model: "原指定模型无效，已自动回退至渠道默认模型",
    };
    return map[raw.toLowerCase()] || raw;
  }

  function buildSceneModelSelectModel({ channel, currentModel = "", isReviewScene = false }) {
    if (!channel) {
      return {
        disabled: true,
        options: [{ value: "", label: isReviewScene ? "请先选择 AI 渠道" : "暂未配置可用渠道" }],
        selectedValue: "",
        isLegacyCustom: false,
        defaultModel: "",
      };
    }
    const { models, defaultModel } = normalizeProviderModels(channel.config || {});
    const options = [
      { value: "", label: `跟随渠道默认（当前为 ${defaultModel || "未配置"}）` },
      ...models.map((m) => ({
        value: m,
        label: m === defaultModel ? `${m} (渠道默认)` : m,
      })),
    ];
    const trimmed = String(currentModel || "").trim();
    let isLegacyCustom = false;
    if (trimmed && !models.includes(trimmed)) {
      options.push({
        value: trimmed,
        label: `${trimmed}（历史自定义 · 建议切换）`,
        legacy: true,
      });
      isLegacyCustom = true;
    }
    return {
      disabled: false,
      options,
      selectedValue: trimmed,
      isLegacyCustom,
      defaultModel,
    };
  }

  let dismissAiModal = null;

  async function renderAiConfig() {
    dismissAiModal?.();
    const info = await api("/api/ai/config");
    if (state.tab !== "ai") return;
    const cfg = info.config || {};
    if (!Array.isArray(cfg.provider_instances) || !info.scenes_meta?.title_search || !info.providers_meta) {
      $("viewRoot").innerHTML = `
        <div class="card">
          <div class="card-header">
            <div>
              <div class="card-title">AI 配置接口版本需要刷新 <span class="badge amber">待重启后端</span></div>
              <div class="card-sub">当前前端已升级至 AI 配置 V3，但本地后端进程尚未重启，暂未返回多实例配置字段。</div>
            </div>
          </div>
          <div class="card-sub" style="line-height:1.7;">
            请重启喵助理本地服务后刷新页面即可正常使用（Mac 可执行 <code>launchctl kickstart -k gui/$(id -u)/com.miao.assistant.server</code>）。
          </div>
        </div>`;
      return;
    }
    const instances = cfg.provider_instances;
    const providers = info.providers_meta;
    const scene = info.scenes_meta.title_search;
    const reviewScene = info.scenes_meta.review_sentiment || {
      id: "review_sentiment",
      name: "评价情感严格判定",
      short: "评价文字语义判定 · 含图/视频也识别文字",
      description: "对关注商品评价的有效文字做严格语义判定（含商品标题与本商品优劣势，不发送图片/视频）；仅 100% 纯正向无转折免推，其余进待处理",
      tone: "amber",
    };
    const prompt = cfg.prompts || {};
    const sources = scene.data_sources || [];
    let systemPromptCustomized = info.system_prompt_customized ?? cfg.system_prompt_customized;
    const defaultRuntime = info.default_runtime || { ai_ready: false, effective_instance_id: "", effective_instance_name: "", effective_model: "" };
    const selectedDefault = instances.find((inst) => inst.id === (defaultRuntime.effective_instance_id || cfg.default_instance_id)) || instances[0] || null;
    const defaultActive = Boolean(selectedDefault?.enabled && defaultRuntime.ai_ready);
    const defaultName = defaultRuntime.ai_ready ? (defaultRuntime.effective_instance_name || selectedDefault?.name || "未配置") : "未配置";
    const isConfigured = ({ config }) => {
      const { defaultModel } = normalizeProviderModels(config);
      return Boolean(config?.has_api_key && config?.base_url && defaultModel);
    };

    // Title search scene state
    const titleBindingId = String((cfg.scene_bindings || {}).title_search || "").trim();
    const sceneBinding = instances.find((inst) => inst.id === titleBindingId) || null;
    const titleModelOverride = String((cfg.scene_models || {}).title_search || "").trim();
    const sceneRuntime = info.title_search_runtime || defaultRuntime;
    const titleEffectiveInst = instances.find((inst) => inst.id === (sceneRuntime.effective_instance_id || sceneBinding?.id || selectedDefault?.id)) || sceneBinding || selectedDefault || null;
    const titleEffectiveInstance = sceneRuntime.effective_instance_name || titleEffectiveInst?.name || "";
    const titleChannelDefaultModel = normalizeProviderModels(titleEffectiveInst?.config).defaultModel;
    const titleEffectiveModel = sceneRuntime.effective_model || titleModelOverride || titleChannelDefaultModel || "";
    const titleFallbackReason = formatAiFallbackReason(sceneRuntime.fallback_reason);

    // Review sentiment scene state
    const reviewBindingId = String((cfg.scene_bindings || {}).review_sentiment || "").trim();
    const reviewBinding = instances.find((inst) => inst.id === reviewBindingId) || null;
    const reviewModelOverride = String((cfg.scene_models || {}).review_sentiment || "").trim();
    const reviewChannelDefaultModel = normalizeProviderModels(reviewBinding?.config).defaultModel;
    const reviewRuntime = info.review_sentiment_runtime || {
      ai_ready: Boolean(reviewBinding && reviewBinding.enabled && isConfigured(reviewBinding)),
      effective_instance_id: reviewBinding?.id || "",
      effective_instance_name: reviewBinding?.name || "",
      effective_model: reviewModelOverride || reviewChannelDefaultModel || "",
    };
    const reviewEffectiveInstance = reviewRuntime.effective_instance_name || reviewBinding?.name || "";
    const reviewEffectiveModel = reviewRuntime.effective_model || reviewModelOverride || reviewChannelDefaultModel || "";
    const reviewFallbackReason = formatAiFallbackReason(reviewRuntime.fallback_reason);
    const reviewNotes = String(prompt.review_sentiment_notes || "");
    const check = (value) => value ? "checked" : "";

    const icons = {
      deepseek: '<img src="/icons/deepseek.png" alt="DeepSeek" draggable="false" />',
      openai_compat: '<img src="/icons/openai.png" alt="OpenAI 兼容" draggable="false" />',
      title_search: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><circle cx="10.5" cy="10.5" r="5.5"/><path d="m15 15 4 4"/></svg>',
      review_sentiment: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1.1-4.8A8 8 0 1 1 21 12Z"/><path d="m9 12 2 2 4-4"/></svg>',
    };
    const providerIcon = (type) => '<span class="notify-ch-icon ' + esc(type) + '">' + (icons[type] || icons.openai_compat) + '</span>';
    const field = (label, input, note = "") => '<label class="ai-modal-field"><span>' + label + '</span>' + input
      + (note ? '<span class="card-sub">' + note + '</span>' : '') + '</label>';

    const root = $("viewRoot");
    const lastLabel = (result) => result?.instance_name || providers[result?.provider]?.name || result?.provider || "—";
    const formatTestSuccess = (res, { fallbackInstanceName = "", requestedModel = "" } = {}) => {
      const instName = res?.instance_name || fallbackInstanceName || lastLabel(res);
      const effModel = res?.effective_model || res?.model || "";
      const usedDefault = res?.using_default_model
        ?? (!String(requestedModel || "").trim() || Boolean(res?.used_default_model || res?.model_source === "channel_default"));
      const modelDisplay = effModel ? `${effModel}${usedDefault ? "（渠道默认）" : ""}` : "";
      const target = [instName, modelDisplay].filter(Boolean).join(" / ");
      return [
        "已连通",
        target,
        isNum(res?.latency_ms) ? `${res.latency_ms} ms` : "",
        res?.reply_preview || "",
      ].filter(Boolean).join(" · ");
    };
    const renderLastTest = (last) => {
      const details = $("aiLastTest");
      if (!details) return;
      const badge = last
        ? (last.ok ? '<span class="badge green">连通正常</span>' : '<span class="badge red">测试失败</span>')
        : '<span class="badge">尚未测试</span>';
      const effModel = last?.effective_model || last?.model || "";
      const summary = last ? [shortTs(last.tested_at), lastLabel(last), effModel, isNum(last.latency_ms) ? last.latency_ms + " ms" : ""].filter(Boolean).join(" · ") : "";
      details.innerHTML = `
        <summary class="ai-details-summary">
          <span class="ai-details-arrow" aria-hidden="true">›</span>
          <span class="ai-details-label">
            <strong>最近一次连通性测试</strong>
            <span class="card-sub">${summary ? esc(summary) : "尚无连通性测试记录"}</span>
          </span>
          ${badge}
        </summary>
        <div class="ai-details-body card-sub">
          ${last ? `
            <div>实例／接入商：${esc(lastLabel(last))} · 模型：${esc(effModel || "—")}</div>
            <div>测试时间：${esc(shortTs(last.tested_at))} · 耗时：${esc(last.latency_ms)} ms</div>
            <div>${last.ok ? "回复预览" : "错误"}：${esc(last.reply_preview || last.error || "—")}</div>
          ` : "暂无记录"}
        </div>`;
    };

    const formatChannelOptionLabel = (inst) => {
      const { models, defaultModel } = normalizeProviderModels(inst.config || {});
      const meta = defaultModel
        ? `默认：${defaultModel}，共 ${models.length} 个模型`
        : (models.length ? `共 ${models.length} 个模型` : "未配模型");
      return `${inst.name}（${meta}）`
        + (inst.enabled ? "" : "（已停用）")
        + (inst.config?.has_api_key ? "" : "（未填密钥）");
    };

    const renderModelBadgeText = ({ bound, effectiveModel, modelOverride, fallbackReason }) => {
      if (!bound) return "";
      if (fallbackReason) {
        return `<span class="badge amber">回退默认 (${esc(effectiveModel || "未配置")})</span>`;
      }
      if (modelOverride) {
        return `<span class="badge green">独立指定：${esc(effectiveModel || modelOverride)}</span>`;
      }
      if (effectiveModel) {
        return `<span class="badge">跟随默认 (${esc(effectiveModel)})</span>`;
      }
      return `<span class="badge amber">待配置模型</span>`;
    };

    const card = (inst, index) => {
      const c = inst.config || {};
      const { models, defaultModel } = normalizeProviderModels(c);
      const isDefault = inst === selectedDefault;
      let host = "";
      if (c.base_url) {
        try { host = new URL(c.base_url).host; } catch { host = "地址待检查"; }
      }
      const detail = inst.type === "deepseek"
        ? (c.thinking_mode === "disabled" ? "非思考" : "思考(" + (c.reasoning_effort || "high") + ")")
        : host;
      const ready = isConfigured(inst);
      const active = isDefault && inst.enabled && ready;
      const fallback = isDefault && !inst.enabled && ready;
      const modelPills = models.length
        ? models.map((m) => `
            <span class="ai-model-pill${m === defaultModel ? " is-default" : ""}" title="${esc(m)}">
              ${m === defaultModel ? "★ " : ""}${esc(m)}
            </span>`).join("")
        : `<span class="badge amber">暂未配置模型</span>`;
      return `
        <div class="notify-ch-card ai-ch-card${active ? " ai-ch-card-default" : ""}" data-ai-edit="${esc(inst.id)}" draggable="true">
          <div class="notify-ch-top">
            ${providerIcon(inst.type)}
            <div class="notify-ch-meta">
              <button type="button" class="ai-ch-edit notify-ch-name" title="${esc(inst.name)}">${esc(inst.name)}</button>
              <div class="notify-ch-type">${esc([providers[inst.type]?.name || inst.type, detail].filter(Boolean).join(" · "))}</div>
            </div>
            <div class="ai-ch-actions">
              ${index > 0 ? `<button type="button" class="ai-ch-pin" aria-label="置顶 ${esc(inst.name)}">置顶</button>` : ""}
              <button type="button" class="notify-ch-del" aria-label="删除 ${esc(inst.name)}">×</button>
            </div>
          </div>
          <div class="ai-ch-models-block">
            <div class="ai-ch-default-line">
              <span class="ai-ch-models-label">默认模型</span>
              ${defaultModel
                ? `<span class="badge ai-default-pill">★ 默认 · ${esc(defaultModel)}</span>`
                : '<span class="badge amber">未指定默认</span>'}
            </div>
            <div class="ai-ch-models-list">
              <span class="ai-ch-models-label">已配模型 (${models.length})</span>
              <div class="ai-model-pills">${modelPills}</div>
            </div>
          </div>
          <div class="ai-ch-tags">
            <span class="badge${active ? " ai-default-pill" : ""}">${active ? "全局默认渠道" : `第 ${index + 1} 顺位`}</span>
            ${c.has_api_key
              ? `<span class="badge ai-key-mask">${esc(c.api_key_masked)}</span>`
              : '<span class="badge amber">未填密钥</span>'}
          </div>
          <div class="notify-ch-foot">
            <span class="notify-status-dot ${inst.enabled ? (ready ? "on" : "pending") : ""}">
              <i></i>${inst.enabled ? (ready ? "已启用" : "待完善") : "已停用"}
            </span>
            <span class="ai-ch-controls">
              ${fallback ? '<span class="badge amber">兜底</span>' : ""}
              <button type="button" class="ai-ch-config" aria-label="配置 ${esc(inst.name)}">编辑模型/密钥 <span aria-hidden="true">›</span></button>
            </span>
          </div>
        </div>`;
    };

    const sceneRoute = sceneBinding
      ? `指定：${sceneBinding.name}`
      : (titleEffectiveInstance ? `跟随全局默认：${titleEffectiveInstance}` : `跟随默认：${defaultName}`);
    const sceneIcon = '<span class="notify-scene-icon ' + esc(scene.tone) + '">' + icons.title_search + '</span>';
    const reviewSceneIcon = '<span class="notify-scene-icon ' + esc(reviewScene.tone || "amber") + '">' + icons.review_sentiment + '</span>';
    const titleBoundEffective = Boolean(sceneBinding || titleEffectiveInst);
    const sceneTags = () => {
      const count = prompt.title_search_data_sources?.length || 0;
      return `
        <span class="badge ai-scene-route">${esc(sceneRoute)}</span>
        ${renderModelBadgeText({
          bound: titleBoundEffective,
          effectiveModel: titleEffectiveModel,
          modelOverride: titleModelOverride,
          fallbackReason: titleFallbackReason,
        })}
        ${count ? `<span class="badge green">已选 ${count} 项数据</span>` : '<span class="badge">仅基础商品信息</span>'}
        <span class="badge">${systemPromptCustomized ? "已自定义提示词" : "默认提示词"}</span>
        ${prompt.title_search_brand_excludes ? '<span class="badge">已设品牌过滤</span>' : ""}`;
    };
    const titleFallbackHtml = titleFallbackReason
      ? `<div class="ai-scene-fallback-note"><span class="badge amber">模型回退</span><span>${esc(titleFallbackReason)}</span></div>`
      : "";
    const titleSceneStatusText = sceneRuntime.ai_ready
      ? `已就绪${titleEffectiveModel ? " · " + titleEffectiveModel : ""}`
      : "待配置模型";

    const reviewSceneBound = Boolean(reviewRuntime.effective_instance_id || reviewBinding);
    const reviewSceneTags = () => `
      ${reviewSceneBound
        ? `<span class="badge ai-scene-route">指定：${esc(reviewEffectiveInstance || reviewBinding?.name || "已绑定")}</span>`
        : '<span class="badge">暂不绑定（评价留待识别）</span>'}
      ${renderModelBadgeText({
        bound: reviewSceneBound,
        effectiveModel: reviewEffectiveModel,
        modelOverride: reviewModelOverride,
        fallbackReason: reviewFallbackReason,
      })}
      <span class="badge${reviewNotes.trim() ? " green" : ""}">${reviewNotes.trim() ? "已填补充示例" : "系统锁死严格规则"}</span>`;
    const reviewFallbackHtml = reviewFallbackReason
      ? `<div class="ai-scene-fallback-note"><span class="badge amber">模型回退</span><span>${esc(reviewFallbackReason)}</span></div>`
      : "";
    const reviewSceneStatusText = reviewRuntime.ai_ready
      ? `已就绪${reviewEffectiveModel ? " · " + reviewEffectiveModel : ""}`
      : (reviewBinding ? "绑定实例未就绪" : "未绑定模型");
    const reviewSceneSoftNote = !reviewRuntime.ai_ready
      ? `<span class="ai-scene-soft-note">${reviewBinding
          ? `绑定实例「${esc(reviewBinding.name)}」尚未启用或未配置完整密钥，新评价文字将留在『待识别』供人工扫一眼通过`
          : "未绑定模型，新评价文字将留在『待识别』供人工扫一眼通过"}</span>`
      : "";

    root.innerHTML = `
      <div class="card ai-section" id="aiPromptConfigCard">
        <div class="card-header">
          <div>
            <div class="card-title">业务场景绑定</div>
            <div class="card-sub">按业务场景选择 AI 渠道与使用模型，不选模型则自动跟随该渠道默认模型</div>
          </div>
        </div>
        <div class="ai-scene-grid">
          <div class="notify-ch-card ai-ch-card ai-scene-card" data-ai-scene-card="title_search">
            <div class="notify-ch-top">
              ${sceneIcon}
              <div class="notify-ch-meta">
                <div class="notify-ch-name">${esc(scene.name)}</div>
                <div class="notify-ch-type">${esc(scene.short)}</div>
              </div>
              <button type="button" class="btn ai-small-button ai-scene-config-btn" id="aiEditScene" data-ai-scene="title_search">配置</button>
            </div>
            <div class="ai-ch-tags" id="aiTitleSceneTags">${sceneTags()}</div>
            ${titleFallbackHtml}
            <div class="notify-ch-foot">
              <span class="notify-status-dot ${sceneRuntime.ai_ready ? "on" : "pending"}">
                <i></i>${esc(titleSceneStatusText)}
              </span>
              <span class="card-sub">title_search</span>
            </div>
          </div>
          <div class="notify-ch-card ai-ch-card ai-scene-card" data-ai-scene-card="review_sentiment">
            <div class="notify-ch-top">
              ${reviewSceneIcon}
              <div class="notify-ch-meta">
                <div class="notify-ch-name">${esc(reviewScene.name)}</div>
                <div class="notify-ch-type">${esc(reviewScene.short)}</div>
              </div>
              <button type="button" class="btn ai-small-button ai-scene-config-btn" id="aiEditReviewScene" data-ai-scene="review_sentiment">配置</button>
            </div>
            <div class="ai-ch-tags" id="aiReviewSceneTags">${reviewSceneTags()}</div>
            ${reviewFallbackHtml}
            ${reviewSceneSoftNote}
            <div class="notify-ch-foot">
              <span class="notify-status-dot ${reviewRuntime.ai_ready ? "on" : "pending"}">
                <i></i>${esc(reviewSceneStatusText)}
              </span>
              <span class="card-sub">review_sentiment</span>
            </div>
          </div>
        </div>
      </div>
      <div class="card ai-section" id="aiConfigView">
        <div class="card-header">
          <div>
            <div class="card-title">AI 渠道列表 <span class="badge green">本地加密存储</span></div>
            <div class="card-sub">每个渠道可维护多个可用模型并指定 1 个默认模型；拖拽卡片可调整全局优先级</div>
          </div>
          <div class="toolbar">
            <span class="badge ai-engine-status ${defaultActive ? "green" : "amber"}">
              ${defaultActive
                ? "当前全局默认：" + esc(defaultName + " · ★ " + (defaultRuntime.effective_model || normalizeProviderModels(selectedDefault?.config).defaultModel))
                : selectedDefault && defaultRuntime.ai_ready
                  ? "已停用（兜底：" + esc(selectedDefault.name) + "）"
                  : "未配置可用渠道"}
            </span>
            <button type="button" class="btn btn-primary ai-small-button" data-ai-add>+ 新增渠道</button>
          </div>
        </div>
        <div class="ai-instance-grid">
          ${instances.map(card).join("")}
          <button type="button" class="ai-add-card" data-ai-add><span aria-hidden="true">+</span> 添加 AI 渠道</button>
        </div>
        <div class="toolbar ai-card-actions">
          <div class="toolbar">
            <button type="button" class="btn btn-primary" id="aiDefaultTest" ${defaultRuntime.ai_ready ? "" : "disabled"}>测试默认连通</button>
            <button type="button" class="btn notify-add-btn" data-ai-add aria-label="添加 AI 渠道">+</button>
          </div>
          <span class="card-sub">拖拽卡片可调顺位，默认自动按顺序回退可用渠道</span>
        </div>
        <div id="aiDefaultTestResult" class="ai-test-result hidden" role="status"></div>
      </div>
      <details class="card ai-details-card" id="aiLastTest"></details>
      <details class="card ai-details-card">
        <summary class="ai-details-summary">
          <span class="ai-details-arrow" aria-hidden="true">›</span>
          <span class="ai-details-label">
            <strong>安全保护说明</strong>
            <span class="card-sub">本地加密存储 · 永不回显明文 · 防 SSRF</span>
          </span>
          ${info.password_protected
            ? '<span class="badge green">已开启访问密码保护</span>'
            : '<span class="badge amber">未开启访问密码保护</span>'}
        </summary>
        <ol class="ai-details-body card-sub">
          <li><strong>本地加密落库。</strong> API Key 使用本机独立密钥文件 <code>data/.ai_secret.key</code>（权限 <code>0600</code>）经 Encrypt-then-MAC 加密后写入 SQLite。</li>
          <li><strong>永不回显明文。</strong> 接口仅显示密钥掩码，异常信息自动脱敏。修改配置时输入框留空会沿用已有密钥。</li>
          <li><strong>防 SSRF 与令牌防泄漏。</strong> 公网自定义地址强制 HTTPS，禁止访问云元数据与保留链路地址，请求禁用重定向。切换自定义域名时须重填或清除密钥。</li>
        </ol>
      </details>
      <div id="aiModalRoot"></div>`;
    renderLastTest(info.last_test);

    const modalRoot = $("aiModalRoot");
    const openModal = ({ title, icon = "", note = "", body, foot = "", size = "", trigger = document.activeElement }) => {
      dismissAiModal?.();
      modalRoot.innerHTML = `
        <div class="notify-modal-backdrop ai-modal-backdrop">
          <div class="notify-modal ai-modal ${size}" role="dialog" aria-modal="true" aria-labelledby="aiModalTitle">
            <div class="notify-modal-head">
              <div class="ai-modal-heading">${icon}<div>
                <div class="card-title" id="aiModalTitle">${esc(title)}</div>
                ${note ? '<div class="card-sub">' + esc(note) + '</div>' : ""}
              </div></div>
              <button type="button" class="btn btn-ghost" data-ai-close>关闭</button>
            </div>
            <div class="notify-modal-body">${body}</div>
            ${foot ? '<div class="notify-modal-foot">' + foot + '</div>' : ""}
          </div>
        </div>`;
      const modal = modalRoot.firstElementChild;
      const dismiss = () => {
        document.removeEventListener("keydown", onKey);
        modal.remove();
        if (dismissAiModal === dismiss) dismissAiModal = null;
        if (trigger?.isConnected) trigger.focus();
      };
      const onKey = (event) => {
        if (event.key === "Escape") {
          event.preventDefault();
          dismiss();
        } else if (event.key === "Tab") {
          const focusable = Array.from(modal.querySelectorAll("button, input, select, textarea"))
            .filter((element) => !element.disabled && element.getClientRects().length);
          const first = focusable[0];
          const last = focusable[focusable.length - 1];
          if (event.shiftKey && document.activeElement === first) {
            event.preventDefault();
            last?.focus();
          } else if (!event.shiftKey && document.activeElement === last) {
            event.preventDefault();
            first?.focus();
          }
        }
      };
      dismissAiModal = dismiss;
      document.addEventListener("keydown", onKey);
      modal.addEventListener("click", (event) => {
        if (event.target === modal || event.target.closest?.("[data-ai-close]")) dismiss();
      });
      modal.querySelectorAll("[data-ai-close]").forEach((btn) => {
        btn.addEventListener("click", (event) => {
          event.stopPropagation?.();
          dismiss();
        });
      });
      (modal.querySelector(".notify-modal-body input, .notify-modal-body select, .notify-modal-body button")
        || modal.querySelector("[data-ai-close]"))?.focus();
      return modal;
    };

    const showResult = (element, ok, message) => {
      if (!element) return;
      element.textContent = message;
      element.className = "ai-test-result " + (ok ? "ok" : "error");
    };
    const checkConnection = async (payload, result, opts = {}) => {
      try {
        const res = await postJson("/api/ai/test", payload);
        showResult(result, true, formatTestSuccess(res, opts));
        if (modalRoot.isConnected) renderLastTest(res);
      } catch (err) {
        showResult(result, false, "测试失败 · " + err.message);
        try {
          const current = await api("/api/ai/config");
          if (modalRoot.isConnected) renderLastTest(current.last_test);
        } catch { /* Keep the displayed test error if the status refresh fails. */ }
      }
    };
    const runButton = async (button, operation) => {
      if (button) button.disabled = true;
      try { await operation(); }
      finally { if (button) button.disabled = false; }
    };
    let savingInstances = false;
    const saveConfig = async (payload, modal = null) => {
      const updatesInstances = Boolean(payload.provider_instances);
      if (updatesInstances && savingInstances) throw new Error("正在保存模型接入实例，请稍候");
      if (updatesInstances) savingInstances = true;
      try {
        await postJson("/api/ai/config", payload);
        state.titleAiReportKey = null;
        if (modal?.isConnected) dismissAiModal?.();
        if (modalRoot.isConnected) await renderAiConfig();
      } finally {
        if (updatesInstances) savingInstances = false;
      }
    };

    const sceneNameById = (sceneId) => {
      if (sceneId === "title_search") return scene.name || "标题与市场分析";
      if (sceneId === "review_sentiment") return reviewScene.name || "评价情感严格判定";
      return info.scenes_meta?.[sceneId]?.name || sceneId;
    };

    const buildConflictResetPayload = (nextInstances, conflicts) => {
      const nextSceneModels = { ...(cfg.scene_models || {}) };
      for (const conflict of (Array.isArray(conflicts) ? conflicts : [])) {
        const sid = String(conflict?.scene || conflict?.scene_id || "").trim();
        if (sid) nextSceneModels[sid] = "";
      }
      return {
        provider_instances: nextInstances,
        scene_models: nextSceneModels,
      };
    };

    const renderConflictItemsHtml = (conflicts) => (Array.isArray(conflicts) ? conflicts : []).map((conflict) => {
      const sid = String(conflict?.scene || conflict?.scene_id || "").trim();
      const sName = conflict?.scene_label || conflict?.scene_name || sceneNameById(sid);
      const modelName = conflict?.model || conflict?.requested_model || "";
      return `<li><strong>${esc(sName)}</strong>${modelName ? `：正在独立指定 <code>${esc(modelName)}</code>` : "：正在使用待移除模型"}</li>`;
    }).join("");

    const openModelInUseConflictModal = ({ conflicts, nextInstances, trigger }) => {
      const modal = openModal({
        title: "存在业务场景正在使用该模型",
        size: "ai-modal-compact",
        trigger,
        body: `
          <div class="ai-conflict-box">
            <div class="ai-conflict-title">以下业务场景正在独立指定待移除的模型，直接保存会导致模型失效：</div>
            <ul class="ai-conflict-list">${renderConflictItemsHtml(conflicts)}</ul>
            <div class="card-sub">可一键将受影响场景切回「跟随渠道默认」后自动保存，或取消本次操作。</div>
          </div>
          <div id="mAiConflictModalResult" class="ai-test-result hidden" role="status"></div>`,
        foot: '<button type="button" class="btn btn-ghost" data-ai-close>取消</button>'
          + '<button type="button" class="btn btn-primary" id="mAiConflictModalResolve">将受影响场景切回「跟随渠道默认」并保存</button>',
      });
      const resolveBtn = modal.querySelector("#mAiConflictModalResolve");
      const resultEl = modal.querySelector("#mAiConflictModalResult");
      resolveBtn?.addEventListener("click", () => {
        runButton(resolveBtn, async () => {
          try {
            await saveConfig(buildConflictResetPayload(nextInstances, conflicts), modal);
          } catch (err) {
            showResult(resultEl, false, "保存失败 · " + err.message);
          }
        });
      });
    };

    const getSceneUsageMapForInstance = (instId) => {
      const usage = new Map();
      const addUsage = (modelName, label) => {
        const m = String(modelName || "").trim();
        if (!m) return;
        if (!usage.has(m)) usage.set(m, []);
        if (!usage.get(m).includes(label)) usage.get(m).push(label);
      };
      const effectiveTitleInstId = sceneBinding?.id || selectedDefault?.id || "";
      if (effectiveTitleInstId === instId && titleModelOverride) {
        addUsage(titleModelOverride, "标题分析在用");
      }
      if (reviewBindingId === instId && reviewModelOverride) {
        addUsage(reviewModelOverride, "评价在用");
      }
      return usage;
    };

    function openInstanceEditor(inst, trigger, isNew = false) {
      const c = inst.config || {};
      const kind = inst.type;
      const deepseek = kind === "deepseek";
      const initialNorm = normalizeProviderModels(c);
      let draftModels = [...initialNorm.models];
      let draftDefaultModel = initialNorm.defaultModel;
      let fetchedCandidates = [];
      let pendingRemoveDefault = false;
      let pendingConflict = null;
      const sceneUsageMap = getSceneUsageMapForInstance(inst.id);

      const modal = openModal({
        title: (isNew ? "新建" : "配置") + " " + (providers[kind]?.name || kind),
        icon: providerIcon(kind),
        note: `接口协议：${providers[kind]?.name || kind} · 可配置多个模型并指定 1 个渠道默认模型`,
        trigger,
        body: `
          <div class="ai-instance-basics">
            ${field("渠道显示名称", '<input class="input" id="mAiName" maxlength="60" value="' + esc(inst.name) + '" />')}
            <div class="toolbar">
              <label class="toggle-chip"><input type="checkbox" id="mAiEnabled" ${check(inst.enabled)} /> 启用此渠道</label>
              <label class="toggle-chip"><input type="checkbox" id="mAiDefault" ${check(inst === instances[0] || !instances.length)} /> 设为全局默认渠道</label>
            </div>
          </div>
          ${field("API Base URL",
            '<input class="input" id="mAiUrl" type="url" value="' + esc(c.base_url || "") + '" ' + (deepseek ? 'readonly' : 'placeholder="https://网关地址/v1"') + ' />',
            deepseek ? "" : "公网强制 HTTPS，本机／局域网私有 IP 允许 HTTP。")}
          <div class="ai-modal-field">
            <div class="ai-field-toolbar">
              <div class="ai-field-label">
                <label for="mAiKey">API Key</label>
                ${c.has_api_key ? '<span class="badge green ai-key-mask" id="mAiKeyStatus">' + esc(c.api_key_masked) + '</span>' : ''}
              </div>
              ${c.has_api_key ? '<button type="button" class="btn btn-ghost ai-small-button" id="mAiClearKey" aria-pressed="false">清除密钥</button>' : ''}
            </div>
            <input class="input" id="mAiKey" type="password" autocomplete="new-password" placeholder="${c.has_api_key ? '留空沿用已保存密钥' : '请输入 API Key'}" />
          </div>
          <section class="ai-models-manager" aria-labelledby="mAiModelsHeading">
            <div class="ai-field-toolbar">
              <strong id="mAiModelsHeading">可用模型列表（至少 1 个，必有 1 个默认）</strong>
              <span class="badge" id="mAiModelsCount">共 ${draftModels.length} 个</span>
            </div>
            <div class="ai-model-add-bar">
              <input class="input" id="mAiModelInput" aria-label="输入模型 ID" maxlength="128" placeholder="输入模型 ID，回车或点 + 添加" />
              <button type="button" class="btn" id="mAiAddModelBtn">+ 添加</button>
              <button type="button" class="btn btn-ghost" id="mAiFetchModels">拉取接口模型</button>
            </div>
            <div id="mAiModelHint" class="card-sub ai-model-hint hidden" role="status"></div>
            <div id="mAiFetchedModelsBox" class="ai-fetched-box hidden"></div>
            <div id="mAiModelList" class="ai-model-list"></div>
            <div id="mAiDefaultRemoveBox" class="ai-default-remove-box hidden"></div>
          </section>
          <div class="ai-modal-columns${deepseek ? "" : " ai-modal-columns-single"}">
            ${deepseek ? field("思考模式", '<select class="input" id="mAiThinking"><option value="enabled">开启</option><option value="disabled">关闭</option></select>') : ""}
            ${deepseek ? field("思考强度", '<select class="input" id="mAiEffort"><option>low</option><option>high</option><option>max</option></select>') : ""}
            ${field("超时时间（秒）", '<input class="input" id="mAiTimeout" type="number" min="5" max="120" step="1" required value="' + esc(c.timeout_sec ?? 30) + '" />')}
          </div>
          <div id="mAiConflictBox" class="ai-conflict-box hidden" role="alert"></div>
          <div id="mAiTestResult" class="ai-test-result hidden" role="status"></div>`,
        foot: '<button type="button" class="btn btn-ghost" id="mAiTest">测试默认模型连通</button>'
          + '<button type="button" class="btn btn-ghost" data-ai-close>取消</button>'
          + '<button type="button" class="btn btn-primary" id="mAiSave">保存渠道</button>',
      });
      const get = (id) => modal.querySelector("#" + id);
      const key = get("mAiKey");
      const modelInput = get("mAiModelInput");
      const addModelBtn = get("mAiAddModelBtn");
      const modelHintEl = get("mAiModelHint");
      const modelListEl = get("mAiModelList");
      const modelsCountEl = get("mAiModelsCount");
      const fetchedBoxEl = get("mAiFetchedModelsBox");
      const defaultRemoveBoxEl = get("mAiDefaultRemoveBox");
      const conflictBoxEl = get("mAiConflictBox");
      const result = get("mAiTestResult");
      const timeout = get("mAiTimeout");
      const checkTimeoutValid = () => (typeof timeout?.reportValidity === "function" ? timeout.reportValidity() : true);

      [get("mAiEnabled"), get("mAiDefault")].forEach((checkbox) => {
        const chip = checkbox?.closest?.(".toggle-chip");
        const syncCheckedState = () => chip?.classList?.toggle("active", checkbox.checked);
        checkbox?.addEventListener("change", syncCheckedState);
        syncCheckedState();
      });

      let clear = false;
      const showModelHint = (msg = "", tone = "") => {
        if (!modelHintEl) return;
        if (!msg) {
          modelHintEl.textContent = "";
          modelHintEl.className = "card-sub ai-model-hint hidden";
          return;
        }
        modelHintEl.textContent = msg;
        modelHintEl.className = "card-sub ai-model-hint" + (tone ? " " + tone : "");
      };

      const clearConflictBox = () => {
        pendingConflict = null;
        if (conflictBoxEl) {
          conflictBoxEl.innerHTML = "";
          conflictBoxEl.className = "ai-conflict-box hidden";
        }
      };

      const renderDefaultRemovePrompt = () => {
        if (!defaultRemoveBoxEl) return;
        const candidates = draftModels.filter((m) => m !== draftDefaultModel);
        if (!pendingRemoveDefault || !candidates.length) {
          pendingRemoveDefault = false;
          defaultRemoveBoxEl.innerHTML = "";
          defaultRemoveBoxEl.className = "ai-default-remove-box hidden";
          return;
        }
        defaultRemoveBoxEl.className = "ai-default-remove-box";
        defaultRemoveBoxEl.innerHTML = `
          <div class="ai-default-remove-text">
            不能直接移除当前默认模型 <strong>${esc(draftDefaultModel)}</strong>，请先指定新的默认模型：
          </div>
          <div class="ai-default-remove-controls">
            <select class="input" id="mAiReplacementDefaultSelect" aria-label="选择新的默认模型">
              ${candidates.map((m) => `<option value="${esc(m)}">${esc(m)}</option>`).join("")}
            </select>
            <button type="button" class="btn btn-primary ai-small-button" id="mAiConfirmReplaceDefault">设为默认并移除</button>
            <button type="button" class="btn btn-ghost ai-small-button" id="mAiCancelReplaceDefault">取消</button>
          </div>`;
        defaultRemoveBoxEl.querySelector("#mAiConfirmReplaceDefault")?.addEventListener("click", () => {
          const replacement = defaultRemoveBoxEl.querySelector("#mAiReplacementDefaultSelect")?.value || candidates[0];
          const oldDefault = draftDefaultModel;
          draftModels = draftModels.filter((m) => m !== oldDefault);
          draftDefaultModel = replacement;
          pendingRemoveDefault = false;
          clearConflictBox();
          showModelHint(`已将「${replacement}」设为默认并移除「${oldDefault}」`, "ok");
          renderDraftModels();
        });
        defaultRemoveBoxEl.querySelector("#mAiCancelReplaceDefault")?.addEventListener("click", () => {
          pendingRemoveDefault = false;
          renderDefaultRemovePrompt();
        });
      };

      const renderFetchedCandidates = () => {
        if (!fetchedBoxEl) return;
        if (!fetchedCandidates.length) {
          fetchedBoxEl.innerHTML = "";
          fetchedBoxEl.className = "ai-fetched-box hidden";
          return;
        }
        const existingSet = new Set(draftModels);
        const newCount = fetchedCandidates.filter((id) => !existingSet.has(id)).length;
        fetchedBoxEl.className = "ai-fetched-box";
        fetchedBoxEl.innerHTML = `
          <div class="ai-fetched-head">
            <span>接口返回模型候选（共 ${fetchedCandidates.length} 个，可导入 ${newCount} 个）</span>
            <div class="toolbar">
              <button type="button" class="btn btn-ghost ai-small-button" id="mAiSelectAllFetched">全选未导入</button>
              <button type="button" class="btn btn-primary ai-small-button" id="mAiImportModelsBtn">导入所选模型</button>
              <button type="button" class="btn btn-ghost ai-small-button" id="mAiCloseFetchedBtn">收起</button>
            </div>
          </div>
          <div class="ai-fetched-list">
            ${fetchedCandidates.map((id) => {
              const alreadyAdded = existingSet.has(id);
              return `
                <label class="ai-fetched-item${alreadyAdded ? " is-added" : ""}">
                  <input type="checkbox" name="aiFetchedModel" value="${esc(id)}" ${alreadyAdded ? "checked disabled" : ""} />
                  <span class="ai-fetched-name">${esc(id)}</span>
                  ${alreadyAdded ? '<span class="badge">已添加</span>' : ""}
                </label>`;
            }).join("")}
          </div>`;
        fetchedBoxEl.querySelector("#mAiSelectAllFetched")?.addEventListener("click", () => {
          fetchedBoxEl.querySelectorAll('input[name="aiFetchedModel"]').forEach((chk) => {
            if (!chk.disabled) chk.checked = true;
          });
        });
        fetchedBoxEl.querySelector("#mAiImportModelsBtn")?.addEventListener("click", () => {
          const picked = Array.from(fetchedBoxEl.querySelectorAll('input[name="aiFetchedModel"]'))
            .filter((chk) => chk.checked && !chk.disabled)
            .map((chk) => String(chk.value || "").trim())
            .filter(Boolean);
          if (!picked.length) {
            showModelHint("请先勾选要导入的候选模型", "warn");
            return;
          }
          let added = 0;
          for (const id of picked) {
            if (!draftModels.includes(id)) {
              draftModels.push(id);
              added += 1;
            }
          }
          if (!draftDefaultModel && draftModels.length) draftDefaultModel = draftModels[0];
          clearConflictBox();
          showModelHint(`已导入 ${added} 个模型到草稿，点击「保存渠道」生效`, "ok");
          renderDraftModels();
          renderFetchedCandidates();
        });
        fetchedBoxEl.querySelector("#mAiCloseFetchedBtn")?.addEventListener("click", () => {
          fetchedCandidates = [];
          renderFetchedCandidates();
        });
      };

      const renderDraftModels = () => {
        if (modelsCountEl) modelsCountEl.textContent = `共 ${draftModels.length} 个`;
        if (!modelListEl) return;
        if (!draftModels.length) {
          modelListEl.innerHTML = `<div class="ai-model-empty">暂未添加模型，请手动输入或拉取接口模型（至少保留 1 个）</div>`;
          renderDefaultRemovePrompt();
          return;
        }
        if (!draftDefaultModel || !draftModels.includes(draftDefaultModel)) {
          draftDefaultModel = draftModels[0];
        }
        const canRemove = draftModels.length > 1;
        modelListEl.innerHTML = draftModels.map((m) => {
          const isDef = m === draftDefaultModel;
          const usages = sceneUsageMap.get(m) || [];
          return `
            <div class="ai-model-row${isDef ? " is-default" : ""}" data-ai-model-row="${esc(m)}">
              <div class="ai-model-row-main">
                <button type="button" class="ai-model-star-btn${isDef ? " is-default" : ""}" data-ai-set-default="${esc(m)}"
                  aria-pressed="${isDef ? "true" : "false"}" title="${isDef ? "当前默认模型" : "设为默认模型"}">
                  ${isDef ? "● ★" : "○"}
                </button>
                <span class="ai-model-name">${esc(m)}</span>
                ${isDef ? '<span class="badge ai-default-pill">默认模型</span>' : ""}
                ${usages.map((u) => `<span class="badge amber">${esc(u)}</span>`).join("")}
              </div>
              <div class="ai-model-row-actions">
                ${isDef ? "" : `<button type="button" class="btn btn-ghost ai-small-button" data-ai-set-default="${esc(m)}">设为默认</button>`}
                <button type="button" class="btn btn-ghost ai-small-button ai-model-remove-btn" data-ai-remove-model="${esc(m)}"
                  ${canRemove ? "" : 'disabled title="至少保留 1 个可用模型"'}>× 移除</button>
              </div>
            </div>`;
        }).join("");

        modelListEl.querySelectorAll("[data-ai-set-default]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const target = btn.dataset.aiSetDefault;
            if (!target || target === draftDefaultModel) return;
            draftDefaultModel = target;
            pendingRemoveDefault = false;
            showModelHint(`已将「${target}」设为渠道默认模型（点击保存生效）`, "ok");
            renderDraftModels();
          });
        });

        modelListEl.querySelectorAll("[data-ai-remove-model]").forEach((btn) => {
          btn.addEventListener("click", () => {
            if (draftModels.length <= 1) return;
            const target = btn.dataset.aiRemoveModel;
            if (!target) return;
            if (target === draftDefaultModel) {
              pendingRemoveDefault = true;
              showModelHint("无法直接移除当前默认模型，请在下方指定新默认模型后再移除", "warn");
              renderDefaultRemovePrompt();
              return;
            }
            draftModels = draftModels.filter((m) => m !== target);
            pendingRemoveDefault = false;
            clearConflictBox();
            showModelHint(`已从草稿移除「${target}」`, "");
            renderDraftModels();
            if (fetchedCandidates.length) renderFetchedCandidates();
          });
        });

        renderDefaultRemovePrompt();
      };

      const addDraftModelFromInput = () => {
        const val = String(modelInput?.value || "").trim();
        if (!val) {
          showModelHint("请输入模型 ID 后再添加", "warn");
          return;
        }
        if (draftModels.includes(val)) {
          showModelHint(`模型「${val}」已在列表中，无需重复添加`, "warn");
          if (modelInput) modelInput.value = "";
          return;
        }
        draftModels.push(val);
        if (!draftDefaultModel) draftDefaultModel = val;
        if (modelInput) modelInput.value = "";
        clearConflictBox();
        showModelHint(`已添加模型「${val}」到草稿`, "ok");
        renderDraftModels();
        if (fetchedCandidates.length) renderFetchedCandidates();
      };

      addModelBtn?.addEventListener("click", addDraftModelFromInput);
      modelInput?.addEventListener("keydown", (event) => {
        if (event.key === "Enter") {
          event.preventDefault?.();
          addDraftModelFromInput();
        }
      });

      renderDraftModels();

      if (deepseek) {
        const thinking = get("mAiThinking");
        const effort = get("mAiEffort");
        if (thinking) thinking.value = c.thinking_mode || "enabled";
        if (effort) effort.value = c.reasoning_effort || "high";
        const updateThinking = () => { if (effort && thinking) effort.disabled = thinking.value === "disabled"; };
        thinking?.addEventListener("change", updateThinking);
        updateThinking();
      }
      get("mAiClearKey")?.addEventListener("click", (event) => {
        clear = !clear;
        if (key) key.disabled = clear;
        if (event.currentTarget) {
          event.currentTarget.textContent = clear ? "撤销清除" : "清除密钥";
          event.currentTarget.setAttribute("aria-pressed", String(clear));
        }
        const status = get("mAiKeyStatus");
        if (status) {
          status.textContent = clear ? "待清除" : c.api_key_masked;
          status.classList.toggle("amber", clear);
          status.classList.toggle("green", !clear);
        }
      });

      const readConfig = () => {
        const normalized = normalizeProviderModels({ model: draftDefaultModel, models: draftModels });
        return {
          base_url: get("mAiUrl").value.trim(),
          model: normalized.defaultModel,
          models: normalized.models,
          timeout_sec: Number(timeout.value),
          ...(deepseek ? {
            thinking_mode: get("mAiThinking").value,
            reasoning_effort: get("mAiEffort").value,
          } : {}),
          ...(clear ? { clear_api_key: true } : { api_key: key.value.trim() }),
        };
      };
      const testPayload = () => ({
        provider: kind,
        instance_id: isNew ? "__new__" : inst.id,
        overrides: { ...readConfig(), ...(clear ? { ignore_saved_key: true } : {}) },
      });

      const renderInlineConflictBox = (conflicts, nextInstances) => {
        pendingConflict = { conflicts, nextInstances };
        if (!conflictBoxEl) return;
        conflictBoxEl.className = "ai-conflict-box";
        conflictBoxEl.innerHTML = `
          <div class="ai-conflict-title">⚠️ 以下业务场景正在独立指定待移除的模型，无法直接保存：</div>
          <ul class="ai-conflict-list">${renderConflictItemsHtml(conflicts)}</ul>
          <div class="ai-conflict-actions">
            <button type="button" class="btn btn-primary ai-small-button" id="mAiConflictResolveBtn">将受影响场景切回「跟随渠道默认」并保存</button>
            <button type="button" class="btn btn-ghost ai-small-button" id="mAiConflictCancelBtn">取消</button>
          </div>`;
        conflictBoxEl.querySelector("#mAiConflictResolveBtn")?.addEventListener("click", (ev) => runButton(ev.currentTarget, async () => {
          try {
            await saveConfig(buildConflictResetPayload(pendingConflict.nextInstances, pendingConflict.conflicts), modal);
          } catch (err) {
            showResult(result, false, "保存失败 · " + err.message);
          }
        }));
        conflictBoxEl.querySelector("#mAiConflictCancelBtn")?.addEventListener("click", () => {
          clearConflictBox();
        });
      };

      get("mAiTest").addEventListener("click", (event) => {
        if (!checkTimeoutValid()) return;
        if (!draftModels.length) {
          showResult(result, false, "请先至少添加 1 个可用模型后再测试连通");
          return;
        }
        runButton(event.currentTarget, () => checkConnection(testPayload(), result, {
          fallbackInstanceName: get("mAiName").value.trim() || providers[kind]?.name || kind,
          requestedModel: "",
        }));
      });
      get("mAiFetchModels").addEventListener("click", (event) => {
        if (!checkTimeoutValid()) return;
        return runButton(event.currentTarget, async () => {
          try {
            const res = await postJson("/api/ai/models", testPayload());
            const live = Array.isArray(res?.models)
              ? Array.from(new Set(res.models.map((m) => String(m ?? "").trim()).filter(Boolean)))
              : [];
            fetchedCandidates = live;
            renderFetchedCandidates();
            if (res?.source === "preset") {
              showResult(result, false, "未获取 DeepSeek 实时模型列表，已展示官方预设供勾选导入。");
            } else if (live.length) {
              showResult(result, true, `已拉取 ${live.length} 个候选模型，勾选后点「导入所选模型」加入草稿。`);
            } else {
              showResult(result, false, "接口未返回模型列表，现有草稿列表已保留，可手动输入模型 ID。");
            }
          } catch (err) {
            showResult(result, false, "拉取模型列表失败 · " + err.message + "（已有模型列表已保留）");
          }
        });
      });
      get("mAiSave").addEventListener("click", (event) => {
        if (!checkTimeoutValid()) return;
        clearConflictBox();
        if (!draftModels.length) {
          showResult(result, false, "保存失败 · 请至少添加 1 个可用模型");
          return;
        }
        return runButton(event.currentTarget, async () => {
          const next = {
            ...inst,
            name: get("mAiName").value.trim() || providers[kind]?.name || kind,
            enabled: get("mAiEnabled").checked,
            config: readConfig(),
          };
          const nextInstances = get("mAiDefault").checked
            ? [next, ...instances.filter((item) => item !== inst)]
            : isNew ? [...instances, next] : instances.map((item) => item === inst ? next : item);
          try {
            await saveConfig({ provider_instances: nextInstances }, modal);
          } catch (err) {
            if (err?.status === 409 && err?.code === "model_in_use") {
              const conflicts = Array.isArray(err.data?.conflicts) ? err.data.conflicts : [];
              renderInlineConflictBox(conflicts, nextInstances);
              showResult(result, false, "有业务场景正在使用被移除的模型，请确认是否切回「跟随渠道默认」");
            } else {
              showResult(result, false, "保存失败 · " + err.message);
            }
          }
        });
      });
    }

    const chooseInstanceType = (event) => {
      const trigger = event.currentTarget;
      const modal = openModal({
        title: "添加 AI 渠道",
        size: "ai-modal-compact",
        trigger,
        body: Object.entries(providers).map(([kind, provider]) => `
          <button type="button" class="notify-scene-card" data-ai-type="${esc(kind)}">
            ${providerIcon(kind)}
            <span class="notify-scene-info">
              <span class="notify-scene-title">${esc(provider.name)}</span>
              <span class="notify-scene-sub">${esc(provider.description)}</span>
            </span>
            <span class="notify-scene-arrow" aria-hidden="true">›</span>
          </button>`).join(""),
      });
      modal.querySelectorAll("[data-ai-type]").forEach((button) => {
        button.addEventListener("click", () => {
          const kind = button.dataset.aiType;
          const suffix = (typeof crypto !== "undefined" && crypto.getRandomValues)
            ? crypto.getRandomValues(new Uint32Array(1))[0].toString(16).padStart(8, "0")
            : Math.random().toString(16).slice(2, 10).padStart(8, "0");
          const config = kind === "deepseek"
            ? { base_url: "https://api.deepseek.com", model: "deepseek-flash", models: ["deepseek-flash"], timeout_sec: 60 }
            : { base_url: "", model: "", models: [], timeout_sec: 30 };
          openInstanceEditor({ id: kind + "_" + suffix, name: providers[kind].name, type: kind, enabled: true, config }, trigger, true);
        });
      });
    };
    root.querySelectorAll("[data-ai-add]").forEach((button) => button.addEventListener("click", chooseInstanceType));
    let draggedCard = null;
    let dropTarget = null;
    const highlightTarget = (element) => {
      dropTarget?.classList.remove("ai-ch-drop-target");
      dropTarget = element;
      dropTarget?.classList.add("ai-ch-drop-target");
    };
    const endDrag = () => {
      draggedCard?.classList.remove("ai-ch-dragging");
      draggedCard = null;
      highlightTarget(null);
    };
    const moveCard = async (inst, index) => {
      const reordered = instances.filter((item) => item !== inst);
      reordered.splice(index, 0, inst);
      try {
        await saveConfig({ provider_instances: reordered });
      } catch (err) { alert("排序保存失败 · " + err.message); }
    };
    root.querySelectorAll("[data-ai-edit]").forEach((element, index) => {
      const inst = instances[index];
      element.addEventListener("click", (event) => {
        if (!event.target?.closest?.(".ai-ch-actions") && !savingInstances) {
          const trigger = event.target?.closest?.("button") || element.querySelector(".ai-ch-edit");
          openInstanceEditor(inst, trigger);
        }
      });
      element.querySelector(".ai-ch-pin")?.addEventListener("click", (event) => {
        event.stopPropagation?.();
        if (!savingInstances) runButton(event.currentTarget, () => moveCard(inst, 0));
      });
      element.addEventListener("dragstart", (event) => {
        if (savingInstances || instances.length < 2 || event.target?.closest?.(".ai-ch-actions")) {
          event.preventDefault();
          return;
        }
        event.dataTransfer.effectAllowed = "move";
        event.dataTransfer.setData("text/plain", inst.id);
        draggedCard = element;
        element.classList.add("ai-ch-dragging");
      });
      element.addEventListener("dragover", (event) => {
        if (!draggedCard || draggedCard === element) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = "move";
        if (dropTarget !== element) highlightTarget(element);
      });
      element.addEventListener("dragleave", (event) => {
        if (dropTarget === element && !element.contains(event.relatedTarget)) highlightTarget(null);
      });
      element.addEventListener("drop", (event) => {
        if (!draggedCard || draggedCard === element) return;
        event.preventDefault();
        const dragged = instances.find((item) => item.id === draggedCard.dataset.aiEdit);
        endDrag();
        if (!savingInstances) moveCard(dragged, index);
      });
      element.addEventListener("dragend", endDrag);
      element.querySelector(".notify-ch-del")?.addEventListener("click", (event) => {
        event.stopPropagation?.();
        if (savingInstances) return;
        if (!confirm("删除「" + inst.name + "」？")) return;
        const remaining = instances.filter((item) => item !== inst);
        runButton(event.currentTarget, async () => {
          try {
            await saveConfig({ provider_instances: remaining });
          } catch (err) {
            if (err?.status === 409 && err?.code === "model_in_use") {
              openModelInUseConflictModal({
                conflicts: Array.isArray(err.data?.conflicts) ? err.data.conflicts : [],
                nextInstances: remaining,
                trigger: event.currentTarget,
              });
            } else {
              alert("删除失败 · " + err.message);
            }
          }
        });
      });
    });
    $("aiDefaultTest").addEventListener("click", (event) => {
      runButton(event.currentTarget, () => checkConnection(
        { instance_id: defaultRuntime.effective_instance_id, provider: defaultRuntime.effective_provider },
        $("aiDefaultTestResult"),
        { fallbackInstanceName: defaultName, requestedModel: "" },
      ));
    });

    const wireSceneModelSelect = ({
      bindingSelect,
      modelSelect,
      modelHintEl,
      testBtn,
      isReviewScene,
      initialModel,
    }) => {
      const resolveChannel = () => {
        const pickedId = String(bindingSelect?.value || "").trim();
        if (pickedId) return instances.find((inst) => inst.id === pickedId) || null;
        return isReviewScene ? null : selectedDefault;
      };
      const syncOptions = (candidateModel, { resetIfMissing = false } = {}) => {
        const channel = resolveChannel();
        let nextModel = String(candidateModel || "").trim();
        if (resetIfMissing) {
          if (!channel) {
            nextModel = "";
          } else {
            const { models } = normalizeProviderModels(channel.config || {});
            if (nextModel && !models.includes(nextModel)) nextModel = "";
          }
        }
        const vmModel = buildSceneModelSelectModel({
          channel,
          currentModel: nextModel,
          isReviewScene,
        });
        if (modelSelect) {
          modelSelect.innerHTML = vmModel.options
            .map((opt) => `<option value="${esc(opt.value)}"${opt.value === vmModel.selectedValue ? " selected" : ""}>${esc(opt.label)}</option>`)
            .join("");
          modelSelect.value = vmModel.selectedValue;
          modelSelect.disabled = vmModel.disabled;
        }
        if (modelHintEl) {
          if (vmModel.isLegacyCustom) {
            modelHintEl.textContent = "当前保存的是历史自定义模型，不在该渠道已配列表中，建议切换为「跟随渠道默认」或列表内模型";
            modelHintEl.className = "card-sub ai-model-hint warn";
          } else if (!channel && isReviewScene) {
            modelHintEl.textContent = "未选择渠道时无需指定模型，新评价文字将留在『待识别』";
            modelHintEl.className = "card-sub ai-model-hint";
          } else {
            modelHintEl.textContent = "不选时默认走「跟随渠道默认」，渠道切换默认模型后本场景自动生效";
            modelHintEl.className = "card-sub ai-model-hint";
          }
        }
        if (testBtn && isReviewScene) {
          testBtn.disabled = !channel;
        }
      };

      syncOptions(initialModel, { resetIfMissing: false });
      bindingSelect?.addEventListener("change", () => {
        syncOptions(modelSelect?.value || "", { resetIfMissing: true });
      });
      modelSelect?.addEventListener("change", () => {
        const channel = resolveChannel();
        if (!channel || !modelHintEl) return;
        const { models } = normalizeProviderModels(channel.config || {});
        const cur = String(modelSelect.value || "").trim();
        if (cur && !models.includes(cur)) {
          modelHintEl.textContent = "当前保存的是历史自定义模型，不在该渠道已配列表中，建议切换为「跟随渠道默认」或列表内模型";
          modelHintEl.className = "card-sub ai-model-hint warn";
        } else {
          modelHintEl.textContent = "不选时默认走「跟随渠道默认」，渠道切换默认模型后本场景自动生效";
          modelHintEl.className = "card-sub ai-model-hint";
        }
      });
      return { resolveChannel, syncOptions };
    };

    const openTitleSceneModal = (trigger) => {
      const modal = openModal({
        title: scene.name + " · 场景配置",
        icon: sceneIcon,
        note: "选择 AI 渠道、使用模型、投喂数据维度与分析规则",
        size: "ai-modal-wide",
        trigger,
        body: `
          <div class="ai-modal-columns ai-modal-columns-2">
            ${field("选择 AI 渠道",
              '<select class="input" id="mAiSceneBinding"><option value="">跟随全局默认渠道（当前：' + esc(defaultName) + '）</option>'
                + instances.map((inst) => '<option value="' + esc(inst.id) + '">' + esc(formatChannelOptionLabel(inst)) + '</option>').join("")
                + '</select>')}
            ${field("使用模型",
              '<select class="input" id="mAiSceneModel"></select>',
              '<span id="mAiSceneModelHint">不选时默认走「跟随渠道默认」</span>')}
          </div>
          ${field("额外竞品品牌过滤词（可选）", '<input class="input" id="mAiBrands" maxlength="2000" placeholder="逗号或空格分隔，避免生成竞品品牌" />')}
          <section class="ai-source-section" aria-labelledby="mAiSourceTitle">
            <div class="ai-field-toolbar">
              <strong id="mAiSourceTitle">投喂给 AI 的数据维度</strong>
              <span class="badge green" id="mAiSourceCount" aria-live="polite"></span>
            </div>
            <div class="card-sub">商品基础信息与当前标题始终自动传入；以下维度可自由增减（默认已勾选当前分析配置）：</div>
            <div class="ai-source-grid">
              ${sources.map((source) => `
                <label class="ai-source-chip">
                  <input type="checkbox" name="aiDataSource" value="${esc(source.id)}" aria-describedby="mAiSource-${esc(source.id)}" />
                  <span class="ai-source-name">${esc(source.name)}</span>
                  <span class="badge" aria-hidden="true">${source.group === "default" ? "默认" : "扩展"}</span>
                  <span class="card-sub ai-source-desc" id="mAiSource-${esc(source.id)}">${esc(source.desc)}</span>
                </label>`).join("")}
            </div>
          </section>
          ${field('AI 分析规则提示词（可按店铺习惯微调） <span class="badge" id="mAiSystemCount"></span>',
            '<textarea class="input ai-prompt-textarea" id="mAiSystemPrompt" rows="8" maxlength="16000" spellcheck="false"></textarea>',
            '生成参数（Temperature / 最大输出 Token）由系统自动匹配最佳值，无需手动调整。')}
          <div id="mAiSceneResult" class="ai-test-result hidden" role="status"></div>`,
        foot: '<button type="button" class="btn btn-ghost ai-reset-prompts" id="mAiReset">恢复默认设置</button>'
          + '<button type="button" class="btn btn-ghost" id="mAiTestScene">测试连通</button>'
          + '<button type="button" class="btn btn-ghost" data-ai-close>关闭</button>'
          + '<button type="button" class="btn btn-primary" id="mAiSaveScene">保存配置</button>',
      });
      const get = (id) => modal.querySelector("#" + id);
      const binding = get("mAiSceneBinding");
      const modelSelect = get("mAiSceneModel");
      const modelHintEl = get("mAiSceneModelHint");
      const testBtn = get("mAiTestScene");
      const result = get("mAiSceneResult");
      const brands = get("mAiBrands");
      const systemPrompt = get("mAiSystemPrompt");
      const sourceInputs = Array.from(modal.querySelectorAll('input[name="aiDataSource"]'));
      const selectedSources = () => sourceInputs.filter((input) => input.checked).map((input) => input.value);
      const countPrompt = () => { if (get("mAiSystemCount")) get("mAiSystemCount").textContent = fmtInt(systemPrompt.value.length) + " 字"; };
      const countSources = () => { if (get("mAiSourceCount")) get("mAiSourceCount").textContent = `已选 ${selectedSources().length} / ${sources.length} 项`; };
      const fill = (values) => {
        brands.value = values.title_search_brand_excludes || "";
        systemPrompt.value = values.title_search_system_prompt || "";
        const selected = new Set(values.title_search_data_sources);
        sourceInputs.forEach((input) => { input.checked = selected.has(input.value); });
        countPrompt();
        countSources();
      };
      binding.value = sceneBinding?.id || "";
      const { resolveChannel } = wireSceneModelSelect({
        bindingSelect: binding,
        modelSelect,
        modelHintEl,
        testBtn,
        isReviewScene: false,
        initialModel: titleModelOverride,
      });
      fill(prompt);
      systemPrompt.addEventListener("input", countPrompt);
      sourceInputs.forEach((input) => input.addEventListener("change", countSources));
      const resetButton = get("mAiReset");
      const saveButton = get("mAiSaveScene");
      testBtn?.addEventListener("click", () => {
        const ch = resolveChannel();
        const reqModel = String(modelSelect.value || "").trim();
        runButton(testBtn, () => checkConnection(
          { scene_id: "title_search", instance_id: binding.value, model: reqModel },
          result,
          { fallbackInstanceName: ch?.name || defaultName, requestedModel: reqModel },
        ));
      });
      resetButton.addEventListener("click", () => {
        if (!confirm("恢复默认提示词与默认投喂数据选项？")) return;
        runButton(resetButton, async () => {
          saveButton.disabled = true;
          try {
            const res = await postJson("/api/ai/config", { reset_prompts: true });
            state.titleAiReportKey = null;
            Object.assign(prompt, res.config.prompts);
            systemPromptCustomized = res.config.system_prompt_customized;
            if (modalRoot.isConnected && $("aiTitleSceneTags")) $("aiTitleSceneTags").innerHTML = sceneTags();
            fill(prompt);
            showResult(result, true, "已恢复默认提示词与默认投喂数据选项。");
          } catch (err) { showResult(result, false, "恢复失败 · " + err.message); }
          finally { saveButton.disabled = false; }
        });
      });
      saveButton.addEventListener("click", () => {
        runButton(saveButton, async () => {
          resetButton.disabled = true;
          try {
            const prompts = {
              title_search_brand_excludes: brands.value.trim(),
              title_search_system_prompt: systemPrompt.value.trim(),
              title_search_data_sources: selectedSources(),
            };
            await saveConfig({
              scene_bindings: { ...(cfg.scene_bindings || {}), title_search: binding.value },
              scene_models: { ...(cfg.scene_models || {}), title_search: String(modelSelect.value || "").trim() },
              prompts,
            }, modal);
          } catch (err) { showResult(result, false, "保存失败 · " + err.message); }
          finally { resetButton.disabled = false; }
        });
      });
    };

    const openReviewSceneModal = (trigger) => {
      const selectableInstances = instances.filter((inst) => inst.enabled || inst.id === reviewBinding?.id);
      const runtimeBannerClass = reviewRuntime.ai_ready
        ? "is-ready"
        : (reviewBinding ? "is-warn" : "is-unbound");
      const runtimeBannerText = reviewRuntime.ai_ready
        ? `当前已就绪：${reviewEffectiveInstance || "已绑定渠道"}${reviewEffectiveModel ? " · 模型：" + reviewEffectiveModel : ""}`
        : (reviewBinding
            ? `已绑定「${reviewBinding.name}」，但当前未就绪；未就绪前新评价文字将留在『待识别』供人工扫一眼通过`
            : "未绑定模型，新评价文字将留在『待识别』供人工扫一眼通过");
      const modal = openModal({
        title: reviewScene.name + " · 场景配置",
        icon: reviewSceneIcon,
        note: "用于评价的严格情感判定：发送评价文字、商品标题与本商品优劣势（图片/视频不发给 AI）；运营备注仅作背景，不改变买家明确不满、反讽或混合评价的判定。",
        size: "ai-modal-wide",
        trigger,
        body: `
          <div class="ai-runtime-banner ${runtimeBannerClass}" id="mAiReviewRuntimeStatus">
            <span class="badge ${reviewRuntime.ai_ready ? "green" : (reviewBinding ? "amber" : "blue")}">${reviewRuntime.ai_ready ? "已就绪" : (reviewBinding ? "待完善" : "未绑定")}</span>
            <span>${esc(runtimeBannerText)}</span>
          </div>
          <div class="ai-modal-columns ai-modal-columns-2">
            ${field("选择 AI 渠道",
              '<select class="input" id="mAiReviewBinding"><option value="">暂不绑定（评价留待识别）</option>'
                + selectableInstances.map((inst) => '<option value="' + esc(inst.id) + '">' + esc(formatChannelOptionLabel(inst)) + '</option>').join("")
                + '</select>',
              selectableInstances.length ? "仅列出已启用的 AI 渠道，保留「暂不绑定」选项" : "当前暂无已启用 AI 渠道，请先在下方添加并启用")}
            ${field("使用模型",
              '<select class="input" id="mAiReviewModel"></select>',
              '<span id="mAiReviewModelHint">不选时默认走「跟随渠道默认」</span>')}
          </div>
          ${field('补充示例 / 行业用语（可选，上限 2000 字） <span class="badge" id="mAiReviewNotesCount"></span>',
            '<textarea class="input ai-prompt-textarea" id="mAiReviewNotes" rows="6" maxlength="2000" spellcheck="false" placeholder="例如：本店主营女装，买家提到『略透』『偏小』『线头』等任何瑕疵均视为非正面"></textarea>',
            '核心硬规则与输出格式由系统锁死：只有 100% 纯正向无转折才算正面；此处仅用于补充本店行业用语或反例（上限 2000 字）')}
          <div id="mAiReviewSceneResult" class="ai-test-result hidden" role="status"></div>`,
        foot: '<button type="button" class="btn btn-ghost" id="mAiTestReviewScene">测试连通</button>'
          + '<button type="button" class="btn btn-ghost" data-ai-close>关闭</button>'
          + '<button type="button" class="btn btn-primary" id="mAiSaveReviewScene">保存配置</button>',
      });
      const get = (id) => modal.querySelector("#" + id);
      const binding = get("mAiReviewBinding");
      const modelSelect = get("mAiReviewModel");
      const modelHintEl = get("mAiReviewModelHint");
      const testBtn = get("mAiTestReviewScene");
      const notes = get("mAiReviewNotes");
      const result = get("mAiReviewSceneResult");
      const saveButton = get("mAiSaveReviewScene");
      const countNotes = () => {
        const counter = get("mAiReviewNotesCount");
        if (counter) counter.textContent = `${fmtInt(notes.value.length)} / 2,000 字`;
      };
      binding.value = reviewBinding?.id || "";
      const { resolveChannel } = wireSceneModelSelect({
        bindingSelect: binding,
        modelSelect,
        modelHintEl,
        testBtn,
        isReviewScene: true,
        initialModel: reviewModelOverride,
      });
      notes.value = reviewNotes;
      countNotes();
      notes.addEventListener("input", countNotes);
      testBtn?.addEventListener("click", () => {
        if (!binding.value) {
          showResult(result, false, "请先选择 AI 渠道后再测试连通");
          return;
        }
        const ch = resolveChannel();
        const reqModel = String(modelSelect.value || "").trim();
        runButton(testBtn, () => checkConnection(
          { scene_id: "review_sentiment", instance_id: binding.value, model: reqModel },
          result,
          { fallbackInstanceName: ch?.name || "", requestedModel: reqModel },
        ));
      });
      saveButton.addEventListener("click", () => {
        runButton(saveButton, async () => {
          try {
            await saveConfig({
              scene_bindings: { ...(cfg.scene_bindings || {}), review_sentiment: binding.value },
              scene_models: { ...(cfg.scene_models || {}), review_sentiment: binding.value ? String(modelSelect.value || "").trim() : "" },
              prompts: { review_sentiment_notes: notes.value.trim() },
            }, modal);
          } catch (err) {
            showResult(result, false, "保存失败 · " + err.message);
          }
        });
      });
    };

    $("aiEditScene").addEventListener("click", (event) => {
      event.stopPropagation?.();
      openTitleSceneModal(event.currentTarget);
    });
    $("aiEditReviewScene").addEventListener("click", (event) => {
      event.stopPropagation?.();
      openReviewSceneModal(event.currentTarget);
    });
  }

  async function renderSettings() {
    const [sys, upd] = await Promise.all([
      api("/api/system/status"),
      api("/api/update/status"),
    ]);
    const auto = sys.autostart || {};
    const desk = sys.desktop_shortcut || {};
    const platLabel = sys.platform === "windows" ? "Windows" : sys.platform === "macos" ? "macOS" : (sys.platform || "未知");
    const isWin = sys.platform === "windows";
    const isMac = sys.platform === "macos";

    const autoBadge = auto.enabled
      ? (auto.matches_current_dir ? `<span class="badge green">已开启</span>` : `<span class="badge amber">指向旧目录</span>`)
      : `<span class="badge amber">未开启</span>`;

    const autostartCard = isWin ? `
      <div class="card">
        <div class="card-header">
          <div>
            <div class="card-title">开机自启检测（Windows） ${autoBadge}</div>
            <div class="card-sub">电脑重启登录后自动在后台静默拉起喵助理（无黑框，无需管理员权限）</div>
          </div>
          <div class="toolbar">
            <button class="btn" id="recheckSysBtn">重新检测</button>
            ${auto.supported ? `
              ${auto.enabled && auto.matches_current_dir
                ? `<button class="btn" id="disableAutostartBtn">关闭开机自启</button>`
                : `<button class="btn btn-primary" id="enableAutostartBtn">${auto.enabled ? "重新写入开机自启" : "一键添加开机自启"}</button>`}
            ` : ""}
          </div>
        </div>
        <div class="status-strip ${auto.enabled && auto.matches_current_dir ? "safe" : "warning"}">
          <span>${esc(auto.note || "")}</span>
        </div>
        <div class="settings-kv">
          <span>当前系统：<strong>Windows</strong></span>
          <span>服务进程 PID：<strong>${esc(sys.pid)}</strong></span>
          ${auto.path ? `<span>启动脚本：<code>${esc(auto.path)}</code></span>` : ""}
        </div>
      </div>` : `
      <div class="card">
        <div class="card-header">
          <div>
            <div class="card-title">运行环境（${esc(platLabel)}）</div>
            <div class="card-sub">${isMac ? "macOS 后台定时采集通过 launchd 管理；Windows 专属的开机自启与电源计划选项仅在 Windows 电脑显示" : "当前系统运行信息"}</div>
          </div>
          <button class="btn" id="recheckSysBtn">刷新状态</button>
        </div>
        <div class="settings-kv">
          <span>当前系统：<strong>${esc(platLabel)}</strong></span>
          <span>服务进程 PID：<strong>${esc(sys.pid)}</strong></span>
          ${isMac ? `<span>定时采集管理：<code>./scripts/miao.sh schedule status</code></span>` : ""}
        </div>
      </div>`;

    const desktopCard = desk.supported ? `
      <div class="card">
        <div class="card-header">
          <div>
            <div class="card-title">桌面快捷图标 ${desk.exists ? `<span class="badge green">已生成</span>` : `<span class="badge">未生成</span>`}</div>
            <div class="card-sub">在桌面生成带猫猫图标的一键启动入口：未启动时自动拉起服务并打开网页，已启动时直接打开网页</div>
          </div>
          <div class="toolbar">
            <button class="btn btn-primary" id="createDesktopShortcutBtn">${desk.exists ? "重新生成桌面图标" : "一键生成桌面图标"}</button>
            ${desk.exists ? `<button class="btn" id="removeDesktopShortcutBtn">移除桌面图标</button>` : ""}
          </div>
        </div>
        <div class="status-strip ${desk.exists ? "safe" : ""}">
          <span>${esc(desk.note || "")}</span>
        </div>
        ${desk.path ? `<div class="settings-kv"><span>图标位置：<code>${esc(desk.path)}</code></span></div>` : ""}
      </div>` : "";

    $("viewRoot").innerHTML = `
      ${desktopCard}
      ${autostartCard}

      <div class="card">
        <div class="card-header">
          <div>
            <div class="card-title">版本与自动更新</div>
            <div class="card-sub">自动更新仅替换代码文件，绝不覆盖本地 data/ 数据库与配置</div>
          </div>
          <div class="toolbar">
            <button class="btn btn-primary" id="settingsCheckUpdateBtn">立即检查更新</button>
          </div>
        </div>
        <div class="settings-kv">
          <span>当前版本：<strong>v${esc(upd.local_version || "0.0.0")}</strong></span>
          <span>更新仓库：<strong>${esc(upd.repo || "未配置")}</strong>（分支 ${esc(upd.branch || "main")}）</span>
        </div>
      </div>

      <div class="card danger-card">
        <div class="card-header">
          <div>
            <div class="card-title">关闭喵助理</div>
            <div class="card-sub">彻底停止喵助理的本地 Web 服务、保活进程及全部关联后台进程</div>
          </div>
          <button class="btn btn-danger" id="shutdownMiaoBtn">关闭喵助理</button>
        </div>
        <div class="mode-card-warn">
          <strong>注意：</strong>点击后将弹出二次确认。关闭后当前网页会断开连接，定时采集与系统保活也会停止；如需再次使用，请双击 <code>scripts\\miao.cmd</code>（Mac 运行 <code>./scripts/miao.sh start --open</code>）重新启动。
        </div>
      </div>`;

    $("recheckSysBtn")?.addEventListener("click", () => renderSettings());
    $("settingsCheckUpdateBtn")?.addEventListener("click", () => checkForUpdates(true));

    $("createDesktopShortcutBtn")?.addEventListener("click", async (e) => {
      e.target.disabled = true;
      e.target.textContent = "正在生成...";
      try {
        const res = await postJson("/api/system/desktop_shortcut", { enabled: true });
        showToast(res.message || "已生成桌面图标", "success");
        await renderSettings();
      } catch (err) {
        showToast("生成桌面图标失败：" + formatApiError(err), "error");
        await renderSettings();
      }
    });

    $("removeDesktopShortcutBtn")?.addEventListener("click", async (e) => {
      e.target.disabled = true;
      try {
        const res = await postJson("/api/system/desktop_shortcut", { enabled: false });
        showToast(res.message || "已移除桌面图标", "info");
        await renderSettings();
      } catch (err) {
        showToast("移除桌面图标失败：" + formatApiError(err), "error");
        await renderSettings();
      }
    });

    $("enableAutostartBtn")?.addEventListener("click", async (e) => {
      e.target.disabled = true;
      try {
        const res = await postJson("/api/system/autostart", { enabled: true });
        showToast(res.message || "已开启开机自启", "success");
        await renderSettings();
      } catch (err) {
        showToast("开启开机自启失败：" + formatApiError(err), "error");
        e.target.disabled = false;
      }
    });

    $("disableAutostartBtn")?.addEventListener("click", async (e) => {
      e.target.disabled = true;
      try {
        const res = await postJson("/api/system/autostart", { enabled: false });
        showToast(res.message || "已关闭开机自启", "info");
        await renderSettings();
      } catch (err) {
        showToast("关闭开机自启失败：" + formatApiError(err), "error");
        e.target.disabled = false;
      }
    });

    $("shutdownMiaoBtn")?.addEventListener("click", async (e) => {
      const ok = window.confirm(
        "⚠️ 确认关闭喵助理吗？\n\n" +
        "这将会：\n" +
        "1. 停止喵助理本地 Web 服务与全部关联进程\n" +
        "2. 释放进程级防休眠保活\n" +
        "3. 断开当前浏览器页面连接\n\n" +
        "（已采集的本地数据不会丢失，之后可重新双击 scripts\\miao.cmd 启动）"
      );
      if (!ok) return;
      e.target.disabled = true;
      e.target.textContent = "正在关闭...";
      try {
        await postJson("/api/system/shutdown", { confirm: true });
      } catch (_) {
        // Server may close connection immediately
      }
      $("viewRoot").innerHTML = `
        <div class="card">
          <div class="empty-state">
            <h2 style="margin:0 0 8px">🐱 喵助理已安全关闭</h2>
            <p style="margin:0 0 6px">所有喵助理后台服务与进程级保活均已停止，本地数据已安全保留。</p>
            <p style="margin:0">你可以直接关闭此浏览器标签页。如需再次使用，请重新运行 <code>scripts\\miao.cmd</code>（Mac 运行 <code>./scripts/miao.sh start --open</code>）。</p>
          </div>
        </div>`;
      hideToast();
    });
  }

  async function renderWatchedAds() {
    const mode = state.watchedAdsMode || "live"; // "live" | "day" | "history"
    const isLive = mode === "live";
    const isDay = mode === "day";
    const isHist = mode === "history";
    $("historyDateControls").classList.add("hidden");

    // Compute query start/end based on mode
    let reqStart = "";
    let reqEnd = "";
    if (isDay && state.watchedAdsDay) {
      reqStart = state.watchedAdsDay;
      reqEnd = state.watchedAdsDay;
    } else if (isHist && state.watchedAdsStart && state.watchedAdsEnd) {
      reqStart = state.watchedAdsStart;
      reqEnd = state.watchedAdsEnd;
    }

    const [data] = await Promise.all([
      api("/api/watched_campaigns", {
        shop: state.shop,
        start: reqStart,
        end: reqEnd,
        date: state.watchedAdsHourlyDate,
      }),
      fetchShopSources(),
    ]);

    const dailyDates = data.available_daily_dates || [];
    const latestDaily = dailyDates[0] || "";
    const oldestDaily = dailyDates[dailyDates.length - 1] || "";

    // Initialize default day / range on first entry and re-query if needed
    if (isDay && (!state.watchedAdsDay || !dailyDates.includes(state.watchedAdsDay)) && latestDaily) {
      state.watchedAdsDay = latestDaily;
      data = await api("/api/watched_campaigns", {
        shop: state.shop,
        start: latestDaily,
        end: latestDaily,
        date: state.watchedAdsHourlyDate,
      });
    } else if (isHist && (!state.watchedAdsStart || !state.watchedAdsEnd) && latestDaily) {
      const daysN = state.watchedAdsRangePreset === "all" ? dailyDates.length : Number(state.watchedAdsRangePreset || 7);
      const isoStart = state.watchedAdsRangePreset === "all"
        ? (oldestDaily || latestDaily)
        : shiftIsoDate(latestDaily, -Math.max(0, daysN - 1));
      state.watchedAdsStart = oldestDaily && isoStart < oldestDaily ? oldestDaily : isoStart;
      state.watchedAdsEnd = latestDaily;
      data = await api("/api/watched_campaigns", {
        shop: state.shop,
        start: state.watchedAdsStart,
        end: state.watchedAdsEnd,
        date: state.watchedAdsHourlyDate,
      });
    }

    const allItems = data.items || [];
    const hourlyDates = data.available_hourly_dates || [];
    if (!state.watchedAdsHourlyDate || !hourlyDates.includes(state.watchedAdsHourlyDate)) {
      state.watchedAdsHourlyDate = data.hourly_date || (hourlyDates[0] || "");
    }
    const sortState = state.sort.watched_ads || { key: isLive ? "live_spend" : "spend", dir: "desc" };

    // Always display ONE watched item at a time
    if (!state.watchedAdsItemId || !allItems.some((it) => it.item_id === state.watchedAdsItemId)) {
      const prefer = allItems.find((it) => it.item_id === state.hourlyFocusItemId) || allItems[0];
      state.watchedAdsItemId = prefer ? prefer.item_id : "";
    }
    const activeItem = allItems.find((it) => it.item_id === state.watchedAdsItemId) || null;

    const sortCampaignRows = (rows, key, dir) => {
      if (!key) return rows;
      return [...rows].sort((a, b) => {
        const av = a[key], bv = b[key];
        if (av === null || av === undefined || av === "") return 1;
        if (bv === null || bv === undefined || bv === "") return -1;
        const cmp = isNum(av) && isNum(bv) ? Number(av) - Number(bv) : String(av).localeCompare(String(bv), "zh-CN");
        return dir === "asc" ? cmp : -cmp;
      });
    };

    // 1. Top Product Switcher Cards
    const switcherHtml = `
      <div class="card" style="padding:12px 14px;">
        <div class="card-header" style="margin-bottom:10px;">
          <div>
            <div class="card-title">选择关注商品（共 ${allItems.length} 款）</div>
            <div class="card-sub">点击商品卡片切换下方「投放总览」与「小时粒度明细」</div>
          </div>
          <div class="toolbar">
            <button class="btn" id="waGotoWatchBtn">配置关注商品 (${allItems.length})</button>
          </div>
        </div>
        ${shopSourceBannerHtml(data.shop || state.shop, { compact: true })}
        ${allItems.length ? `<div class="watched-switcher-grid">
          ${allItems.map((it) => {
            const s = it.summary || {};
            const active = it.item_id === state.watchedAdsItemId;
            const cardSpend = isLive ? s.live_spend : s.spend;
            const cardRoi = isLive ? s.live_roi : s.roi;
            return `<button type="button" class="watched-switch-card ${active ? "active" : ""}" data-wa-pick-item="${esc(it.item_id)}">
              ${it.pict_url ? `<img class="item-thumb" src="${esc(it.pict_url)}" referrerpolicy="no-referrer" alt="" />` : ""}
              <div class="watched-switch-meta">
                <div class="watched-switch-title" title="${esc(it.title)}">★ ${it.alias ? `[${esc(it.alias)}] ` : ""}${esc(it.title)}</div>
                <div class="watched-switch-sub">
                  <span>${s.campaign_count || 0} 条计划</span>
                  <span>${isLive ? "今日" : (isDay ? state.watchedAdsDay.slice(5) : "区间")} <strong>${fmtCny(cardSpend, 2)}</strong> · ROI ${isNum(cardRoi) ? fmtNum(cardRoi, 2) : "—"}</span>
                </div>
              </div>
            </button>`;
          }).join("")}
        </div>` : `<div class="empty-state" style="padding:18px 0;">尚未配置关注商品，请点击「配置关注商品」添加。</div>`}
      </div>`;

    if (!activeItem) {
      $("viewRoot").innerHTML = `
        <div class="notice">${(data.warnings || []).map((w) => `<div>• ${esc(w)}</div>`).join("")}</div>
        ${switcherHtml}`;
      $("waGotoWatchBtn")?.addEventListener("click", gotoWatchedCards);
      bindShopSourceLinks($("viewRoot"));
      return;
    }

    // 2. Top-Middle: Campaign Overview for activeItem
    const s = activeItem.summary || {};
    const allCamps = activeItem.campaigns || [];
    const showAll = Boolean(state.watchedAdsShowAll);
    const isActiveOrTodaySpend = (c) => {
      if (isLive) return (isNum(c.live_spend) && Number(c.live_spend) > 0) || c.display_status === "start";
      if (isDay) return (isNum(c.spend) && Number(c.spend) > 0) || c.display_status === "start";
      return (isNum(c.spend) && Number(c.spend) > 0) || (isNum(c.live_spend) && Number(c.live_spend) > 0) || c.display_status === "start";
    };
    const getFilteredWaCamps = () => {
      const q = (state.watchedAdsSearch || "").toLowerCase();
      const curSort = state.sort.watched_ads || { key: isLive ? "live_spend" : "spend", dir: "desc" };
      return sortCampaignRows(
        allCamps.filter((c) => {
          if (!showAll && !isActiveOrTodaySpend(c)) return false;
          if (state.watchedAdsScene !== "all" && c.scene !== state.watchedAdsScene) return false;
          if (state.watchedAdsStatus !== "all" && (c.display_status || "unknown") !== state.watchedAdsStatus) return false;
          if (q && !(`${c.title} ${c.campaign_id} ${c.scene}`).toLowerCase().includes(q)) return false;
          return true;
        }),
        curSort.key,
        curSort.dir,
      );
    };

    const cols = isLive
      ? [
          { key: "title", label: "计划名称（点击看分时）" },
          { key: "scene", label: "场景" },
          { key: "display_status", label: "状态" },
          { key: "day_budget", label: "日预算", num: true },
          { key: "live_spend", label: "实时花费", num: true },
          { key: "live_impressions", label: "实时展现", num: true },
          { key: "live_clicks", label: "实时点击", num: true },
          { key: "live_ctr", label: "点击率", num: true },
          { key: "live_cpc", label: "PPC", num: true },
          { key: "live_carts", label: "实时加购", num: true },
          { key: "live_collects", label: "实时收藏", num: true },
          { key: "live_dir_orders", label: "直接成交(笔)", num: true },
          { key: "live_attributed", label: "实时归因成交", num: true },
          { key: "live_roi", label: "实时ROI", num: true },
          { key: "spend", label: "历史区间花费", num: true },
        ]
      : [
          { key: "title", label: "计划名称（点击看分时）" },
          { key: "scene", label: "场景" },
          { key: "display_status", label: "状态" },
          { key: "day_budget", label: "日预算", num: true },
          ...(isHist ? [{ key: "active_days", label: "有数天数", num: true }] : []),
          { key: "spend", label: isDay ? "当日花费" : "区间花费", num: true },
          { key: "impressions", label: "展现", num: true },
          { key: "clicks", label: "点击", num: true },
          { key: "ctr", label: "点击率", num: true },
          { key: "cpc", label: "PPC", num: true },
          { key: "carts", label: "加购", num: true },
          { key: "collects", label: "收藏", num: true },
          { key: "dir_orders", label: "直接成交(笔)", num: true },
          { key: "attributed_amount", label: "15日归因成交", num: true },
          { key: "roi", label: "广告ROI", num: true },
          { key: "live_spend", label: "今日实时花费", num: true },
        ];

    const sceneBadgeCls = (scene) => {
      const s = String(scene || "");
      if (s.includes("关键词")) return "blue";
      if (s.includes("人群")) return "amber";
      if (s.includes("全站")) return "green";
      return "";
    };

    const renderOverviewRow = (c) => {
      const spendVal = isLive ? c.live_spend : c.spend;
      const attrVal = isLive ? c.live_attributed : c.attributed_amount;
      const roiVal = validRoi(isLive ? c.live_roi : c.roi, spendVal, attrVal);
      const lowRoi = isNum(roiVal) && Number(spendVal) >= (isHist ? 500 : 100) && roiVal < 1.5;
      const roiHtml = lowRoi
        ? `<span class="badge red">${fmtNum(roiVal, 2)}</span>`
        : (isNum(roiVal) ? fmtNum(roiVal, 2) : "—");
      const selected = state.watchedAdsHourlyView === "by_plan" && state.watchedAdsHourlyPlanId === c.campaign_id;
      if (isLive) {
        return `<tr class="clickable ${selected ? "row-selected" : ""}" data-wa-pick-plan="${esc(c.campaign_id)}">
          <td><span class="cell-title" title="${esc(c.title)}">${esc(c.title)}</span><span class="sub-code">${esc(c.campaign_id)}</span></td>
          <td><span class="badge ${sceneBadgeCls(c.scene)}">${esc(c.scene || "—")}</span></td>
          <td><span class="badge ${c.display_status === "start" ? "green" : ""}">${esc(c.display_status || "—")}</span></td>
          <td class="num">${fmtCny(c.day_budget, 0)}</td>
          <td class="num"><strong>${fmtCny(c.live_spend, 2)}</strong></td>
          <td class="num">${fmtInt(c.live_impressions)}</td>
          <td class="num">${fmtInt(c.live_clicks)}</td>
          <td class="num">${fmtPct(c.live_ctr, 2)}</td>
          <td class="num">${fmtCny(c.live_cpc, 2)}</td>
          <td class="num">${fmtInt(c.live_carts)}</td>
          <td class="num">${fmtInt(c.live_collects)}</td>
          <td class="num">${fmtInt(c.live_dir_orders)}</td>
          <td class="num">${fmtCny(c.live_attributed, 2)}</td>
          <td class="num">${roiHtml}</td>
          <td class="num">${fmtCny(c.spend, 2)}</td>
        </tr>`;
      }
      return `<tr class="clickable ${selected ? "row-selected" : ""}" data-wa-pick-plan="${esc(c.campaign_id)}">
        <td><span class="cell-title" title="${esc(c.title)}">${esc(c.title)}</span><span class="sub-code">${esc(c.campaign_id)}</span></td>
        <td><span class="badge ${sceneBadgeCls(c.scene)}">${esc(c.scene || "—")}</span></td>
        <td><span class="badge ${c.display_status === "start" ? "green" : ""}">${esc(c.display_status || "—")}</span></td>
        <td class="num">${fmtCny(c.day_budget, 0)}</td>
        ${isHist ? `<td class="num">${fmtInt(c.active_days)}</td>` : ""}
        <td class="num"><strong>${fmtCny(c.spend, 2)}</strong></td>
        <td class="num">${fmtInt(c.impressions)}</td>
        <td class="num">${fmtInt(c.clicks)}</td>
        <td class="num">${fmtPct(c.ctr, 2)}</td>
        <td class="num">${fmtCny(c.cpc, 2)}</td>
        <td class="num">${fmtInt(c.carts)}</td>
        <td class="num">${fmtInt(c.collects)}</td>
        <td class="num">${fmtInt(c.dir_orders)}</td>
        <td class="num">${fmtCny(c.attributed_amount, 2)}</td>
        <td class="num">${roiHtml}</td>
        <td class="num">${fmtCny(c.live_spend, 2)}</td>
      </tr>`;
    };

    const sumSpend = isLive ? s.live_spend : s.spend;
    const sumClicks = isLive ? s.live_clicks : s.clicks;
    const sumCpc = isLive ? s.live_cpc : s.cpc;
    const sumCarts = isLive ? s.live_carts : s.carts;
    const sumAttr = isLive ? s.live_attributed : s.attributed_amount;
    const sumRoi = validRoi(isLive ? s.live_roi : s.roi, sumSpend, sumAttr);

    const sceneBadges = (activeItem.scenes || []).map((sc) => {
      const scSpend = isLive ? sc.live_spend : sc.spend;
      const scAttr = isLive ? sc.live_attributed : sc.attributed_amount;
      const scRoi = validRoi(isLive ? sc.live_roi : sc.roi, scSpend, scAttr);
      return `<span class="badge ${sceneBadgeCls(sc.scene)}">${esc(sc.scene)} (${sc.campaign_count}条) · ${fmtCny(scSpend, 2)} · ROI ${isNum(scRoi) ? fmtNum(scRoi, 2) : "—"}</span>`;
    }).join(" ");

    const buildWaTableHtml = () => {
      const curSort = state.sort.watched_ads || { key: isLive ? "live_spend" : "spend", dir: "desc" };
      const rows = getFilteredWaCamps();
      return `
        <table>
          <thead><tr>
            ${cols.map((c) => `<th class="sortable ${c.num ? "num" : ""}" data-wa-sort="${c.key}">${esc(c.label)}${curSort.key === c.key ? (curSort.dir === "asc" ? " ▲" : " ▼") : ""}</th>`).join("")}
          </tr></thead>
          <tbody>
            ${rows.map(renderOverviewRow).join("") || `<tr><td colspan="${cols.length}" class="empty-state">${allCamps.length ? "当前筛选条件下无匹配计划" : "该关注商品暂无关联万相台计划记录"}</td></tr>`}
          </tbody>
        </table>`;
    };

    const overviewHtml = `
      <div class="card">
        <div class="card-header">
          <div class="toolbar">
            <div class="preset-group" id="waScopeToggle">
              <button class="pill ${!showAll ? "active" : ""}" data-showall="0" title="默认仅显示当日有花费或开启状态的计划">有花费/开启中</button>
              <button class="pill ${showAll ? "active" : ""}" data-showall="1">展示全部计划 (${allCamps.length})</button>
            </div>
            <div class="preset-group" id="waModeToggle">
              <button class="pill ${isLive ? "active" : ""}" data-mode="live">今日实时</button>
              <button class="pill ${isDay ? "active" : ""}" data-mode="day">单日</button>
              <button class="pill ${isHist ? "active" : ""}" data-mode="history">历史区间</button>
            </div>
            ${isDay ? renderCalendarTrigger("waDayCal", state.watchedAdsDay) : ""}
            ${isHist ? `<div class="preset-group" id="waRangePresetToggle">
              <button class="pill ${state.watchedAdsRangePreset === "7" ? "active" : ""}" data-rp="7">近7天</button>
              <button class="pill ${state.watchedAdsRangePreset === "14" ? "active" : ""}" data-rp="14">近14天</button>
              <button class="pill ${state.watchedAdsRangePreset === "30" ? "active" : ""}" data-rp="30">近30天</button>
              <button class="pill ${state.watchedAdsRangePreset === "all" ? "active" : ""}" data-rp="all">全部</button>
            </div>
            <label class="date-input"><span>起</span><input type="date" id="waStartDate" value="${esc(state.watchedAdsStart)}" /></label>
            <label class="date-input"><span>止</span><input type="date" id="waEndDate" value="${esc(state.watchedAdsEnd)}" /></label>` : ""}
            <div class="preset-group" id="waSceneToggle">
              <button class="pill ${state.watchedAdsScene === "all" ? "active" : ""}" data-scene="all">全部</button>
              <button class="pill ${state.watchedAdsScene === "关键词推广" ? "active" : ""}" data-scene="关键词推广">关键词</button>
              <button class="pill ${state.watchedAdsScene === "精准人群推广" ? "active" : ""}" data-scene="精准人群推广">人群</button>
              <button class="pill ${state.watchedAdsScene === "货品全站推广" ? "active" : ""}" data-scene="货品全站推广">全站</button>
            </div>
            <select class="select" id="waStatusSelect">
              <option value="all" ${state.watchedAdsStatus === "all" ? "selected" : ""}>全部状态</option>
              <option value="start" ${state.watchedAdsStatus === "start" ? "selected" : ""}>投放中 (start)</option>
              <option value="pause" ${state.watchedAdsStatus === "pause" ? "selected" : ""}>已暂停 (pause)</option>
            </select>
            <input class="input" id="waSearchInput" value="${esc(state.watchedAdsSearch)}" placeholder="搜索计划名 / ID..." style="width:150px;" />
            <button class="btn" id="waDrawerBtn">30天/SKU</button>
          </div>
        </div>

        <div class="kpi-grid" style="margin-bottom:12px;">
          <div class="kpi-card">
            <div class="kpi-label"><span>${isLive ? "今日实时总花费" : (isDay ? "单日总花费" : "区间总花费")}</span></div>
            <div class="kpi-value">${fmtCny(sumSpend, 2)}</div>
            <div class="kpi-sub">${isLive ? `快照 ${esc(shortTs(data.latest_live_observed_at).slice(5))}` : (isDay ? `${esc(state.watchedAdsDay)} 日结` : `${esc(data.period.start_date)} ~ ${esc(data.period.end_date)}`)}</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label"><span>${isLive ? "实时点击 / PPC" : (isDay ? "单日点击 / PPC" : "区间点击 / PPC")}</span></div>
            <div class="kpi-value">${fmtInt(sumClicks)}</div>
            <div class="kpi-sub">平均 PPC ${fmtCny(sumCpc, 2)}</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label"><span>${isLive ? "实时加购" : (isDay ? "单日加购" : "区间加购")}</span></div>
            <div class="kpi-value">${fmtInt(sumCarts)}</div>
            <div class="kpi-sub">收藏 ${fmtInt(isLive ? s.live_collects : s.collects)} · 直接成交 ${fmtInt(isLive ? s.live_dir_orders : s.dir_orders)} 笔</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label"><span>${isLive ? "实时归因成交" : "15日归因成交"}</span></div>
            <div class="kpi-value">${fmtCny(sumAttr, 2)}</div>
            <div class="kpi-sub">综合 ROI ${isNum(sumRoi) ? fmtNum(sumRoi, 2) : "—"}</div>
          </div>
        </div>

        ${sceneBadges ? `<div class="toolbar" style="margin-bottom:10px;">${sceneBadges}</div>` : ""}

        <div class="table-wrap" id="waCampaignTableWrap" style="max-height:380px;">
          ${buildWaTableHtml()}
        </div>
      </div>`;

    // 3. Bottom: Hourly-Granularity Data for activeItem
    const hourlySlots = activeItem.hourly || [];
    const isDelta = state.watchedAdsHourlyMode === "delta";
    const hModeLabel = isDelta ? "小时增量" : "当日累计";
    const isByHour = state.watchedAdsHourlyView === "by_hour";

    // Build plan options appearing in this item's campaigns or hourly slots
    const planOptionsMap = new Map();
    allCamps.forEach((c) => planOptionsMap.set(c.campaign_id, { id: c.campaign_id, title: c.title, scene: c.scene }));
    hourlySlots.forEach((sl) => (sl.campaigns || []).forEach((c) => {
      if (!planOptionsMap.has(c.campaign_id)) planOptionsMap.set(c.campaign_id, { id: c.campaign_id, title: c.title, scene: c.scene });
    }));
    const planOptions = [...planOptionsMap.values()];
    if (state.watchedAdsHourlyPlanId !== "all" && !planOptionsMap.has(state.watchedAdsHourlyPlanId)) {
      state.watchedAdsHourlyPlanId = "all";
    }
    if (!state.watchedAdsHourlyHour || !hourlySlots.some((sl) => sl.hour === state.watchedAdsHourlyHour)) {
      state.watchedAdsHourlyHour = hourlySlots.length ? hourlySlots[hourlySlots.length - 1].hour : "";
    }

    let hourlyTableHtml = "";
    if (!hourlySlots.length) {
      hourlyTableHtml = `<div class="empty-state">日期 ${esc(state.watchedAdsHourlyDate || "—")} 暂无该商品的小时粒度投流快照，请切换上方日期。</div>`;
    } else if (!isByHour) {
      // View 1: By Plan across all hours (all plans summed OR single selected plan)
      const selPlan = state.watchedAdsHourlyPlanId === "all" ? null : planOptionsMap.get(state.watchedAdsHourlyPlanId);
      const getSlotBudget = (sl) => {
        if (!selPlan) return sl.day_budget;
        const found = (sl.campaigns || []).find((c) => c.campaign_id === selPlan.id);
        return found ? found.day_budget : null;
      };
      const rowsHtml = [...hourlySlots].map((sl, idx) => ({ sl, prevSl: idx > 0 ? hourlySlots[idx - 1] : null })).reverse().map(({ sl, prevSl }) => {
        let m = null;
        if (!selPlan) {
          m = isDelta ? sl.delta : sl.cumulative;
        } else {
          const found = (sl.campaigns || []).find((c) => c.campaign_id === selPlan.id);
          if (!found) {
            m = null;
          } else {
            const p = isDelta ? "delta_" : "cum_";
            m = {
              day_budget: found.day_budget,
              spend: found[`${p}spend`],
              impressions: found[`${p}impressions`],
              clicks: found[`${p}clicks`],
              ctr: found[`${p}ctr`],
              cpc: found[`${p}cpc`],
              carts: found[`${p}carts`],
              collects: found[`${p}collects`],
              dir_orders: found[`${p}dir_orders`],
              attributed_amount: found[`${p}attributed`],
              roi: found[`${p}roi`],
            };
          }
        }
        const curB = m ? m.day_budget : getSlotBudget(sl);
        const prevB = prevSl ? getSlotBudget(prevSl) : null;
        let budgetDiffHtml = "";
        if (isNum(curB) && isNum(prevB) && Number(curB) !== Number(prevB)) {
          const diff = Number(curB) - Number(prevB);
          budgetDiffHtml = `<span class="sub-code ${diff > 0 ? "delta-up" : "delta-down"}">${diff > 0 ? `↑+${fmtInt(diff)}` : `↓${fmtInt(diff)}`}</span>`;
        }
        const rowRoi = m ? validRoi(m.roi, m.spend, m.attributed_amount) : null;
        return `<tr>
          <td><strong>${esc(sl.hour)}</strong>${isDelta && sl.span_hours && sl.span_hours > 1.35 ? `<span class="sub-code">${sl.span_hours.toFixed(1)}h跨度</span>` : ""}</td>
          <td>${esc(isDelta ? sl.window : shortTs(sl.snapshot_at).slice(11))}</td>
          <td class="num">${isNum(curB) ? fmtCny(curB, 0) : "—"}${budgetDiffHtml}</td>
          <td class="num"><strong>${m ? fmtCny(m.spend, 2) : "—"}</strong></td>
          <td class="num">${m ? fmtInt(m.impressions) : "—"}</td>
          <td class="num">${m ? fmtInt(m.clicks) : "—"}</td>
          <td class="num">${m ? fmtPct(m.ctr, 2) : "—"}</td>
          <td class="num">${m ? fmtCny(m.cpc, 2) : "—"}</td>
          <td class="num">${m ? fmtInt(m.carts) : "—"}</td>
          <td class="num">${m ? fmtInt(m.collects) : "—"}</td>
          <td class="num">${m ? fmtInt(m.dir_orders) : "—"}</td>
          <td class="num">${m ? fmtCny(m.attributed_amount, 2) : "—"}</td>
          <td class="num">${isNum(rowRoi) ? fmtNum(rowRoi, 2) : "—"}</td>
        </tr>`;
      }).join("");
      hourlyTableHtml = `
        <div class="table-wrap" style="max-height:460px;">
          <table>
            <thead><tr>
              <th>整点</th>
              <th>${isDelta ? "统计窗口" : "快照时间"}</th>
              <th class="num">当时日预算</th>
              <th class="num">${hModeLabel}花费</th>
              <th class="num">${hModeLabel}展现</th>
              <th class="num">${hModeLabel}点击</th>
              <th class="num">点击率</th>
              <th class="num">PPC</th>
              <th class="num">${hModeLabel}加购</th>
              <th class="num">${hModeLabel}收藏</th>
              <th class="num">直接成交(笔)</th>
              <th class="num">${hModeLabel}归因成交</th>
              <th class="num">ROI</th>
            </tr></thead>
            <tbody>${rowsHtml}</tbody>
          </table>
        </div>`;
    } else {
      // View 2: By Hour across all plans of this item
      const activeSlot = hourlySlots.find((sl) => sl.hour === state.watchedAdsHourlyHour) || hourlySlots[hourlySlots.length - 1];
      const p = isDelta ? "delta_" : "cum_";
      const rowsHtml = (activeSlot?.campaigns || []).map((c) => `<tr>
        <td><span class="cell-title" title="${esc(c.title)}">${esc(c.title)}</span><span class="sub-code">${esc(c.campaign_id)}</span></td>
        <td><span class="badge ${sceneBadgeCls(c.scene)}">${esc(c.scene || "—")}</span></td>
        <td class="num">${isNum(c.day_budget) ? fmtCny(c.day_budget, 0) : "—"}</td>
        <td class="num"><strong>${fmtCny(c[`${p}spend`], 2)}</strong></td>
        <td class="num">${fmtInt(c[`${p}impressions`])}</td>
        <td class="num">${fmtInt(c[`${p}clicks`])}</td>
        <td class="num">${fmtPct(c[`${p}ctr`], 2)}</td>
        <td class="num">${fmtCny(c[`${p}cpc`], 2)}</td>
        <td class="num">${fmtInt(c[`${p}carts`])}</td>
        <td class="num">${fmtInt(c[`${p}collects`])}</td>
        <td class="num">${fmtInt(c[`${p}dir_orders`])}</td>
        <td class="num">${fmtCny(c[`${p}attributed`], 2)}</td>
        <td class="num">${isNum(validRoi(c[`${p}roi`], c[`${p}spend`], c[`${p}attributed`])) ? fmtNum(validRoi(c[`${p}roi`], c[`${p}spend`], c[`${p}attributed`]), 2) : "—"}</td>
      </tr>`).join("");
      hourlyTableHtml = `
        <div class="card-sub" style="margin-bottom:8px;">当前整点：<strong>${esc(activeSlot.hour)}</strong>（${esc(isDelta ? activeSlot.window : shortTs(activeSlot.snapshot_at))}） · 该商品合计 ${fmtCny((isDelta ? activeSlot.delta : activeSlot.cumulative).spend, 2)}${isNum(activeSlot.day_budget) ? ` · 当时总日预算 ${fmtCny(activeSlot.day_budget, 0)}` : ""}</div>
        <div class="table-wrap" style="max-height:460px;">
          <table>
            <thead><tr>
              <th>计划名称</th>
              <th>场景</th>
              <th class="num">当时日预算</th>
              <th class="num">${hModeLabel}花费</th>
              <th class="num">${hModeLabel}展现</th>
              <th class="num">${hModeLabel}点击</th>
              <th class="num">点击率</th>
              <th class="num">PPC</th>
              <th class="num">${hModeLabel}加购</th>
              <th class="num">${hModeLabel}收藏</th>
              <th class="num">直接成交(笔)</th>
              <th class="num">${hModeLabel}归因成交</th>
              <th class="num">ROI</th>
            </tr></thead>
            <tbody>${rowsHtml || `<tr><td colspan="13" class="empty-state">该整点无计划数据</td></tr>`}</tbody>
          </table>
        </div>`;
    }

    const hourlyHtml = `
      <div class="card" id="waHourlyCard">
        <div class="card-header">
          <div>
            <div class="card-title">小时粒度投流明细 <span class="badge ${isDelta ? "amber" : "blue"}">${hModeLabel}</span></div>
            <div class="card-sub">${esc(state.watchedAdsHourlyDate || "—")} · 共 ${hourlySlots.length} 个整点快照 · 随「关注商品-小时报」每整点自动拉取（含计划实时表现、开关状态与商品映射），点击上方总览中任意计划行可聚焦其全天分时</div>
          </div>
          <div class="toolbar">
            <div class="preset-group" id="waHourlyViewToggle">
              <button class="pill ${!isByHour ? "active" : ""}" data-view="by_plan">按计划看分时</button>
              <button class="pill ${isByHour ? "active" : ""}" data-view="by_hour">按整点看各计划</button>
            </div>
            ${!isByHour ? `<select class="select" id="waHourlyPlanSelect" style="max-width:240px;">
              <option value="all" ${state.watchedAdsHourlyPlanId === "all" ? "selected" : ""}>全部所属计划合计 (${planOptions.length}条)</option>
              ${planOptions.map((pl) => `<option value="${esc(pl.id)}" ${pl.id === state.watchedAdsHourlyPlanId ? "selected" : ""}>[${esc(pl.scene.slice(0, 2))}] ${esc(pl.title)}</option>`).join("")}
            </select>` : `<select class="select" id="waHourlyHourSelect">
              ${[...hourlySlots].reverse().map((sl) => `<option value="${esc(sl.hour)}" ${sl.hour === state.watchedAdsHourlyHour ? "selected" : ""}>${esc(sl.hour)} (${esc(sl.window)})</option>`).join("")}
            </select>`}
            <div class="preset-group" id="waHourlyModeToggle">
              <button class="pill ${!isDelta ? "active" : ""}" data-hmode="cumulative">当日累计</button>
              <button class="pill ${isDelta ? "active" : ""}" data-hmode="delta">小时增量</button>
            </div>
            ${renderCalendarTrigger("waHourlyDateCal", state.watchedAdsHourlyDate)}
          </div>
        </div>
        ${hourlyTableHtml}
      </div>`;

    $("viewRoot").innerHTML = `
      ${switcherHtml}
      ${overviewHtml}
      ${hourlyHtml}
      <div class="notice">${(data.warnings || []).map((w) => `<div>• ${esc(w)}</div>`).join("")}</div>`;

    // Bind product switcher cards
    document.querySelectorAll("button[data-wa-pick-item]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const iid = btn.dataset.waPickItem;
        if (iid !== state.watchedAdsItemId) {
          state.watchedAdsItemId = iid;
          state.hourlyFocusItemId = iid;
          state.watchedAdsHourlyPlanId = "all";
          state.watchedAdsHourlyHour = "";
          renderWatchedAds();
        }
      });
    });

    // Bind overview controls
    $("waScopeToggle")?.querySelectorAll("button[data-showall]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.watchedAdsShowAll = btn.dataset.showall === "1";
        renderWatchedAds();
      });
    });
    $("waModeToggle")?.querySelectorAll("button[data-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.watchedAdsMode = btn.dataset.mode;
        state.sort.watched_ads = { key: state.watchedAdsMode === "live" ? "live_spend" : "spend", dir: "desc" };
        renderWatchedAds();
      });
    });
    if (isDay) {
      mountCalendarPicker("waDayCal", {
        value: state.watchedAdsDay,
        availableDates: dailyDates,
        allowToday: false,
        onSelect: (iso) => {
          state.watchedAdsDay = iso;
          renderWatchedAds();
        },
        onMissing: (iso) => {
          if (confirm(`日期 ${iso} 暂无万相台单日日结数据，是否立即尝试补全该日数据？`)) {
            state.watchedAdsDay = iso;
            triggerDailyBackfillDates([iso]);
          }
        },
      });
    }
    $("waRangePresetToggle")?.querySelectorAll("button[data-rp]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const rp = btn.dataset.rp;
        state.watchedAdsRangePreset = rp;
        if (latestDaily) {
          if (rp === "all") {
            state.watchedAdsStart = oldestDaily || latestDaily;
            state.watchedAdsEnd = latestDaily;
          } else {
            const iso = shiftIsoDate(latestDaily, -(Number(rp) - 1));
            state.watchedAdsStart = oldestDaily && iso < oldestDaily ? oldestDaily : iso;
            state.watchedAdsEnd = latestDaily;
          }
        }
        renderWatchedAds();
      });
    });
    $("waStartDate")?.addEventListener("change", (e) => {
      state.watchedAdsRangePreset = "custom";
      state.watchedAdsStart = e.target.value;
      renderWatchedAds();
    });
    $("waEndDate")?.addEventListener("change", (e) => {
      state.watchedAdsRangePreset = "custom";
      state.watchedAdsEnd = e.target.value;
      renderWatchedAds();
    });
    $("waSceneToggle")?.querySelectorAll("button[data-scene]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.watchedAdsScene = btn.dataset.scene;
        renderWatchedAds();
      });
    });
    $("waStatusSelect")?.addEventListener("change", (e) => { state.watchedAdsStatus = e.target.value; renderWatchedAds(); });
    const updateWaTableLocal = () => {
      const box = $("waCampaignTableWrap");
      if (!box) return;
      box.innerHTML = buildWaTableHtml();
      bindWaTableEvents();
    };
    const bindWaTableEvents = () => {
      const box = $("waCampaignTableWrap");
      if (!box) return;
      box.querySelectorAll("th[data-wa-sort]").forEach((th) => {
        th.addEventListener("click", () => {
          const k = th.dataset.waSort;
          const cur = state.sort.watched_ads || { key: isLive ? "live_spend" : "spend", dir: "desc" };
          state.sort.watched_ads = { key: k, dir: cur.key === k && cur.dir === "desc" ? "asc" : "desc" };
          updateWaTableLocal();
        });
      });
      box.querySelectorAll("tr[data-wa-pick-plan]").forEach((tr) => {
        tr.addEventListener("click", () => {
          state.watchedAdsHourlyView = "by_plan";
          state.watchedAdsHourlyPlanId = tr.dataset.waPickPlan;
          renderWatchedAds().then(() => {
            $("waHourlyCard")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
          });
        });
      });
    };
    bindWaTableEvents();
    bindImeSearchInput($("waSearchInput"), {
      onSearch: (val) => {
        state.watchedAdsSearch = val;
        updateWaTableLocal();
      },
    });
    $("waDrawerBtn")?.addEventListener("click", () => openProductDrawer(activeItem.item_id, activeItem.title));
    $("waGotoWatchBtn")?.addEventListener("click", gotoWatchedCards);
    bindShopSourceLinks($("viewRoot"));

    // Bind hourly controls
    $("waHourlyViewToggle")?.querySelectorAll("button[data-view]").forEach((btn) => {
      btn.addEventListener("click", () => { state.watchedAdsHourlyView = btn.dataset.view; renderWatchedAds(); });
    });
    $("waHourlyModeToggle")?.querySelectorAll("button[data-hmode]").forEach((btn) => {
      btn.addEventListener("click", () => { state.watchedAdsHourlyMode = btn.dataset.hmode; renderWatchedAds(); });
    });
    $("waHourlyPlanSelect")?.addEventListener("change", (e) => { state.watchedAdsHourlyPlanId = e.target.value; renderWatchedAds(); });
    $("waHourlyHourSelect")?.addEventListener("change", (e) => { state.watchedAdsHourlyHour = e.target.value; renderWatchedAds(); });
    mountCalendarPicker("waHourlyDateCal", {
      value: state.watchedAdsHourlyDate,
      availableDates: hourlyDates,
      allowToday: true,
      onSelect: (iso) => {
        state.watchedAdsHourlyDate = iso;
        state.watchedAdsHourlyHour = "";
        renderWatchedAds();
      },
      onMissing: (iso) => {
        if (iso === _localTodayIso()) {
          if (confirm("今日尚无投流实时快照，是否立即采集一次？")) triggerSync("watched_hourly");
        } else if (confirm(`日期 ${iso} 暂无小时粒度投流快照（平台不支持回补历史整点）。是否尝试补全 ${iso} 的单日日结数据？`)) {
          triggerDailyBackfillDates([iso]);
        }
      },
    });
  }

  // ==================== A/B 测试模块 ====================

  const AB_VERDICT_META = {
    pending: { label: "待评估", cls: "" },
    positive: { label: "有效 · 保留", cls: "green" },
    neutral: { label: "无明显变化", cls: "blue" },
    negative: { label: "负向 · 回滚", cls: "red" },
  };

  const AB_KPI_TABS = [
    { key: "uv", label: "商品访客数", fmt: "int", goodDir: 1 },
    { key: "pay_amt", label: "支付金额", fmt: "amt", goodDir: 1 },
    { key: "pay_buyers", label: "支付买家数", fmt: "int", goodDir: 1 },
    { key: "pay_units", label: "支付件数", fmt: "int", goodDir: 1 },
    { key: "pay_rate", label: "支付转化率", fmt: "pct", goodDir: 1 },
    { key: "cart_cnt", label: "加购件数", fmt: "int", goodDir: 1 },
    { key: "search_item_uv", label: "手淘搜索访客", fmt: "int", goodDir: 1 },
    { key: "ad_ctr", label: "推广点击率", fmt: "pct", goodDir: 1 },
  ];

  const AB_METRIC_GROUPS = [
    {
      title: "单品核心表现（生意参谋实时总览）",
      rows: [
        { key: "uv", label: "访客数 (UV)", fmt: "int", goodDir: 1 },
        { key: "pay_amt", label: "支付金额", fmt: "amt", goodDir: 1 },
        { key: "pay_buyers", label: "支付人数", fmt: "int", goodDir: 1 },
        { key: "pay_units", label: "支付件数", fmt: "int", goodDir: 1 },
        { key: "pay_rate", label: "支付转化率", fmt: "pct", goodDir: 1 },
        { key: "cart_cnt", label: "加购件数", fmt: "int", goodDir: 1 },
        { key: "cart_rate", label: "加购率", fmt: "pct", goodDir: 1 },
        { key: "collect_cnt", label: "收藏人数", fmt: "int", goodDir: 1 },
        { key: "collect_rate", label: "收藏率", fmt: "pct", goodDir: 1 },
        { key: "aov", label: "客单价", fmt: "amt", goodDir: 0 },
      ],
    },
    {
      title: "自然搜索表现（手淘搜索-商品及其他）",
      rows: [
        { key: "search_item_uv", label: "搜索访客", fmt: "int", goodDir: 1 },
        { key: "search_item_pay_buyers", label: "搜索成交人数", fmt: "int", goodDir: 1 },
        { key: "search_item_pay_rate", label: "搜索转化率", fmt: "pct", goodDir: 1 },
      ],
    },
    {
      title: "付费投流汇总（直通车 + 人群 + 全站）",
      rows: [
        { key: "ad_spend", label: "推广花费", fmt: "amt", goodDir: 0 },
        { key: "ad_impressions", label: "推广展现", fmt: "int", goodDir: 1 },
        { key: "ad_clicks", label: "推广点击", fmt: "int", goodDir: 1 },
        { key: "ad_ctr", label: "点击率 (CTR)", fmt: "pct", goodDir: 1 },
        { key: "ad_cpc", label: "平均点击花费 (CPC)", fmt: "amt", goodDir: -1 },
        { key: "ad_dir_orders", label: "直接成交笔数", fmt: "int", goodDir: 1 },
        { key: "ad_gmv", label: "总归因成交额", fmt: "amt", goodDir: 1 },
        { key: "ad_roi", label: "投产比 (ROI)", fmt: "num2", goodDir: 1 },
        { key: "ad_carts", label: "推广加购", fmt: "int", goodDir: 1 },
        { key: "ad_cart_rate", label: "推广加购率", fmt: "pct", goodDir: 1 },
      ],
    },
  ];

  const AB_CHANNEL_GROUPS = [
    { prefix: "ztc", name: "直通车（关键词推广）" },
    { prefix: "crowd", name: "人群推广" },
    { prefix: "site", name: "全站推广" },
  ];

  function fmtAbVal(v, fmt, isPerHour = false) {
    if (!isNum(v)) return "—";
    if (fmt === "amt") return fmtCny(v, 2);
    if (fmt === "pct") return fmtPct(v, 2);
    if (fmt === "num2") return fmtNum(v, 2);
    if (fmt === "int") return isPerHour ? fmtNum(v, 1) : fmtInt(v);
    return String(v);
  }

  function fmtAbKpiDiff(cmp, fmt, goodDir = 1) {
    if (!cmp || cmp.diff === null || cmp.diff === undefined) return `<span class="muted">—</span>`;
    const diff = Number(cmp.diff);
    let cls = "muted";
    let arrow = "—";
    if (diff > 0) {
      cls = goodDir >= 0 ? "ab-kpi-up" : "ab-kpi-down";
      arrow = "▲";
    } else if (diff < 0) {
      cls = goodDir >= 0 ? "ab-kpi-down" : "ab-kpi-up";
      arrow = "▼";
    }
    if (fmt === "pct" && cmp.pp !== null && cmp.pp !== undefined) {
      return `<span class="${cls}">${Math.abs(Number(cmp.pp)).toFixed(2)}pp ${arrow}</span>`;
    }
    if (cmp.pct !== null && cmp.pct !== undefined) {
      return `<span class="${cls}">${(Math.abs(Number(cmp.pct)) * 100).toFixed(2)}% ${arrow}</span>`;
    }
    return `<span class="${cls}">${diff > 0 ? "+" : ""}${fmt === "amt" ? fmtCny(diff, 2) : Math.round(diff)}</span>`;
  }

  function fmtAbDeltaCell(cmp, fmt, goodDir = 1, isPerHour = false) {
    if (!cmp || cmp.diff === null || cmp.diff === undefined) return `<span class="muted">—</span>`;
    const diff = Number(cmp.diff);
    const sign = diff > 0 ? "+" : "";
    let cls = "muted";
    if (diff !== 0 && goodDir !== 0) {
      const isGood = (diff > 0 && goodDir > 0) || (diff < 0 && goodDir < 0);
      cls = isGood ? "delta-up" : "delta-down";
    }
    if (fmt === "pct") {
      const pp = cmp.pp !== null && cmp.pp !== undefined ? `${cmp.pp > 0 ? "+" : ""}${Number(cmp.pp).toFixed(2)}pp` : "—";
      const pctStr = cmp.pct !== null && cmp.pct !== undefined ? `${cmp.pct > 0 ? "+" : ""}${(Number(cmp.pct) * 100).toFixed(1)}%` : "";
      return `<span class="${cls}">${pp}</span>${pctStr ? `<span class="sub-code">${pctStr}</span>` : ""}`;
    }
    let diffStr = "";
    if (fmt === "amt") {
      diffStr = `${diff > 0 ? "+" : diff < 0 ? "-" : ""}¥${Math.abs(diff).toLocaleString("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
    } else if (fmt === "num2") {
      diffStr = `${sign}${diff.toFixed(2)}`;
    } else {
      diffStr = isPerHour ? `${sign}${diff.toFixed(1)}` : `${sign}${Math.round(diff).toLocaleString("zh-CN")}`;
    }
    const pctStr = cmp.pct !== null && cmp.pct !== undefined ? `${cmp.pct > 0 ? "+" : ""}${(Number(cmp.pct) * 100).toFixed(1)}%` : "";
    return `<span class="${cls}">${diffStr}</span>${pctStr ? `<span class="sub-code">${pctStr}</span>` : ""}`;
  }

  function _splitIsoToDateHour(isoStr, isEnd = false) {
    if (!isoStr) return { date: _localTodayIso(), hour: isEnd ? "12" : "00" };
    const clean = String(isoStr).replace(" ", "T");
    const datePart = clean.slice(0, 10);
    const hrPart = clean.slice(11, 13) || "00";
    if (isEnd && hrPart === "00") {
      return { date: shiftIsoDate(datePart, -1) || datePart, hour: "24" };
    }
    return { date: datePart, hour: hrPart };
  }

  function _abSmoothPath(pts) {
    // Monotone cubic Hermite spline (Fritsch-Carlson) so peaks/valleys sit exactly on data points and never dip below 0
    const seg = pts.filter(Boolean);
    const m = seg.length;
    if (!m) return "";
    if (m === 1) return `M ${seg[0].x.toFixed(1)} ${seg[0].y.toFixed(1)}`;
    if (m === 2) return `M ${seg[0].x.toFixed(1)} ${seg[0].y.toFixed(1)} L ${seg[1].x.toFixed(1)} ${seg[1].y.toFixed(1)}`;

    const dx = [];
    const dy = [];
    const slopes = [];
    for (let i = 0; i < m - 1; i++) {
      const dxi = seg[i + 1].x - seg[i].x;
      const dyi = seg[i + 1].y - seg[i].y;
      dx.push(dxi);
      dy.push(dyi);
      slopes.push(dxi !== 0 ? dyi / dxi : 0);
    }

    const tangents = new Array(m);
    tangents[0] = slopes[0];
    tangents[m - 1] = slopes[m - 2];
    for (let i = 1; i < m - 1; i++) {
      if (slopes[i - 1] * slopes[i] <= 0) {
        tangents[i] = 0;
      } else {
        const w1 = 2 * dx[i] + dx[i - 1];
        const w2 = dx[i] + 2 * dx[i - 1];
        tangents[i] = (w1 + w2) / (w1 / slopes[i - 1] + w2 / slopes[i]);
      }
    }

    const parts = [`M ${seg[0].x.toFixed(1)} ${seg[0].y.toFixed(1)}`];
    for (let i = 0; i < m - 1; i++) {
      const p1 = seg[i];
      const p2 = seg[i + 1];
      const h = dx[i] / 3;
      const cp1x = p1.x + h;
      const cp1y = p1.y + tangents[i] * h;
      const cp2x = p2.x - h;
      const cp2y = p2.y - tangents[i + 1] * h;
      parts.push(`C ${cp1x.toFixed(1)} ${cp1y.toFixed(1)}, ${cp2x.toFixed(1)} ${cp2y.toFixed(1)}, ${p2.x.toFixed(1)} ${p2.y.toFixed(1)}`);
    }
    return parts.join(" ");
  }

  function _buildAbCurveSvgHtml(W, H, series, metricKey, metricLabel, fmt, opts = {}) {
    const isDaily = opts.granularity === "daily";
    const vals = [];
    series.forEach((pt) => {
      const tv = pt.test?.[metricKey];
      const yv = pt.yesterday?.[metricKey];
      if (isNum(tv)) vals.push(Number(tv));
      if (!isDaily && isNum(yv)) vals.push(Number(yv));
    });
    const rawMax = Math.max(...vals, 0.0001);
    const maxV = fmt === "pct"
      ? Math.max(0.01, Math.ceil(rawMax * 100 / 2) * 2 / 100)
      : Math.max(4, Math.ceil(rawMax * 1.15));

    const padL = 58, padR = 18, padT = 24, padB = 32;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;
    const n = series.length;
    const xAt = (i) => n === 1 ? (padL + plotW / 2) : (padL + (i / (n - 1)) * plotW);
    const yAt = (v) => padT + plotH - (Math.max(0, Number(v)) / maxV) * plotH;

    let annotationHtml = "";
    if (!isDaily) {
      const inIdx = [];
      series.forEach((pt, i) => { if (pt.in_test) inIdx.push(i); });
      if (inIdx.length && inIdx.length < n) {
        const firstI = inIdx[0];
        const lastI = inIdx[inIdx.length - 1];
        const stepHalf = n > 1 ? (plotW / (n - 1)) * 0.45 : 20;
        const bx1 = Math.max(padL, xAt(firstI) - stepHalf);
        const bx2 = Math.min(W - padR, xAt(lastI) + stepHalf);
        annotationHtml = `
          <rect x="${bx1.toFixed(1)}" y="${padT}" width="${Math.max(6, bx2 - bx1).toFixed(1)}" height="${plotH}"
                fill="rgba(37, 99, 235, 0.08)" rx="4" />
          <line x1="${bx1.toFixed(1)}" y1="${padT}" x2="${bx1.toFixed(1)}" y2="${padT + plotH}" stroke="#2563eb" stroke-dasharray="4,3" stroke-opacity="0.55" />
          <line x1="${bx2.toFixed(1)}" y1="${padT}" x2="${bx2.toFixed(1)}" y2="${padT + plotH}" stroke="#2563eb" stroke-dasharray="4,3" stroke-opacity="0.55" />
          <text x="${((bx1 + bx2) / 2).toFixed(1)}" y="${padT + 13}" text-anchor="middle" fill="#2563eb" font-size="11" font-weight="600">${esc(opts.bandLabel || "A/B 测试时段")}</text>
        `;
      }
    } else {
      const markerParts = [];
      series.forEach((pt, i) => {
        const dTests = pt.tests || [];
        if (!dTests.length) return;
        const cx = xAt(i);
        const firstT = dTests[0];
        const col = firstT.verdict === "positive" ? "#059669" : (firstT.verdict === "negative" ? "#dc2626" : "#f97316");
        const tag = dTests.length > 1 ? `${firstT.change_type}+${dTests.length - 1}` : firstT.change_type;
        markerParts.push(`
          <line x1="${cx.toFixed(1)}" y1="${padT}" x2="${cx.toFixed(1)}" y2="${padT + plotH}" stroke="${col}" stroke-width="1.5" stroke-dasharray="4,3" stroke-opacity="0.7" />
          <g class="ab-daily-marker" data-ab-select="${esc(firstT.test_id)}" style="cursor:pointer;">
            <rect x="${(cx - 22).toFixed(1)}" y="${(padT - 18).toFixed(1)}" width="44" height="16" rx="8" fill="${col}" />
            <text x="${cx.toFixed(1)}" y="${(padT - 7).toFixed(1)}" text-anchor="middle" fill="#fff" font-size="9.5" font-weight="700">${esc(tag.slice(0, 4))}</text>
          </g>
        `);
      });
      annotationHtml = markerParts.join("");
    }

    const yTicks = [0, 0.25, 0.5, 0.75, 1].map((frac) => {
      const y = padT + plotH * (1 - frac);
      const v = maxV * frac;
      const lbl = fmt === "pct" ? `${(v * 100).toFixed(1)}%` : (fmt === "amt" ? `¥${Math.round(v)}` : Math.round(v));
      return `
        <line x1="${padL}" y1="${y.toFixed(1)}" x2="${W - padR}" y2="${y.toFixed(1)}" stroke="var(--border)" stroke-width="1" />
        <text x="${padL - 8}" y="${(y + 4).toFixed(1)}" text-anchor="end" fill="var(--muted)" font-size="11">${esc(lbl)}</text>
      `;
    }).join("");

    const minLabelGap = 46;
    const xStep = Math.max(1, Math.ceil((n * minLabelGap) / Math.max(200, plotW)));
    const xTicks = series.map((pt, i) => {
      if (i % xStep !== 0 && i !== n - 1) return "";
      return `<text x="${xAt(i).toFixed(1)}" y="${H - 9}" text-anchor="middle" fill="var(--muted)" font-size="11">${esc(pt.hour_label)}</text>`;
    }).join("");

    const yPts = isDaily ? [] : series.map((pt, i) => isNum(pt.yesterday?.[metricKey]) ? { x: xAt(i), y: yAt(pt.yesterday[metricKey]), v: Number(pt.yesterday[metricKey]) } : null);
    const tPts = series.map((pt, i) => isNum(pt.test?.[metricKey]) ? { x: xAt(i), y: yAt(pt.test[metricKey]), v: Number(pt.test[metricKey]) } : null);

    const yPath = isDaily ? "" : _abSmoothPath(yPts);
    const tPath = _abSmoothPath(tPts);

    const dotsHtml = isDaily
      ? tPts.map((pt, i) => {
          if (!pt) return "";
          const hasTest = (series[i].tests || []).length > 0;
          return `<circle cx="${pt.x.toFixed(1)}" cy="${pt.y.toFixed(1)}" r="${hasTest ? "4.5" : "2.8"}" fill="${hasTest ? "#f97316" : "#2563eb"}" stroke="#fff" stroke-width="1.2" />`;
        }).join("")
      : [
          ...yPts.map((pt, i) => (pt && !yPts[i - 1] && !yPts[i + 1]) ? `<circle cx="${pt.x.toFixed(1)}" cy="${pt.y.toFixed(1)}" r="3.5" fill="#eab308" />` : ""),
          ...tPts.map((pt, i) => (pt && !tPts[i - 1] && !tPts[i + 1]) ? `<circle cx="${pt.x.toFixed(1)}" cy="${pt.y.toFixed(1)}" r="3.5" fill="#2563eb" />` : ""),
        ].join("");

    return `
      <svg id="abCurveSvg" viewBox="0 0 ${W} ${H}" width="100%" height="${H}" style="display:block;">
        ${yTicks}
        ${annotationHtml}
        ${yPath ? `<path d="${yPath}" fill="none" stroke="#eab308" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" />` : ""}
        ${tPath ? `<path d="${tPath}" fill="none" stroke="#2563eb" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" />` : ""}
        ${dotsHtml}
        <line id="abCrosshair" x1="0" y1="${padT}" x2="0" y2="${padT + plotH}" stroke="var(--muted)" stroke-width="1" stroke-opacity="0.45" style="display:none;" />
        <circle id="abDotYest" cx="0" cy="0" r="4.5" fill="#eab308" stroke="#fff" stroke-width="1.5" style="display:none;" />
        <circle id="abDotTest" cx="0" cy="0" r="5" fill="#2563eb" stroke="#fff" stroke-width="1.5" style="display:none;" />
        ${xTicks}
        <rect id="abHoverOverlay" x="${padL}" y="${padT}" width="${plotW}" height="${plotH}" fill="transparent" style="cursor:crosshair;" />
      </svg>
    `;
  }

  function renderAbSmoothCurveChart(series, metricKey, metricLabel, fmt, opts = {}) {
    const isDaily = opts.granularity === "daily";
    const showScopeToggle = !isDaily && opts.hasSelectedTest;
    if (!series || !series.length) {
      return `<div class="empty-state" style="padding:36px 0;">${isDaily ? "暂无近期正式日结数据" : "暂无可展示的分小时实时快照数据"}</div>`;
    }
    const vals = [];
    series.forEach((pt) => {
      const tv = pt.test?.[metricKey];
      const yv = pt.yesterday?.[metricKey];
      if (isNum(tv)) vals.push(Number(tv));
      if (!isDaily && isNum(yv)) vals.push(Number(yv));
    });
    if (!vals.length) {
      return `<div class="empty-state" style="padding:36px 0;">当前范围暂无「${esc(metricLabel)}」数据</div>`;
    }
    const hasHighlightBand = !isDaily && series.some((pt) => pt.in_test) && !series.every((pt) => pt.in_test);
    return `
      <div class="ab-curve-wrap" id="abCurveWrap">
        <div class="ab-curve-legend-row">
          <div class="ab-chart-legend" style="margin:0;">
            <span><i class="ab-swatch" style="background:#2563eb;"></i>${isDaily ? `每日${esc(metricLabel)}` : esc(metricLabel)}</span>
            ${!isDaily ? `<span><i class="ab-swatch" style="background:#eab308;"></i>昨日${esc(metricLabel)}</span>` : ""}
            ${hasHighlightBand ? `<span><i class="ab-swatch" style="background:rgba(37,99,235,0.2);border:1px dashed #2563eb;"></i>测试时段高亮</span>` : ""}
            ${isDaily ? `<span><i class="ab-swatch" style="background:#f97316;"></i>A/B 测试改动日（点击顶部徽章查看复盘）</span>` : ""}
          </div>
          ${showScopeToggle ? `
            <div class="preset-group" id="abCurveScopeToggle">
              <button type="button" class="pill ${state.abTestCurveScope === "day" ? "active" : ""}" data-ab-curve-scope="day">全天曲线</button>
              <button type="button" class="pill ${state.abTestCurveScope === "window" ? "active" : ""}" data-ab-curve-scope="window">仅测试时段</button>
            </div>
          ` : ""}
        </div>
        <div class="ab-curve-stage" id="abCurveStage">
          <div id="abCurveSvgMount" style="width:100%;min-height:260px;"></div>
          <div class="ab-curve-tooltip hidden" id="abCurveTooltip"></div>
        </div>
      </div>
    `;
  }

  function bindAbCurveHover(series, metricKey, metricLabel, fmt, opts = {}) {
    const isDaily = opts.granularity === "daily";
    const stage = $("abCurveStage");
    const mount = $("abCurveSvgMount");
    const tip = $("abCurveTooltip");
    if (!stage || !mount || !tip || !series || !series.length) return;

    const vals = [];
    series.forEach((pt) => {
      if (isNum(pt.test?.[metricKey])) vals.push(Number(pt.test[metricKey]));
      if (!isDaily && isNum(pt.yesterday?.[metricKey])) vals.push(Number(pt.yesterday[metricKey]));
    });
    if (!vals.length) return;
    const rawMax = Math.max(...vals, 0.0001);
    const maxV = fmt === "pct"
      ? Math.max(0.01, Math.ceil(rawMax * 100 / 2) * 2 / 100)
      : Math.max(4, Math.ceil(rawMax * 1.15));

    const H = 260, padL = 58, padR = 18, padT = 24, padB = 32;
    const plotH = H - padT - padB;
    const n = series.length;
    const yAt = (v) => padT + plotH - (Math.max(0, Number(v)) / maxV) * plotH;

    let lastW = 0;
    const draw = () => {
      const W = Math.max(520, Math.round(stage.clientWidth || 960));
      if (Math.abs(W - lastW) < 4) return;
      lastW = W;
      mount.innerHTML = _buildAbCurveSvgHtml(W, H, series, metricKey, metricLabel, fmt, opts);

      const svg = $("abCurveSvg");
      const crosshair = $("abCrosshair");
      const dotTest = $("abDotTest");
      const dotYest = $("abDotYest");
      if (!svg) return;

      const plotW = W - padL - padR;
      const xAt = (i) => n === 1 ? (padL + plotW / 2) : (padL + (i / (n - 1)) * plotW);

      if (opts.onMarkerSelect) {
        mount.querySelectorAll("[data-ab-select]").forEach((el) => {
          el.addEventListener("click", () => opts.onMarkerSelect(el.dataset.abSelect));
        });
      }

      svg.addEventListener("mousemove", (ev) => {
        const ctm = svg.getScreenCTM();
        if (!ctm) return;
        const svgPt = svg.createSVGPoint();
        svgPt.x = ev.clientX;
        svgPt.y = ev.clientY;
        const local = svgPt.matrixTransform(ctm.inverse());
        const frac = Math.max(0, Math.min(1, (local.x - padL) / plotW));
        const idx = n === 1 ? 0 : Math.round(frac * (n - 1));
        const pt = series[idx];
        if (!pt) return;
        const cx = xAt(idx);
        crosshair.setAttribute("x1", cx.toFixed(1));
        crosshair.setAttribute("x2", cx.toFixed(1));
        crosshair.style.display = "";

        const tv = pt.test?.[metricKey];
        const yv = isDaily ? null : pt.yesterday?.[metricKey];
        if (isNum(tv)) {
          dotTest.setAttribute("cx", cx.toFixed(1));
          dotTest.setAttribute("cy", yAt(tv).toFixed(1));
          dotTest.style.display = "";
        } else {
          dotTest.style.display = "none";
        }
        if (!isDaily && isNum(yv)) {
          dotYest.setAttribute("cx", cx.toFixed(1));
          dotYest.setAttribute("cy", yAt(yv).toFixed(1));
          dotYest.style.display = "";
        } else {
          dotYest.style.display = "none";
        }

        let bodyHtml = "";
        if (isDaily) {
          const dTests = pt.tests || [];
          bodyHtml = `
            <div class="ab-tip-head">
              <strong>${esc(pt.date || pt.hour_label)}</strong>
              ${dTests.length ? `<span class="badge amber" style="font-size:10px;padding:1px 6px;">${dTests.length} 项测试</span>` : `<span class="muted" style="font-size:10.5px;">正式日结</span>`}
            </div>
            <div class="ab-tip-row"><span><i class="ab-swatch" style="background:#2563eb;"></i>${esc(metricLabel)}</span><strong>${esc(fmtAbVal(tv, fmt))}</strong></div>
            ${dTests.map((dt) => `<div class="ab-tip-diff" style="color:var(--accent);">★ ${esc(dt.change_type)} · ${esc(dt.name)}</div>`).join("")}
          `;
        } else {
          let diffLine = "";
          if (isNum(tv) && isNum(yv)) {
            const d = Number(tv) - Number(yv);
            const cls = d > 0 ? "ab-kpi-up" : (d < 0 ? "ab-kpi-down" : "muted");
            if (fmt === "pct") {
              diffLine = `<div class="ab-tip-diff ${cls}">较昨日 ${d > 0 ? "+" : ""}${(d * 100).toFixed(2)}pp</div>`;
            } else if (Number(yv) > 0) {
              diffLine = `<div class="ab-tip-diff ${cls}">较昨日 ${d > 0 ? "+" : ""}${((d / Number(yv)) * 100).toFixed(1)}%</div>`;
            }
          }
          bodyHtml = `
            <div class="ab-tip-head">
              <strong>${esc(pt.hour_label)}</strong>
              ${pt.in_test ? `<span class="badge blue" style="font-size:10px;padding:1px 6px;">测试时段</span>` : `<span class="muted" style="font-size:10.5px;">${esc(pt.window)}</span>`}
            </div>
            <div class="ab-tip-row"><span><i class="ab-swatch" style="background:#2563eb;"></i>${esc(metricLabel)}</span><strong>${esc(fmtAbVal(tv, fmt))}</strong></div>
            <div class="ab-tip-row"><span><i class="ab-swatch" style="background:#eab308;"></i>昨日${esc(metricLabel)}</span><strong>${esc(fmtAbVal(yv, fmt))}</strong></div>
            ${diffLine}
          `;
        }

        tip.innerHTML = bodyHtml;
        tip.classList.remove("hidden");

        const stageRect = stage.getBoundingClientRect();
        const dotSvgPt = svg.createSVGPoint();
        dotSvgPt.x = cx;
        dotSvgPt.y = padT;
        const dotScreen = dotSvgPt.matrixTransform(ctm);
        const pxX = dotScreen.x - stageRect.left;
        const tipW = tip.offsetWidth || 185;
        const left = pxX + 14 + tipW > stageRect.width ? Math.max(8, pxX - tipW - 14) : (pxX + 14);
        tip.style.left = `${left}px`;
        tip.style.top = `18px`;
      });

      svg.addEventListener("mouseleave", () => {
        crosshair.style.display = "none";
        dotTest.style.display = "none";
        dotYest.style.display = "none";
        tip.classList.add("hidden");
      });
    };

    draw();
    if (stage._abRo) stage._abRo.disconnect();
    if (typeof ResizeObserver !== "undefined") {
      const ro = new ResizeObserver(() => draw());
      ro.observe(stage);
      stage._abRo = ro;
    }
  }

  function renderAbCalendar(itemTests, activeTestId, monthStr) {
    const [yy, mm] = monthStr.split("-").map(Number);
    const firstDay = new Date(yy, mm - 1, 1);
    const daysInMonth = new Date(yy, mm, 0).getDate();
    const startOffset = (firstDay.getDay() + 6) % 7;
    const todayIso = _localTodayIso();

    const testsByDate = {};
    (itemTests || []).forEach((t) => {
      const dStr = String(t.start_at || "").slice(0, 10);
      if (dStr) (testsByDate[dStr] ||= []).push(t);
    });

    const cells = [];
    for (let i = 0; i < startOffset; i++) {
      cells.push(`<div class="ab-cal-cell ab-cal-empty"></div>`);
    }
    for (let d = 1; d <= daysInMonth; d++) {
      const iso = `${yy}-${String(mm).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
      const dayTests = testsByDate[iso] || [];
      const isToday = iso === todayIso;
      const hasSelected = dayTests.some((t) => t.test_id === activeTestId);
      const chips = dayTests.map((t) => {
        const isSel = t.test_id === activeTestId;
        const vCls = t.verdict === "positive" ? "pos" : (t.verdict === "negative" ? "neg" : (t.status === "running" ? "run" : "neu"));
        const hrSpan = t.start_at ? t.start_at.slice(11, 13) + "h" : "";
        return `
          <button type="button" class="ab-cal-chip ${vCls} ${isSel ? "active" : ""}" data-ab-select="${esc(t.test_id)}" title="${esc(`${t.change_type} · ${t.name} (${t.window_label})`)}">
            <span class="ab-cal-dot"></span>
            <span class="ab-cal-chip-txt">${esc(t.change_type)} ${esc(t.name)}</span>
            ${hrSpan ? `<span class="ab-cal-chip-hr">${esc(hrSpan)}</span>` : ""}
          </button>
        `;
      }).join("");

      cells.push(`
        <div class="ab-cal-cell ${isToday ? "is-today" : ""} ${hasSelected ? "has-active" : ""}">
          <div class="ab-cal-day-head">
            <span class="ab-cal-day-num">${d}${isToday ? `<span class="ab-cal-today-tag">今</span>` : ""}</span>
            <button type="button" class="ab-cal-add-btn" data-ab-add-date="${iso}" title="在 ${iso} 新建 A/B 测试">＋</button>
          </div>
          <div class="ab-cal-chips">${chips}</div>
        </div>
      `);
    }

    return `
      <div class="ab-cal-weekdays">
        <span>一</span><span>二</span><span>三</span><span>四</span><span>五</span><span>六</span><span>日</span>
      </div>
      <div class="ab-cal-grid">${cells.join("")}</div>
    `;
  }

  async function renderAbTest() {
    const listData = await api("/api/ab_tests", { shop: state.shop });
    const allTests = listData.tests || [];
    const watched = listData.watched_items || [];
    const changeTypes = listData.change_types || ["主图", "标题", "详情页", "价格/促销", "投流策略", "SKU/活动", "其他"];

    // Single-link focus: sync with global hourlyFocusItemId
    if (!state.hourlyFocusItemId || !watched.some((w) => w.item_id === state.hourlyFocusItemId)) {
      if (watched.length) state.hourlyFocusItemId = watched[0].item_id;
    }
    const focusItemId = state.hourlyFocusItemId || "";
    const activeItem = watched.find((w) => w.item_id === focusItemId) || null;

    const testCountByItem = {};
    const runningCountByItem = {};
    allTests.forEach((t) => {
      testCountByItem[t.item_id] = (testCountByItem[t.item_id] || 0) + 1;
      if (t.status === "running") runningCountByItem[t.item_id] = (runningCountByItem[t.item_id] || 0) + 1;
    });

    const itemTests = allTests.filter((t) => (!focusItemId || t.item_id === focusItemId));
    const filteredTests = itemTests.filter((t) => state.abTestFilterStatus === "all" || t.status === state.abTestFilterStatus);

    if (filteredTests.length && !filteredTests.some((t) => t.test_id === state.abTestSelectedId)) {
      state.abTestSelectedId = filteredTests[0].test_id;
    } else if (!filteredTests.length) {
      state.abTestSelectedId = "";
    }

    if (!state.abTestCalMonth) {
      const refDate = filteredTests[0]?.start_at?.slice(0, 7) || _localTodayIso().slice(0, 7);
      state.abTestCalMonth = refDate;
    }

    const gran = state.abTestGranularity === "daily" ? "daily" : "live";

    // Always load recent overview curve (live or daily) for the focused link!
    let curveData = null;
    if (focusItemId) {
      try {
        curveData = await api("/api/ab_tests/curve", {
          item_id: focusItemId,
          shop: state.shop,
          granularity: gran,
          date: gran === "live" ? state.abTestLiveDate : "",
          days: gran === "daily" ? state.abTestDailyDays : "",
          test_id: state.abTestSelectedId || "",
        });
      } catch (err) {
        curveData = { _error: err.message };
      }
    }

    let report = null;
    if (state.abTestSelectedId) {
      try {
        report = await api("/api/ab_tests/report", { test_id: state.abTestSelectedId, shop: state.shop });
      } catch (err) {
        report = { _error: err.message };
      }
    }

    const editingTest = state.abTestEditingId
      ? itemTests.find((t) => t.test_id === state.abTestEditingId) || null
      : null;

    const hourOptsStart = Array.from({ length: 24 }, (_, h) => {
      const s = String(h).padStart(2, "0");
      return `<option value="${s}">${s}:00</option>`;
    }).join("");
    const hourOptsEnd = Array.from({ length: 24 }, (_, idx) => {
      const h = idx + 1;
      const s = String(h).padStart(2, "0");
      return `<option value="${s}">${s}:00</option>`;
    }).join("");

    const presetDay = state.abTestPresetDate || (curveData?.target_date || _localTodayIso());
    const defaultStart = editingTest ? _splitIsoToDateHour(editingTest.start_at, false) : { date: presetDay, hour: "00" };
    const defaultOngoing = editingTest ? !editingTest.end_at : false;
    const defaultEnd = editingTest && editingTest.end_at
      ? _splitIsoToDateHour(editingTest.end_at, true)
      : { date: presetDay, hour: "12" };
    const defaultType = editingTest ? editingTest.change_type : "主图";

    // 1. Single-link product switcher cards
    const abSwitcherHtml = renderProductSwitcherCard({
      title: `选择关注商品（共 ${watched.length} 款）`,
      subtitle: "单链接聚焦：默认展示当前商品的实时曲线，可切换「实时 / 日」粒度，并结合下方测试日历复盘改动效果",
      items: watched,
      activeId: focusItemId,
      dataAttr: "data-ab-pick-item",
      actionsHtml: `
        <button class="btn" id="abGotoWatchBtn">配置关注商品 (${watched.length})</button>
        <button class="btn btn-primary" id="abNewBtn">＋ 新建测试记录</button>
      `,
      renderSub: (w) => {
        const cnt = testCountByItem[w.item_id] || 0;
        const runCnt = runningCountByItem[w.item_id] || 0;
        return {
          left: `${cnt} 条测试`,
          right: runCnt ? `<strong style="color:var(--amber);">${runCnt} 进行中</strong>` : `ID ${esc(w.item_id)}`,
        };
      },
    });

    // 2. Create / Edit Form
    const formHtml = state.abTestShowForm ? `
      <div class="card ab-form-card">
        <div class="card-head">
          <div>
            <div class="card-title">${editingTest ? "编辑 A/B 测试记录" : "新建 A/B 测试记录"}${activeItem ? ` · ${esc(activeItem.alias || activeItem.title)}` : ""}</div>
            <div class="card-sub">记录本次改动起止时段后，自动在曲线上高亮标出并生成相邻前时段 / 昨日同时段对比</div>
          </div>
          <button class="btn btn-ghost" id="abFormCancelTopBtn">收起</button>
        </div>
        <div class="ab-form-grid">
          <div class="ab-field ab-field-full">
            <label>测试名称</label>
            <input type="text" id="abFormName" class="input" placeholder="如：0点更换场景主图 v2" value="${esc(editingTest?.name || "")}" />
          </div>
          <div class="ab-field ab-field-full">
            <label>改动类型</label>
            <div class="toolbar" id="abFormTypePills">
              ${changeTypes.map((ct) => `<button type="button" class="pill ${ct === defaultType ? "active" : ""}" data-ab-type="${esc(ct)}">${esc(ct)}</button>`).join("")}
            </div>
          </div>
          <div class="ab-field ab-field-full">
            <label>快捷时间预设</label>
            <div class="toolbar">
              <button type="button" class="btn btn-ghost" data-ab-preset="day_0_12">00:00 → 12:00</button>
              <button type="button" class="btn btn-ghost" data-ab-preset="day_0_now">00:00 起（进行中）</button>
              <button type="button" class="btn btn-ghost" data-ab-preset="day_12_23">12:00 → 23:00</button>
              <button type="button" class="btn btn-ghost" data-ab-preset="now_ongoing">当前整点起（进行中）</button>
            </div>
          </div>
          <div class="ab-field">
            <label>开始时间</label>
            <div class="ab-dt-row">
              <input type="date" id="abFormStartDate" class="input" value="${esc(defaultStart.date)}" />
              <select id="abFormStartHour" class="input">${hourOptsStart}</select>
            </div>
          </div>
          <div class="ab-field">
            <label style="display:flex;justify-content:space-between;align-items:center;">
              <span>结束时间</span>
              <label class="ab-inline-chk"><input type="checkbox" id="abFormOngoing" ${defaultOngoing ? "checked" : ""} /> <span>进行中（自动取最新整点）</span></label>
            </label>
            <div class="ab-dt-row ${defaultOngoing ? "ab-disabled-row" : ""}" id="abFormEndRow">
              <input type="date" id="abFormEndDate" class="input" value="${esc(defaultEnd.date)}" ${defaultOngoing ? "disabled" : ""} />
              <select id="abFormEndHour" class="input" ${defaultOngoing ? "disabled" : ""}>${hourOptsEnd}</select>
            </div>
          </div>
          <div class="ab-field ab-field-full">
            <label>改动说明 / 预期假设（可选）</label>
            <textarea id="abFormNote" class="input" rows="2" placeholder="例如：原主图为白底图，改为使用场景+核心卖点文案，预期提升点击率和手淘搜索访客">${esc(editingTest?.note || "")}</textarea>
          </div>
        </div>
        <div class="toolbar" style="justify-content:flex-end;margin-top:12px;">
          <span class="card-sub" id="abFormError" style="color:var(--red);margin-right:auto;"></span>
          <button class="btn" id="abFormCancelBtn">取消</button>
          <button class="btn btn-primary" id="abFormSaveBtn">${editingTest ? "保存修改" : "创建测试记录"}</button>
        </div>
      </div>
    ` : "";

    // 3. Always-visible Core Overview + Smooth Curve Card (Live / Daily toggle)
    const activeKpiMeta = AB_KPI_TABS.find((k) => k.key === state.abTestChartMetric) || AB_KPI_TABS[0];
    let activeCurveSeries = [];
    let overviewCardHtml = "";

    if (!focusItemId) {
      overviewCardHtml = `<div class="card"><div class="empty-state">请先配置关注商品后查看单链接实时/日粒度曲线。</div></div>`;
    } else if (curveData && curveData._error) {
      overviewCardHtml = `<div class="card"><div class="empty-state">加载曲线数据失败：${esc(curveData._error)}</div></div>`;
    } else if (curveData) {
      const hasRep = Boolean(report && !report._error);
      const useTestWindowKpis = (gran === "live" && hasRep && state.abTestCurveScope === "window");
      const kpiTotals = useTestWindowKpis ? report.windows.test.totals : (curveData.kpis?.totals || {});
      const kpiVsBase = useTestWindowKpis ? report.comparisons.vs_yesterday_same.totals : (curveData.kpis?.vs_baseline || {});
      const kpiBaseLabel = useTestWindowKpis ? "较昨日同时段" : (curveData.kpis?.baseline_label || "较前日同时段");

      if (gran === "live") {
        if (hasRep && state.abTestCurveScope === "window") {
          activeCurveSeries = report.hourly_series || [];
        } else {
          activeCurveSeries = curveData.series || [];
        }
      } else {
        activeCurveSeries = curveData.series || [];
      }

      const availDates = curveData.available_dates || [];
      const curLiveDate = curveData.target_date || "";
      const granControlsHtml = gran === "live"
        ? (availDates.length ? `
            <select class="select" id="abLiveDateSelect" style="max-width:140px;">
              ${availDates.slice(0, 14).map((d) => `<option value="${esc(d)}" ${d === curLiveDate ? "selected" : ""}>${esc(d)}${d === _localTodayIso() ? " (今)" : ""}</option>`).join("")}
            </select>
          ` : "")
        : `
            <div class="preset-group" id="abDailyDaysToggle">
              <button type="button" class="pill ${state.abTestDailyDays === 7 ? "active" : ""}" data-ab-days="7">近 7 天</button>
              <button type="button" class="pill ${state.abTestDailyDays === 14 ? "active" : ""}" data-ab-days="14">近 14 天</button>
              <button type="button" class="pill ${state.abTestDailyDays === 30 ? "active" : ""}" data-ab-days="30">近 30 天</button>
            </div>
          `;

      const kpiStripHtml = `
        <div class="ab-kpi-strip" id="abKpiStrip">
          ${AB_KPI_TABS.map((k) => {
            const isAct = k.key === activeKpiMeta.key;
            const val = kpiTotals[k.key];
            const cmp = kpiVsBase[k.key];
            return `
              <button type="button" class="ab-kpi-tab ${isAct ? "active" : ""}" data-ab-kpi="${k.key}">
                <div class="ab-kpi-label">${esc(k.label)}</div>
                <div class="ab-kpi-val">${esc(fmtAbVal(val, k.fmt))}</div>
                <div class="ab-kpi-cmp">
                  <span>${esc(kpiBaseLabel.split(" ")[0])}</span>
                  ${fmtAbKpiDiff(cmp, k.fmt, k.goodDir)}
                </div>
              </button>
            `;
          }).join("")}
        </div>
      `;

      const subInfo = gran === "live"
        ? (curLiveDate ? `${curLiveDate} 实时累计（截至 ${curveData.latest_hour || "暂无整点"}）· 蓝线当日 vs 黄线昨日${curveData.highlight_test ? ` · 高亮测试：${curveData.highlight_test.name}` : ""}` : "暂无盘中实时快照")
        : (curveData.start_date ? `正式日结 ${curveData.start_date} ~ ${curveData.end_date}（近 ${curveData.days} 天）· 橙色竖线为历史 A/B 测试改动日` : "暂无正式日结数据");

      overviewCardHtml = `
        <div class="card ab-overview-card">
          <div class="card-header" style="margin-bottom:12px;">
            <div>
              <div class="card-title">
                核心概况 · ${esc(activeItem ? (activeItem.alias || activeItem.title) : focusItemId)}
                <span class="badge blue">${gran === "live" ? "实时粒度" : "日粒度"}</span>
              </div>
              <div class="card-sub">${esc(subInfo)}</div>
            </div>
            <div class="toolbar">
              <div class="preset-group" id="abGranularityToggle">
                <button type="button" class="pill ${gran === "live" ? "active" : ""}" data-ab-gran="live">实时</button>
                <button type="button" class="pill ${gran === "daily" ? "active" : ""}" data-ab-gran="daily">日</button>
              </div>
              ${granControlsHtml}
            </div>
          </div>

          ${kpiStripHtml}

          <div id="abCurveHost" style="margin-top:16px;">
            ${renderAbSmoothCurveChart(activeCurveSeries, activeKpiMeta.key, activeKpiMeta.label, activeKpiMeta.fmt, {
              granularity: gran,
              hasSelectedTest: hasRep,
              bandLabel: curveData.highlight_test ? `${curveData.highlight_test.change_type} · ${curveData.highlight_test.name}` : "A/B 测试时段",
            })}
          </div>
        </div>
      `;
    }

    // 4. Selected Test Detail Comparison & Verdict Card (shown when a test record is selected)
    let testDetailHtml = "";
    if (report && !report._error) {
      const t = report.test;
      const wTest = report.windows.test;
      const wAdj = report.windows.adjacent_prev;
      const wYest = report.windows.yesterday_same;
      const isPerHour = state.abTestMode === "per_hour";
      const mTest = isPerHour ? wTest.per_hour : wTest.totals;
      const mAdj = isPerHour ? wAdj.per_hour : wAdj.totals;
      const mYest = isPerHour ? wYest.per_hour : wYest.totals;
      const cmpAdj = isPerHour ? report.comparisons.vs_adjacent_prev.per_hour : report.comparisons.vs_adjacent_prev.totals;
      const cmpYest = isPerHour ? report.comparisons.vs_yesterday_same.per_hour : report.comparisons.vs_yesterday_same.totals;
      const vm = AB_VERDICT_META[t.verdict] || AB_VERDICT_META.pending;
      const covDiffWarning = (!wTest.missing && !wAdj.missing && wTest.covered_hours !== wAdj.covered_hours)
        || (!wTest.missing && !wYest.missing && wTest.covered_hours !== wYest.covered_hours);

      const renderMetricRow = (r) => `
        <tr>
          <td>${esc(r.label)}</td>
          <td class="num"><strong>${fmtAbVal(mTest[r.key], r.fmt, isPerHour)}</strong></td>
          <td class="num">${fmtAbVal(mAdj[r.key], r.fmt, isPerHour)}</td>
          <td class="num">${fmtAbDeltaCell(cmpAdj[r.key], r.fmt, r.goodDir, isPerHour)}</td>
          <td class="num">${fmtAbVal(mYest[r.key], r.fmt, isPerHour)}</td>
          <td class="num">${fmtAbDeltaCell(cmpYest[r.key], r.fmt, r.goodDir, isPerHour)}</td>
        </tr>
      `;

      const channelRowsHtml = state.abTestShowChannels ? AB_CHANNEL_GROUPS.map((cg) => {
        const subRows = [
          { key: `${cg.prefix}_spend`, label: `${cg.name} · 花费`, fmt: "amt", goodDir: 0 },
          { key: `${cg.prefix}_impressions`, label: `${cg.name} · 展现`, fmt: "int", goodDir: 1 },
          { key: `${cg.prefix}_clicks`, label: `${cg.name} · 点击`, fmt: "int", goodDir: 1 },
          { key: `${cg.prefix}_ctr`, label: `${cg.name} · 点击率 (CTR)`, fmt: "pct", goodDir: 1 },
          { key: `${cg.prefix}_cpc`, label: `${cg.name} · CPC`, fmt: "amt", goodDir: -1 },
          { key: `${cg.prefix}_dir_orders`, label: `${cg.name} · 直接成交`, fmt: "int", goodDir: 1 },
          { key: `${cg.prefix}_gmv`, label: `${cg.name} · 归因成交额`, fmt: "amt", goodDir: 1 },
          { key: `${cg.prefix}_roi`, label: `${cg.name} · ROI`, fmt: "num2", goodDir: 1 },
        ];
        return `<tr class="ab-group-row"><td colspan="6">${esc(cg.name)}</td></tr>${subRows.map(renderMetricRow).join("")}`;
      }).join("") : "";

      const covNotes = [
        ...(wTest.notes || []).map((n) => `测试时段：${n}`),
        ...(wAdj.notes || []).map((n) => `相邻前时段：${n}`),
        ...(wYest.notes || []).map((n) => `昨日同时段：${n}`),
      ];

      testDetailHtml = `
        <div class="card">
          <div class="ab-detail-head" style="margin-bottom:10px;">
            <div>
              <div class="ab-detail-badges">
                <span class="badge blue">${esc(t.change_type)}</span>
                <span class="badge ${t.status === "running" ? "amber" : ""}">${t.status === "running" ? "进行中" : "已结束"}</span>
                <span class="badge ${vm.cls}">${esc(vm.label)}</span>
                <span class="muted">测试时段：${esc(t.window_label)}（${t.duration_hours}h${t.auto_resolved_end ? " · 自动取至最新整点" : ""}）</span>
              </div>
              <div class="card-title">测试复盘 · ${esc(t.name)}</div>
            </div>
            <div class="toolbar">
              <div class="preset-group" id="abModeToggle">
                <button type="button" class="pill ${!isPerHour ? "active" : ""}" data-ab-mode="totals">时段合计</button>
                <button type="button" class="pill ${isPerHour ? "active" : ""}" data-ab-mode="per_hour">小时均值</button>
              </div>
              <button type="button" class="btn" id="abToggleChannelsBtn">${state.abTestShowChannels ? "收起分渠道投流" : "展开分渠道投流"}</button>
              <button class="btn" id="abEditBtn">编辑</button>
              ${t.status === "running" ? `<button class="btn" id="abCompleteBtn">标记结束</button>` : `<button class="btn" id="abReopenBtn">重新开启</button>`}
              <button class="btn btn-ghost" id="abDeleteBtn" style="color:var(--red);">删除</button>
            </div>
          </div>
          ${t.note ? `<div class="ab-note-box" style="margin-top:0;margin-bottom:10px;"><strong>改动说明：</strong>${esc(t.note)}</div>` : ""}
          ${covDiffWarning && !isPerHour ? `<div class="ab-cov-note">提示：各窗口覆盖小时数不同（${wTest.covered_hours}h / ${wAdj.covered_hours}h / ${wYest.covered_hours}h），建议切换为「小时均值」消除时长差异。</div>` : ""}
          ${covNotes.length ? `<div class="ab-cov-note">覆盖说明：${esc(covNotes.join(" ｜ "))}</div>` : ""}
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>指标</th>
                  <th class="num">
                    <div>本次测试时段${isPerHour ? " (均值/h)" : ""}</div>
                    <div class="th-sub">${esc(wTest.label)} · 覆盖 ${wTest.covered_hours}/${wTest.planned_hours}h</div>
                  </th>
                  <th class="num">
                    <div>相邻前时段${isPerHour ? " (均值/h)" : ""}</div>
                    <div class="th-sub">${esc(wAdj.label)} · 覆盖 ${wAdj.covered_hours}/${wAdj.planned_hours}h</div>
                  </th>
                  <th class="num">较相邻前时段</th>
                  <th class="num">
                    <div>昨日同时段${isPerHour ? " (均值/h)" : ""}</div>
                    <div class="th-sub">${esc(wYest.label)} · 覆盖 ${wYest.covered_hours}/${wYest.planned_hours}h</div>
                  </th>
                  <th class="num">较昨日同时段</th>
                </tr>
              </thead>
              <tbody>
                ${AB_METRIC_GROUPS.map((g) => `
                  <tr class="ab-group-row"><td colspan="6">${esc(g.title)}</td></tr>
                  ${g.rows.map(renderMetricRow).join("")}
                `).join("")}
                ${channelRowsHtml}
              </tbody>
            </table>
          </div>
          <div class="ab-verdict-bar">
            <span class="muted" style="font-weight:600;">复盘结论：</span>
            <div class="preset-group" id="abVerdictPills">
              ${Object.entries(AB_VERDICT_META).map(([k, meta]) => `
                <button type="button" class="pill ${t.verdict === k ? "active" : ""}" data-ab-verdict="${k}">${esc(meta.label)}</button>
              `).join("")}
            </div>
            <input type="text" id="abConclusionInput" class="input" style="flex:1;min-width:180px;" placeholder="填写复盘结论（如：点击率提升明显，保留新主图）" value="${esc(t.conclusion || "")}" />
            <button class="btn btn-primary" id="abSaveVerdictBtn">保存结论</button>
          </div>
        </div>
      `;
    }

    // 5. Past Tests Calendar / List Card
    const isCal = state.abTestViewMode !== "list";
    const [calY, calM] = state.abTestCalMonth.split("-");
    const listViewHtml = filteredTests.length ? `
      <div class="ab-horiz-list">
        ${filteredTests.map((t) => {
          const active = t.test_id === state.abTestSelectedId;
          const vm = AB_VERDICT_META[t.verdict] || AB_VERDICT_META.pending;
          return `
            <button type="button" class="ab-list-item ${active ? "active" : ""}" data-ab-select="${esc(t.test_id)}">
              <div class="ab-list-top">
                <span class="badge blue">${esc(t.change_type)}</span>
                <span class="badge ${t.status === "running" ? "amber" : ""}">${t.status === "running" ? "进行中" : "已结束"}</span>
                ${t.verdict !== "pending" ? `<span class="badge ${vm.cls}">${esc(vm.label)}</span>` : ""}
              </div>
              <div class="ab-list-name">${esc(t.name)}</div>
              <div class="ab-list-window">
                <span>${esc(t.window_label)}</span>
                ${t.duration_hours ? `<span class="muted">${t.duration_hours}h</span>` : ""}
              </div>
            </button>
          `;
        }).join("")}
      </div>
    ` : `<div class="empty-state" style="padding:22px 0;">当前商品暂无 A/B 测试记录，点击右上角「＋ 新建测试记录」或日历上的「＋」即可开始记录。</div>`;

    const historyCardHtml = `
      <div class="card">
        <div class="card-header" style="margin-bottom:10px;">
          <div>
            <div class="card-title">历史测试日历 · ${esc(activeItem ? (activeItem.alias || activeItem.title) : "未选择商品")} <span class="badge">${filteredTests.length} 条</span></div>
            <div class="card-sub">${isCal ? "点击日历上的测试标签定位曲线并查看多时段对比，点击日期右上角「＋」新建当日测试" : "点击测试卡片查看多时段对比与曲线"}</div>
          </div>
          <div class="toolbar">
            ${isCal ? `
              <div class="toolbar" style="gap:4px;">
                <button type="button" class="btn btn-ghost" id="abCalPrevBtn">◀</button>
                <strong style="min-width:86px;text-align:center;font-variant-numeric:tabular-nums;">${esc(calY)}年${esc(calM)}月</strong>
                <button type="button" class="btn btn-ghost" id="abCalNextBtn">▶</button>
                <button type="button" class="btn btn-ghost" id="abCalTodayBtn">本月</button>
              </div>
            ` : ""}
            <div class="preset-group" id="abViewModeToggle">
              <button type="button" class="pill ${isCal ? "active" : ""}" data-ab-view="calendar">日历</button>
              <button type="button" class="pill ${!isCal ? "active" : ""}" data-ab-view="list">列表</button>
            </div>
            <div class="preset-group" id="abFilterStatus">
              <button type="button" class="pill ${state.abTestFilterStatus === "all" ? "active" : ""}" data-ab-status="all">全部</button>
              <button type="button" class="pill ${state.abTestFilterStatus === "running" ? "active" : ""}" data-ab-status="running">进行中</button>
              <button type="button" class="pill ${state.abTestFilterStatus === "completed" ? "active" : ""}" data-ab-status="completed">已结束</button>
            </div>
          </div>
        </div>
        ${isCal ? renderAbCalendar(filteredTests, state.abTestSelectedId, state.abTestCalMonth) : listViewHtml}
      </div>
    `;

    $("viewRoot").innerHTML = `
      ${abSwitcherHtml}
      ${formHtml}
      ${overviewCardHtml}
      ${testDetailHtml}
      ${historyCardHtml}
    `;

    // Bind product card switcher
    $("viewRoot").querySelectorAll("[data-ab-pick-item]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const iid = btn.dataset.abPickItem;
        if (!iid || iid === state.hourlyFocusItemId) return;
        state.hourlyFocusItemId = iid;
        state.watchedAdsItemId = iid;
        state.abTestSelectedId = "";
        state.abTestLiveDate = "";
        renderAbTest();
      });
    });
    $("abGotoWatchBtn")?.addEventListener("click", gotoWatchedCards);

    const openNewForm = (presetDate = "") => {
      state.abTestEditingId = "";
      state.abTestPresetDate = presetDate || (curveData?.target_date || _localTodayIso());
      state.abTestShowForm = true;
      renderAbTest();
    };
    $("abNewBtn")?.addEventListener("click", () => openNewForm(""));

    // Bind granularity & curve controls
    $("abGranularityToggle")?.querySelectorAll("[data-ab-gran]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const next = btn.dataset.abGran;
        if (next === state.abTestGranularity) return;
        state.abTestGranularity = next;
        renderAbTest();
      });
    });
    $("abLiveDateSelect")?.addEventListener("change", (e) => {
      state.abTestLiveDate = e.target.value;
      renderAbTest();
    });
    $("abDailyDaysToggle")?.querySelectorAll("[data-ab-days]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.abTestDailyDays = Number(btn.dataset.abDays) || 14;
        renderAbTest();
      });
    });
    const mountCurveForMetric = (kpiKey) => {
      const kMeta = AB_KPI_TABS.find((k) => k.key === kpiKey) || AB_KPI_TABS[0];
      const host = $("abCurveHost");
      if (host) {
        const oldStage = $("abCurveStage");
        if (oldStage?._abRo) oldStage._abRo.disconnect();
        host.innerHTML = renderAbSmoothCurveChart(activeCurveSeries, kMeta.key, kMeta.label, kMeta.fmt, {
          granularity: gran,
          hasSelectedTest: Boolean(report && !report._error),
          bandLabel: curveData?.highlight_test ? `${curveData.highlight_test.change_type} · ${curveData.highlight_test.name}` : "A/B 测试时段",
        });
        $("abCurveScopeToggle")?.querySelectorAll("[data-ab-curve-scope]").forEach((btn) => {
          btn.addEventListener("click", () => {
            state.abTestCurveScope = btn.dataset.abCurveScope;
            renderAbTest();
          });
        });
      }
      bindAbCurveHover(activeCurveSeries, kMeta.key, kMeta.label, kMeta.fmt, {
        granularity: gran,
        bandLabel: curveData?.highlight_test ? `${curveData.highlight_test.change_type} · ${curveData.highlight_test.name}` : "A/B 测试时段",
        onMarkerSelect: (tid) => {
          state.abTestSelectedId = tid;
          renderAbTest();
        },
      });
    };

    $("abKpiStrip")?.querySelectorAll("[data-ab-kpi]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const nextKey = btn.dataset.abKpi;
        if (!nextKey || nextKey === state.abTestChartMetric) return;
        state.abTestChartMetric = nextKey;
        $("abKpiStrip").querySelectorAll("[data-ab-kpi]").forEach((b) => b.classList.toggle("active", b === btn));
        mountCurveForMetric(nextKey);
      });
    });
    $("abCurveScopeToggle")?.querySelectorAll("[data-ab-curve-scope]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.abTestCurveScope = btn.dataset.abCurveScope;
        renderAbTest();
      });
    });
    bindAbCurveHover(activeCurveSeries, activeKpiMeta.key, activeKpiMeta.label, activeKpiMeta.fmt, {
      granularity: gran,
      bandLabel: curveData?.highlight_test ? `${curveData.highlight_test.change_type} · ${curveData.highlight_test.name}` : "A/B 测试时段",
      onMarkerSelect: (tid) => {
        state.abTestSelectedId = tid;
        renderAbTest();
      },
    });

    // Bind calendar / list / daily-marker selection
    $("abViewModeToggle")?.querySelectorAll("[data-ab-view]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.abTestViewMode = btn.dataset.abView;
        renderAbTest();
      });
    });
    $("abFilterStatus")?.querySelectorAll("[data-ab-status]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.abTestFilterStatus = btn.dataset.abStatus;
        renderAbTest();
      });
    });
    const shiftCalMonth = (delta) => {
      const [y, m] = state.abTestCalMonth.split("-").map(Number);
      const d = new Date(y, m - 1 + delta, 1);
      state.abTestCalMonth = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
      renderAbTest();
    };
    $("abCalPrevBtn")?.addEventListener("click", () => shiftCalMonth(-1));
    $("abCalNextBtn")?.addEventListener("click", () => shiftCalMonth(1));
    $("abCalTodayBtn")?.addEventListener("click", () => {
      state.abTestCalMonth = _localTodayIso().slice(0, 7);
      renderAbTest();
    });
    $("viewRoot").querySelectorAll("[data-ab-add-date]").forEach((btn) => {
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        openNewForm(btn.dataset.abAddDate);
      });
    });
    $("viewRoot").querySelectorAll("[data-ab-select]").forEach((el) => {
      el.addEventListener("click", () => {
        const tid = el.dataset.abSelect;
        state.abTestSelectedId = tid;
        const picked = itemTests.find((x) => x.test_id === tid);
        if (picked && picked.start_at && gran === "live") {
          state.abTestLiveDate = String(picked.start_at).slice(0, 10);
        }
        renderAbTest();
      });
    });

    // Bind form
    if (state.abTestShowForm) {
      if ($("abFormStartHour")) $("abFormStartHour").value = defaultStart.hour;
      if ($("abFormEndHour")) $("abFormEndHour").value = defaultEnd.hour;

      let chosenType = defaultType;
      $("abFormTypePills")?.querySelectorAll("[data-ab-type]").forEach((btn) => {
        btn.addEventListener("click", () => {
          chosenType = btn.dataset.abType;
          $("abFormTypePills").querySelectorAll("[data-ab-type]").forEach((b) => b.classList.toggle("active", b === btn));
        });
      });

      const syncOngoingUi = () => {
        const ongoing = $("abFormOngoing")?.checked;
        $("abFormEndRow")?.classList.toggle("ab-disabled-row", !!ongoing);
        if ($("abFormEndDate")) $("abFormEndDate").disabled = !!ongoing;
        if ($("abFormEndHour")) $("abFormEndHour").disabled = !!ongoing;
      };
      $("abFormOngoing")?.addEventListener("change", syncOngoingUi);

      $("viewRoot").querySelectorAll("[data-ab-preset]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const day = $("abFormStartDate")?.value || _localTodayIso();
          const nowHr = String(new Date().getHours()).padStart(2, "0");
          const p = btn.dataset.abPreset;
          if (p === "day_0_12") {
            $("abFormStartDate").value = day;
            $("abFormStartHour").value = "00";
            $("abFormOngoing").checked = false;
            $("abFormEndDate").value = day;
            $("abFormEndHour").value = "12";
          } else if (p === "day_0_now") {
            $("abFormStartDate").value = day;
            $("abFormStartHour").value = "00";
            $("abFormOngoing").checked = true;
          } else if (p === "day_12_23") {
            $("abFormStartDate").value = day;
            $("abFormStartHour").value = "12";
            $("abFormOngoing").checked = false;
            $("abFormEndDate").value = day;
            $("abFormEndHour").value = "23";
          } else if (p === "now_ongoing") {
            $("abFormStartDate").value = _localTodayIso();
            $("abFormStartHour").value = nowHr;
            $("abFormOngoing").checked = true;
          }
          syncOngoingUi();
        });
      });

      const closeForm = () => {
        state.abTestShowForm = false;
        state.abTestEditingId = "";
        renderAbTest();
      };
      $("abFormCancelBtn")?.addEventListener("click", closeForm);
      $("abFormCancelTopBtn")?.addEventListener("click", closeForm);

      $("abFormSaveBtn")?.addEventListener("click", async () => {
        const errEl = $("abFormError");
        if (errEl) errEl.textContent = "";
        const name = ($("abFormName")?.value || "").trim();
        const sDate = $("abFormStartDate")?.value || "";
        const sHour = $("abFormStartHour")?.value || "00";
        const ongoing = !!$("abFormOngoing")?.checked;
        const eDate = $("abFormEndDate")?.value || "";
        const eHour = $("abFormEndHour")?.value || "12";
        const note = ($("abFormNote")?.value || "").trim();

        const payload = {
          action: "save",
          test_id: state.abTestEditingId || undefined,
          shop: state.shop || undefined,
          item_id: editingTest?.item_id || focusItemId,
          name,
          change_type: chosenType,
          start_at: sDate ? `${sDate}T${sHour}:00` : "",
          end_at: ongoing ? "" : (eDate ? `${eDate}T${eHour}:00` : ""),
          status: ongoing ? "running" : "completed",
          verdict: editingTest?.verdict || "pending",
          conclusion: editingTest?.conclusion || "",
          note,
        };
        try {
          const res = await postJson("/api/ab_tests", payload);
          state.abTestShowForm = false;
          state.abTestEditingId = "";
          if (res.saved?.test_id) {
            state.abTestSelectedId = res.saved.test_id;
            state.abTestCalMonth = String(res.saved.start_at || "").slice(0, 7) || state.abTestCalMonth;
            if (gran === "live") state.abTestLiveDate = String(res.saved.start_at || "").slice(0, 10);
          }
          await renderAbTest();
        } catch (err) {
          if (errEl) errEl.textContent = err.message || "保存失败";
        }
      });
    }

    // Bind selected test detail actions
    if (report && !report._error) {
      const t = report.test;
      $("abEditBtn")?.addEventListener("click", () => {
        state.abTestEditingId = t.test_id;
        state.abTestShowForm = true;
        renderAbTest();
      });
      $("abCompleteBtn")?.addEventListener("click", async () => {
        await postJson("/api/ab_tests", {
          action: "verdict",
          test_id: t.test_id,
          status: "completed",
          end_at: t.end_at || t.effective_end_at,
        });
        await renderAbTest();
      });
      $("abReopenBtn")?.addEventListener("click", async () => {
        await postJson("/api/ab_tests", {
          action: "verdict",
          test_id: t.test_id,
          status: "running",
          end_at: "",
        });
        await renderAbTest();
      });
      $("abDeleteBtn")?.addEventListener("click", async () => {
        if (!confirm(`确认删除测试记录「${t.name}」？`)) return;
        await postJson("/api/ab_tests", { action: "delete", test_id: t.test_id, shop: state.shop || undefined });
        state.abTestSelectedId = "";
        await renderAbTest();
      });

      let chosenVerdict = t.verdict || "pending";
      $("abVerdictPills")?.querySelectorAll("[data-ab-verdict]").forEach((btn) => {
        btn.addEventListener("click", () => {
          chosenVerdict = btn.dataset.abVerdict;
          $("abVerdictPills").querySelectorAll("[data-ab-verdict]").forEach((b) => b.classList.toggle("active", b === btn));
        });
      });
      $("abSaveVerdictBtn")?.addEventListener("click", async () => {
        const btn = $("abSaveVerdictBtn");
        if (btn) btn.disabled = true;
        try {
          await postJson("/api/ab_tests", {
            action: "verdict",
            test_id: t.test_id,
            verdict: chosenVerdict,
            conclusion: ($("abConclusionInput")?.value || "").trim(),
          });
          await renderAbTest();
        } finally {
          if (btn) btn.disabled = false;
        }
      });

      $("abModeToggle")?.querySelectorAll("[data-ab-mode]").forEach((btn) => {
        btn.addEventListener("click", () => {
          state.abTestMode = btn.dataset.abMode;
          renderAbTest();
        });
      });
      $("abToggleChannelsBtn")?.addEventListener("click", () => {
        state.abTestShowChannels = !state.abTestShowChannels;
        renderAbTest();
      });
    }
  }
  /* ==================== Watched Product Reviews (评价追踪) ==================== */

  let reviewsRenderSeq = 0;
  let reviewsPollSeq = 0;
  let reviewsExclusionsSeq = 0;
  let reviewsExclusionRefreshSeq = 0;
  let reviewsProductContextSeq = 0;
  let reviewsProductContextRevision = 0;

  function updateReviewsNavBadge(count) {
    const badge = $("reviewsNavBadge");
    if (!badge) return;
    const n = isNum(count) ? Math.max(0, Math.round(Number(count))) : 0;
    if (n > 0) {
      badge.textContent = n > 99 ? "99+" : String(n);
      badge.classList.remove("hidden");
    } else {
      badge.textContent = "";
      badge.classList.add("hidden");
    }
  }

  function resolveReviewsShop(watchData = null) {
    return String(state.shop || state.meta?.active_shop || watchData?.shop || state.reviewsShop || "").trim();
  }

  function isOrderScopeReviewFilter(filter = state.reviewsFilter) {
    const value = String(filter || "");
    return value === "excluded" || value === "awaiting_order";
  }

  // 订单号排除状态：旧版后端不下发 order_status 时一律按 normal 处理，保持兼容行为不变。
  function reviewOrderStatusOf(row) {
    const raw = String(row?.order_status ?? "").trim().toLowerCase();
    if (raw === "excluded" || raw === "awaiting_order") return raw;
    return "normal";
  }

  function isReviewOrderInactive(row) {
    return reviewOrderStatusOf(row) !== "normal";
  }

  function groupReviewOrderStatus(group) {
    const rows = [group?.row, ...(Array.isArray(group?.appends) ? group.appends : [])].filter(Boolean);
    if (rows.some((row) => reviewOrderStatusOf(row) === "excluded")) return "excluded";
    if (rows.some((row) => reviewOrderStatusOf(row) === "awaiting_order")) return "awaiting_order";
    return "normal";
  }

  // 前端与后端同规则校验：每行一个、去两端空白、1..32 位 ASCII 数字、批内去重、非法整批拒绝。
  function parseReviewExclusionInput(raw) {
    const text = String(raw ?? "");
    const lines = text.split(/\r?\n/);
    const valid = [];
    const invalid = [];
    const seen = new Set();
    let duplicates = 0;
    lines.forEach((line, index) => {
      const trimmed = line.trim();
      if (!trimmed) return;
      if (!/^[0-9]{1,32}$/.test(trimmed)) {
        invalid.push({ line: index + 1, value: trimmed });
        return;
      }
      if (seen.has(trimmed)) {
        duplicates += 1;
        return;
      }
      seen.add(trimmed);
      valid.push(trimmed);
    });
    return { valid, invalid, duplicates };
  }

  function ensureReviewExclusionsShop(shop) {
    const next = String(shop || "").trim();
    if (state.reviewsExclusionsShop === next) return;
    reviewsExclusionsSeq += 1;
    reviewsExclusionRefreshSeq += 1;
    const dialog = $("reviewExclusionsDialog");
    if (dialog && dialog.open) {
      try {
        if (typeof dialog.close === "function") dialog.close();
        else dialog.open = false;
      } catch (_) {}
    }
    state.reviewsExclusionsShop = next;
    state.reviewsExclusions = [];
    state.reviewsExclusionsLoaded = false;
    state.reviewsExclusionsOpen = false;
    state.reviewsExclusionsLoading = false;
    state.reviewsExclusionsSaving = false;
    state.reviewsExclusionsError = "";
    state.reviewsExclusionDraft = "";
    state.reviewsExclusionFormError = "";
    state.reviewsExclusionNotice = "";
  }

  function resetReviewExclusionsOnLeave() {
    reviewsExclusionsSeq += 1;
    reviewsExclusionRefreshSeq += 1;
    state.reviewsExclusionsOpen = false;
    state.reviewsExclusionsLoading = false;
    state.reviewsExclusionsSaving = false;
    const dialog = $("reviewExclusionsDialog");
    if (dialog && dialog.open) {
      try {
        if (typeof dialog.close === "function") dialog.close();
        else dialog.open = false;
      } catch (_) {}
    }
  }

  async function refreshReviewsNavBadge() {
    const shop = resolveReviewsShop();
    if (!shop) return;
    try {
      const data = await api("/api/reviews", {
        shop,
        filter: "actionable",
        handled: "unhandled",
        hide_default: "1",
        limit: 1,
      });
      if (resolveReviewsShop() !== shop) return;
      const resolved = resolveReviewCounts(data.counts, data.items || [], "all", "actionable", "unhandled");
      state.reviewsLastKnownUnhandledNeg = resolved.unhandledActionable;
      updateReviewsNavBadge(resolved.unhandledActionable);
    } catch (_) {}
  }

  // 淘宝官网只给年月日，后端统一归一为 00:00:00.000000+08:00。
  // 「精确到午夜零微秒」的 occurred_at 在卡片上只显示日期（不伪造 00:00 的钟点）。
  function isReviewMidnightStamp(ts) {
    const raw = String(ts ?? "").trim();
    if (!raw) return false;
    // 带偏移的 ISO 时间戳：换算到 +08:00（北京）后判午夜零微秒；不带偏移按本地墙上时间判。
    const iso = raw.match(/^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d{1,6}))?)?(Z|[+-]\d{2}:?\d{2})?$/);
    if (iso) {
      const [, y, mo, d, hh, mm, ss = "0", frac = "", tz = ""] = iso;
      if (/[1-9]/.test(frac)) return false;      // 有非零微秒：不是「午夜零微秒」
      let ms = Date.UTC(Number(y), Number(mo) - 1, Number(d), Number(hh), Number(mm), Number(ss), 0);
      if (tz && tz !== "Z") {
        const sign = tz[0] === "-" ? -1 : 1;
        const digits = tz.slice(1).replace(":", "");
        const off = sign * (Number(digits.slice(0, 2)) * 60 + Number(digits.slice(2))) * 60000;
        ms -= off;
      } else if (!tz) {
        // 无时区：按本地墙上时间，直接判是否 00:00:00。
        return Number(hh) === 0 && Number(mm) === 0 && Number(ss) === 0;
      }
      const cn = new Date(ms + 8 * 3600000);
      return cn.getUTCHours() === 0 && cn.getUTCMinutes() === 0 && cn.getUTCSeconds() === 0 && cn.getUTCMilliseconds() === 0;
    }
    const d = new Date(raw);
    if (Number.isNaN(d.getTime())) return false;
    return d.getHours() === 0 && d.getMinutes() === 0 && d.getSeconds() === 0 && d.getMilliseconds() === 0;
  }

  function formatReviewTime(ts, { dateOnlyIfMidnight = false } = {}) {
    if (!ts) return "—";
    const raw = String(ts).trim();
    if (!raw) return "—";
    if (dateOnlyIfMidnight && isReviewMidnightStamp(raw)) {
      // 日期按 +08:00 的墙上日期（与后端的 00:00:00.000000+08:00 对齐）。
      const isoDate = raw.match(/^(\d{4}-\d{2}-\d{2})/);
      if (isoDate) return isoDate[1];
    }
    const plainMatch = raw.match(/^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2})(?::\d{2})?$/);
    if (plainMatch) return `${plainMatch[1]} ${plainMatch[2]}`;
    const d = new Date(raw);
    if (!Number.isNaN(d.getTime())) {
      const pad = (v) => String(v).padStart(2, "0");
      return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
    }
    return shortTs(raw);
  }

  function safeReviewUrl(url, allowMedia = false) {
    const raw = String(url ?? "").trim();
    if (!raw) return "";
    if (/^https?:\/\//i.test(raw)) return raw;
    if (allowMedia && (/^data:image\//i.test(raw) || raw.startsWith("/"))) return raw;
    return "";
  }

  async function copyTextToClipboard(text) {
    const value = String(text ?? "").trim();
    if (!value) return false;
    if (typeof navigator !== "undefined" && navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      try {
        await navigator.clipboard.writeText(value);
        return true;
      } catch (_) {}
    }
    if (typeof document !== "undefined" && document.body && typeof document.createElement === "function") {
      try {
        const ta = document.createElement("textarea");
        ta.value = value;
        ta.setAttribute?.("readonly", "");
        if (ta.style) {
          ta.style.position = "fixed";
          ta.style.opacity = "0";
          ta.style.left = "-9999px";
        }
        document.body.append(ta);
        ta.focus?.();
        ta.select?.();
        const ok = Boolean(document.execCommand?.("copy"));
        ta.remove?.();
        return ok;
      } catch (_) {}
    }
    return false;
  }

  function groupReviewsForDisplay(items) {
    const rows = Array.isArray(items) ? items : [];
    // Keep the position of the first matching record. A parent supplied only for
    // context must never become a handle/undo target or count as a page result.
    const groups = [];
    const byParent = new Map();
    for (const row of rows) {
      if (!row) continue;
      const append = row.rate_type === "append";
      const parentId = append ? row.parent_feed_id : row.feed_id;
      const key = parentId && JSON.stringify([String(row.item_id || ""), String(parentId)]);
      const group = key && byParent.get(key);
      if (!group) {
        const entry = {kind: append ? "standalone_append" : "main", row, appends: []};
        groups.push(entry);
        if (key) byParent.set(key, entry);
      } else if (append) {
        group.appends.push(row);
      } else if (group.kind === "standalone_append") {
        group.appends.unshift(group.row);
        group.row = row;
        group.kind = "main";
      }
    }
    return groups;
  }

  function reviewSentimentOf(row) {
    if (!row || typeof row !== "object") return "";
    const sentiment = String(row.sentiment || "").trim();
    if (["non_positive", "pending", "positive", "empty"].includes(sentiment)) return sentiment;
    const emotion = String(row.emotion || "").trim();
    if (emotion === "negative") return "non_positive";
    if (emotion === "pending") return "pending";
    if (emotion === "positive") return "positive";
    if (emotion === "neutral") return "neutral";
    return "";
  }

  function isReviewMediaAlert(row) {
    if (!row || typeof row !== "object") return false;
    return row.alert_reason === "media" || row.alert_reason === "media_and_non_positive";
  }

  function isReviewNonPositive(row) {
    if (!row || typeof row !== "object") return false;
    return row.alert_reason === "media_and_non_positive"
      || row.sentiment === "non_positive"
      || (!row.sentiment && row.emotion === "negative");
  }

  function isReviewPending(row) {
    if (!row || typeof row !== "object") return false;
    return row.sentiment === "pending" || (!row.sentiment && row.emotion === "pending");
  }

  function isReviewActionable(row) {
    if (!row || typeof row !== "object") return false;
    if (isReviewOrderInactive(row)) return false;
    if (isReviewDefault(row)) return reviewHasMedia(row);
    if (typeof row.needs_action === "boolean") return row.needs_action;
    if (row.alert_reason && row.alert_reason !== "none") return true;
    return isReviewNonPositive(row) || isReviewPending(row) || isReviewMediaAlert(row);
  }

  function reviewMediaOf(row) {
    return Array.isArray(row?.media) ? row.media.filter(Boolean) : [];
  }

  function reviewHasMedia(row) {
    return reviewMediaOf(row).length > 0;
  }

  // 平台默认模板（无媒体、无有效文字）在服务端被标记 is_default；前端仅在「隐藏默认评价」开启时忽略它。
  function isReviewDefault(row) {
    if (!row || typeof row !== "object") return false;
    if (typeof row.is_default === "boolean") return row.is_default;
    return row.is_default === 1 || row.is_default === "1" || row.is_default === true;
  }

  // 「待复核」= 带图/视频且文字不是非正面（正面 / 无有效文字 / 待 AI）。
  // 带媒体但 AI 判非正面的不在此列——它属于非正面，必须单独醒目。
  function isReviewMediaReview(row) {
    if (!row || typeof row !== "object") return false;
    if (isReviewNonPositive(row)) return false;
    if (row.alert_reason === "media") return true;
    return reviewHasMedia(row);
  }


  function reviewRowSeverity(row) {
    if (!row || typeof row !== "object") return 0;
    if (row.alert_reason === "media_and_non_positive") return 5;
    if (isReviewNonPositive(row)) return 4;
    if (row.alert_reason === "media") return 3;
    if (isReviewPending(row)) return 2;
    if (reviewSentimentOf(row) === "positive") return 1;
    return 0;
  }

  function reviewAppendLabel(days) {
    if (!isNum(days) || !Number.isInteger(Number(days)) || Number(days) < 0) return "追评";
    return Number(days) === 0 ? "当天追评" : `${Number(days)}天后追评`;
  }

  function renderReviewBadges(row, options = {}) {
    const alertReason = String(row?.alert_reason || "").trim();
    const sentiment = reviewSentimentOf(row);
    const suppressAction = options && typeof options.suppressAction === "boolean"
      ? options.suppressAction
      : isReviewOrderInactive(row);
    if (isReviewDefault(row)) {
      return '<span class="badge">平台默认评价</span>' + (!suppressAction && isReviewMediaReview(row)
        ? '<span class="badge review-badge-media">带图/视频 · 待复核</span>' : "");
    }
    if (suppressAction) {
      // 已排除 / 待补单号不呈现「待识别 / 待复核」等行动性标签，只保留真实历史判定。
      if (isReviewNonPositive(row)) return `<span class="badge red">AI判定 · 非正面</span>`;
      if (alertReason === "media") {
        if (sentiment === "positive") return `<span class="badge green">文字正面</span>`;
        if (sentiment === "empty") return `<span class="badge review-badge-empty">无有效文字</span>`;
        return "";
      }
      if (sentiment === "positive") return `<span class="badge green">AI判定 · 纯好评</span>`;
      if (sentiment === "pending") return "";
      if (sentiment === "empty") return `<span class="badge review-badge-empty">无图无字</span>`;
      if (sentiment === "neutral") return `<span class="badge">中性</span>`;
      return `<span class="badge">未识别</span>`;
    }
    if (alertReason === "media_and_non_positive") {
      return `<span class="badge review-badge-media-nonpos">带图/视频 · 非正面 ⚠</span>`;
    }
    if (alertReason === "media") {
      const badges = [`<span class="badge review-badge-media">带图/视频 · 待复核</span>`];
      if (sentiment === "positive") badges.push(`<span class="badge review-badge-media-text-pos">文字正面 · 仍需看图</span>`);
      else if (sentiment === "pending") badges.push(`<span class="badge blue">待识别 · AI暂未判定</span>`);
      else if (sentiment === "non_positive") badges.push(`<span class="badge red">AI判定 · 非正面</span>`);
      else if (sentiment === "empty") badges.push(`<span class="badge review-badge-empty">无有效文字 · 需看图</span>`);
      return badges.join("");
    }
    if (isReviewNonPositive(row)) return `<span class="badge red">AI判定 · 非正面</span>`;
    if (sentiment === "pending") return `<span class="badge blue">待识别 · AI暂未判定</span>`;
    if (sentiment === "positive") return `<span class="badge green">AI判定 · 纯好评</span>`;
    if (sentiment === "empty") return `<span class="badge review-badge-empty">无图无字</span>`;
    if (sentiment === "neutral") return `<span class="badge">中性</span>`;
    return `<span class="badge">未识别</span>`;
  }

  function resolveReviewCounts(counts, items, activeItemId, filter, handled) {
    const perItemUnhandledNeg = {};
    const rows = Array.isArray(items) ? items : [];

    const readItemCount = (val) => {
      if (isNum(val)) return Math.max(0, Math.round(Number(val)));
      if (val && typeof val === "object") {
        const candidate = val.unhandled_actionable
          ?? val.unhandled_negative
          ?? val.negative_unhandled
          ?? val.unhandled
          ?? val.count;
        if (isNum(candidate)) return Math.max(0, Math.round(Number(candidate)));
      }
      return null;
    };

    const rawByItem = counts?.by_item ?? counts?.unhandled_negative_by_item ?? counts?.items;
    if (Array.isArray(rawByItem)) {
      for (const entry of rawByItem) {
        if (!entry || !entry.item_id) continue;
        const cnt = readItemCount(entry);
        if (cnt !== null) perItemUnhandledNeg[String(entry.item_id)] = cnt;
      }
    } else if (rawByItem && typeof rawByItem === "object") {
      for (const [k, v] of Object.entries(rawByItem)) {
        const cnt = readItemCount(v);
        if (cnt !== null) perItemUnhandledNeg[String(k)] = cnt;
      }
    }

    const explicitTotal = counts?.unhandled_actionable
      ?? counts?.global_unhandled_negative
      ?? counts?.unhandled_negative
      ?? counts?.negative_unhandled
      ?? counts?.total_unhandled_negative;
    let unhandledActionable = null;
    if (isNum(explicitTotal)) {
      unhandledActionable = Math.max(0, Math.round(Number(explicitTotal)));
    } else if (Object.keys(perItemUnhandledNeg).length > 0) {
      unhandledActionable = Object.values(perItemUnhandledNeg).reduce((sum, v) => sum + v, 0);
    } else if ((filter === "actionable" || filter === "negative") && handled === "unhandled") {
      const unhandledRows = rows.filter((r) => !r.handled && !isReviewOrderInactive(r));
      if (!activeItemId || activeItemId === "all") {
        unhandledActionable = unhandledRows.length;
        for (const r of unhandledRows) {
          const iid = String(r.item_id || "");
          if (iid) perItemUnhandledNeg[iid] = (perItemUnhandledNeg[iid] || 0) + 1;
        }
      } else {
        perItemUnhandledNeg[String(activeItemId)] = unhandledRows.length;
        unhandledActionable = isNum(state.reviewsLastKnownUnhandledNeg)
          ? Math.max(Number(state.reviewsLastKnownUnhandledNeg), unhandledRows.length)
          : unhandledRows.length;
      }
    } else if (isNum(state.reviewsLastKnownUnhandledNeg)) {
      unhandledActionable = Number(state.reviewsLastKnownUnhandledNeg);
    } else {
      unhandledActionable = 0;
    }

    let unhandledPending = 0;
    if (isNum(counts?.unhandled_pending)) {
      unhandledPending = Math.max(0, Math.round(Number(counts.unhandled_pending)));
    } else if (filter === "pending" && handled === "unhandled") {
      unhandledPending = rows.filter((r) => !r.handled && !isReviewOrderInactive(r)).length;
    } else if ((filter === "actionable" || filter === "negative") && handled === "unhandled") {
      unhandledPending = rows.filter((r) => !r.handled && !isReviewOrderInactive(r) && isReviewPending(r)).length;
    }

    const unhandledMedia = isNum(counts?.unhandled_media)
      ? Math.max(0, Math.round(Number(counts.unhandled_media)))
      : 0;
    const unhandledNonPositive = isNum(counts?.unhandled_non_positive)
      ? Math.max(0, Math.round(Number(counts.unhandled_non_positive)))
      : 0;
    // 待复核（带媒体且非 non_positive）：新契约带 unhandled_media_review；旧后端退回 unhandled_media 近似。
    const unhandledMediaReview = isNum(counts?.unhandled_media_review)
      ? Math.max(0, Math.round(Number(counts.unhandled_media_review)))
      : (filter === "media_review" && handled === "unhandled"
          ? rows.filter((r) => !r.handled && !isReviewOrderInactive(r) && isReviewMediaReview(r)).length
          : 0);
    // 被隐藏的无媒体默认评价数量（用于「已隐藏 N 条」提示）。
    const unhandledDefault = isNum(counts?.unhandled_default)
      ? Math.max(0, Math.round(Number(counts.unhandled_default)))
      : 0;

    const rawRecent = counts?.recent_total ?? counts?.total_recent ?? counts?.total ?? counts?.all;
    const recentTotal = isNum(rawRecent) ? Math.max(0, Math.round(Number(rawRecent))) : null;

    return {
      totalUnhandledNeg: unhandledActionable,
      unhandledActionable,
      unhandledPending,
      unhandledMedia,
      unhandledMediaReview,
      unhandledNonPositive,
      unhandledDefault,
      recentTotal,
      perItemUnhandledNeg,
      byItem: perItemUnhandledNeg,
    };
  }

  function resolveScopedReviewCount(counts, items, activeItemId, field, visiblePredicate = null) {
    const rows = Array.isArray(items) ? items : [];
    const isSingleItem = Boolean(activeItemId && activeItemId !== "all");
    const targetId = isSingleItem ? String(activeItemId) : "";

    let count = null;
    if (!isSingleItem) {
      if (isNum(counts?.[field])) count = Math.max(0, Math.round(Number(counts[field])));
    } else {
      const rawByItem = counts?.by_item ?? counts?.unhandled_negative_by_item ?? counts?.items;
      let itemEntry = null;
      if (Array.isArray(rawByItem)) {
        itemEntry = rawByItem.find((entry) => String(entry?.item_id || "") === targetId) || null;
      } else if (rawByItem && typeof rawByItem === "object" && Object.hasOwn(rawByItem, targetId)) {
        itemEntry = rawByItem[targetId];
      }
      if (itemEntry && typeof itemEntry === "object" && isNum(itemEntry[field])) {
        count = Math.max(0, Math.round(Number(itemEntry[field])));
      }
    }
    if (count !== null) return count;
    if (typeof visiblePredicate === "function") {
      return rows.filter((row) => {
        if (!row || row.handled || isReviewOrderInactive(row)) return false;
        if (isSingleItem && String(row.item_id || "") !== targetId) return false;
        return visiblePredicate(row);
      }).length;
    }
    return 0;
  }

  function resolveScopedPendingCount(counts, items, activeItemId, filter) {
    const count = resolveScopedReviewCount(counts, items, activeItemId, "unhandled_pending");
    if (count || filter !== "pending") return count;
    return resolveScopedReviewCount(null, items, activeItemId, "unhandled_pending", isReviewPending);
  }

  function adjustLocalReviewCounts(row, nextHandled) {
    if (!row) return;
    if (isReviewOrderInactive(row)) return;
    const actionable = isReviewActionable(row);
    const pending = isReviewPending(row);
    const media = isReviewMediaAlert(row);
    const nonPositive = isReviewNonPositive(row);
    if (!actionable && !pending && !media && !nonPositive) return;
    const delta = nextHandled ? -1 : 1;
    const clamp = (v) => Math.max(0, Math.round(Number(v || 0)) + delta);
    if (actionable && isNum(state.reviewsLastKnownUnhandledNeg)) {
      state.reviewsLastKnownUnhandledNeg = clamp(state.reviewsLastKnownUnhandledNeg);
    }
    const counts = state.reviewsCounts;
    if (!counts || typeof counts !== "object") return;
    if (actionable) {
      for (const key of [
        "unhandled_actionable",
        "global_unhandled_negative",
        "unhandled_negative",
        "negative_unhandled",
        "total_unhandled_negative",
      ]) {
        if (isNum(counts[key])) counts[key] = clamp(counts[key]);
      }
    }
    if (pending && isNum(counts.unhandled_pending)) {
      counts.unhandled_pending = clamp(counts.unhandled_pending);
    }
    if (media && isNum(counts.unhandled_media)) {
      counts.unhandled_media = clamp(counts.unhandled_media);
    }
    if (isReviewMediaReview(row) && isNum(counts.unhandled_media_review)) {
      counts.unhandled_media_review = clamp(counts.unhandled_media_review);
    }
    if (nonPositive && isNum(counts.unhandled_non_positive)) {
      counts.unhandled_non_positive = clamp(counts.unhandled_non_positive);
    }
    if (isReviewDefault(row) && isNum(counts.unhandled_default)) {
      counts.unhandled_default = clamp(counts.unhandled_default);
    }
    if (!actionable && !pending) return;
    const iid = String(row.item_id || "");
    const byItemContainers = new Set([counts.by_item, counts.unhandled_negative_by_item, counts.items].filter(Boolean));
    if (!iid || !byItemContainers.size) return;
    for (const rawByItem of byItemContainers) {
      if (Array.isArray(rawByItem)) {
        const hit = rawByItem.find((x) => String(x?.item_id || "") === iid);
        if (hit) {
          if (actionable) {
            for (const key of ["unhandled_actionable", "unhandled_negative", "negative_unhandled", "unhandled", "count"]) {
              if (isNum(hit[key])) hit[key] = clamp(hit[key]);
            }
          }
          if (pending && isNum(hit.unhandled_pending)) {
            hit.unhandled_pending = clamp(hit.unhandled_pending);
          }
        }
      } else if (typeof rawByItem === "object" && Object.hasOwn(rawByItem, iid)) {
        const cur = rawByItem[iid];
        if (isNum(cur)) {
          if (actionable) rawByItem[iid] = clamp(cur);
        } else if (cur && typeof cur === "object") {
          if (actionable) {
            for (const key of ["unhandled_actionable", "unhandled_negative", "negative_unhandled", "unhandled", "count"]) {
              if (isNum(cur[key])) cur[key] = clamp(cur[key]);
            }
          }
          if (pending && isNum(cur.unhandled_pending)) {
            cur.unhandled_pending = clamp(cur.unhandled_pending);
          }
        }
      }
    }
  }

  function collectVisibleUnhandledReviewKeys(groups, maxCount = 100) {
    const keys = [];
    const seen = new Set();
    for (const g of (Array.isArray(groups) ? groups : [])) {
      if (!g) continue;
      if (groupReviewOrderStatus(g) !== "normal") continue;
      const rows = [g.row, ...(Array.isArray(g.appends) ? g.appends : [])];
      for (const row of rows) {
        if (!row || row.handled || !row.feed_id || !isReviewActionable(row)) continue;
        const rateType = row.rate_type || "main";
        const keyId = `${rateType}:${row.feed_id}`;
        if (seen.has(keyId)) continue;
        seen.add(keyId);
        keys.push({
          feed_id: String(row.feed_id),
          rate_type: rateType,
          review_version: isNum(row.review_version) ? Number(row.review_version) : (row.review_version ?? 1),
        });
        if (keys.length >= maxCount) return keys;
      }
    }
    return keys;
  }

  function stopReviewsPolling() {
    reviewsPollSeq += 1;
    if (state.reviewsPollTimer) {
      clearTimeout(state.reviewsPollTimer);
      state.reviewsPollTimer = null;
    }
  }

  const REVIEW_STATUS_MESSAGES = {
    login: "千牛登录已失效，请重新登录后手动刷新",
    risk: "千牛触发风控，请确认页面状态后重试",
    identity_unverified: "店铺身份未核验，请确认账号绑定后重试",
    binding_required: "当前店铺尚未绑定千牛取数账号，请到「账号与连接」配置后再刷新评价",
    binding_conflict: "千牛绑定与现有店铺配置冲突，请核对当前店铺和已有绑定后重试",
    bridge_busy: "本机取数桥正被其他采集任务占用，请稍后再试",
    bridge_unavailable: "未检测到 Chrome 千牛取数桥连接，请确认浏览器已打开并启用喵助理取数扩展",
    bridge_upgrade_required: "当前 Chrome 千牛取数扩展版本过低，请更新至最新版本后重新检测",
    not_logged_in: "千牛卖家后台尚未登录，请先在 Chrome 中登录千牛后再重试",
    shop_mismatch: "当前 Chrome 登录的千牛店铺与看板店铺不一致，请切换至目标店铺账号后重试",
    probe_failed: "检测千牛店铺绑定状态失败，请确认 Chrome 取数扩展运行正常后重试",
    fetch_failed: "拉取千牛评价失败，请确认千牛页面与网络状态后重试",
    collection_busy: "当前正在采集中，请稍后再试",
    timeout: "评价同步超时，请确认千牛取数扩展与网络状态后重试",
    ai_not_configured: "尚未配置「评价情感判定」AI 模型，请先到 AI 配置页绑定模型",
    reclassify_busy: "AI 补识别正在进行中，请稍候片刻再试",
    binding_changed: "采集期间千牛店铺绑定发生了变化，请重新刷新确认当前绑定",
    config_changed: "采集期间评价监控配置（关注商品 / 开关）发生了变化，请刷新后重试",
    source_conflict: "同一评价同时来自千牛和淘宝官网且内容冲突，已保留原记录，请稍后刷新确认",
    interrupted: "上次评价同步被意外中断（应用重启或退出），请手动刷新重新采集",
  };

  // 淘宝官网采集自己失败时（不是千牛）的措辞：不能说成「千牛登录失效 / 千牛风控」。
  const REVIEW_STATUS_MESSAGES_TAOBAO = {
    login: "淘宝官网登录已失效，请重新登录淘宝后手动刷新",
    risk: "淘宝官网触发风控，请稍后再试或稍后手动刷新",
    identity_unverified: "淘宝官网账号身份未核验，请确认已登录的淘宝账号后重试",
    fetch_failed: "从淘宝官网拉取评价失败，请检查网络后重试",
    timeout: "淘宝官网采集超时，请检查网络后重试",
  };

  function reviewStatusMessage(reason, fallback = "评价同步异常，请稍后重试", source = "") {
    const raw = String(reason ?? "").trim();
    if (!raw) return fallback;
    const lower = raw.toLowerCase();
    const preferTaobao = String(source ?? "").trim().toLowerCase() === "taobao";
    const pick = (table) => {
      if (Object.hasOwn(table, lower)) return table[lower];
      for (const [code, msg] of Object.entries(table)) {
        if (lower.startsWith(`${code}:`) || lower.includes(`(${code})`)) return msg;
      }
      return null;
    };
    if (preferTaobao) {
      const taobaoMsg = pick(REVIEW_STATUS_MESSAGES_TAOBAO);
      if (taobaoMsg) return taobaoMsg;
    }
    const qiMsg = pick(REVIEW_STATUS_MESSAGES);
    if (qiMsg) return qiMsg;
    if (/^[a-z0-9_.-]+$/.test(raw)) {
      return fallback;
    }
    return raw;
  }

  const REVIEW_SOURCE_LABELS = {
    qianniu: "千牛全店",
    taobao: "淘宝官网",
  };

  // 回退说明保持简明：只说「为什么回退 + 已改用官网」，覆盖范围由「有限覆盖」提醒单独说明。
  const REVIEW_FALLBACK_MESSAGES = {
    login: "千牛登录失效，已改用淘宝官网采集",
    fetch_failed: "千牛取数失败，已改用淘宝官网采集",
    risk: "千牛触发风控，已改用淘宝官网采集",
    bridge_unavailable: "未检测到千牛取数桥，已改用淘宝官网采集",
    bridge_upgrade_required: "千牛取数扩展版本过低，已改用淘宝官网采集",
    not_logged_in: "千牛尚未登录，已改用淘宝官网采集",
    binding_required: "未绑定千牛，已改用淘宝官网采集",
    identity_unverified: "店铺身份未核验，已改用淘宝官网采集",
    shop_mismatch: "千牛登录店铺与看板店铺不一致，已改用淘宝官网采集",
    timeout: "千牛取数超时，已改用淘宝官网采集",
  };

  function reviewSourceLabel(source) {
    const key = String(source ?? "").trim().toLowerCase();
    return REVIEW_SOURCE_LABELS[key] || "";
  }

  // 回退原因固定码 → 可读说明；未知码返回空串（不展示原始英文码）。
  function reviewFallbackMessage(reason) {
    const key = String(reason ?? "").trim().toLowerCase();
    if (!key) return "";
    if (Object.hasOwn(REVIEW_FALLBACK_MESSAGES, key)) return REVIEW_FALLBACK_MESSAGES[key];
    for (const [code, msg] of Object.entries(REVIEW_FALLBACK_MESSAGES)) {
      if (key.startsWith(`${code}:`) || key.includes(`(${code})`)) return msg;
    }
    return "";
  }

  // 淘宝官网只覆盖本店启用的关注商品公开评价：有限覆盖说明，非全店。
  const REVIEW_TAOBAO_SCOPE_NOTE = "仅覆盖本店启用的关注商品公开评价，非全店覆盖";

  // 判断这次失败来自千牛还是淘宝官网：优先用后端给的 last_error_source（本次错误的来源，不是上次成功来源）。
  // 只有旧版后端没有该字段时才退回启发式：最近一次成功来源是官网，或未绑千牛（只有官网这条路）。
  function reviewFailureSource(sync) {
    if (!sync || typeof sync !== "object") return "";
    if (Object.hasOwn(sync, "last_error_source")) {
      const errSource = String(sync.last_error_source ?? "").trim().toLowerCase();
      return (errSource === "qianniu" || errSource === "taobao") ? errSource : "";
    }
    const lastSource = String(sync.last_source ?? "").trim().toLowerCase();
    if (lastSource === "taobao") return "taobao";
    const taobaoAvailable = sync.taobao_available === true || sync.taobao_available === "true";
    if (sync.bound === false && taobaoAvailable) return "taobao";
    return "";
  }

  function buildReviewQueryParams(cursor = "", shopOverride = "") {
    const shop = shopOverride || resolveReviewsShop();
    const filter = state.reviewsFilter || "actionable";
    const handled = (isOrderScopeReviewFilter(filter) && !state.reviewsHandledManual)
      ? "all"
      : (state.reviewsHandled || "unhandled");
    const params = {
      shop,
      filter,
      handled,
      // 默认隐藏没有图片或视频的平台占位评价。
      hide_default: state.reviewsHideDefault === false ? "0" : "1",
      limit: 20,
    };
    if (state.reviewsItemId && state.reviewsItemId !== "all") {
      params.item_id = state.reviewsItemId;
    }
    if (cursor) params.cursor = cursor;
    return params;
  }

  function normalizeReviewFilterState() {
    const filter = state.reviewsFilter || "actionable";
    state.reviewsFilter = filter;
    const prevFilter = state.reviewsLastFilter || "";
    const prevDedicated = isOrderScopeReviewFilter(prevFilter);
    const nextDedicated = isOrderScopeReviewFilter(filter);
    if (!prevFilter) {
      if (nextDedicated) {
        state.reviewsHandled = "all";
        state.reviewsHandledManual = false;
      } else {
        state.reviewsHandled = state.reviewsHandled === "all" ? "all" : "unhandled";
        state.reviewsNormalHandled = state.reviewsHandled;
      }
    } else if (!nextDedicated) {
      if (prevDedicated) {
        state.reviewsHandled = state.reviewsNormalHandled === "all" ? "all" : "unhandled";
        state.reviewsHandledManual = false;
      } else {
        state.reviewsHandled = state.reviewsHandled === "all" ? "all" : "unhandled";
        state.reviewsNormalHandled = state.reviewsHandled;
      }
    } else if (!prevDedicated) {
      state.reviewsNormalHandled = state.reviewsHandled === "all" ? "all" : "unhandled";
      state.reviewsHandled = "all";
      state.reviewsHandledManual = false;
    } else if (prevFilter !== filter) {
      state.reviewsHandled = "all";
      state.reviewsHandledManual = false;
    } else if (!state.reviewsHandledManual) {
      state.reviewsHandled = "all";
    }
    state.reviewsLastFilter = filter;
  }

  function applyReviewExclusionsPayload(data, shop, fallbackIds = null) {
    let ids = Array.isArray(data?.order_ids)
      ? data.order_ids.map((v) => String(v ?? "").trim()).filter((v) => /^[0-9]{1,32}$/.test(v))
      : (Array.isArray(fallbackIds) ? fallbackIds : state.reviewsExclusions);
    ids = [...new Set(ids)];
    state.reviewsExclusions = ids;
    state.reviewsExclusionsShop = String(shop || "").trim();
    state.reviewsExclusionsLoaded = true;
  }

  async function loadReviewExclusions() {
    const shop = resolveReviewsShop();
    ensureReviewExclusionsShop(shop);
    const seq = ++reviewsExclusionsSeq;
    if (!shop) {
      state.reviewsExclusionsLoading = false;
      state.reviewsExclusionsError = "未识别当前店铺，无法管理订单排除名单";
      renderReviewExclusionsDialogContent();
      return;
    }
    state.reviewsExclusionsLoading = true;
    state.reviewsExclusionsError = "";
    renderReviewExclusionsDialogContent();
    try {
      const data = await api("/api/reviews/exclusions", { shop });
      if (seq !== reviewsExclusionsSeq || resolveReviewsShop() !== shop) return;
      applyReviewExclusionsPayload(data, shop);
      state.reviewsExclusionsLoading = false;
      renderReviewExclusionsDialogContent();
    } catch (err) {
      if (seq !== reviewsExclusionsSeq || resolveReviewsShop() !== shop) return;
      state.reviewsExclusionsLoading = false;
      state.reviewsExclusionsError = "加载排除名单失败：" + formatApiError(err);
      renderReviewExclusionsDialogContent();
      showToast("加载订单排除名单失败：" + formatApiError(err), "error");
    }
  }

  async function refreshReviewsAfterExclusionChange(shop, refreshSeq = reviewsExclusionRefreshSeq) {
    const renderSeq = reviewsRenderSeq;
    try {
      const data = await api("/api/reviews", buildReviewQueryParams("", shop));
      if (refreshSeq !== reviewsExclusionRefreshSeq
        || renderSeq !== reviewsRenderSeq || resolveReviewsShop() !== shop || state.tab !== "watched_reviews") return;
      state.reviewsItems = Array.isArray(data.items) ? data.items : [];
      state.reviewsNextCursor = data.next_cursor || null;
      if (data.sync) state.reviewsSync = { ...(state.reviewsSync || {}), ...data.sync };
      if (data.counts !== undefined) state.reviewsCounts = data.counts;
      renderWatchedReviewsDom();
    } catch (err) {
      if (refreshSeq === reviewsExclusionRefreshSeq
        && renderSeq === reviewsRenderSeq && resolveReviewsShop() === shop && state.tab === "watched_reviews") {
        showToast("排除名单已更新，但刷新评价列表失败：" + formatApiError(err), "error", 4600);
      }
    }
  }

  async function mutateReviewExclusions(action, rawIds, options = {}) {
    if (state.reviewsExclusionsSaving) return;
    const shop = resolveReviewsShop();
    const ids = [...new Set((Array.isArray(rawIds) ? rawIds : []).map((v) => String(v ?? "").trim()).filter(Boolean))];
    if (!shop) {
      state.reviewsExclusionFormError = "未识别当前店铺，无法修改订单排除名单";
      renderReviewExclusionsDialogContent();
      return;
    }
    if (!ids.length || ids.length > 500) {
      state.reviewsExclusionFormError = !ids.length
        ? "请输入要添加的订单号（每行一个）"
        : "单次最多操作 500 个订单号，请分批处理";
      renderReviewExclusionsDialogContent();
      return;
    }
    ensureReviewExclusionsShop(shop);
    const seq = ++reviewsExclusionsSeq;
    const refreshSeq = ++reviewsExclusionRefreshSeq;
    state.reviewsExclusionsLoading = false;
    const tab = state.tab;
    const previousIds = new Set((state.reviewsExclusions || []).map(String));
    const duplicateInputCount = Math.max(0, Number(options.duplicateInputCount) || 0);
    state.reviewsExclusionsSaving = true;
    state.reviewsExclusionFormError = "";
    state.reviewsExclusionNotice = "";
    renderReviewExclusionsDialogContent();
    try {
      const data = await postJson("/api/reviews/exclusions", { shop, action, order_ids: ids });
      if (seq !== reviewsExclusionsSeq || resolveReviewsShop() !== shop
        || state.tab !== tab || state.reviewsExclusionsShop !== shop) return;
      let fallbackIds = null;
      if (!Array.isArray(data?.order_ids)) {
        fallbackIds = action === "add"
          ? [...new Set([...(state.reviewsExclusions || []), ...ids])]
          : (state.reviewsExclusions || []).filter((id) => !ids.includes(String(id)));
      }
      const changedFallback = action === "add"
        ? ids.filter((id) => !previousIds.has(id)).length
        : ids.filter((id) => previousIds.has(id)).length;
      const changed = isNum(data?.changed) ? Math.max(0, Math.round(Number(data.changed))) : changedFallback;
      applyReviewExclusionsPayload(data, shop, fallbackIds);
      state.reviewsExclusionsSaving = false;
      state.reviewsExclusionFormError = "";
      if (action === "add") {
        const dedupedCount = Math.max(0, ids.length - changed) + duplicateInputCount;
        state.reviewsExclusionDraft = "";
        state.reviewsExclusionNotice = changed > 0
          ? `已添加 ${changed} 个订单号${dedupedCount > 0 ? `（已自动去重 ${dedupedCount} 个重复单号）` : ""}`
          : `这些订单号均已在当前店铺的排除名单中，未新增${dedupedCount > 0 ? `（已自动去重 ${dedupedCount} 个重复单号）` : ""}`;
      } else {
        state.reviewsExclusionNotice = changed > 0
          ? `已移除 ${changed} 个订单号，相关评价恢复正常判定`
          : "该订单号已不在排除名单中";
      }
      renderReviewExclusionsDialogContent();
      showToast(state.reviewsExclusionNotice, "success", 3600);
      await refreshReviewsAfterExclusionChange(shop, refreshSeq);
    } catch (err) {
      if (seq !== reviewsExclusionsSeq || resolveReviewsShop() !== shop
        || state.tab !== tab || state.reviewsExclusionsShop !== shop) return;
      const verb = action === "add" ? "添加" : "移除";
      state.reviewsExclusionFormError = `${verb}失败：${formatApiError(err)}`;
      renderReviewExclusionsDialogContent();
      showToast(`订单排除名单${verb}失败：${formatApiError(err)}`, "error", 4600);
    } finally {
      if (seq === reviewsExclusionsSeq && resolveReviewsShop() === shop
        && state.tab === tab && state.reviewsExclusionsShop === shop) {
        state.reviewsExclusionsSaving = false;
        renderReviewExclusionsDialogContent();
      }
    }
  }

  function readReviewExclusionDraftFromDom() {
    const domInput = $("reviewExclusionsInput");
    const bodyInput = $("reviewExclusionsBody")?.querySelector?.("#reviewExclusionsInput");
    if (bodyInput && typeof bodyInput.value === "string" && bodyInput.value !== "") return bodyInput.value;
    if (domInput && typeof domInput.value === "string" && domInput.value !== "") return domInput.value;
    return state.reviewsExclusionDraft || "";
  }

  async function addReviewExclusionsFromDraft() {
    if (state.reviewsExclusionsSaving) return;
    const raw = readReviewExclusionDraftFromDom();
    state.reviewsExclusionDraft = raw;
    state.reviewsExclusionNotice = "";
    const parsed = parseReviewExclusionInput(raw);
    if (!String(raw || "").trim()) {
      state.reviewsExclusionFormError = "请输入要添加的订单号（每行一个）";
      renderReviewExclusionsDialogContent();
      return;
    }
    if (parsed.invalid.length) {
      const sample = parsed.invalid.slice(0, 3).map((item) => {
        const shown = item.value.length > 40 ? `${item.value.slice(0, 40)}…` : item.value;
        return `第 ${item.line} 行「${shown}」`;
      }).join("、");
      state.reviewsExclusionFormError = `订单号格式无效（${sample}${parsed.invalid.length > 3 ? ` 等 ${parsed.invalid.length} 处` : ""}）：仅支持 1–32 位数字，可保留前导零；本次未添加任何订单号。`;
      renderReviewExclusionsDialogContent();
      return;
    }
    if (!parsed.valid.length) {
      state.reviewsExclusionFormError = "请输入要添加的订单号（每行一个）";
      renderReviewExclusionsDialogContent();
      return;
    }
    if (parsed.valid.length > 500) {
      state.reviewsExclusionFormError = `单次最多添加 500 个订单号（当前 ${parsed.valid.length} 个），请分批添加；本次未添加任何订单号。`;
      renderReviewExclusionsDialogContent();
      return;
    }
    state.reviewsExclusionFormError = "";
    await mutateReviewExclusions("add", parsed.valid, { duplicateInputCount: parsed.duplicates });
  }

  async function removeReviewExclusion(orderId) {
    const id = String(orderId ?? "").trim();
    if (!id || state.reviewsExclusionsSaving) return;
    await mutateReviewExclusions("remove", [id]);
  }

  function clearReviewExclusionDraft() {
    if (state.reviewsExclusionsSaving) return;
    state.reviewsExclusionDraft = "";
    state.reviewsExclusionFormError = "";
    state.reviewsExclusionNotice = "";
    renderReviewExclusionsDialogContent();
  }

  function bindReviewExclusionsBodyEvents() {
    const bodyEl = $("reviewExclusionsBody");
    const bindClick = (el, handler) => {
      if (!el || el._reviewExclusionsClickBound) return;
      el._reviewExclusionsClickBound = true;
      el.addEventListener("click", handler);
    };
    const bindInput = (el) => {
      if (!el || el._reviewExclusionsInputBound) return;
      el._reviewExclusionsInputBound = true;
      el.addEventListener("input", (e) => {
        state.reviewsExclusionDraft = String(e?.target?.value ?? el.value ?? "");
      });
    };
    const bodyInput = bodyEl?.querySelector?.("#reviewExclusionsInput");
    bindInput(bodyInput);
    bindClick(bodyEl?.querySelector?.("#reviewExclusionsAddBtn"), () => addReviewExclusionsFromDraft());
    bindClick(bodyEl?.querySelector?.("#reviewExclusionsClearDraftBtn"), () => clearReviewExclusionDraft());
    bindClick(bodyEl?.querySelector?.("#reviewExclusionsRetryBtn"), () => loadReviewExclusions());
    bodyEl?.querySelectorAll?.("[data-review-exclusion-remove]").forEach((btn) => {
      if (!btn || btn._reviewExclusionsClickBound) return;
      btn._reviewExclusionsClickBound = true;
      btn.addEventListener("click", () => removeReviewExclusion(btn.dataset.reviewExclusionRemove || ""));
    });
    // 兼容单测/旧 DOM 环境按 id 直接取节点的场景（真实浏览器与 bodyEl 内是同一节点，幂等跳过）。
    bindInput($("reviewExclusionsInput"));
    bindClick($("reviewExclusionsAddBtn"), () => addReviewExclusionsFromDraft());
    bindClick($("reviewExclusionsClearDraftBtn"), () => clearReviewExclusionDraft());
    bindClick($("reviewExclusionsRetryBtn"), () => loadReviewExclusions());
  }

  function buildReviewExclusionsBodyHtml() {
    const shop = resolveReviewsShop() || state.reviewsExclusionsShop;
    const loaded = Boolean(state.reviewsExclusionsLoaded && state.reviewsExclusionsShop === shop);
    const ids = Array.isArray(state.reviewsExclusions) ? state.reviewsExclusions : [];
    const listHtml = state.reviewsExclusionsLoading
      ? `<div class="review-exclusions-loading" id="reviewExclusionsLoading">正在加载当前店铺的排除名单...</div>`
      : (state.reviewsExclusionsError
          ? `<div class="review-exclusions-feedback is-error" id="reviewExclusionsLoadError" role="alert">${esc(state.reviewsExclusionsError)}<button type="button" class="btn btn-ghost review-exclusions-retry" id="reviewExclusionsRetryBtn">重试</button></div>`
          : (loaded && ids.length
              ? `<ul class="review-exclusions-list" id="reviewExclusionsList">${ids.map((id) => `
                  <li class="review-exclusions-item">
                    <code class="review-exclusions-id" title="${esc(id)}">${esc(id)}</code>
                    <button type="button" class="btn review-exclusions-remove-btn" data-review-exclusion-remove="${esc(id)}"
                      aria-label="移除订单号 ${esc(id)}" ${state.reviewsExclusionsSaving ? "disabled" : ""}>移除</button>
                  </li>`).join("")}</ul>`
              : `<div class="review-exclusions-empty" id="reviewExclusionsEmpty">当前店铺还没有排除任何订单号，粘贴后点击「添加排除」。</div>`));
    return `
      <div class="review-exclusions-policy" id="reviewExclusionsPolicy">
        按店铺匹配主单号或子单号（保留前导零）；名单非空但评价及关联主评都无有效订单号时标为「待补单号」，暂缓 AI 和提醒，补齐后自动判定；移出名单不补发历史提醒。
      </div>
      <div class="review-exclusions-form">
        <label class="review-exclusions-label" for="reviewExclusionsInput">批量添加订单号</label>
        <textarea class="review-exclusions-input" id="reviewExclusionsInput" rows="4"
          placeholder="每行一个订单号，例如：&#10;33000111222333&#10;20260000000000000001"
          ${state.reviewsExclusionsSaving ? "disabled" : ""}>${esc(state.reviewsExclusionDraft)}</textarea>
        <div class="review-exclusions-hint">每行一个；1–32 位数字（保留前导零）；自动去重；单次最多 500 个。</div>
        ${state.reviewsExclusionFormError
          ? `<div class="review-exclusions-feedback is-error" id="reviewExclusionsFormError" role="alert">${esc(state.reviewsExclusionFormError)}</div>`
          : ""}
        ${state.reviewsExclusionNotice
          ? `<div class="review-exclusions-feedback is-success" id="reviewExclusionsNotice" role="status">${esc(state.reviewsExclusionNotice)}</div>`
          : ""}
        <div class="review-exclusions-actions">
          <button type="button" class="btn btn-primary" id="reviewExclusionsAddBtn"
            ${state.reviewsExclusionsSaving || state.reviewsExclusionsLoading || !shop ? "disabled" : ""}>${state.reviewsExclusionsSaving ? "处理中..." : "添加排除"}</button>
          <button type="button" class="btn btn-ghost" id="reviewExclusionsClearDraftBtn" ${state.reviewsExclusionsSaving ? "disabled" : ""}>清空输入</button>
        </div>
      </div>
      <div class="review-exclusions-list-section">
        <div class="review-exclusions-list-head">
          <span>当前已排除</span>
          <span class="badge">${loaded ? ids.length : "—"}</span>
        </div>
        ${listHtml}
      </div>`;
  }

  function renderReviewExclusionsDialogContent() {
    const shop = resolveReviewsShop() || state.reviewsExclusionsShop;
    const titleEl = $("reviewExclusionsDialogTitle");
    if (titleEl) titleEl.textContent = `订单排除名单${shop ? ` · ${shop}` : ""}`;
    const bodyEl = $("reviewExclusionsBody");
    if (bodyEl) bodyEl.innerHTML = buildReviewExclusionsBodyHtml();
    const inputNode = $("reviewExclusionsInput");
    if (inputNode) inputNode.value = state.reviewsExclusionDraft || "";
    const addNode = $("reviewExclusionsAddBtn");
    if (addNode) addNode.disabled = Boolean(state.reviewsExclusionsSaving || state.reviewsExclusionsLoading || !shop);
    bindReviewExclusionsBodyEvents();
  }

  async function openReviewExclusionsDialog() {
    const shop = resolveReviewsShop();
    ensureReviewExclusionsShop(shop);
    state.reviewsExclusionsOpen = true;
    state.reviewsExclusionDraft = "";
    state.reviewsExclusionFormError = "";
    state.reviewsExclusionNotice = "";
    state.reviewsExclusionsError = "";
    state.reviewsExclusionsLoading = true;
    renderReviewExclusionsDialogContent();
    const dialog = $("reviewExclusionsDialog");
    if (dialog) {
      if (typeof dialog.showModal === "function") {
        if (!dialog.open) dialog.showModal();
      } else {
        dialog.open = true;
      }
    }
    await loadReviewExclusions();
  }

  function closeReviewExclusionsDialog() {
    state.reviewsExclusionsOpen = false;
    const dialog = $("reviewExclusionsDialog");
    if (!dialog) return;
    if (typeof dialog.close === "function") dialog.close();
    else dialog.open = false;
  }

  // ===== 评价页 · 商品优劣势（按店铺 + 关注商品） =====
  const REVIEW_PRODUCT_CONTEXT_MAX = 500;

  // 与后端 Python len(text.strip()) 对齐：按 Unicode 码点计数，忽略首尾空白。
  function reviewProductContextTextLength(value) {
    return Array.from(String(value ?? "").trim()).length;
  }

  function reviewProductContextOverLimit(strengths, weaknesses) {
    return reviewProductContextTextLength(strengths) > REVIEW_PRODUCT_CONTEXT_MAX
      || reviewProductContextTextLength(weaknesses) > REVIEW_PRODUCT_CONTEXT_MAX;
  }

  function reviewProductContextLimitMessage(strengths, weaknesses) {
    const strengthsLen = reviewProductContextTextLength(strengths);
    const weaknessesLen = reviewProductContextTextLength(weaknesses);
    if (strengthsLen <= REVIEW_PRODUCT_CONTEXT_MAX && weaknessesLen <= REVIEW_PRODUCT_CONTEXT_MAX) return "";
    return `优点、劣势各最多 ${REVIEW_PRODUCT_CONTEXT_MAX} 字（按 Unicode 码点计），当前优点 ${strengthsLen} 字、劣势 ${weaknessesLen} 字，已超出上限，请删减后再保存。`;
  }

  function reviewProductContextKey(shop, itemId) {
    return `${String(shop || "").trim()}\u0000${String(itemId || "").trim()}`;
  }

  function reviewContextSummary(context) {
    const lines = [["优点", context?.strengths], ["劣势", context?.weaknesses]]
      .filter(([, value]) => value)
      .map(([label, value]) => `<span class="review-context-line"><b>${label}</b><span>${esc(value)}</span></span>`);
    if (!lines.length) return '<span class="review-context-add">＋ 添加商品优劣势</span>';
    return `<span class="review-context-lines">${lines.join("")}</span><span class="review-context-edit">编辑</span>`;
  }

  function reviewContextFooter(it) {
    if (!it.item_id || it.watched === false) return "";
    const key = reviewProductContextKey(resolveReviewsShop(), it.item_id);
    return `<button type="button" class="review-context-entry" data-review-context="${esc(it.item_id)}"
      aria-haspopup="dialog" aria-label="编辑${esc(it.alias || it.title || it.item_id)}的商品优劣势">
      ${reviewContextSummary(state.reviewsProductContextCache[key])}
    </button>`;
  }

  function updateReviewContextCard(itemId, key, context) {
    reviewsProductContextRevision += 1;
    state.reviewsProductContextCache[key] = context;
    $("viewRoot").querySelectorAll("[data-review-context]").forEach((btn) => {
      if (btn.dataset.reviewContext === itemId) btn.innerHTML = reviewContextSummary(context);
    });
  }

  function reviewProductContextItems() {
    return (Array.isArray(state.reviewsWatchedItems) ? state.reviewsWatchedItems : [])
      .filter((it) => it && String(it.item_id ?? "").trim() && it.watched !== false);
  }

  function reviewProductContextItemLabel(it) {
    const id = String(it?.item_id ?? "").trim();
    const title = String(it?.title ?? "").trim();
    const alias = String(it?.alias ?? "").trim();
    const main = title || id;
    const idSuffix = title && id && title !== id ? `（ID ${id}）` : "";
    return `${alias ? `[${alias}] ` : ""}${main}${idSuffix}`;
  }

  function reviewProductContextCurrentShop() {
    return String(state.reviewsProductContextShop || resolveReviewsShop() || state.reviewsShop || "").trim();
  }

  function reviewProductContextCurrentItem() {
    const itemId = String(state.reviewsProductContextItemId || "").trim();
    if (!itemId) return null;
    return reviewProductContextItems().find((it) => String(it.item_id) === itemId) || null;
  }

  function reviewProductContextLoaded() {
    const shop = state.reviewsProductContextShop;
    const itemId = state.reviewsProductContextItemId;
    return Boolean(shop && itemId && state.reviewsProductContextLoadedKey === reviewProductContextKey(shop, itemId));
  }

  function reviewProductContextCanSave() {
    return Boolean(
      state.reviewsProductContextOpen
      && state.reviewsProductContextShop
      && state.reviewsProductContextItemId
      && reviewProductContextCurrentItem()
      && reviewProductContextLoaded()
      && !state.reviewsProductContextLoading
      && !state.reviewsProductContextSaving
      && !state.reviewsProductContextLoadError
      && !reviewProductContextOverLimit(
        state.reviewsProductContextStrengths,
        state.reviewsProductContextWeaknesses,
      ),
    );
  }

  function reviewProductContextIsDirty(strengths, weaknesses) {
    return String(strengths ?? "") !== String(state.reviewsProductContextBaseStrengths ?? "")
      || String(weaknesses ?? "") !== String(state.reviewsProductContextBaseWeaknesses ?? "");
  }

  function storeReviewProductContextDraft(shop, itemId, strengths, weaknesses) {
    if (!shop || !itemId) return false;
    const key = reviewProductContextKey(shop, itemId);
    const dirty = reviewProductContextIsDirty(strengths, weaknesses);
    if (dirty) {
      state.reviewsProductContextDrafts[key] = {
        strengths: String(strengths ?? ""),
        weaknesses: String(weaknesses ?? ""),
      };
    } else {
      delete state.reviewsProductContextDrafts[key];
    }
    return dirty;
  }

  function reviewProductContextBodyNode(id) {
    return $("reviewProductContextBody")?.querySelector?.(`#${id}`) || null;
  }

  function setReviewProductContextNodeValue(node, value) {
    if (!node) return;
    const next = String(value ?? "");
    if (node.value !== next) node.value = next;
    node._reviewProductContextSynced = next;
  }

  function setReviewProductContextCount(id, value) {
    const length = reviewProductContextTextLength(value);
    const label = `${length} / ${REVIEW_PRODUCT_CONTEXT_MAX}`;
    const over = length > REVIEW_PRODUCT_CONTEXT_MAX;
    const domNode = $(id);
    if (domNode) {
      domNode.textContent = label;
      domNode.classList?.toggle?.("is-over", over);
    }
    const bodyNode = reviewProductContextBodyNode(id);
    if (bodyNode && bodyNode !== domNode) {
      bodyNode.textContent = label;
      bodyNode.classList?.toggle?.("is-over", over);
    }
  }

  function syncReviewProductContextLimitUi() {
    const message = reviewProductContextLimitMessage(
      state.reviewsProductContextStrengths,
      state.reviewsProductContextWeaknesses,
    );
    const sync = (node) => {
      if (!node) return;
      node.textContent = message;
      node.hidden = !message;
      if (node.style) node.style.display = message ? "" : "none";
    };
    const domNode = $("reviewProductContextLimitError");
    sync(domNode);
    const bodyNode = reviewProductContextBodyNode("reviewProductContextLimitError");
    if (bodyNode && bodyNode !== domNode) sync(bodyNode);
  }

  function readReviewProductContextFields() {
    const readOne = (id, stateValue) => {
      const stateVal = String(stateValue ?? "");
      const domNode = $(id);
      if (domNode && typeof domNode.value === "string"
        && domNode._reviewProductContextSynced !== undefined
        && domNode.value !== domNode._reviewProductContextSynced) return domNode.value;
      const bodyNode = reviewProductContextBodyNode(id);
      if (bodyNode && typeof bodyNode.value === "string"
        && bodyNode._reviewProductContextSynced !== undefined
        && bodyNode.value !== bodyNode._reviewProductContextSynced) return bodyNode.value;
      return stateVal;
    };
    return {
      strengths: readOne("reviewProductContextStrengths", state.reviewsProductContextStrengths),
      weaknesses: readOne("reviewProductContextWeaknesses", state.reviewsProductContextWeaknesses),
    };
  }

  function syncReviewProductContextStateFromDom() {
    if (!state.reviewsProductContextOpen) return;
    const { strengths, weaknesses } = readReviewProductContextFields();
    if (strengths === state.reviewsProductContextStrengths
      && weaknesses === state.reviewsProductContextWeaknesses) return;
    state.reviewsProductContextStrengths = strengths;
    state.reviewsProductContextWeaknesses = weaknesses;
    const shop = state.reviewsProductContextShop;
    const itemId = state.reviewsProductContextItemId;
    if (shop && itemId) {
      state.reviewsProductContextDirty = storeReviewProductContextDraft(shop, itemId, strengths, weaknesses);
    }
  }

  function buildReviewProductContextBodyHtml() {
    const shop = reviewProductContextCurrentShop();
    const items = reviewProductContextItems();
    const itemId = String(state.reviewsProductContextItemId || "");
    const selected = items.find((it) => String(it.item_id) === itemId) || null;
    const loading = Boolean(state.reviewsProductContextLoading);
    const saving = Boolean(state.reviewsProductContextSaving);
    const loaded = reviewProductContextLoaded();
    const loadFailed = Boolean(state.reviewsProductContextLoadError);
    const formDisabled = Boolean(!shop || !selected || loading || saving || !loaded || loadFailed);
    const selectDisabled = Boolean(!items.length || saving || !shop);
    const strengths = String(state.reviewsProductContextStrengths ?? "");
    const weaknesses = String(state.reviewsProductContextWeaknesses ?? "");
    const strengthsLen = reviewProductContextTextLength(strengths);
    const weaknessesLen = reviewProductContextTextLength(weaknesses);
    const limitMessage = reviewProductContextLimitMessage(strengths, weaknesses);
    const optionsHtml = items.length
      ? items.map((it) => {
        const id = String(it.item_id);
        const selectedAttr = id === itemId ? " selected" : "";
        return `<option value="${esc(id)}"${selectedAttr}>${esc(reviewProductContextItemLabel(it))}</option>`;
      }).join("")
      : `<option value="">暂无关注商品</option>`;
    const selectionNote = items.length
      ? `<div class="review-product-context-note" id="reviewProductContextSelectionNote">仅保存当前所选商品的设置</div>`
      : "";
    const emptyHtml = !items.length
      ? `<div class="review-product-context-empty" id="reviewProductContextEmpty">尚未配置关注商品，请先到「采集中心」添加关注商品后再填写。</div>`
      : "";
    const loadingHtml = loading
      ? `<div class="review-product-context-loading" id="reviewProductContextLoading" role="status">正在加载该商品的优劣势...</div>`
      : "";
    const loadErrorHtml = loadFailed
      ? `<div class="review-product-context-feedback is-error" id="reviewProductContextLoadError" role="alert">${esc(state.reviewsProductContextLoadError)}<button type="button" class="btn btn-ghost review-product-context-retry" id="reviewProductContextRetryBtn" ${saving ? "disabled" : ""}>重试</button></div>`
      : "";
    const errorHtml = state.reviewsProductContextError
      ? `<div class="review-product-context-feedback is-error" id="reviewProductContextError" role="alert">${esc(state.reviewsProductContextError)}</div>`
      : "";
    const noticeHtml = state.reviewsProductContextNotice
      ? `<div class="review-product-context-feedback is-success" id="reviewProductContextNotice" role="status">${esc(state.reviewsProductContextNotice)}</div>`
      : "";
    return `
      <div class="review-product-context-policy" id="reviewProductContextPolicy">
        识别时，AI 会参考商品标题和你填写的优劣势。保存不影响已判定的评价。
      </div>
      ${emptyHtml}
      <div class="review-product-context-form">
        <div class="review-product-context-field">
          <label class="review-product-context-label" for="reviewProductContextItem">关注商品</label>
          <select class="select review-product-context-select" id="reviewProductContextItem" ${selectDisabled ? "disabled" : ""}>
            ${optionsHtml}
          </select>
          ${selectionNote}
        </div>
        ${loadingHtml}
        ${loadErrorHtml}
        <div class="review-product-context-field">
          <div class="review-product-context-label-row">
            <label class="review-product-context-label" for="reviewProductContextStrengths">优点（可选）</label>
            <span class="review-product-context-count${strengthsLen > REVIEW_PRODUCT_CONTEXT_MAX ? " is-over" : ""}" id="reviewProductContextStrengthsCount">${strengthsLen} / ${REVIEW_PRODUCT_CONTEXT_MAX}</span>
          </div>
          <textarea class="review-product-context-textarea" id="reviewProductContextStrengths" rows="3"
            placeholder="例：风力大、噪音小、档位多"
            ${formDisabled ? "disabled" : ""}>${esc(strengths)}</textarea>
        </div>
        <div class="review-product-context-field">
          <div class="review-product-context-label-row">
            <label class="review-product-context-label" for="reviewProductContextWeaknesses">劣势（可选）</label>
            <span class="review-product-context-count${weaknessesLen > REVIEW_PRODUCT_CONTEXT_MAX ? " is-over" : ""}" id="reviewProductContextWeaknessesCount">${weaknessesLen} / ${REVIEW_PRODUCT_CONTEXT_MAX}</span>
          </div>
          <textarea class="review-product-context-textarea" id="reviewProductContextWeaknesses" rows="3"
            placeholder="例：电源线偏短、配件较少、包装简单"
            ${formDisabled ? "disabled" : ""}>${esc(weaknesses)}</textarea>
        </div>
        <div class="review-product-context-hint">两项都留空保存可清除该商品的备注。</div>
        <div class="review-product-context-feedback is-error" id="reviewProductContextLimitError" role="alert"${limitMessage ? "" : " hidden"}>${esc(limitMessage)}</div>
        ${errorHtml}
        ${noticeHtml}
      </div>`;
  }

  function updateReviewProductContextLiveUi() {
    const strengths = String(state.reviewsProductContextStrengths ?? "");
    const weaknesses = String(state.reviewsProductContextWeaknesses ?? "");
    setReviewProductContextCount("reviewProductContextStrengthsCount", strengths);
    setReviewProductContextCount("reviewProductContextWeaknessesCount", weaknesses);
    syncReviewProductContextLimitUi();
    const saveBtn = $("reviewProductContextSaveBtn");
    if (saveBtn) saveBtn.disabled = !reviewProductContextCanSave();
    const errorEl = $("reviewProductContextError");
    if (errorEl && !state.reviewsProductContextError) {
      errorEl.textContent = "";
      errorEl.style.display = "none";
    }
    const noticeEl = $("reviewProductContextNotice");
    if (noticeEl && !state.reviewsProductContextNotice) {
      noticeEl.textContent = "";
      noticeEl.style.display = "none";
    }
  }

  function handleReviewProductContextInput(which, value) {
    const next = String(value ?? "");
    if (which === "strengths") state.reviewsProductContextStrengths = next;
    else state.reviewsProductContextWeaknesses = next;
    state.reviewsProductContextError = "";
    state.reviewsProductContextNotice = "";
    const shop = state.reviewsProductContextShop;
    const itemId = state.reviewsProductContextItemId;
    if (shop && itemId) {
      state.reviewsProductContextDirty = storeReviewProductContextDraft(
        shop, itemId, state.reviewsProductContextStrengths, state.reviewsProductContextWeaknesses,
      );
    }
    const id = which === "strengths" ? "reviewProductContextStrengths" : "reviewProductContextWeaknesses";
    const domNode = $(id);
    const bodyNode = reviewProductContextBodyNode(id);
    setReviewProductContextNodeValue(domNode, next);
    if (bodyNode && bodyNode !== domNode) setReviewProductContextNodeValue(bodyNode, next);
    updateReviewProductContextLiveUi();
  }

  function bindReviewProductContextBodyEvents() {
    const bodyEl = $("reviewProductContextBody");
    const bindInput = (el, which) => {
      if (!el || el._reviewProductContextInputBound) return;
      el._reviewProductContextInputBound = true;
      el.addEventListener("input", (e) => {
        const value = e?.target && typeof e.target.value === "string" ? e.target.value : (el.value ?? "");
        handleReviewProductContextInput(which, value);
      });
    };
    const bindSelect = (el) => {
      if (!el || el._reviewProductContextChangeBound) return;
      el._reviewProductContextChangeBound = true;
      el.addEventListener("change", (e) => {
        const value = e?.target && typeof e.target.value === "string" ? e.target.value : (el.value ?? "");
        return switchReviewProductContextItem(value);
      });
    };
    const bindRetry = (el) => {
      if (!el || el._reviewProductContextClickBound) return;
      el._reviewProductContextClickBound = true;
      el.addEventListener("click", () => retryReviewProductContextLoad());
    };
    bindSelect(bodyEl?.querySelector?.("#reviewProductContextItem"));
    bindSelect($("reviewProductContextItem"));
    bindInput(bodyEl?.querySelector?.("#reviewProductContextStrengths"), "strengths");
    bindInput(bodyEl?.querySelector?.("#reviewProductContextWeaknesses"), "weaknesses");
    bindInput($("reviewProductContextStrengths"), "strengths");
    bindInput($("reviewProductContextWeaknesses"), "weaknesses");
    bindRetry(bodyEl?.querySelector?.("#reviewProductContextRetryBtn"));
    bindRetry($("reviewProductContextRetryBtn"));
  }

  function renderReviewProductContextDialogContent() {
    const shop = reviewProductContextCurrentShop();
    const titleEl = $("reviewProductContextTitle");
    if (titleEl) titleEl.textContent = `商品优劣势${shop ? ` · ${shop}` : ""}`;
    const bodyEl = $("reviewProductContextBody");
    if (bodyEl) bodyEl.innerHTML = buildReviewProductContextBodyHtml();

    const items = reviewProductContextItems();
    const itemId = String(state.reviewsProductContextItemId || "");
    const selectDisabled = Boolean(!items.length || state.reviewsProductContextSaving || !shop);
    const syncSelect = (node) => {
      if (!node) return;
      if (node.value !== itemId) node.value = itemId;
      node.disabled = selectDisabled;
    };
    syncSelect($("reviewProductContextItem"));
    syncSelect(reviewProductContextBodyNode("reviewProductContextItem"));

    const loaded = reviewProductContextLoaded();
    const formDisabled = Boolean(
      !shop || !reviewProductContextCurrentItem() || state.reviewsProductContextLoading
      || state.reviewsProductContextSaving || !loaded || state.reviewsProductContextLoadError,
    );
    const syncField = (id, value) => {
      const domNode = $(id);
      const bodyNode = reviewProductContextBodyNode(id);
      setReviewProductContextNodeValue(domNode, value);
      if (bodyNode && bodyNode !== domNode) setReviewProductContextNodeValue(bodyNode, value);
      if (domNode) domNode.disabled = formDisabled;
      if (bodyNode && bodyNode !== domNode) bodyNode.disabled = formDisabled;
    };
    syncField("reviewProductContextStrengths", state.reviewsProductContextStrengths || "");
    syncField("reviewProductContextWeaknesses", state.reviewsProductContextWeaknesses || "");
    setReviewProductContextCount("reviewProductContextStrengthsCount", state.reviewsProductContextStrengths || "");
    setReviewProductContextCount("reviewProductContextWeaknessesCount", state.reviewsProductContextWeaknesses || "");
    syncReviewProductContextLimitUi();

    const saveBtn = $("reviewProductContextSaveBtn");
    if (saveBtn) {
      saveBtn.disabled = !reviewProductContextCanSave();
      saveBtn.textContent = state.reviewsProductContextSaving ? "保存中..." : "保存";
    }
    const cancelBtn = $("reviewProductContextCancelBtn");
    if (cancelBtn) cancelBtn.disabled = Boolean(state.reviewsProductContextSaving);
    bindReviewProductContextBodyEvents();
  }

  async function loadReviewProductContext(shop, itemId) {
    const targetShop = String(shop || "").trim();
    const targetItem = String(itemId || "").trim();
    if (!targetShop || !targetItem) return;
    const seq = ++reviewsProductContextSeq;
    const key = reviewProductContextKey(targetShop, targetItem);
    state.reviewsProductContextLoading = true;
    state.reviewsProductContextLoadError = "";
    state.reviewsProductContextError = "";
    state.reviewsProductContextNotice = "";
    renderReviewProductContextDialogContent();
    try {
      const data = await api("/api/reviews/product-context", { shop: targetShop, item_id: targetItem });
      if (seq !== reviewsProductContextSeq || !state.reviewsProductContextOpen
        || state.reviewsProductContextShop !== targetShop
        || state.reviewsProductContextItemId !== targetItem
        || state.tab !== "watched_reviews"
        || resolveReviewsShop() !== targetShop) return;
      if ((data?.shop && String(data.shop).trim() !== targetShop)
        || (data?.item_id && String(data.item_id).trim() !== targetItem)) {
        throw new Error("返回的商品与当前选择不一致");
      }
      const serverStrengths = String(data?.strengths ?? "");
      const serverWeaknesses = String(data?.weaknesses ?? "");
      updateReviewContextCard(targetItem, key, { strengths: serverStrengths, weaknesses: serverWeaknesses });
      state.reviewsProductContextBaseStrengths = serverStrengths;
      state.reviewsProductContextBaseWeaknesses = serverWeaknesses;
      state.reviewsProductContextLoadedKey = key;
      const draft = state.reviewsProductContextDrafts[key];
      if (draft) {
        state.reviewsProductContextStrengths = draft.strengths;
        state.reviewsProductContextWeaknesses = draft.weaknesses;
        const dirty = reviewProductContextIsDirty(draft.strengths, draft.weaknesses);
        state.reviewsProductContextDirty = dirty;
        if (!dirty) {
          delete state.reviewsProductContextDrafts[key];
          state.reviewsProductContextNotice = "";
        } else {
          state.reviewsProductContextNotice = "已恢复该商品未保存的草稿";
        }
      } else {
        state.reviewsProductContextStrengths = serverStrengths;
        state.reviewsProductContextWeaknesses = serverWeaknesses;
        state.reviewsProductContextDirty = false;
        state.reviewsProductContextNotice = "";
      }
      state.reviewsProductContextLoading = false;
      state.reviewsProductContextLoadError = "";
      renderReviewProductContextDialogContent();
    } catch (err) {
      if (seq !== reviewsProductContextSeq || !state.reviewsProductContextOpen
        || state.reviewsProductContextShop !== targetShop
        || state.reviewsProductContextItemId !== targetItem
        || state.tab !== "watched_reviews"
        || resolveReviewsShop() !== targetShop) return;
      state.reviewsProductContextLoading = false;
      state.reviewsProductContextLoadedKey = "";
      state.reviewsProductContextLoadError = "加载商品优劣势失败：" + formatApiError(err);
      renderReviewProductContextDialogContent();
      showToast("加载商品优劣势失败：" + formatApiError(err), "error", 4600);
    }
  }

  function retryReviewProductContextLoad() {
    if (state.reviewsProductContextLoading || state.reviewsProductContextSaving) return;
    const shop = state.reviewsProductContextShop;
    const itemId = state.reviewsProductContextItemId;
    if (!shop || !itemId) return;
    return loadReviewProductContext(shop, itemId);
  }

  function switchReviewProductContextItem(nextItemId) {
    const shop = state.reviewsProductContextShop;
    const items = reviewProductContextItems();
    const nextId = String(nextItemId || "").trim();
    const nextItem = items.find((it) => String(it.item_id) === nextId);
    if (!shop || !nextItem || state.reviewsProductContextSaving) return;
    const prevItemId = String(state.reviewsProductContextItemId || "").trim();
    if (prevItemId === nextId) return;
    const current = readReviewProductContextFields();
    state.reviewsProductContextStrengths = current.strengths;
    state.reviewsProductContextWeaknesses = current.weaknesses;
    if (prevItemId) {
      storeReviewProductContextDraft(shop, prevItemId, current.strengths, current.weaknesses);
    }
    const key = reviewProductContextKey(shop, nextId);
    const draft = state.reviewsProductContextDrafts[key] || null;
    const cached = state.reviewsProductContextCache[key] || null;
    state.reviewsProductContextItemId = nextId;
    state.reviewsProductContextStrengths = draft ? draft.strengths : (cached ? cached.strengths : "");
    state.reviewsProductContextWeaknesses = draft ? draft.weaknesses : (cached ? cached.weaknesses : "");
    state.reviewsProductContextBaseStrengths = cached ? cached.strengths : "";
    state.reviewsProductContextBaseWeaknesses = cached ? cached.weaknesses : "";
    state.reviewsProductContextLoadedKey = cached ? key : "";
    state.reviewsProductContextDirty = Boolean(draft);
    state.reviewsProductContextLoadError = "";
    state.reviewsProductContextError = "";
    state.reviewsProductContextNotice = draft ? "已恢复该商品未保存的草稿" : "";
    state.reviewsProductContextLoading = true;
    renderReviewProductContextDialogContent();
    return loadReviewProductContext(shop, nextId);
  }

  async function openReviewProductContextDialog(targetItemId) {
    const shop = String(resolveReviewsShop() || state.reviewsShop || "").trim();
    const items = reviewProductContextItems();
    if (!items.length) {
      showToast("尚未配置关注商品，请先到采集中心添加关注商品", "error");
      return;
    }
    if (!shop) {
      showToast("未识别当前店铺，无法编辑商品优劣势", "error");
      return;
    }
    ensureReviewProductContextShop(shop);
    const picked = items.find((it) => String(it.item_id) === targetItemId);
    if (!picked) return;
    const itemId = String(picked.item_id);
    const key = reviewProductContextKey(shop, itemId);
    const draft = state.reviewsProductContextDrafts[key] || null;
    const cached = state.reviewsProductContextCache[key] || null;
    state.reviewsProductContextOpen = true;
    state.reviewsProductContextShop = shop;
    state.reviewsProductContextItemId = itemId;
    state.reviewsProductContextStrengths = draft ? draft.strengths : (cached ? cached.strengths : "");
    state.reviewsProductContextWeaknesses = draft ? draft.weaknesses : (cached ? cached.weaknesses : "");
    state.reviewsProductContextBaseStrengths = cached ? cached.strengths : "";
    state.reviewsProductContextBaseWeaknesses = cached ? cached.weaknesses : "";
    state.reviewsProductContextLoadedKey = cached ? key : "";
    state.reviewsProductContextDirty = Boolean(draft);
    state.reviewsProductContextLoadError = "";
    state.reviewsProductContextError = "";
    state.reviewsProductContextNotice = draft ? "已恢复该商品未保存的草稿" : "";
    state.reviewsProductContextLoading = true;
    renderReviewProductContextDialogContent();
    const dialog = $("reviewProductContextDialog");
    if (dialog) {
      if (typeof dialog.showModal === "function") {
        if (!dialog.open) dialog.showModal();
      } else {
        dialog.open = true;
      }
    }
    await loadReviewProductContext(shop, itemId);
  }

  function closeReviewProductContextDialog(options = {}) {
    const keepDrafts = options && options.keepDrafts === true;
    const shop = state.reviewsProductContextShop;
    reviewsProductContextSeq += 1;
    if (!keepDrafts && shop) {
      for (const key of Object.keys(state.reviewsProductContextDrafts || {})) {
        if (key.startsWith(`${shop}\u0000`)) delete state.reviewsProductContextDrafts[key];
      }
    }
    state.reviewsProductContextOpen = false;
    state.reviewsProductContextLoading = false;
    state.reviewsProductContextSaving = false;
    state.reviewsProductContextLoadError = "";
    state.reviewsProductContextError = "";
    state.reviewsProductContextNotice = "";
    state.reviewsProductContextDirty = false;
    const dialog = $("reviewProductContextDialog");
    if (dialog && dialog.open) {
      try {
        if (typeof dialog.close === "function") dialog.close();
        else dialog.open = false;
      } catch (_) {}
    }
  }

  async function saveReviewProductContext() {
    if (state.reviewsProductContextSaving) return;
    const shop = String(state.reviewsProductContextShop || "").trim();
    const itemId = String(state.reviewsProductContextItemId || "").trim();
    if (!shop || !itemId) return;
    const key = reviewProductContextKey(shop, itemId);
    const current = readReviewProductContextFields();
    state.reviewsProductContextStrengths = current.strengths;
    state.reviewsProductContextWeaknesses = current.weaknesses;
    if (state.reviewsProductContextLoading || state.reviewsProductContextLoadError
      || state.reviewsProductContextLoadedKey !== key) {
      state.reviewsProductContextError = "商品优劣势尚未加载成功，请先重试加载后再保存";
      renderReviewProductContextDialogContent();
      return;
    }
    const strengths = String(current.strengths ?? "").trim();
    const weaknesses = String(current.weaknesses ?? "").trim();
    if (reviewProductContextOverLimit(strengths, weaknesses)) {
      renderReviewProductContextDialogContent();
      return;
    }
    const seq = ++reviewsProductContextSeq;
    state.reviewsProductContextSaving = true;
    state.reviewsProductContextError = "";
    state.reviewsProductContextNotice = "";
    renderReviewProductContextDialogContent();
    try {
      const data = await postJson("/api/reviews/product-context", {
        shop, item_id: itemId, strengths, weaknesses,
      });
      if (seq !== reviewsProductContextSeq || !state.reviewsProductContextOpen
        || state.reviewsProductContextShop !== shop
        || state.reviewsProductContextItemId !== itemId
        || state.tab !== "watched_reviews"
        || resolveReviewsShop() !== shop) return;
      const savedStrengths = String(data?.strengths ?? strengths);
      const savedWeaknesses = String(data?.weaknesses ?? weaknesses);
      updateReviewContextCard(itemId, key, { strengths: savedStrengths, weaknesses: savedWeaknesses });
      state.reviewsProductContextBaseStrengths = savedStrengths;
      state.reviewsProductContextBaseWeaknesses = savedWeaknesses;
      state.reviewsProductContextStrengths = savedStrengths;
      state.reviewsProductContextWeaknesses = savedWeaknesses;
      state.reviewsProductContextLoadedKey = key;
      state.reviewsProductContextSaving = false;
      state.reviewsProductContextDirty = false;
      delete state.reviewsProductContextDrafts[key];
      const item = reviewProductContextItems().find((it) => String(it.item_id) === itemId);
      const name = item
        ? (String(item.alias || "").trim() || String(item.title || "").trim() || itemId)
        : itemId;
      const cleared = !savedStrengths && !savedWeaknesses;
      showToast(cleared ? `已清除「${name}」的商品优劣势` : `已保存「${name}」的商品优劣势`, "success");
      closeReviewProductContextDialog({ keepDrafts: true });
    } catch (err) {
      if (seq !== reviewsProductContextSeq || state.reviewsProductContextShop !== shop
        || state.reviewsProductContextItemId !== itemId || state.tab !== "watched_reviews"
        || resolveReviewsShop() !== shop) return;
      state.reviewsProductContextSaving = false;
      state.reviewsProductContextError = "保存失败：" + formatApiError(err);
      state.reviewsProductContextDirty = storeReviewProductContextDraft(
        shop, itemId, state.reviewsProductContextStrengths, state.reviewsProductContextWeaknesses,
      );
      renderReviewProductContextDialogContent();
      showToast("保存商品优劣势失败：" + formatApiError(err), "error", 4600);
    }
  }

  function ensureReviewProductContextShop(shop) {
    const next = String(shop || "").trim();
    if (state.reviewsProductContextShop === next) return;
    reviewsProductContextSeq += 1;
    closeReviewProductContextDialog({ keepDrafts: true });
    state.reviewsProductContextShop = next;
    state.reviewsProductContextOpen = false;
    state.reviewsProductContextItemId = "";
    state.reviewsProductContextStrengths = "";
    state.reviewsProductContextWeaknesses = "";
    state.reviewsProductContextBaseStrengths = "";
    state.reviewsProductContextBaseWeaknesses = "";
    state.reviewsProductContextLoadedKey = "";
    state.reviewsProductContextLoading = false;
    state.reviewsProductContextSaving = false;
    state.reviewsProductContextLoadError = "";
    state.reviewsProductContextError = "";
    state.reviewsProductContextNotice = "";
    state.reviewsProductContextDirty = false;
  }

  function resetReviewProductContextOnLeave() {
    reviewsProductContextSeq += 1;
    if (state.reviewsProductContextOpen) closeReviewProductContextDialog({ keepDrafts: true });
    state.reviewsProductContextLoading = false;
    state.reviewsProductContextSaving = false;
  }

  function mergeReviewItems(existing, incoming) {
    const out = [];
    const seen = new Set();
    const keyOf = (r) => `${r?.rate_type || "main"}:${r?.feed_id || ""}`;
    for (const r of [...(existing || []), ...(incoming || [])]) {
      if (!r) continue;
      const k = keyOf(r);
      if (r.feed_id && seen.has(k)) continue;
      if (r.feed_id) seen.add(k);
      out.push(r);
    }
    return out;
  }

  function openReviewMediaDialog({ type, url, thumbnail_url, caption }) {
    const dialog = $("reviewMediaDialog");
    const bodyEl = $("reviewMediaDialogBody");
    const titleEl = $("reviewMediaDialogTitle");
    if (!dialog || !bodyEl) return;
    const isVideo = type === "video";
    const safeFull = safeReviewUrl(url, !isVideo);
    const safePoster = safeReviewUrl(thumbnail_url, true);
    if (titleEl) titleEl.textContent = caption || (isVideo ? "买家视频预览" : "买家实拍大图");
    if (isVideo && safeFull) {
      bodyEl.innerHTML = `
        <video class="review-lightbox-video" controls autoplay playsinline src="${esc(safeFull)}"${safePoster ? ` poster="${esc(safePoster)}"` : ""}></video>
        <a class="btn btn-ghost" href="${esc(safeFull)}" target="_blank" rel="noopener noreferrer">新窗口打开视频 ↗</a>`;
    } else if (safeFull || safePoster) {
      const imgUrl = safeFull || safePoster;
      bodyEl.innerHTML = `<img class="review-lightbox-img" src="${esc(imgUrl)}" referrerpolicy="no-referrer" alt="买家实拍大图" />`;
    } else {
      bodyEl.innerHTML = `<div class="empty-state">无法加载媒体预览</div>`;
    }
    if (typeof dialog.showModal === "function") {
      if (!dialog.open) dialog.showModal();
    } else {
      dialog.open = true;
    }
  }

  function startReviewsPolling(notifyOnDone = false, expectedRunId = "", { maxAttempts = 60 } = {}) {
    stopReviewsPolling();
    const myPollSeq = reviewsPollSeq;
    const targetRunId = String(expectedRunId || "").trim();
    let attempts = 0;
    let consecutiveErrors = 0;

    const pollOnce = async () => {
      if (myPollSeq !== reviewsPollSeq) return;
      attempts += 1;
      try {
        const data = await api("/api/reviews", buildReviewQueryParams());
        if (myPollSeq !== reviewsPollSeq) return;
        consecutiveErrors = 0;
        state.reviewsSync = { ...(state.reviewsSync || {}), ...(data.sync || {}) };
        if (data.counts !== undefined) state.reviewsCounts = data.counts;
        const stillRunning = Boolean(data.sync?.running);
        const runConverged = targetRunId
          ? (String(data.sync?.last_run_id || "") === targetRunId && !stillRunning)
          : !stillRunning;
        if (runConverged) {
          stopReviewsPolling();
          state.reviewsFetching = false;
          state.reviewsActiveRunId = "";
          state.reviewsItems = Array.isArray(data.items) ? data.items : [];
          state.reviewsNextCursor = data.next_cursor || null;
          renderWatchedReviewsDom();
          if (notifyOnDone) {
            const failedReason = data.sync?.last_error
              || (data.sync?.last_status === "failed" || data.sync?.status === "failed" ? "fetch_failed" : "");
            if (failedReason) {
              showToast(`评价同步失败：${reviewStatusMessage(failedReason, undefined, reviewFailureSource(data.sync))}`, "error");
            } else {
              showToast("最新评价已刷新", "success");
            }
          }
          return;
        }
        if (attempts >= maxAttempts) {
          stopReviewsPolling();
          state.reviewsFetching = false;
          state.reviewsActiveRunId = "";
          state.reviewsSync = { ...(state.reviewsSync || {}), running: false };
          state.reviewsItems = Array.isArray(data.items) ? data.items : state.reviewsItems;
          state.reviewsNextCursor = data.next_cursor || null;
          renderWatchedReviewsDom();
          if (notifyOnDone) {
            showToast(reviewStatusMessage("timeout"), "error");
          }
          return;
        }
        renderWatchedReviewsDom();
        state.reviewsPollTimer = setTimeout(pollOnce, 2000);
      } catch (err) {
        if (myPollSeq !== reviewsPollSeq) return;
        consecutiveErrors += 1;
        if (consecutiveErrors >= 3) {
          stopReviewsPolling();
          state.reviewsFetching = false;
          state.reviewsActiveRunId = "";
          state.reviewsSync = { ...(state.reviewsSync || {}), running: false };
          renderWatchedReviewsDom();
          if (notifyOnDone) {
            const msg = err?.code ? reviewStatusMessage(err.code, formatApiError(err)) : reviewStatusMessage(formatApiError(err));
            showToast("轮询评价状态失败：" + msg, "error");
          }
          return;
        }
        state.reviewsPollTimer = setTimeout(pollOnce, 2000);
      }
    };

    state.reviewsPollTimer = setTimeout(pollOnce, 2000);
  }

  async function triggerReviewsFetch() {
    if (state.reviewsFetching) return;
    const shop = resolveReviewsShop();
    const tab = state.tab;
    const stillHere = () => state.tab === tab && resolveReviewsShop() === shop;
    state.reviewsFetching = true;
    renderWatchedReviewsDom();
    try {
      const res = await submitTask("/api/reviews/fetch", { shop });
      if (!stillHere() || (res?.task_id && globalThis.window?.MiaoTasks)) {
        state.reviewsFetching = false;
        state.reviewsActiveRunId = "";
        if (state.tab === tab) renderWatchedReviewsDom();
        return;
      }
      if (res?.sync) state.reviewsSync = { ...(state.reviewsSync || {}), ...res.sync };
      const runId = String(res?.run_id || res?.sync?.run_id || "").trim();
      state.reviewsActiveRunId = runId;
      showToast("已开始刷新最新评价...", "info");
      renderWatchedReviewsDom();
      startReviewsPolling(true, runId);
    } catch (err) {
      state.reviewsFetching = false;
      state.reviewsActiveRunId = "";
      const message = isCollectionBusyError(err) ? "当前正在采集中，请稍后再试" :
        err?.code ? reviewStatusMessage(err.code, formatApiError(err)) : reviewStatusMessage(formatApiError(err));
      reportTaskError("刷新评价失败", err, message);
      if (!stillHere()) {
        if (state.tab === tab) renderWatchedReviewsDom();
        return;
      }
      if (err?.code === "binding_required") {
        // 409 binding_required：此次刷新未被受理（没有排采集、没有写 run_id），绝不能提示「已采集」。
        const errData = err?.data && typeof err.data === "object" ? err.data : {};
        const errTaobao = typeof errData.taobao_available === "boolean" ? errData.taobao_available : null;
        state.reviewsSync = { ...(state.reviewsSync || {}), bound: false, running: false };
        if (errTaobao === null) {
          // 旧版后端 409 不带 taobao_available：不沿用页面上的陈旧缓存，先向配置接口取真值。
          // 取不到就把缓存的 taobao_available 清掉，避免"能走官网"的旧状态误导。
          const fresh = await api("/api/reviews/config", { shop }).catch(() => null);
          if (!stillHere()) return;
          const freshTaobao = fresh && typeof fresh.taobao_available === "boolean" ? fresh.taobao_available : null;
          if (freshTaobao !== null) {
            state.reviewsConfig = fresh;
            state.reviewsSync.taobao_available = freshTaobao;
          } else {
            delete state.reviewsSync.taobao_available;
            if (state.reviewsConfig && typeof state.reviewsConfig === "object") {
              const next = { ...state.reviewsConfig };
              delete next.taobao_available;
              state.reviewsConfig = next;
            }
          }
        } else {
          state.reviewsSync.taobao_available = errTaobao;
          if (state.reviewsConfig && typeof state.reviewsConfig === "object") {
            state.reviewsConfig = { ...state.reviewsConfig, taobao_available: errTaobao };
          }
        }
        renderWatchedReviewsDom();
        if (errTaobao === true) {
          // 极少见：后端明确说有关注商品可走官网，却仍是 409（例如刚被清空）。如实说明，不谎称已采集。
          showToast("本次刷新未受理，请稍后重试或在「账号与连接」检查登录状态", "info");
          return;
        }

        return;
      }
      renderWatchedReviewsDom();
    }
  }

  async function toggleReviewsAutoMonitor(nextEnabled, intervalMinutes = null) {
    if (state.reviewsConfigSaving) return;
    const shop = resolveReviewsShop();
    const enabled = Boolean(nextEnabled);
    const intervalOnly = intervalMinutes !== null;
    if (intervalOnly && (!Number.isInteger(intervalMinutes) || intervalMinutes < 5 || intervalMinutes > 1440)) {
      showToast("请输入 5 到 1440 之间的整数分钟数", "error");
      return;
    }
    state.reviewsConfigSaving = true;
    renderWatchedReviewsDom();
    try {
      const res = await postJson("/api/reviews/config", intervalOnly
        ? { shop, interval_minutes: intervalMinutes } : { shop, enabled });
      state.reviewsConfigSaving = false;
      if (state.tab !== "watched_reviews" || resolveReviewsShop() !== shop) return;
      state.reviewsConfig = res || { enabled };
      state.reviewsSync = {
        ...(state.reviewsSync || {}),
        ...(res || {}),
        enabled: typeof res?.enabled === "boolean" ? res.enabled : enabled,
      };
      renderWatchedReviewsDom();
      if (intervalOnly) {
        showToast(`监控间隔已保存，每 ${intervalMinutes} 分钟一次`, "success");
      } else if (state.reviewsSync.enabled && res?.scheduler_enabled === false) {
        showToast("监控设置已保存，本机未启用定时采集", "info");
      } else if (state.reviewsSync.enabled) {
        const unboundTaobao = state.reviewsSync.bound === false
          && state.reviewsSync.taobao_available === true;
        if (unboundTaobao) {
          showToast("已开启自动评价监控，淘宝官网仅覆盖关注商品的公开评价", "success");
        } else {
          showToast("已开启自动评价监控，首次同步将建立基线不补发旧差评", "success");
        }
      } else {
        showToast("已暂停自动评价监控", "info");
      }
    } catch (err) {
      state.reviewsConfigSaving = false;
      if (state.tab !== "watched_reviews" || resolveReviewsShop() !== shop) return;
      renderWatchedReviewsDom();
      showToast("更新自动监控状态失败：" + formatApiError(err), "error");
    }
  }

  async function handleReviewToggle(group) {
    const rows = [group.row, ...group.appends];
    if (rows.some((row) => isReviewOrderInactive(row))) {
      showToast("已排除或待补单号的评价不参与处理，请先移出名单或补齐订单号", "info", 3600);
      return;
    }
    const nextHandled = !rows.every((row) => row.handled);
    const targets = rows.filter((row) => Boolean(row.handled) !== nextHandled);
    const shop = resolveReviewsShop();
    const tab = state.tab;
    const results = await Promise.allSettled(targets.map((row) => postJson("/api/reviews/handle", {
      shop,
      feed_id: row.feed_id,
      rate_type: row.rate_type || "main",
      handled: nextHandled,
    })));
    if (resolveReviewsShop() !== shop || state.tab !== tab) return;
    let serverCounts = null;
    for (const [index, outcome] of results.entries()) {
      if (outcome.status !== "fulfilled") continue;
      const target = targets[index];
      const matched = (state.reviewsItems || []).find(
        (row) => row.feed_id === target.feed_id && (row.rate_type || "main") === (target.rate_type || "main"),
      );
      if (outcome.value?.counts !== undefined) {
        serverCounts = outcome.value.counts;
      }
      if (!matched || Boolean(matched.handled) === nextHandled) continue;
      matched.handled = nextHandled;
      matched.handled_at = outcome.value?.handled_at ?? null;
      if (!serverCounts) adjustLocalReviewCounts(matched, nextHandled);
    }
    if (serverCounts !== null) {
      state.reviewsCounts = serverCounts;
    }
    renderWatchedReviewsDom();
    const failure = results.find((outcome) => outcome.status === "rejected");
    if (failure) throw failure.reason;
    showToast(nextHandled ? "已通过该条评价" : "已撤销通过标记", "success");
  }

  async function handleAllVisibleReviews(keys) {
    const inactiveKeySet = new Set(
      (state.reviewsItems || [])
        .filter((row) => isReviewOrderInactive(row))
        .map((row) => `${row?.rate_type || "main"}:${row?.feed_id || ""}`),
    );
    const batchKeys = (Array.isArray(keys) ? keys : [])
      .filter((k) => !inactiveKeySet.has(`${k?.rate_type || "main"}:${k?.feed_id || ""}`))
      .slice(0, 100);
    if (!batchKeys.length || state.reviewsHandlingAll) return;
    const shop = resolveReviewsShop();
    const tab = state.tab;
    const itemId = state.reviewsItemId && state.reviewsItemId !== "all" ? state.reviewsItemId : undefined;
    state.reviewsHandlingAll = true;
    renderWatchedReviewsDom();
    try {
      const payload = {
        shop,
        ...(itemId ? { item_id: itemId } : {}),
        filter: state.reviewsFilter || "actionable",
        keys: batchKeys,
      };
      const res = await postJson("/api/reviews/handle_all", payload);
      if (resolveReviewsShop() !== shop || state.tab !== tab) return;

      const skippedList = Array.isArray(res?.skipped) ? res.skipped : [];
      const skippedKeySet = new Set(skippedList.map((entry) => {
        if (entry && typeof entry === "object") {
          return `${entry.rate_type || "main"}:${entry.feed_id || ""}`;
        }
        return String(entry || "");
      }));
      const submittedKeySet = new Set(batchKeys.map((k) => `${k.rate_type || "main"}:${k.feed_id}`));
      const passedKeySet = new Set([...submittedKeySet].filter((k) => !skippedKeySet.has(k)));

      if (res?.counts !== undefined) {
        state.reviewsCounts = res.counts;
      }
      state.reviewsItems = (state.reviewsItems || []).map((row) => {
        const key = `${row?.rate_type || "main"}:${row?.feed_id || ""}`;
        if (passedKeySet.has(key)) {
          return { ...row, handled: true };
        }
        return row;
      });
      if ((state.reviewsHandled || "unhandled") === "unhandled") {
        state.reviewsItems = state.reviewsItems.filter((row) => {
          const key = `${row?.rate_type || "main"}:${row?.feed_id || ""}`;
          return !passedKeySet.has(key);
        });
      }

      const updated = isNum(res?.updated) ? Number(res.updated) : 0;
      const alreadyHandled = isNum(res?.already_handled) ? Number(res.already_handled) : 0;
      renderWatchedReviewsDom();
      if (skippedList.length > 0) {
        showToast(`已通过 ${updated} 条，另有 ${skippedList.length} 条因状态变动已保留在待处理`, "info", 4800);
      } else {
        const passedCount = updated > 0 ? updated : (alreadyHandled > 0 ? alreadyHandled : batchKeys.length);
        showToast(`已全部通过 ${passedCount} 条评价`, "success");
      }

      try {
        const refreshed = await api("/api/reviews", buildReviewQueryParams("", shop));
        if (resolveReviewsShop() === shop && state.tab === tab) {
          state.reviewsItems = Array.isArray(refreshed.items) ? refreshed.items : state.reviewsItems;
          state.reviewsNextCursor = refreshed.next_cursor || null;
          if (refreshed.sync) state.reviewsSync = { ...(state.reviewsSync || {}), ...refreshed.sync };
          if (refreshed.counts !== undefined) state.reviewsCounts = refreshed.counts;
        }
      } catch (_) {}
    } catch (err) {
      showToast("批量通过评价失败：" + formatApiError(err), "error");
    } finally {
      state.reviewsHandlingAll = false;
      if (state.tab === tab) renderWatchedReviewsDom();
    }
  }

  function formatReclassifySuccessMessage(data) {
    const remaining = isNum(data?.remaining_pending)
      ? Math.max(0, Math.round(Number(data.remaining_pending)))
      : 0;
    let baseMsg = String(data?.message || "").trim();
    if (!baseMsg) {
      baseMsg = isNum(data?.classified)
        ? `已完成 ${Math.max(0, Math.round(Number(data.classified)))} 条评价 AI 补识别`
        : "AI 补识别完成";
    }
    if (remaining > 0) {
      const mentionsRemaining = new RegExp(
        `(?:剩余|还有|仍有|尚有|余下)\\s*${remaining}|${remaining}\\s*条[^，。；]*?(?:待识别|补识别|未识别)`,
      ).test(baseMsg);
      if (!mentionsRemaining) {
        baseMsg = `${baseMsg.replace(/[。；，]+$/, "")}，还有 ${remaining} 条可再次点击补识别`;
      }
    }
    return baseMsg;
  }

  function formatReclassifyError(err) {
    const code = String(err?.code || err?.data?.code || "").trim().toLowerCase();
    const rawError = String(err?.data?.error || err?.data?.message || "").trim();
    const hasChinese = (text) => /[\u4e00-\u9fff]/.test(String(text || ""));
    if (code === "ai_not_configured") {
      return hasChinese(rawError) ? rawError : REVIEW_STATUS_MESSAGES.ai_not_configured;
    }
    if (code === "reclassify_busy") {
      return hasChinese(rawError) ? rawError : REVIEW_STATUS_MESSAGES.reclassify_busy;
    }
    if (hasChinese(rawError)) return rawError;
    if (code && Object.hasOwn(REVIEW_STATUS_MESSAGES, code)) {
      return REVIEW_STATUS_MESSAGES[code];
    }
    if (isCollectionBusyError(err)) return COLLECTION_BUSY_MSG;
    if (hasChinese(err?.message)) return String(err.message).trim();
    return "AI 补识别失败，请稍后重试";
  }

  async function triggerReviewsReclassify() {
    if (state.reviewsReclassifying) return;
    if (isOrderScopeReviewFilter(state.reviewsFilter)) {
      showToast("已排除 / 待补单号评价不参与 AI 重判，请先移出名单或补齐订单号", "info", 3600);
      return;
    }
    const shop = resolveReviewsShop();
    const tab = state.tab;
    const itemId = state.reviewsItemId && state.reviewsItemId !== "all" ? String(state.reviewsItemId) : "";
    const payload = itemId ? { shop, item_id: itemId } : { shop };
    state.reviewsReclassifying = true;
    renderWatchedReviewsDom();
    try {
      const data = await submitTask("/api/reviews/reclassify", payload);
      if (data?.accepted === true && data.task_id) return;
      if (resolveReviewsShop() !== shop || state.tab !== tab) return;
      if (data?.ok !== true) throw new Error("AI 补识别失败，请稍后重试");
      if (Number(data.non_positive) > 0 && state.reviewsFilter !== "actionable") {
        state.reviewsFilter = "negative";
      }
      try {
        await renderWatchedReviews();
      } catch (_) {}
      if (resolveReviewsShop() === shop && state.tab === tab) {
        const remaining = isNum(data?.remaining_pending) ? Math.max(0, Math.round(Number(data.remaining_pending))) : 0;
        showToast(formatReclassifySuccessMessage(data), "success", remaining > 0 ? 4800 : 3600);
      }
    } catch (err) {
      reportTaskError("评价 AI 补识别失败", err, formatReclassifyError(err));
    } finally {
      state.reviewsReclassifying = false;
      if (state.tab === tab) renderWatchedReviewsDom();
    }
  }

  async function loadMoreReviews() {
    if (state.reviewsLoadingMore || !state.reviewsNextCursor) return;
    const seq = reviewsRenderSeq;
    state.reviewsLoadingMore = true;
    renderWatchedReviewsDom();
    try {
      const data = await api("/api/reviews", buildReviewQueryParams(state.reviewsNextCursor));
      if (seq !== reviewsRenderSeq) return;
      state.reviewsItems = mergeReviewItems(state.reviewsItems, data.items || []);
      state.reviewsNextCursor = data.next_cursor || null;
      if (data.sync) state.reviewsSync = { ...(state.reviewsSync || {}), ...data.sync };
      if (data.counts !== undefined) state.reviewsCounts = data.counts;
    } catch (err) {
      if (seq === reviewsRenderSeq) showToast("加载更多评价失败：" + formatApiError(err), "error");
    } finally {
      if (seq === reviewsRenderSeq) {
        state.reviewsLoadingMore = false;
        renderWatchedReviewsDom();
      }
    }
  }

  function renderWatchedReviewsDom() {
    if (state.reviewsProductContextOpen) {
      const contextItems = reviewProductContextItems();
      if (!contextItems.length
        || !contextItems.some((it) => String(it.item_id) === String(state.reviewsProductContextItemId))) {
        closeReviewProductContextDialog({ keepDrafts: true });
      } else {
        syncReviewProductContextStateFromDom();
      }
    }
    const watchedList = state.reviewsWatchedItems || [];
    const watchedMap = new Map(watchedList.map((w) => [String(w.item_id), w]));
    const items = state.reviewsItems || [];
    const sync = state.reviewsSync || {};
    const filter = state.reviewsFilter || "actionable";
    const handled = state.reviewsHandled || "unhandled";
    const activeItemId = state.reviewsItemId || "all";

    const countsInfo = resolveReviewCounts(state.reviewsCounts, items, activeItemId, filter, handled);
    state.reviewsLastKnownUnhandledNeg = countsInfo.unhandledActionable;
    updateReviewsNavBadge(countsInfo.unhandledActionable);

    const isSyncing = Boolean(state.reviewsFetching || (!globalThis.window?.MiaoTasks && sync.running));
    const autoEnabled = Boolean(sync.enabled);
    const schedulerOff = sync.scheduler_enabled === false;
    const interval = sync.interval_minutes || 60;
    const baselineAt = sync.baseline_at || state.reviewsConfig?.baseline_at || "";
    const hasCoverageGap = sync.coverage === "partial" || Boolean(sync.coverage_gap);
    const coverageDetail = typeof sync.coverage_gap === "string" && sync.coverage_gap.trim()
      ? sync.coverage_gap.trim()
      : (sync.coverage_note || "存在覆盖缺口，部分旧评价未扫全");

    // 采集来源 / 回退 / 官网采集条件（旧版后端无这些字段时保持原行为）。
    const lastSource = String(sync.last_source ?? state.reviewsConfig?.last_source ?? "").trim().toLowerCase();
    const fallbackReasonRaw = sync.fallback_reason ?? state.reviewsConfig?.fallback_reason ?? null;
    const fallbackReason = fallbackReasonRaw ? String(fallbackReasonRaw).trim().toLowerCase() : "";
    const taobaoAvailableRaw = typeof sync.taobao_available === "boolean"
      ? sync.taobao_available
      : (typeof state.reviewsConfig?.taobao_available === "boolean" ? state.reviewsConfig.taobao_available : null);
    // 旧版后端不下发 taobao_available 时保持原有「未绑定先引导绑定」行为，不自行推断。
    const taobaoAvailable = taobaoAvailableRaw === true;
    const sourceLabel = reviewSourceLabel(lastSource);
    // 最近一次成功采集来自官网（或已回退官网）才提示「有限覆盖」，避免对千牛全店采集误导。
    const usingTaobao = lastSource === "taobao" || Boolean(reviewFallbackMessage(fallbackReason));
    // 未绑千牛（bound=false）时只能走官网：这时的 login/risk 失败来自淘宝官网，不能说成千牛。
    const failureSource = reviewFailureSource({ ...sync, taobao_available: taobaoAvailable });
    // 有当前错误时，fallback_reason / last_source 可能还是上次成功那次的记录：
    // 别把「上次成功回退」当成这次的结果展示。
    const hasActiveError = Boolean(sync.last_error) || Boolean(sync.paused_reason);
    // 「未绑千牛 → 直接走官网」不是回退（fallback_reason=binding_required 或空），
    // 不再叠一条「已回退官网」；有限覆盖 + 可选绑定横幅已经说明，避免重复。
    const unboundDirectTaobao = sync.bound === false && taobaoAvailable;
    const fallbackMessage = (unboundDirectTaobao || fallbackReason === "binding_required" || hasActiveError)
      ? ""
      : reviewFallbackMessage(fallbackReason);

    const statusAlerts = [];
    if (sync.paused_reason) {
      const pausedCode = String(sync.paused_reason).trim().toLowerCase();
      const pausedMsg = reviewStatusMessage(sync.paused_reason, undefined, failureSource);
      if (taobaoAvailable && (pausedCode === "login" || pausedCode.startsWith("login:"))) {
        // 千牛登录失效但官网仍可采集：不要再说「已暂停」+「请重新登录后手动刷新」，避免自相矛盾。
        const heading = failureSource === "taobao" ? "淘宝官网登录失效" : "千牛登录失效";
        const detail = failureSource === "taobao"
          ? "淘宝官网登录已失效，请重新登录淘宝后手动刷新"
          : "千牛登录已失效；本店关注商品仍可用淘宝官网采集（可手动刷新或开启自动监控），重新登录千牛可恢复全店覆盖";
        statusAlerts.push(`<span class="reviews-status-alert is-warn"><span class="badge amber">${esc(heading)}</span><span>${esc(detail)}</span></span>`);
      } else {
        const pausedHeading = failureSource === "taobao" ? "已暂停（官网采集）" : "已暂停";
        statusAlerts.push(`<span class="reviews-status-alert is-danger"><span class="badge red">${esc(pausedHeading)}</span><span>${esc(pausedMsg)}</span></span>`);
      }
    }
    if (hasCoverageGap) {
      statusAlerts.push(`<span class="reviews-status-alert is-warn"><span class="badge amber">覆盖缺口</span><span>${esc(coverageDetail)}</span></span>`);
    }
    if (sync.last_error) {
      const errCode = String(sync.last_error).trim().toLowerCase();
      const pausedCode = String(sync.paused_reason ?? "").trim().toLowerCase();
      // 同步异常若与「已暂停」是同一个错误码，就不必再说一遍（避免两条重复提醒）。
      const sameAsPaused = Boolean(pausedCode) && (errCode === pausedCode || errCode.startsWith(`${pausedCode}:`));
      if (!sameAsPaused) {
        const errMsg = reviewStatusMessage(sync.last_error, undefined, failureSource);
        statusAlerts.push(`<span class="reviews-status-alert is-danger"><span class="badge red">同步异常</span><span title="${esc(sync.last_error)}">${esc(errMsg)}</span></span>`);
      }
    }
    if (fallbackMessage) {
      statusAlerts.push(`<span class="reviews-status-alert is-warn" id="reviewsFallbackNote"><span class="badge amber">已回退官网</span><span>${esc(fallbackMessage)}</span></span>`);
    }
    if (usingTaobao) {
      statusAlerts.push(`<span class="reviews-status-alert is-warn" id="reviewsTaobaoScopeNote"><span class="badge amber">有限覆盖</span><span>${esc(REVIEW_TAOBAO_SCOPE_NOTE)}</span></span>`);
    }
    const statusAlertsHtml = statusAlerts.length
      ? `<div class="reviews-status-alerts">${statusAlerts.join("")}</div>`
      : "";

    const autoHintHtml = autoEnabled
      ? (baselineAt
          ? `<span class="reviews-status-note">已建立基线</span>`
          : "")
      : "";

    const switcherHtml = renderProductSwitcherCard({
      title: `关注商品评价（共 ${watchedList.length} 款）`,
      subtitle: "点商品切换评价，点优劣势编辑 AI 识别参考信息。",
      items: watchedList,
      activeId: activeItemId,
      dataAttr: "data-review-pick-item",
      contextHtml: shopSourceBannerHtml(resolveReviewsShop() || state.reviewsShop || state.shop, { compact: true }),
      renderFooter: reviewContextFooter,
      allCard: {
        title: "全部关注商品",
        leftHtml: `共 ${watchedList.length} 款`,
        rightHtml: countsInfo.unhandledActionable > 0
          ? `<span class="badge red">待处理 ${countsInfo.unhandledActionable}</span>`
          : `<span class="badge green">0 待处理</span>`,
      },
      renderSub: (it) => {
        const cnt = countsInfo.perItemUnhandledNeg[String(it.item_id)];
        return {
          left: it.alias ? esc(it.alias) : `ID ${esc(it.item_id)}`,
          right: isNum(cnt) && cnt > 0
            ? `<span class="badge red">${cnt}</span>`
            : `<span class="muted">${isNum(cnt) ? "0 待处理" : "—"}</span>`,
        };
      },
    });

    const renderMediaRow = (mediaList, caption) => {
      const list = (Array.isArray(mediaList) ? mediaList : [])
        .map((m) => {
          const mType = m?.type === "video" ? "video" : "image";
          const thumb = safeReviewUrl(m?.thumbnail_url || (mType === "image" ? m?.url : ""), true);
          const full = safeReviewUrl(m?.url || m?.thumbnail_url, mType !== "video");
          if (!thumb && !full) return null;
          return { type: mType, thumb: thumb || full, full: full || thumb };
        })
        .filter(Boolean);
      if (!list.length) return "";
      return `
        <div class="review-media-row">
          ${list.map((m, idx) => `
            <button type="button" class="review-media-thumb ${m.type === "video" ? "is-video" : ""}"
              data-review-media-url="${esc(m.full)}"
              data-review-media-thumb="${esc(m.thumb)}"
              data-review-media-type="${esc(m.type)}"
              data-review-media-caption="${esc(caption)}"
              aria-label="${m.type === "video" ? `播放买家视频 ${idx + 1}` : `查看买家实拍大图 ${idx + 1}`}">
              <img src="${esc(m.thumb)}" referrerpolicy="no-referrer" alt="${m.type === "video" ? "买家视频" : "买家实拍"}" loading="lazy" />
              ${m.type === "video" ? `<span class="review-video-play" aria-hidden="true">▶</span>` : ""}
            </button>`).join("")}
        </div>`;
    };

    const renderLabels = (labels) => {
      const clean = (Array.isArray(labels) ? labels : []).map((x) => String(x || "").trim()).filter(Boolean);
      if (!clean.length) return "";
      return `<div class="review-labels">${clean.map((lb) => `<span class="review-label-chip">${esc(lb)}</span>`).join("")}</div>`;
    };

    const renderContent = (text) => {
      const clean = String(text ?? "").trim();
      return clean
        ? `<div class="review-body-text">${esc(clean)}</div>`
        : `<div class="review-body-empty">买家未填写文字评价</div>`;
    };

    const renderReply = (row) => {
      const replyText = String(row?.reply_content ?? "").trim();
      if (!row?.seller_replied || !replyText) return "";
      const timeStr = row.reply_at ? ` · ${formatReviewTime(row.reply_at)}` : "";
      return `<div class="review-reply-box"><span class="review-reply-label">商家回复${esc(timeStr)}：</span>${esc(replyText)}</div>`;
    };

    const groups = groupReviewsForDisplay(items);
    const visibleUnhandledKeys = collectVisibleUnhandledReviewKeys(groups, 100);
    const batchCount = visibleUnhandledKeys.length;
    const canHandleAll = batchCount > 0 && !state.reviewsHandlingAll;
    const isOrderScopeFilter = isOrderScopeReviewFilter(filter);
    const pendingCount = isOrderScopeFilter
      ? 0
      : resolveScopedPendingCount(state.reviewsCounts, items, activeItemId, filter);
    const showReclassifyBtn = isOrderScopeFilter || pendingCount > 0 || state.reviewsReclassifying;
    const hasInactiveOrderRows = items.some((row) => isReviewOrderInactive(row))
      || groups.some((g) => groupReviewOrderStatus(g) !== "normal");

    const cardEntries = groups.map((g, index) => {
      const row = g.row;
      const appends = g.appends || [];
      const allRows = [row, ...appends];
      const isStandaloneAppend = g.kind === "standalone_append";
      const main = isStandaloneAppend ? row.parent_review : row;
      const followups = isStandaloneAppend ? allRows : appends;
      const watched = watchedMap.get(String(row.item_id));
      const thumbUrl = safeReviewUrl(watched?.pict_url, true);
      const shortName = watched?.alias || watched?.title || row.item_title || `商品 ${row.item_id || ""}`;
      const fullTitle = watched?.title || row.item_title || row.item_id || "";

      // Pick highest-severity row in merged card for primary badge & metadata.
      let primaryRow = row;
      for (const candidate of appends) {
        if (reviewRowSeverity(candidate) > reviewRowSeverity(primaryRow)) {
          primaryRow = candidate;
        }
      }

      const anyNonPositive = allRows.some((r) => isReviewNonPositive(r));
      const anyMediaAlert = allRows.some((r) => isReviewMediaAlert(r));
      const anyMediaReview = allRows.some((r) => isReviewMediaReview(r));
      const anyPending = allRows.some((r) => isReviewPending(r));
      const orderStatus = groupReviewOrderStatus(g);
      const isOrderInactive = orderStatus !== "normal";
      const isHandled = allRows.every((review) => review.handled);
      const cardToneClass = isOrderInactive
        ? ""
        : (anyNonPositive
            ? "is-non-positive is-negative"
            : (anyMediaAlert || anyMediaReview ? "is-media is-media-review" : (anyPending ? "is-pending" : "")));
      const orderStatusClass = orderStatus === "excluded"
        ? "is-order-excluded"
        : (orderStatus === "awaiting_order" ? "is-order-awaiting" : "");

      const displayTime = formatReviewTime(
        main?.occurred_at,
        { dateOnlyIfMidnight: true },
      );
      const fallbackMetaRow = appends[0] || row;
      const buyerMasked = primaryRow.buyer_masked || row.buyer_masked || fallbackMetaRow.buyer_masked || "";
      const orderNo = primaryRow.copy_order_no || primaryRow.main_order_id || primaryRow.order_id
        || row.copy_order_no || row.main_order_id || row.order_id
        || fallbackMetaRow.copy_order_no || fallbackMetaRow.main_order_id || fallbackMetaRow.order_id || "";
      const qnUrl = safeReviewUrl(primaryRow.qianniu_order_url || row.qianniu_order_url || fallbackMetaRow.qianniu_order_url);

      const mainSectionHtml = main ? `
        <div class="review-main-section">
          ${renderContent(main.content)}
          ${renderLabels(main.labels)}
          ${renderMediaRow(main.media, `${shortName} · 买家实拍`)}
          ${renderReply(main)}
        </div>` : "";

      const appendBlocksHtml = followups.map((ap) => `
        <div class="review-append-box" data-append-feed-id="${esc(ap.feed_id)}">
          <div class="review-append-line">
            <span class="review-append-tag">${reviewAppendLabel(ap.append_days)}：</span>${renderContent(ap.content)}
          </div>
          ${renderLabels(ap.labels)}
          ${renderMediaRow(ap.media, `${shortName} · 追评实拍`)}
          ${renderReply(ap)}
          <div class="review-append-meta">
            ${renderReviewBadges(ap, { suppressAction: isOrderInactive })}
            ${ap.occurred_at ? `<span class="review-time">${esc(formatReviewTime(ap.occurred_at, { dateOnlyIfMidnight: true }))}</span>` : ""}
          </div>
        </div>`).join("");

      const card = `
        <article class="review-card ${cardToneClass} ${orderStatusClass} ${isHandled ? "is-handled" : ""}"
          data-review-card="${esc(primaryRow.feed_id)}" data-review-order-status="${esc(orderStatus)}">
          <div class="review-card-head">
            <div class="review-product-info">
              ${thumbUrl
                ? `<img class="item-thumb" src="${esc(thumbUrl)}" referrerpolicy="no-referrer" alt="" />`
                : `<span class="review-thumb-placeholder" aria-hidden="true">🛍</span>`}
              <span class="review-product-name" title="${esc(fullTitle)}">${esc(shortName)}</span>
              ${!isStandaloneAppend ? renderReviewBadges(row, { suppressAction: isOrderInactive }) : main?.is_default ? '<span class="badge">平台默认评价</span>' : ""}
              ${orderStatus === "excluded"
                ? `<span class="badge review-order-status-badge is-excluded" title="匹配当前店铺排除名单，不参与待处理、批量、AI 和提醒">已排除</span>`
                : ""}
              ${orderStatus === "awaiting_order"
                ? `<span class="badge review-order-status-badge is-awaiting" title="排除名单非空但暂无有效订单号，补齐后自动判定">待补单号</span>`
                : ""}
              ${isHandled ? `<span class="badge review-handled-badge">✓ 已通过</span>` : ""}
            </div>
            ${main?.occurred_at ? `<span class="review-time">${esc(displayTime)}</span>` : ""}
          </div>

          ${mainSectionHtml}
          ${appendBlocksHtml}

          <div class="review-card-foot">
            <div class="review-foot-meta">
              ${buyerMasked ? `<span>买家：<strong>${esc(buyerMasked)}</strong></span>` : ""}
              ${orderNo ? `
                <span>订单：<code class="review-order-no">${esc(orderNo)}</code></span>
                <button type="button" class="btn review-copy-btn" data-copy-order="${esc(orderNo)}">复制单号</button>` : ""}
              ${orderStatus === "awaiting_order"
                ? `<span class="review-order-status-hint is-awaiting">补齐订单号后自动判定</span>`
                : (orderStatus === "excluded"
                    ? `<span class="review-order-status-hint is-excluded">移出名单后恢复</span>`
                    : "")}
            </div>
            <div class="review-foot-actions">
              <button type="button" class="btn review-handle-btn ${isHandled ? "is-done" : ""}"
                data-review-handle="${index}" ${isOrderInactive ? "disabled" : ""}
                ${isOrderInactive ? `title="${orderStatus === "excluded" ? "移出排除名单后可处理" : "补齐订单号后可处理"}"` : ""}>
                ${isHandled ? "撤销通过" : "✓ 通过"}
              </button>
              ${qnUrl
                ? `<a class="btn review-qn-link" href="${esc(qnUrl)}" target="_blank" rel="noopener noreferrer">去千牛处理 →</a>`
                : ""}
            </div>
          </div>
        </article>`;
      return { g, index, html: card };
    });

    // 默认待处理页：首屏最上方给「非正面」独立分区（服务端已全局非正面优先，这里只负责视觉分隔）。
    const zoneOf = (group) => {
      if (groupReviewOrderStatus(group) !== "normal") return "other";
      const rows = [group.row, ...(Array.isArray(group.appends) ? group.appends : [])];
      if (rows.some((r) => isReviewNonPositive(r))) return "non_positive";
      if (rows.some((r) => isReviewMediaReview(r))) return "media_review";
      if (rows.some((r) => isReviewPending(r))) return "pending";
      return "other";
    };
    const zoneTitles = {
      non_positive: { label: "非正面优先", icon: "⚠", cls: "is-non-positive-zone" },
      media_review: { label: "待复核 · 带图/视频", icon: "🖼", cls: "is-media-review-zone" },
      pending: { label: "待识别 · 等待 AI", icon: "🤖", cls: "is-pending-zone" },
      other: { label: "其他", icon: "·", cls: "" },
    };
    const zoneHead = (zone, count) => {
      const meta = zoneTitles[zone] || zoneTitles.other;
      return `<div class="reviews-zone-head ${esc(meta.cls)}" data-review-zone="${esc(zone)}">
          <span class="reviews-zone-icon" aria-hidden="true">${meta.icon}</span>
          <span class="reviews-zone-title">${esc(meta.label)}</span>
          <span class="reviews-zone-count">${count}</span>
        </div>`;
    };
    const nonPositiveEntries = cardEntries.filter((entry) => zoneOf(entry.g) === "non_positive");
    const restEntries = cardEntries.filter((entry) => zoneOf(entry.g) !== "non_positive");
    let nonPositiveZoneHtml = "";
    let restZoneHtml = "";
    if (nonPositiveEntries.length) {
      nonPositiveZoneHtml = `<section class="reviews-zone reviews-zone-non-positive" aria-label="非正面优先区">
          ${zoneHead("non_positive", nonPositiveEntries.length)}
          <div class="reviews-zone-feed">${nonPositiveEntries.map((e) => e.html).join("")}</div>
        </section>`;
    }
    if (restEntries.length) {
      // 非正面区之外按 待复核 → 待识别 → 其他 分组并各带小标题（顺序与后端 actionable 的 tier 一致）。
      const restKinds = ["media_review", "pending", "other"];
      const restParts = restKinds
        .map((kind) => ({ kind, entries: restEntries.filter((e) => zoneOf(e.g) === kind) }))
        .filter((part) => part.entries.length);
      const showRestHeads = nonPositiveEntries.length > 0 || restParts.length > 1;
      const restBody = restParts.map((part) => `
          ${showRestHeads ? zoneHead(part.kind, part.entries.length) : ""}
          <div class="reviews-zone-feed">${part.entries.map((e) => e.html).join("")}</div>`).join("");
      restZoneHtml = `<section class="reviews-zone reviews-zone-rest" aria-label="其他待处理">${restBody}
        </section>`;
    }
    const cardsHtml = filter === "actionable"
      ? `${nonPositiveZoneHtml}${restZoneHtml}`
      : cardEntries.map((entry) => entry.html).join("");

    const needsAccount = sync.bound === false && !taobaoAvailable;
    let emptyHint = "当前筛选条件下暂无最新评价";
    if (!watchedList.length) {
      emptyHint = "尚未配置关注商品，请先前往「采集中心」添加需要监控的关注商品";
    } else if (needsAccount) {
      emptyHint = "请先在「账号与连接」配置店铺，再刷新评价";
    } else if (filter === "excluded") {
      emptyHint = "暂无已排除评价";
    } else if (filter === "awaiting_order") {
      emptyHint = "暂无待补单号评价";
    } else if (!sync.last_sync_at) {
      emptyHint = "暂无评价记录，点击下方按钮立即拉取最新评价";
    } else if (filter === "negative" && handled === "unhandled") {
      emptyHint = "暂无未通过的非正面评价 🎉";
    } else if (filter === "actionable" && handled === "unhandled") {
      emptyHint = "暂无待处理评价 🎉";
    } else if (filter === "pending" && handled === "unhandled") {
      emptyHint = "暂无待识别评价 🎉";
    } else if (filter === "media_review") {
      emptyHint = "暂无待复核评价（带图/视频且 AI 未判非正面）";
    } else if (filter === "media" || filter === "media_append") {
      emptyHint = "当前筛选下暂无带图/视频或追评评价";
    }

    const emptyActionBtnHtml = watchedList.length
      ? (needsAccount
          ? `<button type="button" class="btn btn-primary reviews-empty-action-btn" id="reviewsEmptyActionBtn" data-reviews-empty-action="auth">前往账号与连接</button>`
          : `<button type="button" class="btn btn-primary reviews-empty-action-btn" id="reviewsEmptyActionBtn" data-reviews-empty-action="refresh" ${isSyncing ? "disabled" : ""}>${isSyncing ? "同步中..." : "↻ 立即刷新评价"}</button>`)
      : "";

    // 列表为空但开着「隐藏默认评价」且确有被隐藏的默认模板 → 告诉用户怎么把「全部最新」看回来。
    const scopedCounts = state.reviewsCounts?.by_item?.[activeItemId];
    const tabs = scopedCounts ? resolveReviewCounts(scopedCounts, items, "all", filter, handled) : countsInfo;
    const hiddenDefaultHint = (state.reviewsHideDefault !== false && tabs.unhandledDefault > 0 && !groups.length)
      ? `<div class="reviews-empty-sub reviews-default-empty-note">已隐藏 ${tabs.unhandledDefault} 条平台默认评价，关闭上方「隐藏默认评价」即可在「全部最新」里查看</div>`
      : "";
    const feedHtml = groups.length
      ? `<div class="reviews-feed" id="reviewsFeed">${cardsHtml}</div>`
      : `<div class="card"><div class="empty-state reviews-empty-card"><div class="reviews-empty-text">${esc(emptyHint)}</div>${hiddenDefaultHint}${emptyActionBtnHtml}</div></div>`;

    const loadMoreHtml = state.reviewsNextCursor
      ? `<div class="reviews-load-more-wrap">
           <button type="button" class="btn reviews-load-more-btn" id="reviewsLoadMoreBtn" ${state.reviewsLoadingMore ? "disabled" : ""}>
             ${state.reviewsLoadingMore ? "加载中..." : "加载更多"}
           </button>
         </div>`
      : "";

    const orderStatusHintHtml = filter === "excluded"
      ? `<div class="reviews-order-status-hint" id="reviewsOrderStatusHint">已排除：匹配当前店铺排除名单，不计入待处理，也不参与批量通过、AI 重判和提醒；移出名单后恢复。</div>`
      : (filter === "awaiting_order"
          ? `<div class="reviews-order-status-hint" id="reviewsOrderStatusHint">待补单号：排除名单非空，但评价及关联主评都没有有效订单号；补齐后自动重新判定。</div>`
          : "");

    $("viewRoot").innerHTML = `
      ${switcherHtml}

      <div class="reviews-status-bar">
        <div class="reviews-status-row">
          <div class="reviews-status-meta">
            <label class="ios-switch ${state.reviewsConfigSaving ? "is-busy" : ""}" for="reviewsAutoMonitorChk">
              <input type="checkbox" class="ios-switch-input" id="reviewsAutoMonitorChk" ${autoEnabled ? "checked" : ""} ${state.reviewsConfigSaving ? "disabled" : ""} />
              <span class="ios-switch-track" aria-hidden="true"></span>
              <span class="ios-switch-label">自动监控</span>
              <span class="badge ${autoEnabled && !schedulerOff ? "green" : ""}">${autoEnabled ? (schedulerOff ? "已设置" : "已开启") : "未开启"}</span>
            </label>
            <form class="review-interval" id="reviewsIntervalForm">
              <label>每 <input id="reviewsInterval" type="number" inputmode="numeric" min="5" max="1440" step="1" required
                value="${interval}" aria-label="监控间隔（分钟）" title="5 到 1440 分钟" ${state.reviewsConfigSaving ? "disabled" : ""}> 分钟</label>
              <button class="btn" type="submit" id="reviewsIntervalSave" disabled>保存</button>
            </form>
            ${schedulerOff ? '<span class="reviews-status-item">本机未启用定时采集</span>' : ""}
            ${autoHintHtml}
            <span class="reviews-status-divider"></span>
            ${countsInfo.recentTotal !== null
              ? `<span class="reviews-status-item">最新评价 <strong>${fmtInt(countsInfo.recentTotal)} 条</strong></span><span class="reviews-status-divider"></span>`
              : ""}
            <span class="reviews-status-item">
              待处理 <span class="badge ${countsInfo.unhandledActionable > 0 ? "red" : "green"}">${countsInfo.unhandledActionable}</span>${countsInfo.unhandledPending > 0 ? ` <span class="reviews-status-pending">· 含待识别 <strong class="reviews-pending-num">${countsInfo.unhandledPending}</strong></span>` : ""}
            </span>
            <span class="reviews-status-item reviews-status-nonpos ${countsInfo.unhandledNonPositive > 0 ? "is-hot" : ""}" id="reviewsNonPositiveStat" title="所有未通过的非正面评价（含带图/视频判非正面）">
              非正面 <span class="badge ${countsInfo.unhandledNonPositive > 0 ? "red" : ""}">${countsInfo.unhandledNonPositive}</span>
            </span>
            ${countsInfo.unhandledMediaReview > 0
              ? `<span class="reviews-status-item reviews-status-media-review" id="reviewsMediaReviewStat" title="带图/视频且 AI 未判非正面：需人工看图">待复核 <span class="badge amber">${countsInfo.unhandledMediaReview}</span></span>`
              : ""}
            <span class="reviews-status-divider"></span>
            <span class="reviews-status-item">上次同步 <strong>${esc(sync.last_sync_at ? formatReviewTime(sync.last_sync_at) : "尚未同步")}</strong></span>
            ${sourceLabel
              ? `<span class="reviews-status-divider"></span><span class="reviews-status-item reviews-source-pill ${lastSource === "taobao" ? "is-taobao" : "is-qianniu"}" id="reviewsSourceInfo" title="${esc(lastSource === "taobao" ? "最近一次成功采集来自淘宝官网（有限覆盖）" : "最近一次成功采集来自千牛全店")}">来源 <strong>${esc(sourceLabel)}</strong></span>`
              : ""}
            ${isSyncing || sync.running ? `<span class="badge amber">同步中...</span>` : ""}
          </div>
          <div class="toolbar reviews-status-actions">
            <button type="button" class="btn" id="reviewsRefreshBtn" ${isSyncing ? "disabled" : ""}>
              ${isSyncing ? "同步中..." : "↻ 立即刷新评价"}
            </button>
            <button type="button" class="btn reviews-exclusions-btn" id="reviewsExclusionsBtn"
              title="管理当前店铺的订单排除名单">订单排除名单</button>
            ${showReclassifyBtn
              ? `<button type="button" class="btn reviews-reclassify-btn ${state.reviewsReclassifying ? "is-busy" : ""}" id="reviewsReclassifyBtn"
                  ${state.reviewsReclassifying || isOrderScopeFilter ? "disabled" : ""}
                  ${isOrderScopeFilter ? 'title="当前筛选不参与 AI 重判"' : ""}>
                  ${state.reviewsReclassifying
                    ? "AI 识别中..."
                    : (isOrderScopeFilter ? "✨ AI 补识别" : `✨ AI 补识别 (${pendingCount})`)}
                </button>`
              : ""}
            <button type="button" class="btn btn-primary reviews-handle-all-btn ${canHandleAll ? "" : "is-empty"}"
              id="reviewsHandleAllBtn" ${canHandleAll ? "" : "disabled"}
              ${isOrderScopeFilter || hasInactiveOrderRows ? 'title="已排除 / 待补单号评价不参与批量通过"' : ""}>
              ${state.reviewsHandlingAll ? "处理中..." : `✓ 全部通过 (${batchCount})`}
            </button>
          </div>
        </div>
        ${statusAlertsHtml}
      </div>

      <div class="reviews-filter-bar">
        <div class="reviews-filter-group reviews-filter-group-primary">
          <span class="reviews-filter-label">筛选</span>
          <div class="ios-segmented" id="reviewsFilterSeg" role="tablist" aria-label="评价类型筛选">
            <button type="button" class="pill ${filter === "actionable" ? "active" : ""}" data-review-filter="actionable">
              待处理${tabs.unhandledActionable > 0 ? ` <span class="reviews-seg-badge is-red">${tabs.unhandledActionable}</span>` : ""}
            </button>
            <button type="button" class="pill is-negative-pill ${filter === "negative" ? "active" : ""}" data-review-filter="negative">
              非正面${tabs.unhandledNonPositive > 0 ? ` <span class="reviews-seg-badge is-red is-strong">${tabs.unhandledNonPositive}</span>` : ""}
            </button>
            <button type="button" class="pill ${filter === "media_review" ? "active" : ""}" data-review-filter="media_review">
              待复核${tabs.unhandledMediaReview > 0 ? ` <span class="reviews-seg-badge is-amber">${tabs.unhandledMediaReview}</span>` : ""}
            </button>
            <button type="button" class="pill ${filter === "pending" ? "active" : ""}" data-review-filter="pending">
              待识别${tabs.unhandledPending > 0 ? ` <span class="reviews-seg-badge is-blue">${tabs.unhandledPending}</span>` : ""}
            </button>
            <button type="button" class="pill ${filter === "excluded" ? "active" : ""}" data-review-filter="excluded">已排除</button>
            <button type="button" class="pill ${filter === "awaiting_order" ? "active" : ""}" data-review-filter="awaiting_order">待补单号</button>
            <button type="button" class="pill ${filter === "all" ? "active" : ""}" data-review-filter="all">全部最新</button>
          </div>
        </div>
        <div class="reviews-filter-group">
          <label class="ios-switch reviews-default-switch" for="reviewsHideDefaultChk"
            title="平台默认模板（如『该用户未填写评价内容』）没有图片或视频时默认隐藏，关闭后可在全部最新中查看">
            <input type="checkbox" class="ios-switch-input" id="reviewsHideDefaultChk" ${state.reviewsHideDefault !== false ? "checked" : ""} />
            <span class="ios-switch-track" aria-hidden="true"></span>
            <span class="ios-switch-label">隐藏默认评价</span>
            ${state.reviewsHideDefault !== false && tabs.unhandledDefault > 0 ? `<span class="reviews-default-hidden-note">已隐藏 ${tabs.unhandledDefault}</span>` : ""}
          </label>
          <span class="reviews-filter-label">状态</span>
          <div class="ios-segmented" id="reviewsHandledSeg" role="tablist" aria-label="处理状态筛选">
            <button type="button" class="pill ${handled === "unhandled" ? "active" : ""}" data-review-handled="unhandled">未通过</button>
            <button type="button" class="pill ${handled === "all" ? "active" : ""}" data-review-handled="all">含已通过</button>
          </div>
        </div>
      </div>

      ${orderStatusHintHtml}

      ${feedHtml}
      ${loadMoreHtml}

      <dialog class="review-media-dialog" id="reviewMediaDialog" aria-labelledby="reviewMediaDialogTitle">
        <div class="review-media-dialog-head">
          <div class="review-media-dialog-title" id="reviewMediaDialogTitle">买家实拍预览</div>
          <button type="button" class="btn btn-ghost" id="reviewMediaDialogClose">关闭</button>
        </div>
        <div class="review-media-dialog-body" id="reviewMediaDialogBody"></div>
      </dialog>

      <dialog class="review-confirm-dialog" id="reviewHandleAllDialog" aria-labelledby="reviewHandleAllDialogTitle">
        <div class="review-confirm-dialog-head">
          <div class="review-confirm-dialog-title" id="reviewHandleAllDialogTitle">确认批量通过评价</div>
          <button type="button" class="btn btn-ghost" id="reviewHandleAllCancelTop" aria-label="关闭">关闭</button>
        </div>
        <div class="review-confirm-dialog-body">
          <p class="review-confirm-main" id="reviewHandleAllDialogMsg"></p>
          <p class="review-confirm-sub" id="reviewHandleAllDialogSub"></p>
        </div>
        <div class="review-confirm-dialog-foot">
          <button type="button" class="btn btn-ghost" id="reviewHandleAllCancelBtn">取消</button>
          <button type="button" class="btn btn-primary reviews-handle-all-confirm" id="reviewHandleAllConfirmBtn">确认全部通过</button>
        </div>
      </dialog>

      <dialog class="review-confirm-dialog review-exclusions-dialog" id="reviewExclusionsDialog" aria-labelledby="reviewExclusionsDialogTitle">
        <div class="review-confirm-dialog-head">
          <div class="review-confirm-dialog-title" id="reviewExclusionsDialogTitle">订单排除名单${(state.reviewsShop || resolveReviewsShop()) ? ` · ${esc(state.reviewsShop || resolveReviewsShop())}` : ""}</div>
          <button type="button" class="btn btn-ghost review-exclusions-close-icon" id="reviewExclusionsCloseTop" aria-label="关闭" title="关闭">×</button>
        </div>
        <div class="review-confirm-dialog-body review-exclusions-body" id="reviewExclusionsBody">${buildReviewExclusionsBodyHtml()}</div>
        <div class="review-confirm-dialog-foot">
          <button type="button" class="btn btn-ghost" id="reviewExclusionsCloseBtn">关闭</button>
        </div>
      </dialog>

      <dialog class="review-confirm-dialog review-product-context-dialog" id="reviewProductContextDialog" aria-labelledby="reviewProductContextTitle">
        <div class="review-confirm-dialog-head">
          <div class="review-confirm-dialog-title" id="reviewProductContextTitle">商品优劣势${(state.reviewsProductContextShop || resolveReviewsShop()) ? ` · ${esc(state.reviewsProductContextShop || resolveReviewsShop())}` : ""}</div>
          <button type="button" class="btn btn-ghost review-product-context-close-icon" id="reviewProductContextCloseTop" aria-label="关闭" title="关闭">×</button>
        </div>
        <div class="review-confirm-dialog-body review-product-context-body" id="reviewProductContextBody">${buildReviewProductContextBodyHtml()}</div>
        <div class="review-confirm-dialog-foot">
          <button type="button" class="btn btn-ghost" id="reviewProductContextCancelBtn">取消</button>
          <button type="button" class="btn btn-primary" id="reviewProductContextSaveBtn" ${reviewProductContextCanSave() ? "" : "disabled"}>保存</button>
        </div>
      </dialog>`;

    const root = $("viewRoot");
    renderReviewExclusionsDialogContent();
    renderReviewProductContextDialogContent();

    root.querySelectorAll("[data-review-pick-item]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const picked = btn.dataset.reviewPickItem || "all";
        if (picked === state.reviewsItemId) return;
        state.reviewsItemId = picked;
        renderWatchedReviews();
      });
    });

    root.querySelectorAll("[data-review-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const nextFilter = btn.dataset.reviewFilter || "actionable";
        if (nextFilter === state.reviewsFilter) return;
        state.reviewsFilter = nextFilter;
        renderWatchedReviews();
      });
    });

    root.querySelectorAll("[data-review-handled]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const nextHandled = btn.dataset.reviewHandled || "unhandled";
        if (nextHandled === state.reviewsHandled) return;
        state.reviewsHandled = nextHandled;
        state.reviewsHandledManual = true;
        if (!isOrderScopeReviewFilter(state.reviewsFilter)) {
          state.reviewsNormalHandled = nextHandled;
        }
        renderWatchedReviews();
      });
    });

    $("reviewsHideDefaultChk")?.addEventListener("change", (e) => {
      const checked = Boolean(e?.target?.checked ?? $("reviewsHideDefaultChk")?.checked);
      if (checked === (state.reviewsHideDefault !== false)) return;
      state.reviewsHideDefault = checked;
      // 重新拉取当前筛选（游标随筛选/隐藏开关绑定，切回后从头看起）。
      renderWatchedReviews();
    });

    $("reviewsInterval")?.addEventListener("input", (event) => {
      $("reviewsIntervalSave").disabled = state.reviewsConfigSaving || Number(event.target.value) === interval;
    });
    $("reviewsIntervalForm")?.addEventListener("submit", (event) => {
      event.preventDefault();
      const minutes = Number($("reviewsInterval").value);
      if (minutes !== interval) return toggleReviewsAutoMonitor(autoEnabled, minutes);
    });
    $("reviewsAutoMonitorChk")?.addEventListener("change", (e) => {
      const checked = Boolean(e?.target?.checked ?? $("reviewsAutoMonitorChk")?.checked);
      return toggleReviewsAutoMonitor(checked);
    });

    $("reviewsRefreshBtn")?.addEventListener("click", () => triggerReviewsFetch());
    if (showReclassifyBtn) {
      const reclassifyBtn = $("reviewsReclassifyBtn");
      if (reclassifyBtn) {
        reclassifyBtn.disabled = Boolean(state.reviewsReclassifying || isOrderScopeFilter);
        reclassifyBtn.addEventListener("click", () => triggerReviewsReclassify());
      }
    }
    root.querySelectorAll("[data-review-context]").forEach((btn) => {
      btn.addEventListener("click", () => openReviewProductContextDialog(btn.dataset.reviewContext));
    });
    $("reviewsExclusionsBtn")?.addEventListener("click", () => openReviewExclusionsDialog());
    const handleAllBtn = $("reviewsHandleAllBtn");
    if (handleAllBtn) handleAllBtn.disabled = !canHandleAll;
    $("reviewsEmptyActionBtn")?.addEventListener("click", () => {
      if (needsAccount) {
        authPlatform = null;
        return switchToTab("auth");
      }
      return triggerReviewsFetch();
    });

    const exclusionsDialog = $("reviewExclusionsDialog");
    $("reviewExclusionsCloseBtn")?.addEventListener("click", closeReviewExclusionsDialog);
    $("reviewExclusionsCloseTop")?.addEventListener("click", closeReviewExclusionsDialog);
    exclusionsDialog?.addEventListener("click", (e) => {
      if (e.target === exclusionsDialog) closeReviewExclusionsDialog();
    });
    exclusionsDialog?.addEventListener("close", () => {
      const current = $("reviewExclusionsDialog");
      if (!current || current === exclusionsDialog || current.open !== true) {
        state.reviewsExclusionsOpen = false;
      }
    });
    if (state.reviewsExclusionsOpen && exclusionsDialog) {
      if (typeof exclusionsDialog.showModal === "function") {
        if (!exclusionsDialog.open) exclusionsDialog.showModal();
      } else {
        exclusionsDialog.open = true;
      }
    }

    const productContextDialog = $("reviewProductContextDialog");
    $("reviewProductContextCloseTop")?.addEventListener("click", () => closeReviewProductContextDialog());
    $("reviewProductContextCancelBtn")?.addEventListener("click", () => closeReviewProductContextDialog());
    $("reviewProductContextSaveBtn")?.addEventListener("click", () => saveReviewProductContext());
    productContextDialog?.addEventListener("click", (e) => {
      if (e.target === productContextDialog) closeReviewProductContextDialog();
    });
    productContextDialog?.addEventListener("close", () => {
      const current = $("reviewProductContextDialog");
      if (!current || current === productContextDialog || current.open !== true) {
        if (state.reviewsProductContextOpen) closeReviewProductContextDialog();
      }
    });
    if (state.reviewsProductContextOpen && productContextDialog) {
      if (typeof productContextDialog.showModal === "function") {
        if (!productContextDialog.open) productContextDialog.showModal();
      } else {
        productContextDialog.open = true;
      }
    }

    let pendingBatchKeys = [];
    const confirmDialog = $("reviewHandleAllDialog");
    const closeConfirmDialog = () => {
      if (!confirmDialog) return;
      if (typeof confirmDialog.close === "function") confirmDialog.close();
      else confirmDialog.open = false;
    };
    $("reviewsHandleAllBtn")?.addEventListener("click", () => {
      pendingBatchKeys = collectVisibleUnhandledReviewKeys(groups, 100);
      if (!pendingBatchKeys.length || state.reviewsHandlingAll) return;
      const msgEl = $("reviewHandleAllDialogMsg");
      const subEl = $("reviewHandleAllDialogSub");
      if (msgEl) msgEl.textContent = `确认通过当前已看到的 ${pendingBatchKeys.length} 条待处理评价？`;
      if (subEl) subEl.textContent = `仅通过屏幕上已展示的这 ${pendingBatchKeys.length} 条，点击瞬间新进或刚更新的评价不会被误通过`;
      if (confirmDialog) {
        if (typeof confirmDialog.showModal === "function") {
          if (!confirmDialog.open) confirmDialog.showModal();
        } else {
          confirmDialog.open = true;
        }
      }
    });
    $("reviewHandleAllCancelBtn")?.addEventListener("click", closeConfirmDialog);
    $("reviewHandleAllCancelTop")?.addEventListener("click", closeConfirmDialog);
    confirmDialog?.addEventListener("click", (e) => {
      if (e.target === confirmDialog) closeConfirmDialog();
    });
    $("reviewHandleAllConfirmBtn")?.addEventListener("click", async () => {
      const keysToSubmit = pendingBatchKeys;
      pendingBatchKeys = [];
      closeConfirmDialog();
      await handleAllVisibleReviews(keysToSubmit);
    });

    $("reviewsLoadMoreBtn")?.addEventListener("click", () => loadMoreReviews());

    root.querySelectorAll("[data-copy-order]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const orderNo = btn.dataset.copyOrder || "";
        const ok = await copyTextToClipboard(orderNo);
        if (ok) showToast("订单号已复制", "success");
        else showToast("复制失败，请手动复制订单号", "error");
      });
    });

    root.querySelectorAll("[data-review-handle]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (btn.disabled) return;
        btn.disabled = true;
        try {
          await handleReviewToggle(groups[Number(btn.dataset.reviewHandle)]);
        } catch (err) {
          btn.disabled = false;
          showToast("更新处理状态失败：" + formatApiError(err), "error");
        }
      });
    });

    root.querySelectorAll("[data-review-media-url]").forEach((btn) => {
      btn.addEventListener("click", () => {
        openReviewMediaDialog({
          type: btn.dataset.reviewMediaType || "image",
          url: btn.dataset.reviewMediaUrl || "",
          thumbnail_url: btn.dataset.reviewMediaThumb || "",
          caption: btn.dataset.reviewMediaCaption || "",
        });
      });
    });

    const dialog = $("reviewMediaDialog");
    $("reviewMediaDialogClose")?.addEventListener("click", () => {
      dialog?.close?.();
    });
    dialog?.addEventListener("click", (e) => {
      if (e.target === dialog) dialog.close?.();
    });
    dialog?.addEventListener("close", () => {
      const bodyEl = $("reviewMediaDialogBody");
      if (bodyEl) bodyEl.innerHTML = "";
    });
    bindShopSourceLinks(root);
  }

  async function renderWatchedReviews() {
    const seq = ++reviewsRenderSeq;
    const contextRevision = reviewsProductContextRevision;
    state.reviewsLoadingMore = false;
    stopReviewsPolling();
    normalizeReviewFilterState();

    let watchData;
    let reviewsDataInitial;
    let configData = null;
    let effectiveShop = resolveReviewsShop();

    if (effectiveShop) {
      [watchData, reviewsDataInitial, configData] = await Promise.all([
        api("/api/watched", { shop: effectiveShop }),
        api("/api/reviews", buildReviewQueryParams("", effectiveShop)),
        api("/api/reviews/config", { shop: effectiveShop }).catch(() => null),
        fetchShopSources(),
      ]);
      if (seq !== reviewsRenderSeq) return;
      effectiveShop = resolveReviewsShop(watchData) || effectiveShop;
    } else {
      watchData = await api("/api/watched", { shop: state.shop });
      if (seq !== reviewsRenderSeq) return;
      effectiveShop = resolveReviewsShop(watchData);
      state.reviewsShop = effectiveShop;
      [reviewsDataInitial, configData] = await Promise.all([
        api("/api/reviews", buildReviewQueryParams("", effectiveShop)),
        api("/api/reviews/config", { shop: effectiveShop }).catch(() => null),
        fetchShopSources(),
      ]);
      if (seq !== reviewsRenderSeq) return;
    }

    state.reviewsShop = effectiveShop || reviewsDataInitial?.shop || "";
    ensureReviewExclusionsShop(resolveReviewsShop() || state.reviewsShop);
    ensureReviewProductContextShop(resolveReviewsShop() || state.reviewsShop);
    const watchedList = watchData.items || [];
    state.reviewsWatchedItems = watchedList;

    let reviewsData = reviewsDataInitial;
    if (state.reviewsItemId && state.reviewsItemId !== "all"
      && !watchedList.some((w) => String(w.item_id) === String(state.reviewsItemId))) {
      state.reviewsItemId = "all";
      reviewsData = await api("/api/reviews", buildReviewQueryParams("", state.reviewsShop));
      if (seq !== reviewsRenderSeq) return;
    }

    // 轮询开始后若弹窗已读到或保存了更新的值，保留新值。
    if (reviewsData.product_contexts && reviewsData.shop === resolveReviewsShop()
        && contextRevision === reviewsProductContextRevision) {
      for (const it of watchedList) {
        const key = reviewProductContextKey(reviewsData.shop, it.item_id);
        const context = reviewsData.product_contexts[it.item_id];
        if (context) state.reviewsProductContextCache[key] = context;
        else delete state.reviewsProductContextCache[key];
      }
    }
    state.reviewsItems = Array.isArray(reviewsData.items) ? reviewsData.items : [];
    state.reviewsNextCursor = reviewsData.next_cursor || null;
    state.reviewsConfig = configData || null;
    const mergedSync = {
      ...(configData || {}),
      ...(reviewsData.sync || {}),
    };
    if (typeof configData?.enabled === "boolean") {
      mergedSync.enabled = configData.enabled;
    } else if (typeof reviewsData.sync?.enabled === "boolean") {
      mergedSync.enabled = reviewsData.sync.enabled;
    } else {
      mergedSync.enabled = false;
    }
    if (configData?.baseline_at && !mergedSync.baseline_at) mergedSync.baseline_at = configData.baseline_at;
    if (configData?.enabled_at && !mergedSync.enabled_at) mergedSync.enabled_at = configData.enabled_at;
    if (typeof mergedSync.taobao_available !== "boolean" && typeof configData?.taobao_available === "boolean") {
      mergedSync.taobao_available = configData.taobao_available;
    }
    if (mergedSync.last_source === undefined && configData?.last_source !== undefined) mergedSync.last_source = configData.last_source;
    if (mergedSync.fallback_reason === undefined && configData?.fallback_reason !== undefined) mergedSync.fallback_reason = configData.fallback_reason;
    if (mergedSync.last_error_source === undefined && configData?.last_error_source !== undefined) mergedSync.last_error_source = configData.last_error_source;
    state.reviewsSync = mergedSync;
    state.reviewsCounts = reviewsData.counts ?? null;
    if (!globalThis.window?.MiaoTasks) state.reviewsFetching = Boolean(state.reviewsSync.running);

    renderWatchedReviewsDom();

    if (state.reviewsSync.running && !globalThis.window?.MiaoTasks) {
      startReviewsPolling(false, state.reviewsSync.last_run_id || state.reviewsSync.run_id || "");
    }
  }

  // -------------------------------------------------------------------------
  // 评价素材库（图片素材 / 商品链接 / 分类管理 / 导出）
  // -------------------------------------------------------------------------

  function raFilters() {
    if (!state.reviewAssetFilters) {
      state.reviewAssetFilters = {
        product_id: "", style_id: "", display_form_id: "", link_id: "", used: "", copy: "", q: "",
      };
    }
    return state.reviewAssetFilters;
  }

  function raResetFilters() {
    state.reviewAssetFilters = {
      product_id: "", style_id: "", display_form_id: "", link_id: "", used: "", copy: "", q: "",
    };
  }

  function raQueryParams() {
    const f = raFilters();
    return {
      product_id: f.product_id || "",
      style_id: f.style_id || "",
      display_form_id: f.display_form_id || "",
      link_id: f.link_id || "",
      used: f.used || "",
      copy: f.copy || "",
      q: String(f.q || "").trim(),
    };
  }

  function raSafeHref(url) {
    const text = String(url || "").trim();
    return /^https?:\/\//i.test(text) ? text : "";
  }

  function raSafeAssetUrl(url) {
    const text = String(url || "").trim();
    return /^\/api\/review_assets\/\d+\/(?:thumb|original)$/.test(text) ? text : "";
  }

  function raCopySnippet(text, maxLen = 120) {
    const clean = String(text || "").replace(/\s+/g, " ").trim();
    if (!clean) return "";
    return clean.length > maxLen ? `${clean.slice(0, maxLen)}…` : clean;
  }

  function raProductOptions(products, selected) {
    const sel = String(selected ?? "");
    return `<option value="">未指定商品</option>` + (products || []).map((p) => {
      const label = p.short_name ? `${p.name}（${p.short_name}）` : p.name;
      return `<option value="${p.product_id}" ${sel === String(p.product_id) ? "selected" : ""}>${esc(label)}</option>`;
    }).join("");
  }

  function raStyleOptions(products, productId, selected) {
    const sel = String(selected ?? "");
    const pid = String(productId || "");
    let list = [];
    if (pid) {
      const product = (products || []).find((p) => String(p.product_id) === pid);
      list = (product?.styles || []).map((s) => ({ ...s, product_name: product?.name || "" }));
    } else {
      list = (products || []).flatMap((p) => (p.styles || []).map((s) => ({ ...s, product_name: p.name })));
    }
    return `<option value="">未指定款式/颜色</option>` + list.map((s) => (
      `<option value="${s.style_id}" ${sel === String(s.style_id) ? "selected" : ""}>${esc(s.name)}${pid ? "" : `（${esc(s.product_name)}）`}</option>`
    )).join("");
  }

  function raFormOptions(forms, selected) {
    const sel = String(selected ?? "");
    return `<option value="">未指定展示形式</option>` + (forms || []).map((f) => (
      `<option value="${f.display_form_id}" ${sel === String(f.display_form_id) ? "selected" : ""}>${esc(f.name)}</option>`
    )).join("");
  }

  function raOpenDialog(html) {
    const root = $("raDialogRoot");
    if (!root) return null;
    root.innerHTML = html;
    const dialog = root.querySelector("dialog");
    if (!dialog) return null;
    dialog.addEventListener("cancel", (ev) => { ev.preventDefault(); raCloseDialog(); });
    dialog.addEventListener("click", (ev) => { if (ev.target === dialog) raCloseDialog(); });
    dialog.querySelectorAll("[data-ra-close]").forEach((btn) => {
      btn.addEventListener("click", () => raCloseDialog());
    });
    if (typeof dialog.showModal === "function") {
      if (!dialog.open) dialog.showModal();
    } else {
      dialog.setAttribute("open", "");
    }
    return dialog;
  }

  function raCloseDialog() {
    const root = $("raDialogRoot");
    if (!root) return;
    const dialog = root.querySelector("dialog");
    if (dialog && typeof dialog.close === "function" && dialog.open) {
      try { dialog.close(); } catch (_) {}
    }
    root.innerHTML = "";
  }

  function raConfirm(message, confirmText = "确认", danger = false) {
    return new Promise((resolve) => {
      const dialog = raOpenDialog(`
        <dialog class="ra-dialog ra-dialog-small" aria-label="确认操作">
          <div class="ra-dialog-head">
            <div class="card-title">请确认</div>
            <button type="button" class="btn btn-ghost" data-ra-close>关闭</button>
          </div>
          <div class="ra-dialog-body">
            <p class="ra-confirm-text">${esc(message)}</p>
          </div>
          <div class="ra-dialog-foot">
            <button type="button" class="btn btn-ghost" data-ra-close>取消</button>
            <button type="button" class="btn ${danger ? "btn-danger" : "btn-primary"}" id="raConfirmOk">${esc(confirmText)}</button>
          </div>
        </dialog>`);
      if (!dialog) { resolve(false); return; }
      let settled = false;
      const finish = (value) => {
        if (settled) return;
        settled = true;
        raCloseDialog();
        resolve(value);
      };
      dialog.querySelectorAll("[data-ra-close]").forEach((btn) => {
        btn.addEventListener("click", () => finish(false));
      });
      dialog.querySelector("#raConfirmOk")?.addEventListener("click", () => finish(true));
      dialog.addEventListener("close", () => finish(false));
      dialog.addEventListener("cancel", (ev) => { ev.preventDefault(); finish(false); });
    });
  }

  async function raMakeThumbnail(file) {
    const maxSide = 480;
    let source = null;
    let objectUrl = "";
    try {
      if (typeof createImageBitmap === "function") {
        try { source = await createImageBitmap(file); } catch (_) { source = null; }
      }
      if (!source) {
        objectUrl = URL.createObjectURL(file);
        source = await new Promise((resolve, reject) => {
          const img = new Image();
          img.onload = () => resolve(img);
          img.onerror = () => reject(new Error("图片解码失败"));
          img.src = objectUrl;
        });
      }
      const width = source.width || source.naturalWidth || 0;
      const height = source.height || source.naturalHeight || 0;
      if (!width || !height) return null;
      const scale = Math.min(1, maxSide / Math.max(width, height));
      const targetW = Math.max(1, Math.round(width * scale));
      const targetH = Math.max(1, Math.round(height * scale));
      const canvas = document.createElement("canvas");
      canvas.width = targetW;
      canvas.height = targetH;
      const ctx = canvas.getContext("2d");
      if (!ctx) return null;
      ctx.fillStyle = "#ffffff";
      ctx.fillRect(0, 0, targetW, targetH);
      ctx.drawImage(source, 0, 0, targetW, targetH);
      if (typeof source.close === "function") source.close();
      return await new Promise((resolve) => canvas.toBlob((blob) => resolve(blob), "image/jpeg", 0.82));
    } finally {
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    }
  }

  function raCurrentImportDefaults() {
    const dialog = document.querySelector("#raDialogRoot dialog");
    if (!dialog) return {};
    return {
      product_id: dialog.querySelector("#raImportProduct")?.value || "",
      style_id: dialog.querySelector("#raImportStyle")?.value || "",
      display_form_id: dialog.querySelector("#raImportForm")?.value || "",
    };
  }

  async function importReviewAssetFiles(fileList) {
    if (state.reviewAssetImporting) return;
    const supported = /\.(jpe?g|png|webp|gif)$/i;
    const candidates = [];
    let skipped = 0;
    for (const file of Array.from(fileList || [])) {
      if (!file || !file.name) continue;
      if (!supported.test(file.name)) { skipped += 1; continue; }
      candidates.push(file);
    }
    if (!candidates.length) {
      showToast(skipped ? "没有可导入的图片（仅支持 jpg / png / webp / gif）" : "未选择文件", "info");
      return;
    }
    const defaults = raCurrentImportDefaults();
    state.reviewAssetImporting = true;
    const progressEl = $("raImportProgress");
    const dialog = document.querySelector("#raDialogRoot dialog");
    dialog?.querySelectorAll("button:not([data-ra-close])").forEach((btn) => { btn.disabled = true; });
    if (progressEl) {
      progressEl.hidden = false;
      progressEl.textContent = `准备导入 ${candidates.length} 张图片...`;
    }
    let okCount = 0;
    const errors = [];
    for (let i = 0; i < candidates.length; i += 1) {
      const file = candidates[i];
      if (progressEl) progressEl.textContent = `正在导入 ${i + 1}/${candidates.length}：${file.name}`;
      try {
        const qs = new URLSearchParams({ filename: file.name });
        if (defaults.product_id) qs.set("product_id", defaults.product_id);
        if (defaults.style_id) qs.set("style_id", defaults.style_id);
        if (defaults.display_form_id) qs.set("display_form_id", defaults.display_form_id);
        const res = await fetch(`/api/review_assets/import?${qs.toString()}`, {
          method: "POST",
          headers: { "Content-Type": file.type || "application/octet-stream" },
          body: file,
        });
        const data = await parseApiResponse(res);
        const assetId = data?.asset?.asset_id;
        if (assetId) {
          try {
            const thumbBlob = await raMakeThumbnail(file);
            if (thumbBlob) {
              const thumbRes = await fetch(`/api/review_assets/${assetId}/thumbnail`, {
                method: "POST",
                headers: { "Content-Type": "image/jpeg" },
                body: thumbBlob,
              });
              await parseApiResponse(thumbRes);
            }
          } catch (_) {
            // 原图已保存成功，缩略图失败不阻断导入
          }
        }
        okCount += 1;
      } catch (err) {
        errors.push(`${file.name}：${formatApiError(err, "导入失败")}`);
      }
    }
    state.reviewAssetImporting = false;
    if (progressEl) progressEl.hidden = true;
    dialog?.querySelectorAll("button:not([data-ra-close])").forEach((btn) => { btn.disabled = false; });
    const parts = [`已导入 ${okCount} 张`];
    if (skipped) parts.push(`跳过 ${skipped} 个非图片文件`);
    if (errors.length) parts.push(`失败 ${errors.length} 张（${errors[0]}）`);
    showToast(parts.join("，"), errors.length ? "error" : "success", errors.length ? 7000 : 3400);
    raCloseDialog();
    await renderReviewAssets();
  }

  function openReviewAssetImportDialog(kind) {
    const data = state.reviewAssetData || {};
    const products = data.products || [];
    const forms = data.display_forms || [];
    const dialog = raOpenDialog(`
      <dialog class="ra-dialog" aria-label="导入评价素材">
        <div class="ra-dialog-head">
          <div>
            <div class="card-title">导入评价素材</div>
            <div class="card-sub">${kind === "folder" ? "选择整个文件夹批量导入" : "可一次选择多张图片"} · 支持 jpg / png / webp / gif · 缩略图在浏览器本地生成</div>
          </div>
          <button type="button" class="btn btn-ghost" data-ra-close>关闭</button>
        </div>
        <div class="ra-dialog-body">
          <div class="ra-form-grid ra-form-grid-3">
            <label class="ra-field"><span>默认商品</span><select class="select" id="raImportProduct">${raProductOptions(products, "")}</select></label>
            <label class="ra-field"><span>默认款式/颜色</span><select class="select" id="raImportStyle">${raStyleOptions(products, "", "")}</select></label>
            <label class="ra-field"><span>默认展示形式</span><select class="select" id="raImportForm">${raFormOptions(forms, "")}</select></label>
          </div>
          <div class="ra-import-drop" id="raImportDrop">
            <div class="ra-import-drop-title">${kind === "folder" ? "按文件名顺序批量导入文件夹里的图片" : "按选择顺序导入图片"}</div>
            <div class="ra-import-drop-hint">原图保存在本地 data/review_assets/originals，可随时下载或导出；导入后可逐张修改分类与文案。</div>
            <div class="toolbar">
              <button type="button" class="btn btn-primary" id="raImportPickBtn">${kind === "folder" ? "选择文件夹..." : "选择图片..."}</button>
            </div>
            <div class="ra-import-progress" id="raImportProgress" hidden></div>
          </div>
          <p class="card-sub">也可以把图片文件直接拖到上面的区域（不支持拖文件夹）。</p>
        </div>
        <div class="ra-dialog-foot">
          <button type="button" class="btn btn-ghost" data-ra-close>关闭</button>
        </div>
      </dialog>`);
    if (!dialog) return;
    const productSel = dialog.querySelector("#raImportProduct");
    const styleSel = dialog.querySelector("#raImportStyle");
    productSel?.addEventListener("change", () => {
      if (styleSel) styleSel.innerHTML = raStyleOptions(products, productSel.value, "");
    });
    dialog.querySelector("#raImportPickBtn")?.addEventListener("click", () => {
      const input = $(kind === "folder" ? "raFolderInput" : "raFileInput");
      if (!input) return;
      input.value = "";
      input.click();
    });
    const drop = dialog.querySelector("#raImportDrop");
    if (drop) {
      drop.addEventListener("dragover", (ev) => { ev.preventDefault(); drop.classList.add("is-dragover"); });
      drop.addEventListener("dragleave", () => drop.classList.remove("is-dragover"));
      drop.addEventListener("drop", (ev) => {
        ev.preventDefault();
        drop.classList.remove("is-dragover");
        const files = Array.from(ev.dataTransfer?.files || []);
        importReviewAssetFiles(files);
      });
    }
  }

  function openReviewAssetExportDialog() {
    const data = state.reviewAssetData || {};
    const folder = state.reviewAssetExportFolder || data.default_export_folder || "";
    const template = data.template || "{链接编号}_{商品简称}_{序号}";
    const dialog = raOpenDialog(`
      <dialog class="ra-dialog" aria-label="导出评价素材">
        <div class="ra-dialog-head">
          <div>
            <div class="card-title">导出当前筛选素材</div>
            <div class="card-sub">当前筛选共 ${data.total || 0} 张；原图复制到目标文件夹，并生成 文案.csv 与 文案.txt</div>
          </div>
          <button type="button" class="btn btn-ghost" data-ra-close>关闭</button>
        </div>
        <div class="ra-dialog-body">
          <label class="ra-field"><span>导出文件夹（本机路径）</span>
            <input class="input" id="raExportFolder" type="text" value="${esc(folder)}" placeholder="例如 /Users/you/Downloads/评价素材导出 或 D:\\评价素材导出" />
          </label>
          <label class="ra-field"><span>文件名模板（保存为下次默认）</span>
            <input class="input" id="raExportTemplate" type="text" value="${esc(template)}" placeholder="{链接编号}_{商品简称}_{序号}" />
          </label>
          <div class="ra-template-help">
            可用占位符：<code>{链接编号}</code> <code>{商品简称}</code> <code>{商品全称}</code> <code>{款式颜色}</code>
            <code>{展示形式}</code> <code>{序号}</code> <code>{日期}</code>（<code>{01}</code> 可自定义补零位数）。
            默认模板 <code>{链接编号}_{商品简称}_{序号}</code>，例如按链接 TB-2026-001 导出得到 <code>TB-2026-001_电吹风_01</code>；
            <code>{序号}</code> 从 01 起两位编号，<code>{日期}</code> 为导出当天日期（YYYY-MM-DD）。
            未按链接筛选时 <code>{链接编号}</code> 留空并自动收掉多余分隔符；商品未填简称时回退为商品名称。
          </div>
          <div id="raExportResult" class="ra-export-result hidden"></div>
        </div>
        <div class="ra-dialog-foot">
          <button type="button" class="btn btn-ghost" data-ra-close>关闭</button>
          <button type="button" class="btn btn-primary" id="raExportSubmitBtn">导出 ${data.total || 0} 张</button>
        </div>
      </dialog>`);
    if (!dialog) return;
    const submitBtn = dialog.querySelector("#raExportSubmitBtn");
    submitBtn?.addEventListener("click", async () => {
      const folderInput = dialog.querySelector("#raExportFolder");
      const templateInput = dialog.querySelector("#raExportTemplate");
      const folderVal = String(folderInput?.value || "").trim();
      const templateVal = String(templateInput?.value || "").trim();
      if (!folderVal) {
        showToast("请填写导出文件夹路径", "error");
        folderInput?.focus();
        return;
      }
      const originalText = submitBtn.textContent;
      submitBtn.disabled = true;
      submitBtn.textContent = "正在导出...";
      try {
        const result = await postJson("/api/review_assets/export", {
          filters: raQueryParams(),
          folder: folderVal,
          template: templateVal,
        });
        state.reviewAssetExportFolder = result.folder || folderVal;
        try { localStorage.setItem("miao_review_asset_export_folder", state.reviewAssetExportFolder); } catch (_) {}
        if (state.reviewAssetData) state.reviewAssetData.template = result.template || templateVal;
        const box = dialog.querySelector("#raExportResult");
        if (box) {
          box.classList.remove("hidden");
          box.innerHTML = `
            <div class="ra-export-success"><span class="badge green">导出完成</span> 已导出 <strong>${result.count}</strong> 张到 <code>${esc(result.folder)}</code></div>
            <div class="card-sub">已生成清单：<code>${esc(result.csv)}</code> 与 <code>${esc(result.txt)}</code></div>
            <div class="toolbar"><button type="button" class="btn" id="raCopyExportPath">复制文件夹路径</button></div>`;
          box.querySelector("#raCopyExportPath")?.addEventListener("click", async () => {
            try {
              await navigator.clipboard.writeText(result.folder);
              showToast("已复制导出文件夹路径", "success");
            } catch (_) {
              showToast("复制失败，请手动选择路径文本", "error");
            }
          });
        }
        submitBtn.disabled = false;
        submitBtn.textContent = "再次导出";
        showToast(`已导出 ${result.count} 张素材到 ${result.folder}`, "success");
      } catch (err) {
        submitBtn.disabled = false;
        submitBtn.textContent = originalText || "导出";
        showToast(formatApiError(err, "导出失败"), "error");
      }
    });
  }

  function openReviewAssetDialog(assetId) {
    const data = state.reviewAssetData || {};
    const asset = (data.assets || []).find((item) => item.asset_id === assetId);
    if (!asset) {
      showToast("素材不存在或不在当前筛选结果中", "error");
      return;
    }
    const products = data.products || [];
    const links = data.links || [];
    const selectedLinkIds = new Set((asset.link_ids || []).map(String));
    const thumbUrl = raSafeAssetUrl(asset.thumb_url);
    const originalUrl = raSafeAssetUrl(asset.original_url);
    const dialog = raOpenDialog(`
      <dialog class="ra-dialog ra-dialog-wide" aria-label="编辑素材">
        <div class="ra-dialog-head">
          <div>
            <div class="card-title">编辑素材 #${asset.asset_id}</div>
            <div class="card-sub">${esc(asset.original_name || "未命名")} · 导入于 ${esc(shortTs(asset.imported_at))}</div>
          </div>
          <button type="button" class="btn btn-ghost" data-ra-close>关闭</button>
        </div>
        <div class="ra-dialog-body ra-asset-editor">
          <div class="ra-editor-preview">
            ${thumbUrl ? `<img class="ra-editor-thumb" src="${esc(thumbUrl)}" alt="${esc(asset.original_name || "素材预览")}" />` : `<div class="ra-editor-thumb ra-thumb-placeholder">无缩略图</div>`}
            <div class="toolbar">
              ${originalUrl ? `<a class="btn" href="${esc(originalUrl)}" target="_blank" rel="noopener noreferrer">查看原图 ↗</a>` : ""}
              ${originalUrl ? `<a class="btn btn-ghost" href="${esc(originalUrl)}?download=1">下载原图</a>` : ""}
            </div>
            <div class="card-sub">${esc(asset.mime_type || "")} · ${Math.max(1, Math.round(Number(asset.file_size || 0) / 1024))} KB</div>
          </div>
          <div class="ra-editor-fields">
            <div class="ra-form-grid ra-form-grid-3">
              <label class="ra-field"><span>商品</span><select class="select" id="raEditProduct">${raProductOptions(products, asset.product_id)}</select></label>
              <label class="ra-field"><span>款式/颜色</span><select class="select" id="raEditStyle">${raStyleOptions(products, asset.product_id, asset.style_id)}</select></label>
              <label class="ra-field"><span>展示形式</span><select class="select" id="raEditForm">${raFormOptions(data.display_forms || [], asset.display_form_id)}</select></label>
            </div>
            <label class="ra-field"><span>评价文案</span>
              <textarea class="input ra-textarea" id="raEditCopy" rows="5" placeholder="填写这张图对应的评价文案（可多行）">${esc(asset.copy_text || "")}</textarea>
            </label>
            <label class="ra-field"><span>备注</span>
              <input class="input" id="raEditNote" type="text" value="${esc(asset.note || "")}" placeholder="可选" />
            </label>
            <label class="ra-check">
              <input type="checkbox" id="raEditUsedManual" ${asset.used_manual ? "checked" : ""} />
              <span>手动标记为已使用（关联链接后会自动视为已使用）</span>
            </label>
            <div class="ra-link-picker">
              <div class="ra-link-picker-head">
                <strong>使用该素材的商品链接</strong>
                <span class="card-sub">勾选 / 取消即可增删关联；同一张图可被多条链接复用</span>
              </div>
              ${links.length ? `<div class="ra-link-checklist">${links.map((link) => `
                <label class="ra-link-check">
                  <input type="checkbox" data-ra-edit-link value="${link.link_id}" ${selectedLinkIds.has(String(link.link_id)) ? "checked" : ""} />
                  <span><strong>${esc(link.code)}</strong>${link.platform ? ` · ${esc(link.platform)}` : ""}${link.product_name ? ` · ${esc(link.product_name)}` : ""}</span>
                </label>`).join("")}</div>` : `<div class="card-sub">还没有商品链接，请先到「商品链接」页新建。</div>`}
            </div>
          </div>
        </div>
        <div class="ra-dialog-foot ra-dialog-foot-split">
          <button type="button" class="btn btn-danger" id="raEditDeleteBtn">删除素材</button>
          <div class="toolbar">
            <button type="button" class="btn btn-ghost" data-ra-close>取消</button>
            <button type="button" class="btn btn-primary" id="raEditSaveBtn">保存修改</button>
          </div>
        </div>
      </dialog>`);
    if (!dialog) return;
    const productSel = dialog.querySelector("#raEditProduct");
    const styleSel = dialog.querySelector("#raEditStyle");
    productSel?.addEventListener("change", () => {
      if (styleSel) styleSel.innerHTML = raStyleOptions(products, productSel.value, "");
    });
    dialog.querySelector("#raEditSaveBtn")?.addEventListener("click", async () => {
      const saveBtn = dialog.querySelector("#raEditSaveBtn");
      saveBtn.disabled = true;
      try {
        await postJson("/api/review_assets", {
          action: "save_asset",
          asset_id: asset.asset_id,
          product_id: dialog.querySelector("#raEditProduct")?.value || null,
          style_id: dialog.querySelector("#raEditStyle")?.value || null,
          display_form_id: dialog.querySelector("#raEditForm")?.value || null,
          copy_text: dialog.querySelector("#raEditCopy")?.value || "",
          note: dialog.querySelector("#raEditNote")?.value || "",
          used_manual: Boolean(dialog.querySelector("#raEditUsedManual")?.checked),
          link_ids: Array.from(dialog.querySelectorAll("[data-ra-edit-link]:checked")).map((el) => Number(el.value)),
        });
        raCloseDialog();
        showToast("已保存素材修改", "success");
        await renderReviewAssets();
      } catch (err) {
        saveBtn.disabled = false;
        showToast(formatApiError(err, "保存失败"), "error");
      }
    });
    dialog.querySelector("#raEditDeleteBtn")?.addEventListener("click", async () => {
      const confirmed = await raConfirm(`确定删除素材「${asset.original_name || asset.asset_id}」？原图文件也会一并删除，且不可恢复。`, "删除素材", true);
      if (!confirmed) return;
      try {
        await postJson("/api/review_assets", { action: "delete_asset", asset_id: asset.asset_id });
        raCloseDialog();
        showToast("已删除素材", "success");
        await renderReviewAssets();
      } catch (err) {
        showToast(formatApiError(err, "删除失败"), "error");
      }
    });
  }

  function openReviewLinkDialog(linkId) {
    const data = state.reviewAssetData || {};
    const link = linkId ? (data.links || []).find((item) => item.link_id === linkId) : null;
    if (linkId && !link) {
      showToast("商品链接不存在", "error");
      return;
    }
    const assets = data.assets || [];
    const selectedAssetIds = new Set(((link?.asset_ids) || []).map(String));
    const dialog = raOpenDialog(`
      <dialog class="ra-dialog ra-dialog-wide" aria-label="${link ? "编辑商品链接" : "新建商品链接"}">
        <div class="ra-dialog-head">
          <div>
            <div class="card-title">${link ? `编辑链接 ${esc(link.code)}` : "新建商品链接"}</div>
            <div class="card-sub">一条链接可以使用多张素材，同一张素材也可以被多条链接复用</div>
          </div>
          <button type="button" class="btn btn-ghost" data-ra-close>关闭</button>
        </div>
        <div class="ra-dialog-body">
          <div class="ra-form-grid ra-form-grid-3">
            <label class="ra-field"><span>链接编号</span>
              <input class="input" id="raLinkCode" type="text" value="${esc(link?.code || "")}" placeholder="如 TB-2026-001" />
            </label>
            <label class="ra-field"><span>平台</span>
              <input class="input" id="raLinkPlatform" type="text" list="raPlatformList" value="${esc(link?.platform || "")}" placeholder="淘宝 / 天猫 / 拼多多 / 抖音..." />
              <datalist id="raPlatformList">
                <option value="淘宝"></option><option value="天猫"></option><option value="拼多多"></option>
                <option value="抖音"></option><option value="京东"></option><option value="其他"></option>
              </datalist>
            </label>
            <label class="ra-field"><span>商品</span>
              <select class="select" id="raLinkProduct">${raProductOptions(data.products || [], link?.product_id)}</select>
            </label>
          </div>
          <label class="ra-field"><span>URL</span>
            <input class="input" id="raLinkUrl" type="text" value="${esc(link?.url || "")}" placeholder="https://..." />
          </label>
          <label class="ra-field"><span>该链接文案</span>
            <textarea class="input ra-textarea" id="raLinkCopy" rows="4" placeholder="该链接使用的评价文案（可多行）">${esc(link?.copy_text || "")}</textarea>
          </label>
          <div class="ra-link-picker">
            <div class="ra-link-picker-head">
              <strong>该链接使用的素材（已选 <span id="raLinkAssetCount">${selectedAssetIds.size}</span> 张）</strong>
              <span class="card-sub">直接勾选 / 取消即可增删关联</span>
            </div>
            ${assets.length ? `<div class="ra-asset-checklist">${assets.map((asset) => {
              const thumb = raSafeAssetUrl(asset.thumb_url);
              return `
                <label class="ra-asset-check">
                  <input type="checkbox" data-ra-link-asset value="${asset.asset_id}" ${selectedAssetIds.has(String(asset.asset_id)) ? "checked" : ""} />
                  ${thumb ? `<img class="ra-mini-thumb" src="${esc(thumb)}" loading="lazy" alt="" />` : `<span class="ra-mini-thumb ra-thumb-placeholder">—</span>`}
                  <span class="ra-asset-check-text">
                    <strong>#${asset.asset_id}</strong> ${esc(asset.product_name || "未分类商品")}${asset.display_form_name ? ` · ${esc(asset.display_form_name)}` : ""}
                    <small>${esc(raCopySnippet(asset.copy_text, 42) || "（无文案）")}</small>
                  </span>
                </label>`;
            }).join("")}</div>` : `<div class="card-sub">还没有素材，请先到「素材库」导入图片。</div>`}
          </div>
        </div>
        <div class="ra-dialog-foot ra-dialog-foot-split">
          ${link ? `<button type="button" class="btn btn-danger" id="raLinkDeleteBtn">删除链接</button>` : `<span></span>`}
          <div class="toolbar">
            <button type="button" class="btn btn-ghost" data-ra-close>取消</button>
            <button type="button" class="btn btn-primary" id="raLinkSaveBtn">${link ? "保存修改" : "创建链接"}</button>
          </div>
        </div>
      </dialog>`);
    if (!dialog) return;
    dialog.querySelectorAll("[data-ra-link-asset]").forEach((box) => {
      box.addEventListener("change", () => {
        const count = dialog.querySelectorAll("[data-ra-link-asset]:checked").length;
        const counter = dialog.querySelector("#raLinkAssetCount");
        if (counter) counter.textContent = String(count);
      });
    });
    dialog.querySelector("#raLinkSaveBtn")?.addEventListener("click", async () => {
      const saveBtn = dialog.querySelector("#raLinkSaveBtn");
      const code = String(dialog.querySelector("#raLinkCode")?.value || "").trim();
      if (!code) {
        showToast("请填写链接编号", "error");
        dialog.querySelector("#raLinkCode")?.focus();
        return;
      }
      saveBtn.disabled = true;
      try {
        await postJson("/api/review_assets", {
          action: "save_link",
          link_id: link?.link_id || null,
          code,
          platform: dialog.querySelector("#raLinkPlatform")?.value || "",
          product_id: dialog.querySelector("#raLinkProduct")?.value || null,
          url: dialog.querySelector("#raLinkUrl")?.value || "",
          copy_text: dialog.querySelector("#raLinkCopy")?.value || "",
          asset_ids: Array.from(dialog.querySelectorAll("[data-ra-link-asset]:checked")).map((el) => Number(el.value)),
        });
        raCloseDialog();
        showToast(link ? "已保存商品链接" : "已创建商品链接", "success");
        await renderReviewAssets();
      } catch (err) {
        saveBtn.disabled = false;
        showToast(formatApiError(err, "保存失败"), "error");
      }
    });
    dialog.querySelector("#raLinkDeleteBtn")?.addEventListener("click", async () => {
      const confirmed = await raConfirm(`确定删除商品链接「${link.code}」？它与素材的关联也会一并移除，素材本身保留。`, "删除链接", true);
      if (!confirmed) return;
      try {
        await postJson("/api/review_assets", { action: "delete_link", link_id: link.link_id });
        raCloseDialog();
        showToast("已删除商品链接", "success");
        await renderReviewAssets();
      } catch (err) {
        showToast(formatApiError(err, "删除失败"), "error");
      }
    });
  }

  async function raRunAction(payload, successMessage) {
    try {
      await postJson("/api/review_assets", payload);
      if (successMessage) showToast(successMessage, "success");
      await renderReviewAssets();
      return true;
    } catch (err) {
      showToast(formatApiError(err, "操作失败"), "error");
      return false;
    }
  }

  function raPageMarkup(data) {
    const mode = state.reviewAssetMode;
    const view = state.reviewAssetView;
    const f = raFilters();
    const products = data.products || [];
    const links = data.links || [];
    const filterBar = mode === "assets" ? `
      <div class="ra-filter-bar">
        <label class="ra-filter-field"><span>商品</span>
          <select class="select" id="raFilterProduct">${raProductOptions(products, f.product_id)}</select>
        </label>
        <label class="ra-filter-field"><span>款式/颜色</span>
          <select class="select" id="raFilterStyle">${raStyleOptions(products, f.product_id, f.style_id)}</select>
        </label>
        <label class="ra-filter-field"><span>展示形式</span>
          <select class="select" id="raFilterForm">${raFormOptions(data.display_forms || [], f.display_form_id)}</select>
        </label>
        <label class="ra-filter-field"><span>链接</span>
          <select class="select" id="raFilterLink">
            <option value="">全部链接</option>
            ${links.map((l) => `<option value="${l.link_id}" ${String(f.link_id) === String(l.link_id) ? "selected" : ""}>${esc(l.code)}${l.platform ? `（${esc(l.platform)}）` : ""}</option>`).join("")}
          </select>
        </label>
        <label class="ra-filter-field"><span>是否已使用</span>
          <select class="select" id="raFilterUsed">
            <option value="" ${!f.used ? "selected" : ""}>全部</option>
            <option value="yes" ${f.used === "yes" ? "selected" : ""}>已使用</option>
            <option value="no" ${f.used === "no" ? "selected" : ""}>未使用</option>
          </select>
        </label>
        <label class="ra-filter-field"><span>文案</span>
          <select class="select" id="raFilterCopy">
            <option value="" ${!f.copy ? "selected" : ""}>全部</option>
            <option value="filled" ${f.copy === "filled" ? "selected" : ""}>有文案</option>
            <option value="empty" ${f.copy === "empty" ? "selected" : ""}>文案为空</option>
          </select>
        </label>
        <label class="ra-filter-field ra-filter-search"><span>搜索</span>
          <input class="input" id="raFilterSearch" type="search" value="${esc(f.q || "")}" placeholder="文案关键词 / 商品名 / 备注" />
        </label>
        <button type="button" class="btn btn-ghost" id="raFilterReset">清空筛选</button>
      </div>` : "";
    return `
      <div class="card ra-toolbar-card">
        <div class="ra-top-row">
          <div class="ra-summary">
            <span class="badge blue">素材总数 ${data.all_total}</span>
            <span class="badge green">已使用 ${data.used_total}</span>
            <span class="badge">未使用 ${data.unused_total}</span>
            <span class="badge amber">文案为空 ${data.copy_empty_total}</span>
            ${mode === "assets" ? `<span class="badge" id="raFilteredCountBadge">当前筛选 ${data.total} 张</span>` : ""}
          </div>
          <div class="toolbar ra-actions">
            <button type="button" class="btn btn-primary" id="raImportFilesBtn">＋ 导入图片</button>
            <button type="button" class="btn" id="raImportFolderBtn">📁 导入文件夹</button>
            ${mode === "assets" ? `<button type="button" class="btn" id="raExportBtn">导出当前筛选 (${data.total})</button>` : ""}
            <button type="button" class="btn btn-ghost" id="raRefreshBtn">刷新</button>
          </div>
        </div>
        <div class="ra-mode-row">
          <div class="preset-group" id="raModeSeg" role="tablist" aria-label="买家秀素材库视图">
            <button type="button" class="pill ${mode === "assets" ? "active" : ""}" data-ra-mode="assets">素材库 (${data.all_total})</button>
            <button type="button" class="pill ${mode === "links" ? "active" : ""}" data-ra-mode="links">商品链接 (${links.length})</button>
            <button type="button" class="pill ${mode === "taxonomy" ? "active" : ""}" data-ra-mode="taxonomy">分类管理</button>
          </div>
          ${mode === "assets" ? `
            <div class="preset-group" id="raViewSeg" role="tablist" aria-label="素材视图">
              <button type="button" class="pill ${view === "grid" ? "active" : ""}" data-ra-view="grid">卡片</button>
              <button type="button" class="pill ${view === "list" ? "active" : ""}" data-ra-view="list">列表</button>
            </div>` : ""}
        </div>
        ${filterBar}
      </div>
      <div id="raBody"></div>
      <input type="file" id="raFileInput" accept="image/jpeg,image/png,image/webp,image/gif,.jpg,.jpeg,.png,.webp,.gif" multiple hidden />
      <input type="file" id="raFolderInput" webkitdirectory multiple hidden />
      <div id="raDialogRoot"></div>`;
  }

  function raAssetsBodyMarkup(data) {
    const assets = data.assets || [];
    if (!assets.length) {
      const hint = data.all_total
        ? "当前筛选条件下没有素材，试试清空筛选或调整条件。"
        : "还没有素材，点击右上角「导入图片」或「导入文件夹」开始整理买家秀素材。";
      return `<div class="card"><div class="empty-state">${esc(hint)}</div></div>`;
    }
    if (state.reviewAssetView === "list") {
      return `
        <div class="card ra-list-card">
          <div class="table-wrap ra-list-wrap">
            <table class="ra-table">
              <thead>
                <tr>
                  <th>缩略图</th><th>商品 / 款式</th><th>展示形式</th><th>文案</th>
                  <th>使用链接</th><th>状态</th><th>导入时间</th><th>操作</th>
                </tr>
              </thead>
              <tbody>
                ${assets.map((asset) => {
                  const thumb = raSafeAssetUrl(asset.thumb_url);
                  const original = raSafeAssetUrl(asset.original_url);
                  return `
                    <tr>
                      <td>${thumb
                        ? `<img class="ra-list-thumb" src="${esc(thumb)}" loading="lazy" decoding="async" alt="${esc(asset.original_name || "素材")}" />`
                        : `<span class="ra-list-thumb ra-thumb-placeholder">—</span>`}</td>
                      <td>
                        <div><strong>${esc(asset.product_name || "未分类商品")}</strong></div>
                        <div class="sub-code">${esc(asset.style_name || "未设款式")}${asset.product_short_name ? ` · 简称 ${esc(asset.product_short_name)}` : ""}</div>
                      </td>
                      <td>${asset.display_form_name ? `<span class="badge amber">${esc(asset.display_form_name)}</span>` : `<span class="muted">未设</span>`}</td>
                      <td class="ra-copy-cell">${asset.copy_text ? esc(raCopySnippet(asset.copy_text, 70)) : `<span class="muted">（无文案）</span>`}</td>
                      <td>${(asset.links || []).length ? `<div class="ra-card-links">${asset.links.map((l) => `<span class="ra-link-chip">${esc(l.code)}</span>`).join("")}</div>` : `<span class="muted">—</span>`}</td>
                      <td>${asset.is_used ? `<span class="badge green">已使用</span>${asset.used_manual ? `<span class="sub-code">手动标记</span>` : ""}` : `<span class="badge">未使用</span>`}</td>
                      <td>${esc(shortTs(asset.imported_at))}</td>
                      <td>
                        <div class="toolbar">
                          <button type="button" class="btn" data-ra-edit-asset="${asset.asset_id}">编辑 / 关联</button>
                          ${original ? `<a class="btn btn-ghost" href="${esc(original)}?download=1">原图</a>` : ""}
                        </div>
                      </td>
                    </tr>`;
                }).join("")}
              </tbody>
            </table>
          </div>
        </div>`;
    }
    return `
      <div class="ra-grid">
        ${assets.map((asset) => {
          const thumb = raSafeAssetUrl(asset.thumb_url);
          const original = raSafeAssetUrl(asset.original_url);
          return `
            <article class="ra-card" data-ra-open-asset="${asset.asset_id}">
              <div class="ra-card-thumb-wrap">
                ${thumb
                  ? `<img class="ra-card-thumb" src="${esc(thumb)}" loading="lazy" decoding="async" alt="${esc(asset.original_name || "素材")}" />`
                  : `<div class="ra-card-thumb ra-thumb-placeholder">无缩略图</div>`}
                <span class="ra-used-pill ${asset.is_used ? "is-used" : ""}">${asset.is_used ? "已使用" : "未使用"}</span>
              </div>
              <div class="ra-card-body">
                <div class="ra-card-tags">
                  ${asset.product_name ? `<span class="badge blue">${esc(asset.product_name)}</span>` : `<span class="badge">未分类商品</span>`}
                  ${asset.style_name ? `<span class="badge">${esc(asset.style_name)}</span>` : ""}
                  ${asset.display_form_name ? `<span class="badge amber">${esc(asset.display_form_name)}</span>` : `<span class="badge">未设形式</span>`}
                </div>
                <div class="ra-card-copy ${asset.copy_text ? "" : "is-empty"}">${asset.copy_text ? esc(raCopySnippet(asset.copy_text, 120)) : "（暂无文案）"}</div>
                ${(asset.links || []).length ? `<div class="ra-card-links">${asset.links.map((l) => `<span class="ra-link-chip">${esc(l.code)}</span>`).join("")}</div>` : ""}
                ${asset.note ? `<div class="ra-card-note">备注：${esc(raCopySnippet(asset.note, 60))}</div>` : ""}
              </div>
              <div class="ra-card-foot">
                <button type="button" class="btn" data-ra-edit-asset="${asset.asset_id}">编辑 / 关联</button>
                ${original ? `<a class="btn btn-ghost" href="${esc(original)}?download=1">下载原图</a>` : ""}
              </div>
            </article>`;
        }).join("")}
      </div>`;
  }

  function raLinksBodyMarkup(data) {
    const links = data.links || [];
    return `
      <div class="card ra-links-card">
        <div class="card-header">
          <div>
            <div class="card-title">商品链接（共 ${links.length} 条）</div>
            <div class="card-sub">一行一条链接；一条链接可用多张素材，同一张图也可被多条链接复用</div>
          </div>
          <div class="toolbar">
            <button type="button" class="btn btn-primary" id="raNewLinkBtn">＋ 新建链接</button>
          </div>
        </div>
        ${links.length ? `
          <div class="table-wrap ra-list-wrap">
            <table class="ra-table">
              <thead>
                <tr><th>链接编号</th><th>平台</th><th>商品</th><th>URL</th><th>链接文案</th><th>使用素材</th><th>操作</th></tr>
              </thead>
              <tbody>
                ${links.map((link) => {
                  const safeHref = raSafeHref(link.url);
                  const assetThumbs = (link.assets || []).slice(0, 4).map((asset) => {
                    const thumb = raSafeAssetUrl(asset.thumb_url);
                    return thumb
                      ? `<img class="ra-mini-thumb" src="${esc(thumb)}" loading="lazy" decoding="async" alt="" title="#${asset.asset_id}" />`
                      : `<span class="ra-mini-thumb ra-thumb-placeholder" title="#${asset.asset_id}">—</span>`;
                  }).join("");
                  return `
                    <tr>
                      <td><strong>${esc(link.code)}</strong></td>
                      <td>${esc(link.platform || "—")}</td>
                      <td>${esc(link.product_name || "—")}</td>
                      <td class="ra-url-cell">${safeHref
                        ? `<a href="${esc(safeHref)}" target="_blank" rel="noopener noreferrer">${esc(raCopySnippet(link.url, 42))}</a>`
                        : esc(link.url || "—")}</td>
                      <td class="ra-copy-cell">${link.copy_text ? esc(raCopySnippet(link.copy_text, 60)) : `<span class="muted">（无文案）</span>`}</td>
                      <td>
                        <div class="ra-link-assets">
                          ${assetThumbs}
                          ${(link.assets || []).length > 4 ? `<span class="badge">+${link.assets.length - 4}</span>` : ""}
                          ${link.asset_count ? `<span class="badge blue">${link.asset_count} 张</span>` : `<span class="muted">未关联</span>`}
                        </div>
                      </td>
                      <td>
                        <div class="toolbar">
                          <button type="button" class="btn" data-ra-edit-link="${link.link_id}">编辑 / 关联素材</button>
                          <button type="button" class="btn btn-ghost" data-ra-delete-link="${link.link_id}">删除</button>
                        </div>
                      </td>
                    </tr>`;
                }).join("")}
              </tbody>
            </table>
          </div>` : `<div class="empty-state">还没有商品链接，点击「新建链接」开始登记链接编号、平台与文案。</div>`}
      </div>`;
  }

  function raTaxonomyBodyMarkup(data) {
    const products = data.products || [];
    const forms = data.display_forms || [];
    return `
      <div class="ra-taxonomy-grid">
        <div class="card">
          <div class="card-header">
            <div>
              <div class="card-title">商品与款式/颜色</div>
              <div class="card-sub">一个商品可配置多个款式/颜色；简称用于导出文件名模板</div>
            </div>
          </div>
          <div class="ra-inline-add">
            <input class="input" id="raNewProductName" type="text" placeholder="商品名称" />
            <input class="input" id="raNewProductShort" type="text" placeholder="简称（如 主推款）" />
            <button type="button" class="btn btn-primary" id="raAddProductBtn">添加商品</button>
          </div>
          ${products.length ? products.map((product) => `
            <div class="ra-product-block" data-ra-product-id="${product.product_id}">
              <div class="ra-product-row">
                <input class="input" data-ra-product-name type="text" value="${esc(product.name)}" placeholder="商品名称" />
                <input class="input" data-ra-product-short type="text" value="${esc(product.short_name)}" placeholder="简称" />
                <button type="button" class="btn" data-ra-save-product>保存</button>
                <button type="button" class="btn btn-ghost" data-ra-delete-product>删除</button>
              </div>
              <div class="ra-style-list">
                ${(product.styles || []).map((style) => `
                  <div class="ra-style-row" data-ra-style-id="${style.style_id}">
                    <input class="input" data-ra-style-name type="text" value="${esc(style.name)}" placeholder="款式/颜色" />
                    <button type="button" class="btn" data-ra-save-style>保存</button>
                    <button type="button" class="btn btn-ghost" data-ra-delete-style>删除</button>
                  </div>`).join("")}
                <div class="ra-style-row ra-style-add">
                  <input class="input" data-ra-new-style type="text" placeholder="新增款式/颜色，如 黑色 / XL" />
                  <button type="button" class="btn" data-ra-add-style>添加款式</button>
                </div>
              </div>
            </div>`).join("") : `<div class="empty-state">还没有商品，先在上方添加一个商品。</div>`}
        </div>
        <div class="card">
          <div class="card-header">
            <div>
              <div class="card-title">展示形式</div>
              <div class="card-sub">单选维度；默认 平铺 / 模特 / 场景 / 其他，可增删</div>
            </div>
          </div>
          <div class="ra-inline-add">
            <input class="input" id="raNewFormName" type="text" placeholder="新增展示形式" />
            <button type="button" class="btn btn-primary" id="raAddFormBtn">添加</button>
          </div>
          ${forms.length ? forms.map((form) => `
            <div class="ra-form-row" data-ra-form-id="${form.display_form_id}">
              <input class="input" data-ra-form-name type="text" value="${esc(form.name)}" />
              <span class="badge ${form.asset_count ? "amber" : ""}">${form.asset_count} 张</span>
              <button type="button" class="btn" data-ra-save-form>保存</button>
              <button type="button" class="btn btn-ghost" data-ra-delete-form ${form.asset_count ? `disabled title="仍被 ${form.asset_count} 张素材使用，请先调整素材分类"` : ""}>删除</button>
            </div>`).join("") : `<div class="empty-state">暂无展示形式，先添加一个。</div>`}
        </div>
      </div>`;
  }

  function bindReviewAssetAssetsBody(root, data) {
    root.querySelectorAll("[data-ra-edit-asset]").forEach((btn) => {
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        openReviewAssetDialog(Number(btn.dataset.raEditAsset));
      });
    });
    root.querySelectorAll("[data-ra-open-asset]").forEach((card) => {
      card.addEventListener("click", (ev) => {
        if (ev.target.closest("a, button")) return;
        openReviewAssetDialog(Number(card.dataset.raOpenAsset));
      });
    });
  }

  function bindReviewAssetLinksBody(root) {
    root.querySelector("#raNewLinkBtn")?.addEventListener("click", () => openReviewLinkDialog(null));
    root.querySelectorAll("[data-ra-edit-link]").forEach((btn) => {
      btn.addEventListener("click", () => openReviewLinkDialog(Number(btn.dataset.raEditLink)));
    });
    root.querySelectorAll("[data-ra-delete-link]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const linkId = Number(btn.dataset.raDeleteLink);
        const link = (state.reviewAssetData?.links || []).find((item) => item.link_id === linkId);
        const confirmed = await raConfirm(`确定删除商品链接「${link?.code || linkId}」？它与素材的关联也会移除，素材本身保留。`, "删除链接", true);
        if (!confirmed) return;
        await raRunAction({ action: "delete_link", link_id: linkId }, "已删除商品链接");
      });
    });
  }

  function bindReviewAssetTaxonomyBody(root) {
    root.querySelector("#raAddProductBtn")?.addEventListener("click", async () => {
      const name = String(root.querySelector("#raNewProductName")?.value || "").trim();
      const shortName = String(root.querySelector("#raNewProductShort")?.value || "").trim();
      if (!name) { showToast("请填写商品名称", "error"); return; }
      await raRunAction({ action: "save_product", name, short_name: shortName }, "已添加商品");
    });
    root.querySelectorAll("[data-ra-save-product]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const block = btn.closest("[data-ra-product-id]");
        if (!block) return;
        const name = String(block.querySelector("[data-ra-product-name]")?.value || "").trim();
        const shortName = String(block.querySelector("[data-ra-product-short]")?.value || "").trim();
        if (!name) { showToast("商品名称不能为空", "error"); return; }
        await raRunAction({
          action: "save_product",
          product_id: Number(block.dataset.raProductId),
          name,
          short_name: shortName,
        }, "已保存商品");
      });
    });
    root.querySelectorAll("[data-ra-delete-product]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const block = btn.closest("[data-ra-product-id]");
        if (!block) return;
        const productId = Number(block.dataset.raProductId);
        const product = (state.reviewAssetData?.products || []).find((item) => item.product_id === productId);
        const confirmed = await raConfirm(`确定删除商品「${product?.name || productId}」？其款式/颜色也会删除，素材与链接保留但会清空对应分类。`, "删除商品", true);
        if (!confirmed) return;
        await raRunAction({ action: "delete_product", product_id: productId }, "已删除商品");
      });
    });
    root.querySelectorAll("[data-ra-add-style]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const block = btn.closest("[data-ra-product-id]");
        if (!block) return;
        const name = String(block.querySelector("[data-ra-new-style]")?.value || "").trim();
        if (!name) { showToast("请填写款式/颜色名称", "error"); return; }
        await raRunAction({
          action: "save_style",
          product_id: Number(block.dataset.raProductId),
          name,
        }, "已添加款式/颜色");
      });
    });
    root.querySelectorAll("[data-ra-save-style]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const row = btn.closest("[data-ra-style-id]");
        const block = btn.closest("[data-ra-product-id]");
        if (!row || !block) return;
        const name = String(row.querySelector("[data-ra-style-name]")?.value || "").trim();
        if (!name) { showToast("款式/颜色名称不能为空", "error"); return; }
        await raRunAction({
          action: "save_style",
          style_id: Number(row.dataset.raStyleId),
          product_id: Number(block.dataset.raProductId),
          name,
        }, "已保存款式/颜色");
      });
    });
    root.querySelectorAll("[data-ra-delete-style]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const row = btn.closest("[data-ra-style-id]");
        if (!row) return;
        const styleId = Number(row.dataset.raStyleId);
        const confirmed = await raConfirm("确定删除这个款式/颜色？使用它的素材会清空款式/颜色，素材本身保留。", "删除款式/颜色", true);
        if (!confirmed) return;
        await raRunAction({ action: "delete_style", style_id: styleId }, "已删除款式/颜色");
      });
    });
    root.querySelector("#raAddFormBtn")?.addEventListener("click", async () => {
      const name = String(root.querySelector("#raNewFormName")?.value || "").trim();
      if (!name) { showToast("请填写展示形式名称", "error"); return; }
      await raRunAction({ action: "save_display_form", name }, "已添加展示形式");
    });
    root.querySelectorAll("[data-ra-save-form]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const row = btn.closest("[data-ra-form-id]");
        if (!row) return;
        const name = String(row.querySelector("[data-ra-form-name]")?.value || "").trim();
        if (!name) { showToast("展示形式名称不能为空", "error"); return; }
        await raRunAction({
          action: "save_display_form",
          display_form_id: Number(row.dataset.raFormId),
          name,
        }, "已保存展示形式");
      });
    });
    root.querySelectorAll("[data-ra-delete-form]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const row = btn.closest("[data-ra-form-id]");
        if (!row) return;
        const formId = Number(row.dataset.raFormId);
        const confirmed = await raConfirm("确定删除这个展示形式？", "删除展示形式", true);
        if (!confirmed) return;
        await raRunAction({ action: "delete_display_form", display_form_id: formId }, "已删除展示形式");
      });
    });
  }

  function paintReviewAssetBody() {
    const root = $("raBody");
    if (!root) return;
    const data = state.reviewAssetData;
    if (!data) return;
    if (state.reviewAssetMode === "links") {
      root.innerHTML = raLinksBodyMarkup(data);
      bindReviewAssetLinksBody(root);
      return;
    }
    if (state.reviewAssetMode === "taxonomy") {
      root.innerHTML = raTaxonomyBodyMarkup(data);
      bindReviewAssetTaxonomyBody(root);
      return;
    }
    root.innerHTML = raAssetsBodyMarkup(data);
    bindReviewAssetAssetsBody(root, data);
  }

  async function loadReviewAssetData() {
    const seq = ++state.reviewAssetSeq;
    const params = state.reviewAssetMode === "assets" ? raQueryParams() : {};
    const data = await api("/api/review_assets", params);
    if (seq !== state.reviewAssetSeq) return null;
    state.reviewAssetData = data;
    if (!state.reviewAssetExportFolder) {
      let saved = "";
      try { saved = localStorage.getItem("miao_review_asset_export_folder") || ""; } catch (_) {}
      state.reviewAssetExportFolder = saved || data.default_export_folder || "";
    }
    return data;
  }

  async function reloadAndPaintReviewAssets() {
    const startTab = state.tab;
    try {
      const data = await loadReviewAssetData();
      if (!data || state.tab !== startTab) return;
      const countBadge = $("raFilteredCountBadge");
      if (countBadge) countBadge.textContent = `当前筛选 ${data.total} 张`;
      const exportBtn = $("raExportBtn");
      if (exportBtn) exportBtn.textContent = `导出当前筛选 (${data.total})`;
      paintReviewAssetBody();
    } catch (err) {
      showToast(formatApiError(err, "加载素材失败"), "error");
    }
  }

  function bindReviewAssetPage() {
    $("raModeSeg")?.querySelectorAll("[data-ra-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const mode = btn.dataset.raMode || "assets";
        if (mode === state.reviewAssetMode) return;
        state.reviewAssetMode = mode;
        renderReviewAssets();
      });
    });
    $("raViewSeg")?.querySelectorAll("[data-ra-view]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const view = btn.dataset.raView || "grid";
        if (view === state.reviewAssetView) return;
        state.reviewAssetView = view;
        $("raViewSeg")?.querySelectorAll("[data-ra-view]").forEach((b) => b.classList.toggle("active", b.dataset.raView === view));
        paintReviewAssetBody();
      });
    });
    $("raImportFilesBtn")?.addEventListener("click", () => openReviewAssetImportDialog("files"));
    $("raImportFolderBtn")?.addEventListener("click", () => openReviewAssetImportDialog("folder"));
    $("raExportBtn")?.addEventListener("click", () => openReviewAssetExportDialog());
    $("raRefreshBtn")?.addEventListener("click", () => renderReviewAssets());
    const f = raFilters();
    $("raFilterProduct")?.addEventListener("change", (ev) => {
      f.product_id = ev.target.value || "";
      const product = (state.reviewAssetData?.products || []).find((p) => String(p.product_id) === String(f.product_id));
      if (f.style_id && (!product || !(product.styles || []).some((s) => String(s.style_id) === String(f.style_id)))) {
        f.style_id = "";
      }
      renderReviewAssets();
    });
    $("raFilterStyle")?.addEventListener("change", (ev) => { f.style_id = ev.target.value || ""; reloadAndPaintReviewAssets(); });
    $("raFilterForm")?.addEventListener("change", (ev) => { f.display_form_id = ev.target.value || ""; reloadAndPaintReviewAssets(); });
    $("raFilterLink")?.addEventListener("change", (ev) => { f.link_id = ev.target.value || ""; reloadAndPaintReviewAssets(); });
    $("raFilterUsed")?.addEventListener("change", (ev) => { f.used = ev.target.value || ""; reloadAndPaintReviewAssets(); });
    $("raFilterCopy")?.addEventListener("change", (ev) => { f.copy = ev.target.value || ""; reloadAndPaintReviewAssets(); });
    const searchEl = $("raFilterSearch");
    if (searchEl) {
      bindImeSearchInput(searchEl, {
        onSearch: (val) => { f.q = val || ""; reloadAndPaintReviewAssets(); },
        delay: 240,
      });
      searchEl.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter") {
          ev.preventDefault();
          f.q = searchEl.value || "";
          reloadAndPaintReviewAssets();
        }
      });
    }
    $("raFilterReset")?.addEventListener("click", () => {
      raResetFilters();
      renderReviewAssets();
    });
    $("raFileInput")?.addEventListener("change", (ev) => {
      const files = Array.from(ev.target.files || []);
      ev.target.value = "";
      importReviewAssetFiles(files);
    });
    $("raFolderInput")?.addEventListener("change", (ev) => {
      const files = Array.from(ev.target.files || []);
      ev.target.value = "";
      importReviewAssetFiles(files);
    });
  }

  async function renderReviewAssets() {
    const startTab = state.tab;
    let data;
    try {
      data = await loadReviewAssetData();
    } catch (err) {
      if (state.tab === startTab) {
        $("viewRoot").innerHTML = `<div class="card"><div class="empty-state">加载失败：${esc(formatApiError(err, "加载素材失败"))}</div></div>`;
      }
      return;
    }
    if (!data || state.tab !== startTab) return;
    $("viewRoot").innerHTML = raPageMarkup(data);
    bindReviewAssetPage();
    paintReviewAssetBody();
  }

  async function renderActiveTab() {
    dismissAiModal?.();
    if (state.tab !== "watched_reviews") {
      reviewsRenderSeq++;
      stopReviewsPolling();
      resetReviewExclusionsOnLeave();
      resetReviewProductContextOnLeave();
    }
    if (state.tab !== "watched_supplements") stopSupplementLookupTasks();
    if (state.tab !== "auth") {
      stopCompetitorBuyerCftPolling();
      stopShopBrowserCftPolling();
    }
    if (state.tab !== "competitors") globalThis.MiaoCompetitors?.leave?.();
    $("pageTitle").textContent = TAB_TITLES[state.tab] || "喵助理";
    $("historyDateControls").classList.toggle("hidden", !["overview", "analysis", "explorer"].includes(state.tab));
    $("syncNowBtn").classList.toggle("hidden", state.tab === "competitors");
    $("viewRoot").innerHTML = `<div class="empty-state">加载中...</div>`;
    try {
      if (state.tab === "watched") await renderWatched();
      else if (state.tab === "watched_daily") await renderWatchedDaily();
      else if (state.tab === "watched_supplements") await renderWatchedSupplements();
      else if (state.tab === "watched_sku") await renderWatchedSku();
      else if (state.tab === "watched_title") await renderWatchedTitle();
      else if (state.tab === "watched_ads") await renderWatchedAds();
      else if (state.tab === "watched_reviews") await renderWatchedReviews();
      else if (state.tab === "review_assets") await renderReviewAssets();
      else if (state.tab === "ab_test") await renderAbTest();
      else if (state.tab === "sync") await renderSyncCenter();
      else if (state.tab === "auth") await renderAuth();
      else if (state.tab === "notify") await renderNotify();
      else if (state.tab === "ai") await renderAiConfig();
      else if (state.tab === "overview") await renderOverview();
      else if (state.tab === "analysis") await renderAnalysis();
      else if (state.tab === "explorer") await renderExplorer();
      else if (state.tab === "settings") await renderSettings();
      else if (state.tab === "competitors") {
        if (globalThis.MiaoCompetitors?.render) {
          await globalThis.MiaoCompetitors.render({
            root: $("viewRoot"),
            isActive: () => state.tab === "competitors",
            showToast,
            goAuth: () => switchToTab("auth"),
          });
        } else {
          $("viewRoot").innerHTML = `<div class="card"><div class="empty-state">竞品监控模块未加载，请刷新页面重试</div></div>`;
        }
      }
    } catch (err) {
      $("viewRoot").innerHTML = `<div class="card"><div class="empty-state">加载失败：${esc(err.message)}</div></div>`;
    }
  }

  function applyDatePreset(days) {
    const maxD = state.meta?.history_range?.max_date, minD = state.meta?.history_range?.min_date;
    if (!maxD || !minD) return;
    if (days === "all") { state.start = minD; state.end = maxD; }
    else {
      const iso = shiftIsoDate(maxD, -(Number(days) - 1));
      state.start = iso < minD ? minD : iso; state.end = maxD;
    }
    if ($("startDate")) $("startDate").value = state.start;
    if ($("endDate")) $("endDate").value = state.end;
  }

  async function loadMeta(resetDates) {
    state.meta = await api("/api/meta", { shop: state.shop });
    state.shop = state.meta.active_shop || "";
    $("shopTitle").textContent = state.shop || "本地实时看板";
    $("shopBadge").textContent = state.shop || "喵助理";
    $("latestTs").textContent = shortTs(state.meta.latest_observed_at).slice(5);
    const hr = state.meta.history_range || {};
    $("historyRange").textContent = hr.min_date && hr.max_date ? `${hr.min_date.slice(5)} ~ ${hr.max_date.slice(5)}` : "—";
    if (resetDates) applyDatePreset("all");
  }

  // 异步任务队列结束提示：过去只提醒「可点刷新查看」。评价采集（review_fetch）与评价补识别 /
  // 自动 AI（review_ai）真正结束时要主动刷新当前评价列表、徽标和分页——否则在 Mac 队列模式下
  // 用户从待识别发起「AI 补识别」成功看到的是旧列表（旧游标 + 旧筛选挡住新判出的非正面）。
  const REVIEW_TASK_KINDS = new Set(["review_fetch", "review_ai"]);
  let taskTerminalTimer;
  let taskTerminalEvents = [];

  function collectReviewTerminalKinds(details) {
    const kinds = new Set();
    for (const detail of details) {
      const last = detail && typeof detail === "object" ? detail.last : null;
      if (last && REVIEW_TASK_KINDS.has(String(last.kind || ""))) kinds.add(String(last.kind));
    }
    // 同一轮有多项完成时，摘要仅提供最后一项。详情面板关闭时没有 recent 快照。
    // 评价页保守地重取一次，防止其他任务遮住刚刚结束的识别任务。
    if (state.tab === "watched_reviews" && details.some((d) => d?.delta > 1)) kinds.add("mixed");
    return kinds;
  }

  // 评价类任务结束后：在评价页就重新拉第 1 页（重置旧游标），并让新判出的非正面立刻出现在首屏；
  // 不在评价页只刷新导航徽标；绝不刷新其它页面。
  function reviewNonPositiveCount() {
    return resolveScopedReviewCount(state.reviewsCounts, state.reviewsItems, state.reviewsItemId,
      "unhandled_non_positive", isReviewNonPositive);
  }

  async function refreshReviewsAfterTerminal(kinds) {
    if (!kinds.size) return false;
    if (state.tab !== "watched_reviews") {
      await refreshReviewsNavBadge();
      return true;
    }
    // 任务已收敛：手动/自动 AI 完成或采集完成，按钮不再卡在「AI 识别中...」。
    state.reviewsReclassifying = false;
    const shop = resolveReviewsShop();
    const seq = reviewsRenderSeq + 1;
    const filter = state.reviewsFilter || "actionable";
    // 其他筛选可能看不到本轮找出的非正面，全部最新也可能将它排到后续页。
    const hidesNonPositive = filter !== "negative" && filter !== "actionable";
    const before = reviewNonPositiveCount();
    // 先按当前筛选重新拉第 1 页（丢弃旧游标），列表 / 徽标 / 计数 / 分页一起刷新。
    try {
      await renderWatchedReviews();
    } catch (_) {
      return true;
    }
    if (!hidesNonPositive || seq !== reviewsRenderSeq || resolveReviewsShop() !== shop) return true;
    // 刷新后若非正面变多（AI 刚判出来的）：切到「待处理」（服务端全局非正面优先，跨页）或
    // 「非正面」，让它们在首屏最上方出现，而不是继续被旧筛选挡住。
    const after = reviewNonPositiveCount();
    if (after > before && state.tab === "watched_reviews") {
      state.reviewsFilter = "negative";
      try {
        await renderWatchedReviews();
      } catch (_) {}
      if (state.tab === "watched_reviews") {
        showToast(`发现 ${after - before} 条新的非正面评价，已切到「非正面」立即查看`, "success", 4800);
      }
    }
    return true;
  }

  globalThis.window?.addEventListener?.("miao:tasks-terminal", (event) => {
    taskTerminalEvents.push(event?.detail || null);
    clearTimeout(taskTerminalTimer);
    taskTerminalTimer = setTimeout(() => {
      const details = taskTerminalEvents;
      taskTerminalEvents = [];
      const kinds = collectReviewTerminalKinds(details);
      const handledCompetitor = state.tab === "competitors"
        && globalThis.MiaoCompetitors?.handleTasksTerminal?.(details) === true;
      if (kinds.size) {
        refreshReviewsAfterTerminal(kinds).catch(() => {});
        return;
      }
      if (!handledCompetitor) showToast("有新任务结果，可点刷新查看");
      refreshReviewsNavBadge();
    }, 400);
  });

  async function init() {
    if (localStorage.getItem("miao_theme") === "dark") document.documentElement.setAttribute("data-theme", "dark");
    $("themeToggle").addEventListener("click", () => {
      const dark = document.documentElement.getAttribute("data-theme") === "dark";
      document.documentElement.setAttribute("data-theme", dark ? "light" : "dark");
      localStorage.setItem("miao_theme", dark ? "light" : "dark");
    });
    $("mainNav")?.querySelectorAll(".nav-group-head").forEach((head) => {
      head.addEventListener("click", () => {
        head.closest(".nav-group")?.classList.toggle("open");
      });
    });
    $("mainNav").querySelectorAll(".nav-item").forEach((btn) => btn.addEventListener("click", () => {
      $("mainNav").querySelectorAll(".nav-item").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active"); state.tab = btn.dataset.tab; renderActiveTab();
    }));
    $("datePresets").querySelectorAll(".pill").forEach((btn) => btn.addEventListener("click", () => {
      $("datePresets").querySelectorAll(".pill").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active"); applyDatePreset(btn.dataset.days); renderActiveTab();
    }));
    $("startDate").addEventListener("change", (e) => { state.start = e.target.value; renderActiveTab(); });
    $("endDate").addEventListener("change", (e) => { state.end = e.target.value; renderActiveTab(); });
    $("refreshBtn").addEventListener("click", async () => {
      if (state.tab === "competitors" && globalThis.MiaoCompetitors?.refresh) {
        await globalThis.MiaoCompetitors.refresh();
        return;
      }
      await loadMeta(false); await renderActiveTab();
    });
    $("syncNowBtn").addEventListener("click", () => triggerSync("watched_hourly"));
    const closeDrawer = () => { $("drawerBackdrop").classList.add("hidden"); $("detailDrawer").classList.add("hidden"); };
    $("drawerClose").addEventListener("click", closeDrawer);
    $("drawerBackdrop").addEventListener("click", closeDrawer);

    initUpdater();
    initGuide();
    refreshAuthConnections();
    setInterval(refreshAuthConnections, 15000);
    window.addEventListener("focus", refreshAuthConnections);

    await loadMeta(true);
    refreshReviewsNavBadge();
    await renderActiveTab();
  }

  let guideStep = 0;
  let guidePlatform = "";
  let guideViewPlatform = "";
  let guideInDocker = false;
  let guideExtPath = "";
  let guideBuiltinBrowser = null;
  let guideProfiles = {};
  let guideEntry = null;

  const guidePlatformLabels = { macos: "macOS", windows: "Windows", linux: "Linux/NAS" };
  const guideSubtitles = {
    macos: "当前环境：macOS · 支持免插件直读 Chrome 或插件切多号，纯本地只读运行",
    windows: "当前环境：Windows · 支持专用后台浏览器或 Edge/Chrome 取数桥，纯本地只读运行",
    linux: "当前环境：Linux / NAS · 支持内置网页浏览器 (:4321) 扫码常驻，纯本地只读运行",
  };
  const guideLoginSteps = {
    macos: '默认 <strong>「自动（推荐）」</strong>模式可免装插件直读 Chrome 登录态。在 Chrome 分别打开万相台和生意参谋扫码登录即可。需要管理多个店铺或使用非默认浏览器时，再加载取数桥插件。',
    windows: '推荐到「账号与连接」启用<strong>「后台专用浏览器」</strong>，点「打开登录窗口」或「首次配置向导」进入专用窗口，加载一次取数桥并扫码。专用浏览器与日常浏览器隔离，关闭日常浏览器也能继续采集。也可以在日常 Edge / Chrome 的 <code>edge://extensions</code> / <code>chrome://extensions</code> 开启开发人员模式，加载插件后登录两个后台。',
    linux: '打开 <strong>NAS 内置网页浏览器</strong>，在里面分别扫码登录万相台与生意参谋。取数桥已内置挂载，扫码后可以常驻取数。',
  };

  function _guideStepsData() {
    const platform = guideViewPlatform || "macos";
    const isLinux = platform === "linux";
    const defaultNasUrl = resolveBuiltinBrowserUrl({ ...guideBuiltinBrowser, enabled: true }, true);
    const configuredNasUrl = guideProfiles.linux?.browser_url
      || (guidePlatform === "linux" || guideInDocker ? guideBuiltinBrowser?.url : "");
    const nasUrl = authLink(configuredNasUrl, defaultNasUrl);
    const resourceValue = isLinux ? nasUrl : guideExtPath;
    const loginLink = (url, label) =>
      `<a class="btn" href="${esc(url)}" target="_blank" rel="noopener noreferrer">${label} ↗</a>`;
    const go = (tab, label, primary = false) =>
      `<button type="button" class="btn${primary ? " btn-primary" : ""}" data-guide-go="${tab}">${label}</button>`;
    const cards = (items) => items.map(([tone, title, body, badge], index) => `
      <li class="guide-card guide-numbered guide-tone-${tone}">
        <span class="guide-number"${badge ? "" : ' aria-hidden="true"'}>${badge || index + 1}</span>
        <div><h3>${title}</h3><p>${body}</p></div>
      </li>`).join("");
    return [
      {
        tab: "1. 运行原理",
        title: "喵助理是怎么工作的？（30 秒看懂）",
        html: `
          <div class="guide-flow">
            <article class="guide-card guide-tone-blue">
              <h3>你的浏览器登录态</h3>
              <p>万相台 + 生意参谋<br>凭证留在浏览器本地</p>
              <strong class="guide-emphasis">不存密码 · 不外传 Cookie</strong>
            </article>
            <article class="guide-card guide-tone-orange">
              <h3>本地喵助理（只读采集）</h3>
              <p>按小时 / 每日自动拉数<br>数据存本机 <code>data/</code> 目录</p>
              <strong class="guide-emphasis">绝不改计划 / 出价 / 开关</strong>
            </article>
            <article class="guide-card guide-tone-green">
              <h3>看板 · 推送 · AI 诊断</h3>
              <p>小时报 / 日报 / SKU / 标题<br>飞书 / 钉钉 / Bark 推送</p>
              <strong class="guide-emphasis">AI 一键词根与波动分析</strong>
            </article>
          </div>
          <div class="guide-grid guide-points">
            <article class="guide-card">
              <h3>为什么三端方式不同？</h3>
              <ul>
                <li><strong>macOS</strong> 可免插件直读 Chrome，装插件可切多号</li>
                <li><strong>Windows</strong> 受 Chrome 加密限制，走专用后台浏览器或取数桥插件</li>
                <li><strong>Linux / NAS</strong> 用内置网页浏览器（<code>:4321</code>）扫码，24 小时常驻</li>
              </ul>
            </article>
            <article class="guide-card">
              <h3>万相台和生意参谋什么关系？</h3>
              <ul>
                <li>共用同一套淘宝账号，存一次、切一次即可</li>
                <li>两个平台的会话独立，可能单边过期</li>
                <li>账号卡片会分别检测，并以绿 / 红标示状态</li>
              </ul>
            </article>
            <article class="guide-card">
              <h3>安全与隐私边界</h3>
              <ul>
                <li>数据与配置保存在本地电脑 / NAS</li>
                <li>推荐使用仅有查看权限的店铺子账号</li>
                <li>店铺接口严格只读，绝不做写操作</li>
              </ul>
            </article>
          </div>`,
      },
      {
        tab: "2. 连接账号",
        title: "按你的系统完成首次连接（支持多账号）",
        header: `<div class="guide-platforms" role="group" aria-label="查看系统连接方式">
          ${Object.entries(guidePlatformLabels).map(([id, label]) => `
            <button type="button" aria-pressed="${id === platform}" data-guide-platform="${id}">
              ${label}${id === guidePlatform ? "<small>本机</small>" : ""}
            </button>`).join("")}
        </div>`,
        html: `
          <ol class="guide-grid">
            ${cards([
              ["blue", "登录万相台与生意参谋", guideLoginSteps[platform]],
              ["green", "一键检测四个平台", "到左侧「账号与连接」点 <strong>「一键检测」</strong>。在当前店铺卡片中查看各平台的状态与浏览器。首次使用千牛时点「配置千牛」核对店铺。淘宝官网需至少一款关注商品。"],
              ["orange", "多账号点 + 智能管理", "在「账号与连接」点 <strong>「+」</strong>。浏览器里已登录且未收录的账号可直接「读取并保存为账号」，免重扫。新增第二个店铺时，喵助理会先备份并收起原号，再让你扫码。账号卡片支持一键查活和切号。"],
            ])}
          </ol>
          <div class="guide-resource">
            <h3>${isLinux ? "NAS 内置网页浏览器入口" : "取数桥插件目录"}</h3>
            ${isLinux ? "" : `<p>${platform === "macos"
              ? "仅多账号或使用独立浏览器时需要加载插件。"
              : "在 Edge / Chrome 扩展页开启「开发人员模式」，点「加载解压缩的扩展」并选择此目录。"}</p>`}
            <div class="guide-path-box">
              <code id="guideResourceValue">${esc(resourceValue || "暂未获取插件目录")}</code>
              <button type="button" class="btn" data-guide-copy${resourceValue ? "" : " disabled"}>${isLinux ? "复制地址" : "复制路径"}</button>
              ${isLinux ? loginLink(nasUrl, "打开网页浏览器扫码") : ""}
            </div>
          </div>
          <div class="toolbar guide-actions">
            ${go("auth", "去「账号与连接」检测", true)}
            ${loginLink(isLinux ? nasUrl : "https://one.alimama.com/", "打开万相台")}
            ${loginLink(isLinux ? nasUrl : "https://sycm.taobao.com/", "打开生意参谋")}
          </div>`,
      },
      {
        tab: "3. 后续怎么用",
        title: "账号连通后，按这 4 步开始日常盯店",
        html: `
          <ol class="guide-grid guide-workflow">
            ${cards([
              ["blue", "采集中心（加商品 &amp; 定时抓数）", "填入主推商品 ID 并起个简称（如 <strong>188主推</strong>），点右上角「立即采集」出数。按需开启整点自动采集，次日 09:05 自动补全昨日日结精准数据。"],
              ["orange", "关注商品看板（日常复盘核心）", "小时报看每小时增量访客、成交、投流 ROI 与异常。日报与 SKU 看多日趋势、各 SKU 动销与库存预警。标题与投流看词根转化和全站计划花费。"],
              ["green", "通知渠道（可选，强烈推荐）", "接入飞书 / 钉钉 / Bark，自动推送整点战报和每日总结。掉登录、采集失败或指标异动时，第一时间收到手机提醒。"],
              ["blue", "AI 配置（可选）", "接入 DeepSeek 或 OpenAI 兼容模型，密钥本地加密保存。支持标题词根优化建议，并按卡片顺序自动尝试备用模型。"],
            ])}
          </ol>
          <div class="toolbar guide-actions">
            ${go("sync", "去「采集中心」加商品", true)}
            ${go("notify", "去配通知渠道")}
            ${go("ai", "去配 AI 模型")}
          </div>`,
      },
      {
        tab: "4. 注意事项",
        title: "长期稳定运行必看：5 条核心注意事项",
        html: `
          <ul class="guide-grid guide-cautions">
            ${cards([
              ["red", "切勿多台设备同时开自动采集", "同一个店铺账号只在 <strong>1 台主力设备</strong>（如 NAS 或常用电脑）启用定时调度。其余设备仅用于查看或调试，避免互踢登录态或触发平台风控。", "危"],
              ["orange", "切勿在淘宝网页点「退出登录」", "网页手动退出会让阿里服务端作废当前会话。新增第二个账号或切号，请用喵助理的 <strong>「+」</strong>和<strong>「切换」</strong>按钮。", "警"],
              ["blue", "保持浏览器存活与系统不休眠", "macOS 可以关窗口，避免用 <kbd>Cmd + Q</kbd> 彻底退出 Chrome。Windows 推荐启用「后台专用浏览器」和「系统防休眠保活」。NAS 可用 <code>:4321</code> 让网页浏览器 24 小时常驻。", "稳"],
              ["neutral", "万相台与生意参谋可能单边过期", "账号卡里单个平台变红时，点该卡对应的 <strong>「重登 ›」</strong> 打开对应页面补扫即可，无需重装。", "常"],
              ["green", "本地数据安全与一键升级", "数据和配置都保存在本地 <code>data/</code> 目录。有新版本时顶部会自动提示，点 <strong>「一键更新」</strong> 即可升级，更新会保留本地数据。左下角「新手图文教程」可随时重看。", "安"],
            ])}
          </ul>
          <div class="toolbar guide-actions">
            ${go("auth", "去「账号与连接」开启保活", true)}
            ${go("settings", "去「设置」配置自启 / 桌面图标")}
          </div>`,
      },
    ];
  }

  function renderGuideStep({ resetScroll = true } = {}) {
    const steps = _guideStepsData();
    guideStep = Math.max(0, Math.min(guideStep, steps.length - 1));
    const current = steps[guideStep];
    $("guideStepsBar").innerHTML = steps.map((step, index) => `
      <button type="button" class="guide-step-pill" aria-current="${index === guideStep ? "step" : "false"}"
        data-gstep="${index}">${esc(step.tab)}</button>`).join("");
    const body = $("guideBody");
    body.innerHTML = `<div class="guide-step-header"><h2>${esc(current.title)}</h2>${current.header || ""}</div>${current.html}`;
    if (resetScroll) body.scrollTop = 0;

    $("guidePrevBtn").disabled = guideStep === 0;
    const next = $("guideNextBtn");
    const complete = guideStep === steps.length - 1;
    next.textContent = complete ? "完成，开始使用" : "下一步";
    next.toggleAttribute("data-complete", complete);
  }

  function openGuideModal(startStep = 0) {
    const backdrop = $("guideBackdrop");
    if (backdrop.classList.contains("hidden")) guideEntry = document.activeElement;
    guideStep = startStep;
    guideViewPlatform = guidePlatform;
    $("guideSub").textContent = guideSubtitles[guidePlatform] || "纯本地只读运行，自动适配你的系统连接方式";
    $("guideDontShowChk").checked = localStorage.getItem("miao_guide_dismissed") === "1";
    backdrop.classList.remove("hidden");
    renderGuideStep();
    $("guideCloseBtn").focus({ preventScroll: true });
  }

  function closeGuideModal() {
    if ($("guideDontShowChk").checked) localStorage.setItem("miao_guide_dismissed", "1");
    else localStorage.removeItem("miao_guide_dismissed");
    $("guideBackdrop").classList.add("hidden");
    guideEntry?.focus({ preventScroll: true });
    guideEntry = null;
  }

  function initGuide() {
    const backdrop = $("guideBackdrop");
    $("openGuideBtn").addEventListener("click", () => openGuideModal(0));
    $("guideCloseBtn").addEventListener("click", closeGuideModal);
    backdrop.addEventListener("click", (event) => {
      if (event.target === backdrop) closeGuideModal();
      const button = event.target.closest("button");
      if (!button) return;
      if (button.hasAttribute("data-gstep")) {
        guideStep = Number(button.dataset.gstep);
        renderGuideStep();
        $("guideStepsBar").querySelector('[aria-current="step"]').focus();
      } else if (button.dataset.guidePlatform) {
        guideViewPlatform = button.dataset.guidePlatform;
        renderGuideStep({ resetScroll: false });
        $("guideBody").querySelector('[aria-pressed="true"]').focus({ preventScroll: true });
      } else if (button.hasAttribute("data-guide-copy")) {
        authCopy($("guideResourceValue").textContent, button);
      } else if (button.dataset.guideGo) {
        closeGuideModal();
        if (button.dataset.guideGo === "auth") authPlatform = guidePlatform || authPlatform;
        if (button.dataset.guideGo === "sync") gotoWatchedCards();
        else switchToTab(button.dataset.guideGo);
        $("mainNav").querySelector(".nav-item.active")?.focus({ preventScroll: true });
      }
    });
    backdrop.addEventListener("keydown", (event) => {
      if (event.key === "Escape") closeGuideModal();
      if (event.key !== "Tab") return;
      const controls = backdrop.querySelectorAll("button:not(:disabled), a[href], input");
      const first = controls[0];
      const last = controls[controls.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    });
    $("guidePrevBtn").addEventListener("click", () => {
      guideStep -= 1;
      renderGuideStep();
      if (!guideStep) $("guideNextBtn").focus();
    });
    $("guideNextBtn").addEventListener("click", (event) => {
      if (event.currentTarget.hasAttribute("data-complete")) {
        $("guideDontShowChk").checked = true;
        closeGuideModal();
      } else {
        guideStep += 1;
        renderGuideStep();
      }
    });

    api("/api/auth/config").then((info) => {
      guideInDocker = Boolean(info.in_docker);
      guidePlatform = info.current_platform || (guideInDocker ? "linux" : "");
      guideViewPlatform ||= guidePlatform;
      guideExtPath = info.extension_path || "";
      guideBuiltinBrowser = info.builtin_browser;
      guideProfiles = info.profiles || {};
      if (!backdrop.classList.contains("hidden")) {
        $("guideSub").textContent = guideSubtitles[guidePlatform] || $("guideSub").textContent;
        renderGuideStep({ resetScroll: false });
        return;
      }
      const dismissed = localStorage.getItem("miao_guide_dismissed") === "1";
      const ready = ["alimama", "sycm"].every((platform) => info.connections?.[platform]?.ok);
      if (!dismissed && !ready) openGuideModal(0);
    }).catch(() => {});
  }

  let updateApplying = false;

  function setUpdateDot(hasUpdate, remoteVersion = "") {
    const dot = $("updateDot");
    const btn = $("checkUpdateBtn");
    if (dot) {
      dot.classList.toggle("hidden", !hasUpdate);
      dot.title = hasUpdate && remoteVersion ? `发现新版本 v${remoteVersion}` : "发现新版本";
    }
    if (btn) {
      btn.title = hasUpdate && remoteVersion ? `发现新版本 v${remoteVersion}，点击查看更新内容` : "检查是否有新版本";
    }
  }

  function showUpdateModal({
    title = "检查更新",
    variant = "info",
    badge = "新版本",
    badgeClass = "blue",
    localVersion = "",
    remoteVersion = "",
    releasedAt = "",
    notes = "",
    message = "",
    showApply = false,
    dismissText = "关闭",
  }) {
    $("updateModalTitle").textContent = title;
    const badgeEl = $("updateBadge");
    badgeEl.textContent = badge;
    badgeEl.className = `badge ${badgeClass}`;

    const verGrid = $("updateVersionGrid");
    if (localVersion && remoteVersion) {
      $("updateLocalVer").textContent = `v${localVersion}`;
      $("updateRemoteVer").textContent = `v${remoteVersion}`;
      verGrid.classList.remove("hidden");
    } else {
      verGrid.classList.add("hidden");
    }

    const notesCard = $("updateNotesCard");
    if (notes) {
      $("updateNotesBody").textContent = notes;
      $("updateReleaseDate").textContent = releasedAt || "";
      notesCard.classList.remove("hidden");
    } else {
      notesCard.classList.add("hidden");
    }

    const msgEl = $("updateMessage");
    msgEl.textContent = message || "";
    msgEl.className = "update-status-msg" + (variant === "success" ? " success" : variant === "error" ? " error" : "");
    msgEl.classList.toggle("hidden", !message);

    const applyBtn = $("applyUpdateBtn");
    applyBtn.classList.toggle("hidden", !showApply);
    applyBtn.disabled = false;
    applyBtn.textContent = "一键更新";

    const dismissBtn = $("dismissUpdateBtn");
    dismissBtn.disabled = false;
    dismissBtn.textContent = dismissText;

    const closeBtn = $("updateCloseBtn");
    if (closeBtn) closeBtn.disabled = false;

    $("updateBackdrop").classList.remove("hidden");
  }

  function hideUpdateModal() {
    if (updateApplying) return;
    $("updateBackdrop")?.classList.add("hidden");
  }

  let currentBootId = "";
  let pendingRestartTimer = null;

  function renderAppVersionLabel(data) {
    const el = $("appVersion");
    if (!el || !data) return;
    const ver = data.running_version || data.local_version || "";
    if (!ver) return;
    el.textContent = data.restart_pending ? `v${ver}（待重启）` : `v${ver}`;
    el.title = data.restart_pending ? (data.restart_reason || "新版本已就绪，将在空闲时自动重启") : "";
  }

  function startPendingRestartWatch(previousBootId) {
    if (pendingRestartTimer) return;
    const baseBootId = previousBootId || currentBootId;
    pendingRestartTimer = setInterval(async () => {
      try {
        const res = await fetch("/api/update/status", { cache: "no-store" });
        if (!res.ok) return;
        const data = await res.json();
        if (data.boot_id && baseBootId && data.boot_id !== baseBootId && !data.restarting) {
          clearInterval(pendingRestartTimer);
          pendingRestartTimer = null;
          window.location.reload();
          return;
        }
        renderAppVersionLabel(data);
      } catch (_) {}
    }, 5000);
  }

  async function waitForRestartAndReload(expectedVersion, previousBootId) {
    const deadline = Date.now() + 35000;
    let sawDisconnect = false;
    while (Date.now() < deadline) {
      await new Promise((r) => setTimeout(r, 700));
      try {
        const res = await fetch("/api/update/status", { cache: "no-store" });
        if (res.ok) {
          const data = await res.json();
          if (data.restarting) continue;
          const bootChanged = Boolean(data.boot_id && previousBootId && data.boot_id !== previousBootId);
          const upgradedFromLegacy = Boolean(!previousBootId && (sawDisconnect || data.boot_id));
          if (bootChanged || upgradedFromLegacy) {
            window.location.reload();
            return;
          }
        }
      } catch (_) {
        sawDisconnect = true;
      }
    }
    updateApplying = false;
    showUpdateModal({
      title: "更新完成",
      variant: "error",
      badge: "需手动刷新",
      badgeClass: "amber",
      message: "更新已完成，但自动重连超时。请手动刷新页面或重新打开喵助理。",
      showApply: false,
      dismissText: "知道了",
    });
  }

  async function checkForUpdates(manual = false) {
    const btn = $("checkUpdateBtn");
    const btnText = $("checkUpdateBtnText");
    if (manual && btn) {
      btn.disabled = true;
      if (btnText) btnText.textContent = "检查中...";
    }
    try {
      const data = await api("/api/update/status", { check: "1" });
      if (data.boot_id && !currentBootId) currentBootId = data.boot_id;
      renderAppVersionLabel(data);
      if (data.restart_pending) startPendingRestartWatch(data.boot_id || currentBootId);
      if (!data.configured) {
        setUpdateDot(false);
        if (manual) {
          showUpdateModal({
            title: "检查更新",
            variant: "info",
            badge: "未配置",
            badgeClass: "amber",
            message: data.error || "尚未配置更新仓库地址（version.json 中的 repo 字段）",
            showApply: false,
          });
        }
        return;
      }
      if (data.error) {
        if (manual) {
          showUpdateModal({
            title: "检查更新",
            variant: "error",
            badge: "检查失败",
            badgeClass: "red",
            message: `无法连接更新源：${data.error}`,
            showApply: false,
          });
        }
        return;
      }
      if (data.has_update) {
        setUpdateDot(true, data.remote_version || "");
        if (manual) {
          showUpdateModal({
            title: "发现新版本",
            variant: "info",
            badge: `v${data.remote_version}`,
            badgeClass: "blue",
            localVersion: data.local_version || "",
            remoteVersion: data.remote_version || "",
            releasedAt: data.released_at || "",
            notes: data.notes || "包含功能优化与问题修复",
            message: "点击「一键更新」将自动拉取最新代码并重启（本地 data/ 数据不会被改动）。",
            showApply: true,
            dismissText: "稍后再说",
          });
        }
      } else {
        setUpdateDot(false);
        if (manual) {
          if (data.restart_pending) {
            showUpdateModal({
              title: "新版本等待重启生效",
              variant: "info",
              badge: "待自动重启",
              badgeClass: "amber",
              localVersion: data.running_version || data.local_version || "",
              remoteVersion: data.local_version || "",
              releasedAt: data.local_released_at || "",
              notes: data.notes || "",
              message: `${data.restart_reason || "新版本已下载完成"}，空闲后将自动重启并刷新页面。`,
              showApply: false,
              dismissText: "知道了",
            });
          } else {
            showUpdateModal({
              title: "检查更新",
              variant: "success",
              badge: "已是最新",
              badgeClass: "green",
              localVersion: data.local_version || "",
              remoteVersion: data.remote_version || data.local_version || "",
              releasedAt: data.released_at || "",
              notes: data.notes || "",
              message: `当前已是最新版本 v${data.local_version}，无需更新。`,
              showApply: false,
              dismissText: "知道了",
            });
          }
        }
      }
    } catch (err) {
      if (manual) {
        showUpdateModal({
          title: "检查更新",
          variant: "error",
          badge: "检查失败",
          badgeClass: "red",
          message: `检查更新出错：${err.message}`,
          showApply: false,
        });
      }
    } finally {
      if (manual && btn) {
        btn.disabled = false;
        if (btnText) btnText.textContent = "检查更新";
      }
    }
  }

  async function applyRemoteUpdate() {
    updateApplying = true;
    const applyBtn = $("applyUpdateBtn");
    const dismissBtn = $("dismissUpdateBtn");
    const closeBtn = $("updateCloseBtn");
    const msgEl = $("updateMessage");
    applyBtn.disabled = true;
    applyBtn.textContent = "正在更新...";
    dismissBtn.disabled = true;
    if (closeBtn) closeBtn.disabled = true;
    msgEl.className = "update-status-msg";
    msgEl.classList.remove("hidden");
    msgEl.textContent = "正在下载喵助理最新代码并替换文件（本地 data/ 数据不会被改动），请稍候...";
    try {
      const res = await fetch("/api/update/apply", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ restart: true }),
      });
      const data = await res.json();
      if (!res.ok || !data.ok) {
        throw new Error(data.error || `HTTP ${res.status}`);
      }
      setUpdateDot(false);
      sessionStorage.setItem(
        "miao_just_updated",
        JSON.stringify({
          to_version: data.to_version,
          updated_files: data.updated_files,
        })
      );
      const prevBootId = data.boot_id || currentBootId;
      if (data.restarting) {
        $("updateBadge").textContent = "重启中";
        $("updateBadge").className = "badge green";
        msgEl.className = "update-status-msg success";
        msgEl.textContent = `已更新至 v${data.to_version}（共 ${data.updated_files} 个文件），正在重启喵助理并自动刷新...`;
        await waitForRestartAndReload(data.to_version, prevBootId);
      } else if (data.restart_pending) {
        updateApplying = false;
        dismissBtn.disabled = false;
        dismissBtn.textContent = "知道了（后台自动重启）";
        if (closeBtn) closeBtn.disabled = false;
        applyBtn.classList.add("hidden");
        $("updateBadge").textContent = "待自动重启";
        $("updateBadge").className = "badge amber";
        msgEl.className = "update-status-msg";
        msgEl.textContent = `已更新至 v${data.to_version}（共 ${data.updated_files} 个文件）。${data.restart_reason || "当前有任务运行或临近计划任务"}，重启完成后页面将自动刷新。`;
        renderAppVersionLabel({
          running_version: data.from_version,
          local_version: data.to_version,
          restart_pending: true,
          restart_reason: data.restart_reason,
        });
        startPendingRestartWatch(prevBootId);
      } else {
        window.location.reload();
      }
    } catch (err) {
      updateApplying = false;
      dismissBtn.disabled = false;
      if (closeBtn) closeBtn.disabled = false;
      applyBtn.disabled = false;
      applyBtn.textContent = "重试更新";
      $("updateBadge").textContent = "更新失败";
      $("updateBadge").className = "badge red";
      msgEl.className = "update-status-msg error";
      msgEl.textContent = `更新未完成：${err.message}`;
    }
  }

  function initUpdater() {
    const saved = sessionStorage.getItem("miao_just_updated");
    if (saved) {
      sessionStorage.removeItem("miao_just_updated");
      try {
        const info = JSON.parse(saved);
        showUpdateModal({
          title: "更新完成",
          variant: "success",
          badge: `v${info.to_version}`,
          badgeClass: "green",
          message: `喵助理已成功更新到 v${info.to_version}（共更新 ${info.updated_files} 个文件）。`,
          showApply: false,
          dismissText: "知道了",
        });
      } catch (_) {}
    }

    $("checkUpdateBtn")?.addEventListener("click", () => checkForUpdates(true));
    $("applyUpdateBtn")?.addEventListener("click", () => applyRemoteUpdate());
    $("dismissUpdateBtn")?.addEventListener("click", () => hideUpdateModal());
    $("updateCloseBtn")?.addEventListener("click", () => hideUpdateModal());
    $("updateBackdrop")?.addEventListener("click", (e) => {
      if (e.target === $("updateBackdrop")) hideUpdateModal();
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && !$("updateBackdrop")?.classList.contains("hidden")) {
        hideUpdateModal();
      }
    });

    api("/api/update/status")
      .then((d) => {
        if (d.boot_id) currentBootId = d.boot_id;
        renderAppVersionLabel(d);
        if (d.restart_pending) startPendingRestartWatch(d.boot_id);
      })
      .catch(() => {});
    checkForUpdates(false);
  }

  init();
})();
