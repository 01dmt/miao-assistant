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
    aiDsModels: [],
    aiOcModels: [],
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
    showWatchManager: false,
    showThresholdEditor: false,
    explorerDataset: "",
    explorerScope: "",
    explorerSearch: "",
    explorerOffset: 0,
    explorerLimit: 200,
    syncPollTimer: null,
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
    watched_sku: "关注商品 · SKU 销量",
    watched_title: "关注商品 · 标题与选词",
    watched_ads: "关注商品 · 投流",
    ab_test: "A/B测试 · 改动效果对比与复盘",
    sync: "采集中心 · 自定义任务与能力边界",
    auth: "账号与 Cookies 连接检测",
    notify: "通知渠道 · Bark 与小时报推送",
    ai: "AI 配置 · DeepSeek 官方与自定义 OpenAI 兼容",
    overview: "经营总览",
    analysis: "商品与广告复盘",
    explorer: "全量数据浏览器",
    settings: "系统设置 · 自启、保活与控制",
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
  const calcFeeAndRoi = (m) => {
    if (!m) return { feeRatio: null, roi: null };
    const totalSpend = (isNum(m.ztc_spend) ? Math.max(0, Number(m.ztc_spend)) : 0)
      + (isNum(m.crowd_spend) ? Math.max(0, Number(m.crowd_spend)) : 0)
      + (isNum(m.site_spend) ? Math.max(0, Number(m.site_spend)) : 0);
    const payAmt = isNum(m.pay_amt) ? Number(m.pay_amt) : null;
    const feeRatio = (payAmt !== null && payAmt > 0 && totalSpend > 0) ? totalSpend / payAmt : null;
    const roi = (payAmt !== null && totalSpend > 0) ? payAmt / totalSpend : null;
    return { feeRatio, roi };
  };

  async function api(path, params = {}) {
    const usp = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => { if (v !== undefined && v !== null && v !== "") usp.set(k, v); });
    const res = await fetch(usp.toString() ? `${path}?${usp}` : path);
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }

  async function postJson(path, body) {
    const res = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }

  function renderDonutChart(slices) {
    const total = slices.reduce((s, x) => s + Math.max(0, Number(x.value) || 0), 0);
    const R = 22, C = 2 * Math.PI * R;
    let offset = 0;
    const arcs = total > 0
      ? slices.filter((s) => (Number(s.value) || 0) > 0).map((s) => {
          const val = Number(s.value) || 0;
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
      const val = Math.max(0, Number(s.value) || 0);
      const pct = total > 0 ? ((val / total) * 100).toFixed(1) + "%" : "0.0%";
      return `<div class="pie-legend-row">
        <span class="pie-legend-left"><i class="pie-swatch" style="background:${s.color}"></i>${esc(s.label)}</span>
        <span style="font-variant-numeric:tabular-nums;"><strong>${fmtCny(val, 0)}</strong> <span style="color:var(--muted);">${pct}</span></span>
      </div>`;
    }).join("");

    return `
      <div class="pie-inline">
        <svg viewBox="0 0 60 60" style="width:58px;height:58px;flex-shrink:0;">${arcs}</svg>
        <div class="pie-legend">${legend}</div>
      </div>`;
  }

  function renderSimpleBarChart(rows, xKey, yKey, label, color = "var(--chart-2)") {
    if (!rows.length) return `<div class="empty-state">暂无数据</div>`;
    const W = Math.max(460, rows.length * 36), H = 175, padL = 42, padR = 12, padT = 16, padB = 28;
    const innerW = W - padL - padR, innerH = H - padT - padB;
    const maxV = Math.max(...rows.map((r) => Number(r[yKey]) || 0), 1);
    const step = innerW / rows.length;
    const barW = Math.max(10, Math.min(24, step * 0.58));
    const bars = rows.map((r, i) => {
      const v = Number(r[yKey]) || 0;
      const h = (v / maxV) * innerH;
      const x = padL + i * step + (step - barW) / 2;
      const y = padT + innerH - h;
      return `<rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${barW.toFixed(1)}" height="${h.toFixed(1)}" rx="3" fill="${color}"><title>${esc(r.title || r[xKey])} ${label}: ${v}</title></rect>
              <text x="${(x + barW / 2).toFixed(1)}" y="${H - 8}" text-anchor="middle" font-size="10" fill="var(--muted)">${esc(r[xKey])}时</text>`;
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
      const res = await postJson("/api/sync/trigger", { job_id: jobId });
      updateSyncPill(true, res.message || "采集中...");
      renderSyncPanel({
        running: true,
        step_done: 0,
        step_total: 0,
        current_step: res.message || "正在启动采集任务...",
        logs: [],
      });
      startSyncPolling();
    } catch (err) {
      alert("触发采集失败：" + err.message);
    }
  }

  async function triggerDailyBackfillDates(dates) {
    try {
      const res = await postJson("/api/sync/backfill_daily", { dates });
      updateSyncPill(true, res.message || "补全单日日结中...");
      renderSyncPanel({
        running: true,
        step_done: 0,
        step_total: 0,
        current_step: res.message || `正在补全 ${dates.join(", ")} 日结数据...`,
        logs: [],
      });
      startSyncPolling();
    } catch (err) {
      alert("启动单日补全失败：" + err.message);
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

  function updateSyncPill(running, text) {
    const pill = $("syncStatusPill");
    const btn = $("syncNowBtn");
    if (running) {
      pill.textContent = text || "采集中...";
      pill.classList.remove("hidden");
      btn.disabled = true;
      btn.textContent = "采集中...";
    } else {
      pill.classList.add("hidden");
      btn.disabled = false;
      btn.textContent = "立即采集";
    }
  }

  function renderSyncPanel(st) {
    const panel = $("syncPanel");
    if (!panel) return;
    panel.classList.remove("hidden");
    const badge = $("syncPanelBadge");
    const stepEl = $("syncPanelStep");
    const countEl = $("syncPanelCount");
    const fill = $("syncProgressFill");
    const logBox = $("syncLogBox");
    const done = Number(st.step_done || 0);
    const total = Number(st.step_total || 0);
    const pct = total > 0 ? Math.min(100, Math.round((done / total) * 100)) : (st.running ? 12 : 100);

    if (st.running) {
      badge.textContent = "采集中";
      badge.className = "badge amber";
      stepEl.textContent = st.current_step || "正在抓取数据...";
      countEl.textContent = total > 0 ? `${done} / ${total} (${pct}%)` : "";
      fill.className = "sync-progress-fill";
      fill.style.width = `${pct}%`;
    } else {
      const lr = st.last_result || {};
      const stCode = lr.status || "ok";
      badge.textContent = stCode === "ok" ? "采集完成" : stCode === "partial" ? "部分失败" : "采集失败";
      badge.className = `badge ${stCode === "ok" ? "green" : stCode === "partial" ? "amber" : "red"}`;
      stepEl.textContent = lr.summary || "采集任务已结束";
      countEl.textContent = total > 0 ? `${total} / ${total} (100%)` : "";
      fill.className = `sync-progress-fill ${stCode}`;
      fill.style.width = "100%";
    }

    const lines = st.logs || (st.last_result && st.last_result.logs) || [];
    logBox.textContent = lines.length ? lines.join("\n") : "等待采集日志...";
    logBox.scrollTop = logBox.scrollHeight;
  }

  function startSyncPolling() {
    if (state.syncPollTimer) clearInterval(state.syncPollTimer);
    const poll = async () => {
      try {
        const st = await api("/api/sync/status");
        renderSyncPanel(st);
        if (st.running) {
          const total = Number(st.step_total || 0);
          const done = Number(st.step_done || 0);
          const pillText = total > 0 ? `采集中 ${done}/${total}` : (st.current_step || "采集中...");
          updateSyncPill(true, pillText);
        } else {
          clearInterval(state.syncPollTimer);
          state.syncPollTimer = null;
          updateSyncPill(false);
          await loadMeta(false);
          await renderActiveTab();
        }
      } catch {
        clearInterval(state.syncPollTimer);
        state.syncPollTimer = null;
        updateSyncPill(false);
      }
    };
    poll();
    state.syncPollTimer = setInterval(poll, 800);
  }

  function switchToTab(tabName, scrollToId = "") {
    state.tab = tabName;
    $("mainNav")?.querySelectorAll(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.tab === tabName));
    const p = renderActiveTab();
    if (scrollToId) {
      Promise.resolve(p).then(() => {
        setTimeout(() => {
          const el = $(scrollToId);
          if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
        }, 60);
      });
    }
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

  function downloadDailyTable(rows, filename) {
    const columns = [
      "日期", "成交金额", "访客", "支付件数", "支付人数", "支付率",
      "加购", "加购率", "收藏", "收藏率",
      "搜索访客", "搜索成交", "搜索转化率", "费比", "ROI",
      "直通车花费", "直通车ROI", "直通车PPC", "直通车点击", "直通车成交", "直通车转化率", "直通车加购", "直通车加购率", "直通车收藏", "直通车收藏率",
      "人群花费", "人群ROI", "人群PPC", "人群点击", "人群成交", "人群转化率", "人群加购", "人群加购率", "人群收藏", "人群收藏率",
      "全站花费", "全站ROI", "全站PPC", "全站点击", "全站成交", "全站转化率", "全站加购", "全站加购率", "全站收藏", "全站收藏率",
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
        const { feeRatio, roi } = calcFeeAndRoi(m);
        return [
          r.date || "",
          amount(m.pay_amt),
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
          amount(m.ztc_spend),
          amount(m.ztc_roi),
          amount(calcPpc(m.ztc_spend, m.ztc_clicks)),
          integer(m.ztc_clicks),
          integer(m.ztc_dir_orders),
          rate(m.ztc_dir_orders, m.ztc_clicks),
          integer(m.ztc_carts),
          rate(m.ztc_carts, m.ztc_clicks),
          integer(m.ztc_collects),
          rate(m.ztc_collects, m.ztc_clicks),
          amount(m.crowd_spend),
          amount(m.crowd_roi),
          amount(calcPpc(m.crowd_spend, m.crowd_clicks)),
          integer(m.crowd_clicks),
          integer(m.crowd_dir_orders),
          rate(m.crowd_dir_orders, m.crowd_clicks),
          integer(m.crowd_carts),
          rate(m.crowd_carts, m.crowd_clicks),
          integer(m.crowd_collects),
          rate(m.crowd_collects, m.crowd_clicks),
          amount(m.site_spend),
          amount(m.site_roi),
          amount(calcPpc(m.site_spend, m.site_clicks)),
          integer(m.site_clicks),
          integer(m.site_dir_orders),
          rate(m.site_dir_orders, m.site_clicks),
          integer(m.site_carts),
          rate(m.site_carts, m.site_clicks),
          integer(m.site_collects),
          rate(m.site_collects, m.site_clicks),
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
    emptyText = "尚未配置关注商品，请点击「配置关注商品」添加。",
    renderSub,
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
        return `<button type="button" class="watched-switch-card ${active ? "active" : ""}" ${dataAttr}="${esc(it.item_id)}">
          ${it.pict_url ? `<img class="item-thumb" src="${esc(it.pict_url)}" referrerpolicy="no-referrer" alt="" />` : ""}
          <div class="watched-switch-meta">
            <div class="watched-switch-title" title="${esc(it.title || it.item_id)}">${star}${it.alias ? `[${esc(it.alias)}] ` : ""}${esc(it.title || it.item_id)}</div>
            <div class="watched-switch-sub">
              <span>${sub.left || ""}</span>
              <span>${sub.right || ""}</span>
            </div>
          </div>
        </button>`;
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
        ${(list.length || allCard) ? `<div class="watched-switcher-grid">${cardsHtml}</div>` : `<div class="empty-state" style="padding:18px 0;">${esc(emptyText)}</div>`}
      </div>`;
  }

  async function renderWatchedTitle() {
    const watchData = await api("/api/watched", { shop: state.shop });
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
    const rankQuery = (state.marketRankSearch || "").trim().toLowerCase();
    const filteredRankRows = rankQuery
      ? activeRankRows.filter((r) => String(r.keyword || "").toLowerCase().includes(rankQuery))
      : activeRankRows;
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
    const q = (state.titleSearch || "").trim().toLowerCase();
    const sk = state.titleSortKey || "uv";
    const sd = state.titleSortDir || "desc";
    const sortArrow = (k) => (sk === k ? (sd === "asc" ? " ↑" : " ↓") : "");

    const sortList = (arr) => [...arr].sort((a, b) => {
      const av = a[sk], bv = b[sk];
      if (av === null || av === undefined) return 1;
      if (bv === null || bv === undefined) return -1;
      const cmp = isNum(av) && isNum(bv) ? Number(av) - Number(bv) : String(av).localeCompare(String(bv), "zh-CN");
      return sd === "asc" ? cmp : -cmp;
    });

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
    const sortedRootRows = activeTab === "root_analysis"
      ? sortList(q ? rootRows.filter((row) => String(row.root || "").toLowerCase().includes(q)) : rootRows)
      : [];

    let tableHtml = "";
    if (needsSearchExport) {
      tableHtml = `<div class="empty-state">请重新拉取标题数据，获取生意参谋官方搜索词导出。</div>`;
    } else if (activeTab === "root_analysis") {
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

      tableHtml = `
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
    } else if (activeTab === "se_keyword" || activeTab === "core_keyword" || activeTab === "prop_keyword") {
      const src = activeTab === "se_keyword" ? seList : activeTab === "core_keyword" ? coreList : propList;
      const filtered = q ? src.filter((r) => String(r.keyword || "").toLowerCase().includes(q)) : src;
      const sorted = sortList(filtered);
      tableHtml = `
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
    } else if (activeTab === "words") {
      const filtered = q ? words.filter((w) => String(w.word || "").toLowerCase().includes(q)) : words;
      const sorted = sortList(filtered);
      tableHtml = `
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
    } else {
      const filtered = q ? recFlat.filter((r) => String(r.word || "").toLowerCase().includes(q) || String(r.group || "").includes(q)) : recFlat;
      tableHtml = `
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
    }

    const titleSwitcherHtml = renderProductSwitcherCard({
      title: `选择关注商品（共 ${watchedList.length} 款）`,
      subtitle: "点击商品卡片切换下方「标题与选词优化」数据",
      items: watchedList,
      activeId: state.hourlyFocusItemId,
      dataAttr: "data-title-pick-item",
      actionsHtml: `<button class="btn" id="titleGotoWatchBtn">配置关注商品 (${watchedList.length})</button>`,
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

          ${tableHtml}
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
              市场（普惠版）搜索人气榜 · 日 / 近 7 天 / 近 30 天各最多 300 条（点击标题分析自动同步当日数据，已有缓存自动跳过）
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
            ${filteredRankRows.length ? `<button type="button" class="btn" id="exportMarketRankBtn">导出当前表格</button>` : ""}
            <button type="button" class="btn" id="fetchMarketRankBtn" ${!activeItem || state.marketRankSyncing ? "disabled" : ""}>${state.marketRankSyncing ? "同步中..." : (marketRank.has_data ? "重新拉取排行" : "立即拉取排行")}</button>
          </div>
        </div>
        ${marketRank.has_data ? `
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
                ${filteredRankRows.map((r) => `<tr>
                  <td class="num"><strong>${isNum(r.rank) ? fmtInt(r.rank) : "—"}</strong></td>
                  <td><strong>${esc(r.keyword)}</strong></td>
                  <td class="num">${esc(r.popularity || "—")}</td>
                  <td class="num">${isNum(r.click_rate) ? fmtPct(r.click_rate, 0) : "—"}</td>
                  <td class="num">${esc(r.pay_rate || "—")}</td>
                </tr>`).join("") || `<tr><td colspan="5" class="empty-state">${activeRankRows.length ? "暂无匹配的搜索词" : "当前周期暂无排行数据"}</td></tr>`}
              </tbody>
            </table>
          </div>
          <div class="card-sub" style="margin-top:8px;">当前展示 ${fmtInt(filteredRankRows.length)} / ${fmtInt(activeRankRows.length)} 条</div>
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
    $("titleGotoWatchBtn")?.addEventListener("click", () => switchToTab("sync"));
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
          state.titleDay = iso;
          const btn = $("fetchTitleBtn");
          if (btn) { btn.disabled = true; btn.textContent = `补全 ${iso} 中...`; }
          try {
            await postJson("/api/title/fetch", {
              shop: state.shop,
              item_id: activeItem.item_id,
              start: iso,
              end: iso,
            });
            await renderWatchedTitle();
          } catch (err) {
            alert("补全失败：" + err.message);
            await renderWatchedTitle();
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
    $("titleSearchInput")?.addEventListener("input", (e) => {
      state.titleSearch = e.target.value;
      const pos = e.target.selectionStart;
      renderWatchedTitle().then(() => {
        const el = $("titleSearchInput");
        if (el) { el.focus(); el.setSelectionRange(pos, pos); }
      });
    });
    document.querySelectorAll("th[data-title-sort]").forEach((th) => th.addEventListener("click", () => {
      const k = th.dataset.titleSort;
      if (state.titleSortKey === k) state.titleSortDir = state.titleSortDir === "desc" ? "asc" : "desc";
      else { state.titleSortKey = k; state.titleSortDir = "desc"; }
      renderWatchedTitle();
    }));
    document.querySelectorAll("tr[data-root-expand]").forEach((tr) => tr.addEventListener("click", () => {
      const rw = tr.dataset.rootExpand;
      state.titleExpandedRoot = state.titleExpandedRoot === rw ? "" : rw;
      renderWatchedTitle();
    }));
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
    $("addAnalysisRootsBtn")?.addEventListener("click", addAnalysisRoots);
    $("analysisRootsInput")?.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.isComposing) addAnalysisRoots();
    });
    document.querySelectorAll(".root-manage-remove").forEach((btn) => btn.addEventListener("click", async () => {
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

    const doFetch = async (btnEl) => {
      if (!activeItem) return;
      if (btnEl) { btnEl.disabled = true; btnEl.textContent = "下载搜索词并拉取标题中..."; }
      try {
        await postJson("/api/title/fetch", {
          shop: state.shop,
          item_id: activeItem.item_id,
          start: win.start,
          end: win.end,
        });
        await renderWatchedTitle();
      } catch (err) {
        alert("拉取标题数据失败：" + err.message);
        await renderWatchedTitle();
      }
    };
    $("fetchTitleBtn")?.addEventListener("click", (e) => doFetch(e.target));
    $("emptyFetchTitleBtn")?.addEventListener("click", (e) => doFetch(e.target));

    const runTitleAiAnalyze = async () => {
      if (!activeItem || !data.has_data || state.titleAiLoading) return;
      state.titleAiLoading = true;
      state.titleAiError = "";
      state.titleAiCollapsed = false;
      renderWatchedTitle();
      try {
        const report = await postJson("/api/title/ai_analyze", {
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
        alert("获取喂入数据失败：" + err.message);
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

    const triggerMarketRankFetch = async (forceFetch = false) => {
      if (!activeItem || state.marketRankSyncing) return;
      state.marketRankSyncing = true;
      state.marketRankError = "";
      renderWatchedTitle();
      try {
        const res = await postJson("/api/title/search_rank/fetch", {
          shop: data.shop || state.shop,
          item_id: activeItem.item_id,
          cate_id: marketRank.cate_id || undefined,
          force: forceFetch,
        });
        state.marketRankSyncing = false;
        state.marketRankError = res && res.ok === false ? (res.error || "未知错误") : "";
        if (state.tab === "watched_title") await renderWatchedTitle();
      } catch (err) {
        state.marketRankSyncing = false;
        state.marketRankError = err.message || String(err);
        if (state.tab === "watched_title") await renderWatchedTitle();
      }
    };

    $("marketRankPeriodToggle")?.querySelectorAll(".pill").forEach((btn) => btn.addEventListener("click", () => {
      state.marketRankPeriod = btn.dataset.rankPeriod;
      renderWatchedTitle();
    }));
    $("marketRankSearchInput")?.addEventListener("input", (e) => {
      state.marketRankSearch = e.target.value;
      const pos = e.target.selectionStart;
      renderWatchedTitle().then(() => {
        const el = $("marketRankSearchInput");
        if (el) { el.focus(); el.setSelectionRange(pos, pos); }
      });
    });
    $("exportMarketRankBtn")?.addEventListener("click", () => {
      const pName = rankPeriod === "day" ? "日" : rankPeriod === "recent7" ? "近7天" : "近30天";
      const safeCate = String(rankCateLabel || marketRank.cate_id || "类目").replace(/[\\/:*?"<>|\s>]+/g, "_");
      const safeDate = String(rankDateLabel || "").replace(/\s*~\s*/g, "_");
      downloadMarketRankTable(filteredRankRows, rankDateLabel, `搜索排行_${safeCate}_${pName}_${safeDate}.csv`);
    });
    $("fetchMarketRankBtn")?.addEventListener("click", () => triggerMarketRankFetch(true));
    $("emptyFetchMarketRankBtn")?.addEventListener("click", () => triggerMarketRankFetch(true));

    const autoSyncKey = `${_isoDaysAgo(0)}:${marketRank.cate_id || activeItem?.item_id || ""}`;
    if (activeItem && !marketRank.has_today_data && !state.marketRankSyncing && !state.marketRankAutoTried[autoSyncKey]) {
      state.marketRankAutoTried[autoSyncKey] = true;
      triggerMarketRankFetch(false);
    }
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
    const watchData = await api("/api/watched", { shop: state.shop });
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
    $("skuGotoWatchBtn")?.addEventListener("click", () => switchToTab("sync"));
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
      if (btnEl) { btnEl.disabled = true; btnEl.textContent = "拉取中..."; }
      try {
        await postJson("/api/sku/fetch", {
          shop: state.shop,
          item_id: activeItem.item_id,
          mode: win.mode,
          start: win.start,
          end: win.end,
        });
        await renderWatchedSku();
      } catch (err) {
        alert("拉取 SKU 失败：" + err.message);
        await renderWatchedSku();
      }
    };
    $("fetchSkuBtn")?.addEventListener("click", (e) => doFetch(e.target));
    $("emptyFetchSkuBtn")?.addEventListener("click", (e) => doFetch(e.target));
  }

  async function renderWatchedDaily() {
    const [data, watchData] = await Promise.all([
      api("/api/watched_daily", { shop: state.shop }),
      api("/api/watched", { shop: state.shop }),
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
    const linkRows = daysOpt === "all" ? allRows : allRows.slice(-Number(daysOpt));

    if (!state.dailyPaidDate || !linkRows.some((r) => r.date === state.dailyPaidDate)) {
      state.dailyPaidDate = linkRows.length ? linkRows[linkRows.length - 1].date : "";
    }
    const paidRow = linkRows.find((r) => r.date === state.dailyPaidDate)
      || (linkRows.length ? linkRows[linkRows.length - 1] : null);
    const pm = paidRow ? (paidRow.metrics || {}) : {};
    const ztcSp = Math.max(0, Number(pm.ztc_spend) || 0);
    const crwSp = Math.max(0, Number(pm.crowd_spend) || 0);
    const sitSp = Math.max(0, Number(pm.site_spend) || 0);
    const totalPaidSpend = ztcSp + crwSp + sitSp;
    const linkPayAmt = isNum(pm.pay_amt) ? Number(pm.pay_amt) : null;
    const totalFeeRatio = (linkPayAmt !== null && linkPayAmt > 0 && totalPaidSpend > 0) ? totalPaidSpend / linkPayAmt : null;
    const totalRoi = (linkPayAmt !== null && totalPaidSpend > 0) ? linkPayAmt / totalPaidSpend : null;
    const paidSlices = [
      { label: "直通车", value: ztcSp, color: "#2563eb" },
      { label: "人群推广", value: crwSp, color: "#f97316" },
      { label: "全站推广", value: sitSp, color: "#10b981" },
    ];

    const uvChartRows = linkRows.filter((r) => isNum(r.metrics?.uv)).map((r) => ({
      day: r.date.slice(5), title: r.date, val: Math.max(0, Number(r.metrics.uv) || 0),
    }));
    const spendChartRows = linkRows.filter((r) => isNum(r.metrics?.ztc_spend)).map((r) => ({
      day: r.date.slice(5), title: r.date, val: Math.max(0, Number(r.metrics.ztc_spend) || 0),
    }));

    const dailySwitcherHtml = renderProductSwitcherCard({
      title: `选择关注商品（共 ${board.length} 款）`,
      subtitle: "点击商品卡片切换下方「日报经营表」与趋势图",
      items: board,
      activeId: state.hourlyFocusItemId,
      dataAttr: "data-daily-pick-item",
      actionsHtml: `<button class="btn" id="dailyGotoWatchBtn">配置关注商品 (${watchedList.length})</button>`,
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
              <div class="card-title">关注商品 · 日报经营表 <span class="badge blue">正式日结</span></div>
              <div class="card-sub">${activeLink ? `${activeLink.watched ? "★ 关注中 · " : ""}${activeLink.alias ? `[${esc(activeLink.alias)}] ` : ""}${esc(activeLink.title)}（${esc(activeLink.item_id)}）· 每日 09:00 自动抓取，若延迟 12:00 自动补抓` : "暂无关注商品往日日结数据"}</div>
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
              <th class="num">访客</th>
              <th class="num col-group-start">支付件数</th>
              <th class="num">支付人数</th><th class="num col-rate">支付率</th>
              <th class="num col-group-start">加购</th><th class="num col-rate">加购率</th>
              <th class="num col-group-start">收藏</th><th class="num col-rate">收藏率</th>
              <th class="num col-group-start">搜索访客<span class="sub-code">商品及其他/引导</span></th>
              <th class="num">搜索成交</th><th class="num col-rate">搜索转化率</th>
              <th class="num col-group-start">费比</th>
              <th class="num">ROI</th>
            </tr></thead>
            <tbody>
              ${[...linkRows].reverse().map((r) => {
                const m = r.metrics || {};
                const { feeRatio, roi } = calcFeeAndRoi(m);
                return `<tr>
                  <td><strong>${esc(r.date)}</strong></td>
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
              }).join("") || `<tr><td colspan="15" class="empty-state">该商品暂无往日数据</td></tr>`}
            </tbody>
          </table>
        </div>

        <div style="margin-top:16px;">
          <div class="paid-header-bar">
            <div>
              <div class="card-title">付费统计 · ${esc(paidRow?.date || "—")} <span class="badge blue">正式日结</span></div>
              <div class="card-sub" style="margin-top:3px;">直通车 · 人群推广 · 全站推广（万相台口径 · 直接成交笔数 · 点击下方任意日期行切换）</div>
              <div class="card-sub" style="margin-top:2px;">付费合计 <strong>${fmtCny(totalPaidSpend, 2)}</strong> ｜ 单品成交 <strong>${fmtCny(linkPayAmt, 2)}</strong></div>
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
              ${renderDonutChart(paidSlices)}
            </div>
          </div>

          <div class="table-wrap">
            <table>
              <thead><tr>
                <th>日期</th>
                <th class="num">直通车花费</th><th class="num">直通车ROI</th><th class="num">直通车PPC</th><th class="num">直通车点击</th>
                <th class="num">直通车成交</th><th class="num">直通车转化率</th>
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
                  const m = r.metrics || {};
                  const active = paidRow && r.date === paidRow.date;
                  return `<tr class="clickable" data-daily-paid-date="${esc(r.date)}" style="${active ? "background:var(--accent-soft);" : ""}">
                    <td><strong>${esc(r.date)}</strong></td>
                    <td class="num"><strong>${fmtCny(m.ztc_spend, 2)}</strong></td>
                    <td class="num"><strong>${isNum(m.ztc_roi) ? fmtNum(m.ztc_roi, 2) : "—"}</strong></td>
                    <td class="num">${fmtCny(calcPpc(m.ztc_spend, m.ztc_clicks), 2)}</td>
                    <td class="num"><strong>${fmtInt(m.ztc_clicks)}</strong></td>
                    <td class="num"><strong>${fmtInt(m.ztc_dir_orders)}</strong></td>
                    <td class="num" style="color:var(--muted);">${fmtRate(m.ztc_dir_orders, m.ztc_clicks)}</td>
                    <td class="num"><strong>${fmtInt(m.ztc_carts)}</strong></td>
                    <td class="num" style="color:var(--muted);">${fmtRate(m.ztc_carts, m.ztc_clicks)}</td>
                    <td class="num"><strong>${fmtInt(m.ztc_collects)}</strong></td>
                    <td class="num" style="color:var(--muted);">${fmtRate(m.ztc_collects, m.ztc_clicks)}</td>
                    <td class="num"><strong>${fmtCny(m.crowd_spend, 2)}</strong></td>
                    <td class="num"><strong>${isNum(m.crowd_roi) ? fmtNum(m.crowd_roi, 2) : "—"}</strong></td>
                    <td class="num">${fmtCny(calcPpc(m.crowd_spend, m.crowd_clicks), 2)}</td>
                    <td class="num"><strong>${fmtInt(m.crowd_clicks)}</strong></td>
                    <td class="num"><strong>${fmtInt(m.crowd_dir_orders)}</strong></td>
                    <td class="num" style="color:var(--muted);">${fmtRate(m.crowd_dir_orders, m.crowd_clicks)}</td>
                    <td class="num"><strong>${fmtInt(m.crowd_carts)}</strong></td>
                    <td class="num" style="color:var(--muted);">${fmtRate(m.crowd_carts, m.crowd_clicks)}</td>
                    <td class="num"><strong>${fmtInt(m.crowd_collects)}</strong></td>
                    <td class="num" style="color:var(--muted);">${fmtRate(m.crowd_collects, m.crowd_clicks)}</td>
                    <td class="num"><strong>${fmtCny(m.site_spend, 2)}</strong></td>
                    <td class="num"><strong>${isNum(m.site_roi) ? fmtNum(m.site_roi, 2) : "—"}</strong></td>
                    <td class="num">${fmtCny(calcPpc(m.site_spend, m.site_clicks), 2)}</td>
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
          ${renderSimpleBarChart(uvChartRows, "day", "val", "单品访客", "var(--chart-1)")}
        </div>
        <div class="card">
          <div class="card-header"><div class="card-title">单品每日直通车花费趋势</div></div>
          ${renderSimpleBarChart(spendChartRows, "day", "val", "直通车花费", "var(--chart-2)")}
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
    $("dailyGotoWatchBtn")?.addEventListener("click", () => {
      state.tab = "sync";
      $("mainNav").querySelectorAll(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.tab === "sync"));
      renderActiveTab();
    });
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
      const displayRows = [...linkRows].reverse();
      const itemLabel = String(activeLink.alias || activeLink.item_id).replace(/[\\/:*?"<>|\s]+/g, "_");
      const rangeLabel = daysOpt === "all" ? `全部${linkRows.length}天` : `近${daysOpt}天`;
      const firstDate = linkRows[0]?.date || "";
      const lastDate = linkRows[linkRows.length - 1]?.date || "";
      downloadDailyTable(displayRows, `日报_${itemLabel}_${rangeLabel}_${firstDate}_${lastDate}.csv`);
    });
    $("backfillDailyBtn")?.addEventListener("click", async () => {
      try {
        const res = await postJson("/api/sync/backfill_daily", { lookback_days: 30 });
        updateSyncPill(true, res.message || "补全往日日结中...");
        renderSyncPanel({
          running: true,
          step_done: 0,
          step_total: 0,
          current_step: res.message || "正在补全往日日结...",
          logs: [],
        });
        startSyncPolling();
      } catch (err) {
        alert("启动日结补全失败：" + err.message);
      }
    });
    document.querySelectorAll("tr[data-daily-paid-date]").forEach((tr) => tr.addEventListener("click", () => {
      state.dailyPaidDate = tr.dataset.dailyPaidDate;
      renderWatchedDaily();
    }));
  }

  async function renderWatched() {
    const [data, watchData] = await Promise.all([
      api("/api/hourly", { shop: state.shop, date: state.hourlyDate, all_snapshots: state.hourlyAllSnapshots ? "1" : "0" }),
      api("/api/watched", { shop: state.shop }),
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
    const linkRows = activeLink ? activeLink.rows : [];

    const validPaidRows = linkRows.filter((r) => !r.missing);
    if (!state.hourlyPaidHour || !linkRows.some((r) => r.hour === state.hourlyPaidHour)) {
      state.hourlyPaidHour = validPaidRows.length
        ? validPaidRows[validPaidRows.length - 1].hour
        : (linkRows.length ? linkRows[linkRows.length - 1].hour : "");
    }
    const paidRow = linkRows.find((r) => r.hour === state.hourlyPaidHour)
      || (validPaidRows.length ? validPaidRows[validPaidRows.length - 1] : null);
    const pm = paidRow ? (isDelta ? paidRow.delta : paidRow.cumulative) : {};
    const ztcSp = Math.max(0, Number(pm.ztc_spend) || 0);
    const crwSp = Math.max(0, Number(pm.crowd_spend) || 0);
    const sitSp = Math.max(0, Number(pm.site_spend) || 0);
    const totalPaidSpend = ztcSp + crwSp + sitSp;
    const linkPayAmt = isNum(pm.pay_amt) ? Number(pm.pay_amt) : null;
    const totalFeeRatio = (linkPayAmt !== null && linkPayAmt > 0 && totalPaidSpend > 0) ? totalPaidSpend / linkPayAmt : null;
    const totalRoi = (linkPayAmt !== null && totalPaidSpend > 0) ? linkPayAmt / totalPaidSpend : null;
    const paidSlices = [
      { label: "直通车", value: ztcSp, color: "#2563eb" },
      { label: "人群推广", value: crwSp, color: "#f97316" },
      { label: "全站推广", value: sitSp, color: "#10b981" },
    ];

    if (!state.hourlySelectedFlow || !flowRows.some((r) => r.hour === state.hourlySelectedFlow)) {
      state.hourlySelectedFlow = flowRows.length ? flowRows[flowRows.length - 1].hour : "";
    }
    const focusFlowSeries = activeLink
      ? flowRows.filter((s) => s.items && s.items[activeLink.item_id]).map((s) => ({ ...s, ...s.items[activeLink.item_id] }))
      : [];
    const selFocusFlow = focusFlowSeries.find((r) => r.hour === state.hourlySelectedFlow)
      || (focusFlowSeries.length ? focusFlowSeries[focusFlowSeries.length - 1] : null);

    const uvChartRows = linkRows.filter((r) => isNum(isDelta ? r.delta.uv : r.cumulative.uv)).map((r) => ({
      hour: r.hour.slice(0, 2), title: `${r.hour}`, val: Math.max(0, Number(isDelta ? r.delta.uv : r.cumulative.uv) || 0),
    }));
    const spendChartRows = linkRows.filter((r) => isNum(isDelta ? r.delta.ztc_spend : r.cumulative.ztc_spend)).map((r) => ({
      hour: r.hour.slice(0, 2), title: `${r.hour}`, val: Math.max(0, Number(isDelta ? r.delta.ztc_spend : r.cumulative.ztc_spend) || 0),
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
              <div class="card-title">关注商品 · 小时经营表 <span class="badge ${isDelta ? "amber" : "blue"}">${modeLabel}</span> <span class="badge ${state.hourlyAllSnapshots ? "amber" : ""}">${state.hourlyAllSnapshots ? "全量时间粒度" : "严格整点 ≤5m"}</span></div>
              <div class="card-sub">${activeLink ? `${activeLink.watched ? "★ 关注中 · " : ""}${activeLink.alias ? `[${esc(activeLink.alias)}] ` : ""}${esc(activeLink.title)}（${esc(activeLink.item_id)}）` : "暂无关注商品数据"}</div>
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
              <th class="num">支付人数</th><th class="num col-rate">支付率</th>
              <th class="num col-group-start">加购</th><th class="num col-rate">加购率</th>
              <th class="num col-group-start">收藏</th><th class="num col-rate">收藏率</th>
              <th class="num col-group-start">搜索访客<span class="sub-code">商品及其他</span></th>
              <th class="num">搜索成交</th><th class="num col-rate">搜索转化率</th>
              <th class="num col-group-start">费比</th>
              <th class="num">ROI</th>
            </tr></thead>
            <tbody>
              ${[...linkRows].reverse().map((r) => {
                const m = isDelta ? r.delta : r.cumulative;
                const { feeRatio, roi } = calcFeeAndRoi(m);
                return `<tr${r.missing ? ` style="opacity:0.55;"` : ""}>
                  <td><strong>${esc(r.hour)}</strong>${!r.missing && isDelta && r.span_hours && r.span_hours > 1.35 ? `<span class="span-tag" title="距上一有效快照 ${r.span_hours.toFixed(1)} 小时">${r.span_hours.toFixed(1)}h</span>` : ""}</td>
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
              <div class="card-sub" style="margin-top:2px;">付费合计 <strong>${fmtCny(totalPaidSpend, 2)}</strong> ｜ 单品成交 <strong>${fmtCny(linkPayAmt, 2)}</strong></div>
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
              ${renderDonutChart(paidSlices)}
            </div>
          </div>

          <div class="table-wrap">
            <table>
              <thead><tr>
                <th>整点</th>
                <th class="num">直通车花费</th><th class="num">直通车ROI</th><th class="num">直通车PPC</th><th class="num">直通车点击</th>
                <th class="num">直通车成交</th><th class="num">直通车转化率</th>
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
                  const m = isDelta ? r.delta : r.cumulative;
                  const active = paidRow && r.hour === paidRow.hour;
                  const badZtc = isDelta && isNum(m.ztc_spend) && m.ztc_spend >= (thresholds.high_spend_zero_dir_orders ?? 80) && (!m.ztc_dir_orders);
                  const badCrw = isDelta && isNum(m.crowd_spend) && m.crowd_spend >= (thresholds.high_spend_zero_dir_orders ?? 80) && (!m.crowd_dir_orders);
                  return `<tr class="clickable" data-paid-hour="${esc(r.hour)}" style="${active ? "background:var(--accent-soft);" : ""}">
                    <td><strong>${esc(r.hour)}</strong></td>
                    <td class="num" style="${badZtc ? "color:var(--red);font-weight:800;" : ""}"><strong>${fmtCny(m.ztc_spend, 2)}</strong></td>
                    <td class="num"><strong>${isNum(m.ztc_roi) ? fmtNum(m.ztc_roi, 2) : "—"}</strong></td>
                    <td class="num">${fmtCny(calcPpc(m.ztc_spend, m.ztc_clicks), 2)}</td>
                    <td class="num"><strong>${fmtInt(m.ztc_clicks)}</strong></td>
                    <td class="num"><strong>${fmtInt(m.ztc_dir_orders)}</strong></td>
                    <td class="num" style="color:var(--muted);">${fmtRate(m.ztc_dir_orders, m.ztc_clicks)}</td>
                    <td class="num"><strong>${fmtInt(m.ztc_carts)}</strong></td>
                    <td class="num" style="color:var(--muted);">${fmtRate(m.ztc_carts, m.ztc_clicks)}</td>
                    <td class="num"><strong>${fmtInt(m.ztc_collects)}</strong></td>
                    <td class="num" style="color:var(--muted);">${fmtRate(m.ztc_collects, m.ztc_clicks)}</td>
                    <td class="num" style="${badCrw ? "color:var(--red);font-weight:800;" : ""}"><strong>${fmtCny(m.crowd_spend, 2)}</strong></td>
                    <td class="num"><strong>${isNum(m.crowd_roi) ? fmtNum(m.crowd_roi, 2) : "—"}</strong></td>
                    <td class="num">${fmtCny(calcPpc(m.crowd_spend, m.crowd_clicks), 2)}</td>
                    <td class="num"><strong>${fmtInt(m.crowd_clicks)}</strong></td>
                    <td class="num"><strong>${fmtInt(m.crowd_dir_orders)}</strong></td>
                    <td class="num" style="color:var(--muted);">${fmtRate(m.crowd_dir_orders, m.crowd_clicks)}</td>
                    <td class="num"><strong>${fmtInt(m.crowd_carts)}</strong></td>
                    <td class="num" style="color:var(--muted);">${fmtRate(m.crowd_carts, m.crowd_clicks)}</td>
                    <td class="num"><strong>${fmtInt(m.crowd_collects)}</strong></td>
                    <td class="num" style="color:var(--muted);">${fmtRate(m.crowd_collects, m.crowd_clicks)}</td>
                    <td class="num">${fmtCny(m.site_spend, 2)}</td>
                    <td class="num">${isNum(m.site_roi) ? fmtNum(m.site_roi, 2) : "—"}</td>
                    <td class="num">${fmtCny(calcPpc(m.site_spend, m.site_clicks), 2)}</td>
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
            ${renderSimpleBarChart(uvChartRows, "hour", "val", `${modeLabel}访客`, "var(--chart-1)")}
          </div>
          <div>
            <div class="card-sub" style="margin-bottom:6px;">每整点${modeLabel}直通车花费</div>
            ${renderSimpleBarChart(spendChartRows, "hour", "val", `${modeLabel}直通车花费`, "var(--chart-2)")}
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
    $("gotoSyncWatchBtn")?.addEventListener("click", () => {
      state.tab = "sync";
      $("mainNav").querySelectorAll(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.tab === "sync"));
      renderActiveTab();
    });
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
  }

  async function renderSyncCenter() {
    const [jobsData, statusData, watchData] = await Promise.all([
      api("/api/jobs"),
      api("/api/sync/status"),
      api("/api/watched", { shop: state.shop }),
    ]);
    const jobs = jobsData.jobs || [];
    const caps = jobsData.capabilities || [];
    const scheduler = jobsData.scheduler || {};
    const runs = statusData.runs || [];
    const watchedList = watchData.items || [];
    const candidates = watchData.candidates || [];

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

    const estimateSecondsPerLink = (job) => {
      const itemCnt = job.target_mode === "watched"
        ? Math.max(1, watchedList.length)
        : (job.target_mode === "custom" ? Math.max(1, (job.custom_items || "").split(",").filter((x) => x.trim()).length) : 1);
      let totalSec = 0;
      for (const cid of (job.capabilities || [])) {
        const c = capById[cid];
        if (!c) continue;
        totalSec += (c.scope === "per_item" ? itemCnt : 1) * Number(c.est_seconds || 1.5);
      }
      return Math.max(1, Math.round(totalSec / itemCnt));
    };

    const targetLabel = (job) => {
      if (job.target_mode === "watched") return `全部关注商品（${watchedList.length} 款）`;
      if (job.target_mode === "custom") {
        const ids = (job.custom_items || "").split(",").map((x) => x.trim()).filter(Boolean);
        return `指定商品（${ids.length} 款）`;
      }
      return "全店";
    };

    const renderJobCard = (job) => {
      const isHourly = !!job.schedule_hourly;
      const last = lastRunByJob[job.job_id];
      const estPerLink = estimateSecondsPerLink(job);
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
        <div class="sync-task-card ${isHourly ? "auto-hourly" : "manual"}">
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
              <span class="sync-meta-val">${esc(targetLabel(job))} · 约 ${estPerLink} 秒/链接</span>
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

    $("viewRoot").innerHTML = `
      <div class="card">
        <div class="card-header">
          <div>
            <div class="card-title">关注商品 · 自动定时采集任务</div>
            <div class="card-sub">仅展示按时间自动运行的任务；SKU、标题词根等按需数据请在对应页面点击按钮拉取</div>
          </div>
          <div class="toolbar">
            ${scheduler.hourly_builtin_enabled
              ? `<span class="badge green">自动整点调度已开启</span>`
              : scheduler.hourly_scheduler_source === "launchd"
                ? `<span class="badge green">系统 launchd 整点调度已启用</span>`
                : `<span class="badge">整点调度已手动关闭</span>`}
            <button class="btn" id="openNewJobBtn">+ 新建定时任务</button>
            <button class="btn btn-primary" id="syncWatchedNowBtn">立即采集关注商品</button>
          </div>
        </div>

        <div class="sync-watch-chips">
          <span class="muted">当前关注商品（${watchedList.length} 款）：</span>
          ${watchedList.length
            ? watchedList.map((w) => `
                <span class="sync-watch-chip" title="${esc(w.title)}">
                  <span>${esc(w.alias || (w.title || w.item_id).slice(0, 14))}</span>
                  <span class="sync-watch-chip-id">${esc(w.item_id)}</span>
                </span>`).join("")
            : `<span class="muted">暂未添加关注商品，请在下方添加</span>`}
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

      <div class="card hidden" id="jobEditorCard">
        <div class="card-header">
          <div>
            <div class="card-title" id="jobFormTitle">新建自定义采集任务</div>
            <div class="card-sub">自由组合下方只读 API 采集能力；勾选「参与整点自动调度」后会随每小时整点自动执行</div>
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

      <div class="card">
        <div class="card-header">
          <div>
            <div class="card-title">关注商品配置（当前 ${watchedList.length} 款）</div>
            <div class="card-sub">在这里增删关注商品或修改备注，上方所有「关注商品」采集任务会自动同步生效</div>
          </div>
        </div>
        <div class="toolbar" style="margin-bottom:12px;">
          <select class="select" id="watchCandidateSel" style="max-width:280px;">
            <option value="">从本店商品快速选择...</option>
            ${candidates.map((c) => `<option value="${esc(c.item_id)}">[${esc(c.state || "")}] ${esc((c.title || c.item_id).slice(0, 24))} (${esc(c.item_id)})</option>`).join("")}
          </select>
          <input class="input" id="watchItemIdInput" placeholder="或手动输入商品 ID" style="width:170px;" />
          <input class="input" id="watchAliasInput" placeholder="备注（可选，如 188主推）" style="width:170px;" />
          <button class="btn btn-primary" id="watchAddBtn">添加关注商品</button>
        </div>
        <div class="table-wrap" style="max-height:240px;">
          <table>
            <thead><tr><th>主图</th><th>商品 ID</th><th>备注</th><th>商品标题</th><th>主档状态</th><th>添加时间</th><th class="num">操作</th></tr></thead>
            <tbody>
              ${watchedList.map((w) => `<tr>
                <td>${w.pict_url ? `<img class="item-thumb" src="${esc(w.pict_url)}" referrerpolicy="no-referrer" alt="" />` : `<span class="badge">无图</span>`}</td>
                <td><strong>${esc(w.item_id)}</strong></td>
                <td>
                  <div style="display:flex;align-items:center;gap:6px;">
                    <input class="input" data-alias-input="${esc(w.item_id)}" value="${esc(w.alias || "")}" placeholder="填写备注" style="width:130px;padding:4px 8px;" />
                    <button class="btn" data-save-alias="${esc(w.item_id)}" style="padding:4px 8px;">保存</button>
                  </div>
                </td>
                <td><span class="cell-title" title="${esc(w.title)}">${esc(w.title)}</span></td>
                <td><span class="badge ${w.qn_state === "出售中" ? "green" : ""}">${esc(w.qn_state || "—")}</span></td>
                <td>${esc(shortTs(w.added_at))}</td>
                <td class="num"><button class="btn" data-remove-watch="${esc(w.item_id)}">移除</button></td>
              </tr>`).join("") || `<tr><td colspan="7" class="empty-state">暂无关注商品，请在上方添加</td></tr>`}
            </tbody>
          </table>
        </div>
      </div>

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
        $("jobFormTitle").textContent = "新建定时采集任务";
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
    $("syncWatchedNowBtn")?.addEventListener("click", () => triggerSync("watched_hourly"));
    $("syncBackfillDailyBtn")?.addEventListener("click", async () => {
      try {
        const res = await postJson("/api/sync/backfill_daily", { lookback_days: 30 });
        updateSyncPill(true, res.message || "补全往日日结中...");
        renderSyncPanel({
          running: true,
          step_done: 0,
          step_total: 0,
          current_step: res.message || "正在补全往日日结...",
          logs: [],
        });
        startSyncPolling();
      } catch (err) {
        alert("触发补全失败：" + err.message);
      }
    });
    document.querySelectorAll("button[data-jump-tab]").forEach((btn) => btn.addEventListener("click", () => {
      const tab = btn.dataset.jumpTab;
      if (tab) {
        document.querySelector(`.nav-item[data-tab="${tab}"]`)?.click();
      }
    }));

    $("watchCandidateSel")?.addEventListener("change", (e) => { if (e.target.value && $("watchItemIdInput")) $("watchItemIdInput").value = e.target.value; });
    $("watchAddBtn")?.addEventListener("click", async () => {
      const btn = $("watchAddBtn");
      const iid = ($("watchItemIdInput")?.value || "").trim();
      const alias = ($("watchAliasInput")?.value || "").trim();
      if (!iid) return alert("请输入或选择商品 ID");
      btn.disabled = true;
      btn.textContent = "校验商品ID中...";
      try {
        const res = await postJson("/api/watched", { action: "add", shop: state.shop, item_id: iid, alias });
        if (!state.shop && res?.added?.shop) state.shop = res.added.shop;
        state.hourlyFocusItemId = iid;
        await renderSyncCenter();
      } catch (err) {
        alert(err.message);
        btn.disabled = false;
        btn.textContent = "添加关注商品";
      }
    });
    document.querySelectorAll("button[data-save-alias]").forEach((btn) => btn.addEventListener("click", async () => {
      const iid = btn.dataset.saveAlias;
      const input = document.querySelector(`input[data-alias-input="${iid}"]`);
      const alias = (input?.value || "").trim();
      btn.disabled = true;
      btn.textContent = "保存中...";
      try {
        await postJson("/api/watched", { action: "update_alias", shop: state.shop, item_id: iid, alias });
        renderSyncCenter();
      } catch (err) {
        alert(err.message);
        btn.disabled = false;
        btn.textContent = "保存";
      }
    }));
    document.querySelectorAll("input[data-alias-input]").forEach((inp) => inp.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        document.querySelector(`button[data-save-alias="${inp.dataset.aliasInput}"]`)?.click();
      }
    }));
    document.querySelectorAll("button[data-remove-watch]").forEach((btn) => btn.addEventListener("click", async () => {
      await postJson("/api/watched", { action: "remove", shop: state.shop, item_id: btn.dataset.removeWatch });
      renderSyncCenter();
    }));

    document.querySelectorAll("button[data-run-job]").forEach((btn) => btn.addEventListener("click", () => triggerSync(btn.dataset.runJob)));
    document.querySelectorAll("button[data-del-job]").forEach((btn) => btn.addEventListener("click", async () => {
      if (!confirm("确认删除该采集任务？")) return;
      await postJson("/api/jobs", { action: "delete", job_id: btn.dataset.delJob });
      renderSyncCenter();
    }));
    document.querySelectorAll("button[data-edit-job]").forEach((btn) => btn.addEventListener("click", () => {
      const j = jobs.find((x) => x.job_id === btn.dataset.editJob);
      if (j) openEditor(j);
    }));
    $("saveJobBtn").addEventListener("click", async () => {
      const selectedCaps = [...$("capCheckboxGrid").querySelectorAll("input[type=checkbox]:checked")].map((cb) => cb.value);
      try {
        await postJson("/api/jobs", {
          job_id: $("jobIdInput").value.trim() || undefined,
          name: $("jobNameInput").value.trim(),
          target_mode: $("jobTargetMode").value,
          custom_items: $("jobCustomItems").value.trim(),
          schedule_hourly: $("jobSchedCheck").checked,
          capabilities: selectedCaps,
        });
        renderSyncCenter();
      } catch (err) { alert(err.message); }
    });
    $("reloadRunsBtn").addEventListener("click", renderSyncCenter);
  }

  async function renderOverview() {
    const data = await api("/api/overview", { shop: state.shop, start: state.start, end: state.end });
    const s = data.summary || {}, p = data.previous_summary || {};
    const maxChan = Math.max(...(data.channels || []).map((c) => Number(c.spend) || 0), 1);
    $("viewRoot").innerHTML = `
      <div class="kpi-grid">
        <div class="kpi-card"><div class="kpi-label"><span>全店支付额</span>${fmtDelta(s.revenue, p.revenue)}</div><div class="kpi-value">${fmtCny(s.revenue, 0)}</div><div class="kpi-sub">${s.days || 0} 天</div></div>
        <div class="kpi-card"><div class="kpi-label"><span>万相台总花费</span>${fmtDelta(s.ad_spend, p.ad_spend)}</div><div class="kpi-value">${fmtCny(s.ad_spend, 0)}</div><div class="kpi-sub">费比 ${fmtPct(s.ad_ratio, 1)}</div></div>
        <div class="kpi-card"><div class="kpi-label"><span>综合 ROAS</span>${fmtDelta(s.roas, p.roas)}</div><div class="kpi-value">${isNum(s.roas) ? fmtNum(s.roas, 2) + "x" : "—"}</div><div class="kpi-sub">全店支付 ÷ 总花费</div></div>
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
                <td class="num">${isNum(r.ad_roi) ? fmtNum(r.ad_roi, 2) : "—"}</td>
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
                <td class="num">${isNum(r.roi) ? fmtNum(r.roi, 2) : "—"}</td>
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

  function updateAuthConnections(connections) {
    const warning = $("authNavWarning");
    const failures = Object.values(connections).filter((connection) => !connection.ok);
    warning.classList.toggle("hidden", !failures.length);
    warning.title = failures.map((connection) => connection.summary).join("；");

    for (const platform of ["alimama", "sycm"]) {
      const connection = connections[platform];
      const card = $(`authConnection-${platform}`);
      if (!card) continue;
      const badge = card.querySelector(".badge");
      const badgeText = connection ? (connection.ok ? "已连通" : "异常") : "未检测";
      if (badge.textContent !== badgeText) badge.textContent = badgeText;
      badge.classList.toggle("green", connection?.ok === true);
      badge.classList.toggle("red", connection?.ok === false);
      const summary = card.querySelector(".kpi-value");
      const summaryText = connection?.summary || "尚未检测";
      if (summary.textContent !== summaryText) summary.textContent = summaryText;
      const detail = card.querySelector(".kpi-sub");
      const source = connection?.source === "collection" ? "采集结果" : "手动检测";
      const detailText = connection ? `${source} · ${shortTs(connection.checked_at)}` : "";
      if (detail.textContent !== detailText) detail.textContent = detailText;
    }
  }

  async function refreshAuthConnections() {
    try {
      const info = await api("/api/auth/status");
      updateAuthConnections(info.connections || {});
    } catch {
      // Keep the last known account state when the dashboard server is unreachable.
    }
  }

  async function renderAuth(managedBrowserOverride = null) {
    const info = await api("/api/auth/config");
    const cfg = info.config || {};
    const last = info.last_check || null;
    const builtinBrowser = info.builtin_browser || {};
    const mb = managedBrowserOverride || info.managed_browser || {};
    const mbCfg = mb.config || {};
    const builtinBrowserUrl = resolveBuiltinBrowserUrl(builtinBrowser);
    const autoBuiltinBrowserUrl = resolveBuiltinBrowserUrl(builtinBrowser, true);
    const alimamaLoginHref = builtinBrowserUrl || "https://one.alimama.com";
    const sycmLoginHref = builtinBrowserUrl || "https://sycm.taobao.com";

    const mbBadge = mb.running
      ? (mb.visible
        ? `<span class="badge amber">登录窗口已显示${mb.pid ? ` · PID ${esc(mb.pid)}` : ""}</span>`
        : `<span class="badge green">后台隐身运行中${mb.pid ? ` · PID ${esc(mb.pid)}` : ""}</span>`)
      : (mbCfg.enabled
        ? (mbCfg.idle_release
          ? `<span class="badge">省内存待命 · 采集自动唤醒</span>`
          : `<span class="badge amber">已启用 · 未启动</span>`)
        : `<span class="badge">未启用</span>`);
    const mbExtBadge = mb.extension_installed
      ? (mb.extension_enabled
        ? `<span class="badge green">已安装${mb.extension_version ? ` v${esc(mb.extension_version)}` : ""}</span>`
        : `<span class="badge amber">已安装但被停用</span>`)
      : `<span class="badge amber">未安装（首次需加载一次）</span>`;
    const mbBrowserLabel = mb.resolved_browser === "edge"
      ? "Microsoft Edge"
      : (mb.resolved_browser === "chrome" ? "Google Chrome" : (mb.resolved_binary || "未检测到浏览器"));

    $("viewRoot").innerHTML = `
      <div class="card">
        <div class="card-header">
          <div>
            <div class="card-title">一键账号 &amp; Cookies 连接检测</div>
            <div class="card-sub">账号状态随采集结果自动更新${builtinBrowserUrl ? ` · NAS 内置浏览器：${esc(builtinBrowserUrl)}` : ""}</div>
          </div>
          <div class="toolbar">
            <a class="btn" href="${esc(alimamaLoginHref)}" target="_blank" rel="noreferrer"${builtinBrowserUrl ? ` title="在 NAS 内置浏览器中登录万相台 (${esc(builtinBrowserUrl)})"` : ""}>打开万相台登录</a>
            <a class="btn" href="${esc(sycmLoginHref)}" target="_blank" rel="noreferrer"${builtinBrowserUrl ? ` title="在 NAS 内置浏览器中登录生意参谋 (${esc(builtinBrowserUrl)})"` : ""}>打开生意参谋登录</a>
            <button class="btn btn-primary" id="runAuthCheckBtn">一键检测登录态 / Cookies</button>
          </div>
        </div>

        <div class="kpi-grid">
          <div class="kpi-card">
            <div class="kpi-label"><span>最近检测到的浏览器账号</span>${last?.current_account ? `<span class="badge green">已识别</span>` : `<span class="badge">待检测</span>`}</div>
            <div class="kpi-value" style="font-size:17px;">${esc(last?.current_account || "点击右上角一键检测")}</div>
            <div class="kpi-sub">取数模式：${esc(cfg.mode || "extension")}</div>
          </div>
          ${[["alimama", "万相台"], ["sycm", "生意参谋"]].map(([platform, label]) => `
            <div class="kpi-card" id="authConnection-${platform}" aria-live="polite">
              <div class="kpi-label"><span>${label}</span><span class="badge"></span></div>
              <div class="kpi-value" style="font-size:16px;"></div>
              <div class="kpi-sub"></div>
            </div>`).join("")}
        </div>
      </div>

      <div class="card" id="managedBrowserCard">
        <div class="card-header">
          <div>
            <div class="card-title" style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
              <span>免开日常浏览器 · 专用后台浏览器</span>
              ${mbBadge}
            </div>
            <div class="card-sub">
              使用独立 Edge/Chrome 目录后台隐身运行，与日常浏览器彻底隔离（不占任务栏，随便关自己浏览器也不断采；热更新自动保留登录态）
            </div>
          </div>
          <div class="toolbar">
            <button class="btn ${!mb.extension_installed || !mb.running ? "btn-primary" : ""}" id="mbShowBtn">${mb.extension_installed ? "弹出登录窗口" : "打开首次配置窗口"}</button>
            ${mb.running ? `<button class="btn btn-primary" id="mbHideBtn">隐藏到后台${mbCfg.enabled ? "" : "并启用"}</button>` : ""}
            ${!mb.running && mb.extension_installed ? `<button class="btn" id="mbStartHiddenBtn">后台隐身启动</button>` : ""}
            ${mb.running ? `<button class="btn" id="mbStopBtn">优雅关闭</button>` : ""}
            <button class="btn" id="mbRefreshBtn">刷新状态</button>
          </div>
        </div>

        <div class="kpi-grid" style="margin-bottom:12px;">
          <div class="kpi-card">
            <div class="kpi-label"><span>专用浏览器内核</span><span class="badge">${mb.supported ? "Windows 隐身支持" : esc(mb.platform || "桌面端")}</span></div>
            <div class="kpi-value" style="font-size:15px;">${esc(mbBrowserLabel)}</div>
            <div class="kpi-sub" title="${esc(mb.profile_dir || "")}">独立目录：data/browser-profile${mb.memory_mb != null ? ` · 约 ${esc(mb.memory_mb)} MB` : ""}</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label"><span>专用目录取数桥插件</span>${mbExtBadge}</div>
            <div class="kpi-value" style="font-size:15px;">${mb.extension_installed ? (mb.extension_enabled ? "已就绪" : "请启用扩展") : "待首次加载"}</div>
            <div class="kpi-sub">
              <button type="button" class="btn" id="mbCopyExtPathBtn" style="padding:2px 8px;font-size:12px;">复制插件目录路径</button>
            </div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label"><span>专属实例绑定（防多浏览器冲突）</span>${mb.effective_binding ? `<span class="badge green">已绑定</span>` : `<span class="badge">自动匹配</span>`}</div>
            <div class="kpi-value" style="font-size:15px;">${esc(mb.effective_binding || "尚未识别")}</div>
            <div class="kpi-sub">
              <button type="button" class="btn" id="mbBindBtn" style="padding:2px 8px;font-size:12px;">重新识别绑定</button>
            </div>
          </div>
        </div>

        <div class="grid-2" style="gap:12px;">
          <div style="display:flex;flex-direction:column;gap:8px;">
            <label style="display:flex;align-items:center;gap:8px;font-size:13px;cursor:pointer;">
              <input type="checkbox" id="mbEnabledChk" ${mbCfg.enabled ? "checked" : ""} />
              <span><strong>启用专用后台浏览器接管采集</strong>（采集/检测前自动唤醒并绑定专用实例）</span>
            </label>
            <label style="display:flex;align-items:center;gap:8px;font-size:13px;cursor:pointer;">
              <input type="checkbox" id="mbAutoStartChk" ${mbCfg.auto_start !== false ? "checked" : ""} />
              <span>随喵助理启动自动隐身运行（仅后台常驻模式生效）</span>
            </label>
            <label class="card-sub">运行策略
              <select class="select" id="mbIdleModeSel" style="width:100%;margin-top:4px;">
                <option value="resident" ${!mbCfg.idle_release ? "selected" : ""}>后台常驻（默认推荐 · 约 100~200MB，秒连采集，登录态最稳）</option>
                <option value="ondemand" ${mbCfg.idle_release ? "selected" : ""}>省内存按需模式（闲置自动优雅关闭，下次采集前自动隐身唤醒）</option>
              </select>
            </label>
            <div id="mbIdleMinWrap" style="display:${mbCfg.idle_release ? "flex" : "none"};align-items:center;gap:8px;font-size:13px;">
              <span>闲置释放阈值（分钟）：</span>
              <input class="input" id="mbIdleMinInput" type="number" min="3" max="120" value="${esc(mbCfg.idle_minutes || 10)}" style="width:90px;" />
              <span class="card-sub">整点计划任务前 3 分钟内不会关闭</span>
            </div>
          </div>
          <div style="display:flex;flex-direction:column;gap:8px;">
            <label class="card-sub">浏览器选择
              <select class="select" id="mbBrowserSel" style="width:100%;margin-top:4px;">
                <option value="auto" ${(mbCfg.browser || "auto") === "auto" ? "selected" : ""}>自动（Windows 优先系统自带 Edge，其次 Chrome）</option>
                <option value="edge" ${mbCfg.browser === "edge" ? "selected" : ""}>Microsoft Edge</option>
                <option value="chrome" ${mbCfg.browser === "chrome" ? "selected" : ""}>Google Chrome</option>
                <option value="custom" ${mbCfg.browser === "custom" ? "selected" : ""}>自定义浏览器路径</option>
              </select>
            </label>
            <div id="mbCustomPathWrap" style="display:${mbCfg.browser === "custom" || mbCfg.binary_path ? "block" : "none"};">
              <label class="card-sub">浏览器可执行文件路径
                <input class="input" id="mbBinaryInput" style="width:100%;margin-top:4px;" value="${esc(mbCfg.binary_path || "")}" placeholder="如 C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe" />
              </label>
            </div>
            <div class="toolbar" style="margin-top:4px;">
              <button class="btn btn-primary" id="mbSaveBtn">保存后台浏览器设置</button>
              <span class="card-sub" id="mbStatusHint">${mb.last_error ? esc(mb.last_error) : ""}</span>
            </div>
          </div>
        </div>

        <details style="margin-top:10px;" ${!mb.extension_installed ? "open" : ""}>
          <summary style="cursor:pointer;font-size:13px;font-weight:600;">首次配置只需 1 分钟（之后即可彻底关掉日常浏览器）</summary>
          <div class="code-block" style="margin-top:8px;">1. 点击上方「打开首次配置窗口」，会弹出独立的专用 Edge/Chrome 窗口（已自动开启开发人员模式）。
2. 在扩展页点击「加载解压缩的扩展」，选择目录：
   ${esc(mb.extension_path || info.extension_path || "")}
   然后在旁边已自动打开的标签页登录「万相台」与「生意参谋」。
3. 登录完成后，不要点浏览器右上角 × 关闭，回到这里点「隐藏到后台并启用」——窗口会立刻从桌面和任务栏隐藏，定时采集照常全自动运行！
   （以后若收到登录过期提示，点「弹出登录窗口」扫一次码再点「隐藏到后台」即可，全程不重启进程、不掉登录。）</div>
        </details>
      </div>

      <div class="grid-2">
        <div class="card">
          <div class="card-header">
            <div>
              <div class="card-title">快捷读取 / 配置取数通道</div>
              <div class="card-sub">保存后立即作用于「立即采集」和整点自动调度</div>
            </div>
          </div>
          <div style="display:flex;flex-direction:column;gap:10px;">
            <label class="card-sub">取数方式
              <select class="select" id="authModeSel" style="width:100%;margin-top:4px;">
                <option value="extension" ${cfg.mode === "extension" ? "selected" : ""}>取数桥插件（推荐 · 最稳，支持 Ego Lite / Chrome / Windows）</option>
                <option value="cookies" ${cfg.mode === "cookies" ? "selected" : ""}>Mac 直读系统 Chrome Cookies（无需插件，需在 Chrome 登录）</option>
                <option value="auto" ${cfg.mode === "auto" ? "selected" : ""}>自动模式（优先插件，未连接时回退 Chrome Cookies）</option>
              </select>
            </label>
            <label class="card-sub">取数桥扩展 ID（留空则自动连当前活跃插件）
              <input class="input" id="authExtInput" style="width:100%;margin-top:4px;" value="${esc(cfg.extension_id || "")}" placeholder="32位小写扩展 ID，留空则自动匹配" />
            </label>
            <label class="card-sub">默认账号名（多账号切换时填写，单账号可留空）
              <input class="input" id="authAccInput" style="width:100%;margin-top:4px;" value="${esc(cfg.account || "")}" placeholder="可选，如 店铺主号" />
            </label>
            ${(builtinBrowser.enabled || cfg.browser_url) ? `
            <label class="card-sub">NAS 内置浏览器地址（留空则自动使用 ${esc(autoBuiltinBrowserUrl || "https://<当前主机>:4321/")}）
              <input class="input" id="authBrowserUrlInput" style="width:100%;margin-top:4px;" value="${esc(cfg.browser_url || "")}" placeholder="${esc(autoBuiltinBrowserUrl || "https://<NAS_IP>:4321/")}" />
            </label>` : ""}
            <div class="toolbar">
              <button class="btn btn-primary" id="saveAuthCfgBtn">保存配置</button>
              <button class="btn" id="saveAndCheckBtn">保存并立即检测</button>
            </div>
          </div>
        </div>

        <div class="card">
          <div class="card-header">
            <div>
              <div class="card-title">快捷账号保存 / 切换（取数桥插件）</div>
              <div class="card-sub">首次使用可把当前浏览器已登录账号存一个名字，方便后续多店切换</div>
            </div>
          </div>
          <div class="toolbar" style="margin-bottom:10px;">
            <input class="input" id="saveAccNameInput" placeholder="给当前登录账号起个名字" style="flex:1;" />
            <button class="btn btn-primary" id="saveCurrentAccBtn">保存当前登录账号</button>
          </div>
          ${(last?.saved_accounts || []).length ? `
            <div class="table-wrap" style="max-height:150px;">
              <table>
                <thead><tr><th>已存账号名</th><th class="num">操作</th></tr></thead>
                <tbody>${last.saved_accounts.map((a) => `<tr><td><strong>${esc(a.name)}</strong><span class="sub-code">${esc(a.raw)}</span></td><td class="num"><button class="btn" data-use-acc="${esc(a.name)}">切换使用</button></td></tr>`).join("")}</tbody>
              </table>
            </div>` : `<div class="card-sub" style="margin-bottom:10px;">插件中暂未保存命名账号（单店使用直接保持当前登录即可）。</div>`}
          <div class="code-block" style="margin-top:10px;">首次使用 3 步引导：
1. 在 Chrome / Ego Lite 打开扩展页加载取数桥目录：
   ${esc(info.extension_path || "")}
2. ${builtinBrowserUrl ? `在 NAS 内置浏览器 (${esc(builtinBrowserUrl)}) 登录万相台 (one.alimama.com) 和生意参谋 (sycm.taobao.com)` : "在同一浏览器登录万相台 (one.alimama.com) 和生意参谋 (sycm.taobao.com)"}
3. 点击上方「一键检测登录态 / Cookies」，两项变绿即可开始整点采集！</div>
        </div>
      </div>

      ${last ? `<details class="card">
        <summary style="cursor:pointer;font-weight:600;font-size:13px;">查看最近一次检测详情（已脱敏）</summary>
        <div class="grid-2" style="margin-top:10px;">
          <div><div class="card-sub" style="margin-bottom:4px;">万相台检测日志</div><div class="code-block">${esc(last.alimama?.detail || "—")}</div></div>
          <div><div class="card-sub" style="margin-bottom:4px;">生意参谋检测日志</div><div class="code-block">${esc(last.sycm?.detail || "—")}</div></div>
        </div>
      </details>` : ""}`;

    updateAuthConnections(info.connections || {});

    const doCheck = async () => {
      const btn = $("runAuthCheckBtn");
      if (btn) { btn.disabled = true; btn.textContent = "检测中（约5~15秒）..."; }
      try {
        await postJson("/api/auth/check", {});
        await renderAuth();
      } catch (err) {
        alert("检测失败：" + err.message);
        if (btn) { btn.disabled = false; btn.textContent = "一键检测登录态 / Cookies"; }
      }
    };
    const doSave = async () => {
      const browserUrlEl = $("authBrowserUrlInput");
      await postJson("/api/auth/config", {
        mode: $("authModeSel").value,
        extension_id: $("authExtInput").value.trim(),
        account: $("authAccInput").value.trim(),
        ...(browserUrlEl ? { browser_url: browserUrlEl.value.trim() } : {}),
      });
    };
    $("runAuthCheckBtn").addEventListener("click", doCheck);
    $("saveAuthCfgBtn").addEventListener("click", async () => { await doSave(); alert("取数通道配置已保存"); renderAuth(); });
    $("saveAndCheckBtn").addEventListener("click", async () => { await doSave(); await doCheck(); });
    $("saveCurrentAccBtn").addEventListener("click", async () => {
      const name = $("saveAccNameInput").value.trim();
      if (!name) return alert("请先输入账号名称");
      const r = await postJson("/api/auth/account", { action: "save", name });
      alert(r.ok ? `已保存账号：${name}` : `保存失败：${r.output}`);
      await doCheck();
    });
    document.querySelectorAll("button[data-use-acc]").forEach((btn) => btn.addEventListener("click", async () => {
      const name = btn.dataset.useAcc;
      const r = await postJson("/api/auth/account", { action: "use", name });
      alert(r.ok ? `已切换到账号：${name}` : `切换失败：${r.output}`);
      await doCheck();
    }));

    // Dedicated managed background browser controls
    $("mbIdleModeSel")?.addEventListener("change", (e) => {
      const wrap = $("mbIdleMinWrap");
      if (wrap) wrap.style.display = e.target.value === "ondemand" ? "flex" : "none";
    });
    $("mbBrowserSel")?.addEventListener("change", (e) => {
      const wrap = $("mbCustomPathWrap");
      if (wrap) wrap.style.display = e.target.value === "custom" ? "block" : "none";
    });
    $("mbCopyExtPathBtn")?.addEventListener("click", async (e) => {
      const p = mb.extension_path || info.extension_path || "";
      if (!p) return;
      try {
        await navigator.clipboard.writeText(p);
        const btn = e.currentTarget;
        const old = btn.textContent;
        btn.textContent = "已复制路径 ✓";
        setTimeout(() => { btn.textContent = old; }, 1600);
      } catch {
        prompt("请手动复制插件目录路径：", p);
      }
    });
    const runMbAction = async (payload, btnEl, busyLabel) => {
      const old = btnEl?.textContent;
      if (btnEl) { btnEl.disabled = true; btnEl.textContent = busyLabel; }
      try {
        const res = await postJson("/api/browser/action", payload);
        if (res.message) {
          const hint = $("mbStatusHint");
          if (hint) hint.textContent = res.message;
        }
        await renderAuth();
      } catch (err) {
        alert("操作失败：" + err.message);
        if (btnEl) { btnEl.disabled = false; btnEl.textContent = old; }
      }
    };
    $("mbShowBtn")?.addEventListener("click", (e) => runMbAction({ action: mb.extension_installed ? "show" : "setup" }, e.currentTarget, "正在打开窗口..."));
    $("mbHideBtn")?.addEventListener("click", (e) => runMbAction({ action: "hide", enable: !mbCfg.enabled }, e.currentTarget, "正在隐藏..."));
    $("mbStartHiddenBtn")?.addEventListener("click", (e) => runMbAction({ action: "start_hidden" }, e.currentTarget, "正在隐身启动..."));
    $("mbStopBtn")?.addEventListener("click", (e) => runMbAction({ action: "stop" }, e.currentTarget, "正在优雅关闭..."));
    $("mbBindBtn")?.addEventListener("click", (e) => runMbAction({ action: "refresh_binding" }, e.currentTarget, "识别中..."));
    $("mbRefreshBtn")?.addEventListener("click", async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      btn.textContent = "刷新中...";
      try {
        const st = await api("/api/browser/status?memory=1");
        await renderAuth(st);
      } catch (err) {
        alert("刷新失败：" + err.message);
        btn.disabled = false;
        btn.textContent = "刷新状态";
      }
    });
    $("mbSaveBtn")?.addEventListener("click", async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      btn.textContent = "保存中...";
      try {
        const enabled = Boolean($("mbEnabledChk")?.checked);
        const auto_start = Boolean($("mbAutoStartChk")?.checked);
        const idle_release = ($("mbIdleModeSel")?.value === "ondemand");
        const idle_minutes = Number($("mbIdleMinInput")?.value || 10);
        const browserSel = $("mbBrowserSel")?.value || "auto";
        const binary_path = ($("mbBinaryInput")?.value || "").trim();
        await postJson("/api/browser/config", {
          enabled,
          auto_start,
          idle_release,
          idle_minutes,
          browser: browserSel,
          binary_path: browserSel === "custom" ? binary_path : "",
          start_now: enabled && !idle_release,
        });
        alert("专用后台浏览器设置已保存");
        await renderAuth();
      } catch (err) {
        alert("保存失败：" + err.message);
        btn.disabled = false;
        btn.textContent = "保存后台浏览器设置";
      }
    });
  }

  async function renderNotify() {
    const info = await api("/api/notify/config");
    const cfg = info.config || {};
    const hr = cfg.hourly_report || {};
    const instances = Array.isArray(cfg.channel_instances) ? [...cfg.channel_instances] : [];
    const scenesMeta = info.scenes_meta || [];
    const last = info.last_result;

    const CHANNEL_ICONS = { bark: "🔔", feishu: "✈️", dingtalk: "⚡" };
    const SCENE_ICONS = {
      hourly_report: "📊",
      daily_summary: "📅",
      hourly_alert: "🚨",
      sync_failure: "⚠️",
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
                <span class="notify-ch-icon bark">🔔</span>
                <div class="notify-scene-info">
                  <div class="notify-scene-title">Bark</div>
                  <div class="notify-scene-sub">iPhone / Mac 秒级弹窗，支持官方与自建服务端</div>
                </div>
                <span class="notify-scene-arrow">›</span>
              </button>
              <button type="button" class="notify-scene-card" data-add-type="feishu">
                <span class="notify-ch-icon feishu">✈️</span>
                <div class="notify-scene-info">
                  <div class="notify-scene-title">飞书</div>
                  <div class="notify-scene-sub">自建应用私聊直推 / 群机器人 Webhook（安卓必达）</div>
                </div>
                <span class="notify-scene-arrow">›</span>
              </button>
              <button type="button" class="notify-scene-card" data-add-type="dingtalk">
                <span class="notify-ch-icon dingtalk">⚡</span>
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
          openChannelEditModal({
            id: `${t}_${Date.now().toString(36)}`,
            name: defaults.name,
            type: t,
            enabled: true,
            scenes: scenesMeta.map((s) => s.id),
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
        const prev = await api("/api/notify/preview", { scene: sceneId });
        const meta = prev.meta || {};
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
            const r = await postJson("/api/notify/test", { scene: sceneId });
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

    document.querySelectorAll("div[data-edit-ch]").forEach((card) => {
      card.addEventListener("click", (e) => {
        if (e.target.closest("button[data-del-ch]")) return;
        const found = instances.find((x) => x.id === card.dataset.editCh);
        if (found) openChannelEditModal(found, false);
      });
    });
    document.querySelectorAll("button[data-del-ch]").forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        const target = instances.find((x) => x.id === btn.dataset.delCh);
        if (!target || !confirm(`确定删除渠道「${target.name}」吗？`)) return;
        const nextList = instances.filter((x) => x.id !== target.id);
        await persistConfig(nextList);
        await renderNotify();
      });
    });
    document.querySelectorAll("button[data-preview-scene]").forEach((btn) => {
      btn.addEventListener("click", () => openScenePreviewModal(btn.dataset.previewScene));
    });
  }

  async function renderAiConfig() {
    const info = await api("/api/ai/config");
    const cfg = info.config || {};
    const promptsCfg = cfg.prompts || {};
    const defaultPrompts = info.default_prompts || {};
    const provs = cfg.providers || {};
    const ds = provs.deepseek || {};
    const oc = provs.openai_compat || {};
    const activeProv = cfg.active_provider === "openai_compat" ? "openai_compat" : "deepseek";
    const lastTest = info.last_test || null;
    const dsModels = info.deepseek_models || [
      { id: "deepseek-flash", label: "deepseek-flash（DeepSeek-V4.1-Flash · 官方主力）" },
      { id: "deepseek-v4-pro", label: "deepseek-v4-pro（DeepSeek-V4-Pro · 旗舰推理）" },
    ];
    const dsMergedModels = [...dsModels];
    const dsPresetIds = new Set(dsModels.map((m) => m.id));
    for (const liveId of state.aiDsModels || []) {
      if (!dsPresetIds.has(liveId)) {
        dsPresetIds.add(liveId);
        dsMergedModels.push({ id: liveId, label: `${liveId}（官方实时拉取）` });
      }
    }
    const dsCurModel = ds.model || "deepseek-flash";
    const dsModelCustom = dsCurModel && !dsPresetIds.has(dsCurModel) ? dsCurModel : "";
    const dsThinkingMode = ds.thinking_mode === "disabled" ? "disabled" : "enabled";
    const dsEffort = ["low", "high", "max"].includes(ds.reasoning_effort) ? ds.reasoning_effort : "high";
    const dsReady = Boolean(ds.enabled && ds.has_api_key && dsCurModel);
    const ocReady = Boolean(oc.enabled && oc.has_api_key && oc.base_url && oc.model);
    const activeReady = activeProv === "deepseek" ? dsReady : ocReady;

    const lastTestBadge = !lastTest
      ? `<span class="badge">尚未测试</span>`
      : lastTest.ok
        ? `<span class="badge green">连通正常</span>`
        : `<span class="badge red">测试失败</span>`;

    $("viewRoot").innerHTML = `
      <div class="card">
        <div class="card-header">
          <div>
            <div class="card-title">AI 模型接入配置 <span class="badge green">本地加密存储 · 永不回显明文</span></div>
            <div class="card-sub">支持 DeepSeek 官方 API 与自定义 OpenAI 兼容接口（如 OpenRouter / OneAPI / NewAPI / 局域网自建网关）</div>
          </div>
          <div class="toolbar">
            <div class="preset-group" id="aiActiveProvToggle">
              <button type="button" class="pill ${activeProv === "deepseek" ? "active" : ""}" data-ai-prov="deepseek">默认：DeepSeek 官方</button>
              <button type="button" class="pill ${activeProv === "openai_compat" ? "active" : ""}" data-ai-prov="openai_compat">默认：${esc(oc.provider_name || "自定义 OpenAI 兼容")}</button>
            </div>
            <button type="button" class="btn btn-primary" id="saveAllAiCfgBtn">保存全部配置</button>
          </div>
        </div>
        <div class="kpi-grid">
          <div class="kpi-card">
            <div class="kpi-label"><span>当前默认 AI 引擎</span>${activeReady ? `<span class="badge green">已就绪</span>` : `<span class="badge amber">待完善</span>`}</div>
            <div class="kpi-value" style="font-size:16px;">${activeProv === "deepseek" ? "DeepSeek 官方" : esc(oc.provider_name || "自定义 OpenAI 兼容")}</div>
            <div class="kpi-sub">模型：${esc((activeProv === "deepseek" ? ds.model : oc.model) || "未填写")}</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label"><span>DeepSeek 官方接入</span>${dsReady ? `<span class="badge green">已启用</span>` : (ds.has_api_key ? `<span class="badge blue">密钥已存</span>` : `<span class="badge">未配置</span>`)}</div>
            <div class="kpi-value" style="font-size:15px;">${esc(ds.has_api_key ? ds.api_key_masked : "未填写 API Key")}</div>
            <div class="kpi-sub">api.deepseek.com · ${esc(dsCurModel)} · ${dsThinkingMode === "enabled" ? `思考(${dsEffort})` : "非思考"}</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label"><span>自定义 OpenAI 兼容</span>${ocReady ? `<span class="badge green">已启用</span>` : (oc.has_api_key ? `<span class="badge blue">密钥已存</span>` : `<span class="badge">未配置</span>`)}</div>
            <div class="kpi-value" style="font-size:15px;">${esc(oc.base_url || "未填写 Base URL")}</div>
            <div class="kpi-sub">${esc(oc.has_api_key ? `密钥 ${oc.api_key_masked}` : "未填写密钥")} · 模型：${esc(oc.model || "未填")}</div>
          </div>
          <div class="kpi-card">
            <div class="kpi-label"><span>最近一次连通性测试</span>${lastTestBadge}</div>
            <div class="kpi-value" style="font-size:15px;">${lastTest ? `${esc(lastTest.provider === "deepseek" ? "DeepSeek" : "自定义")} · ${fmtInt(lastTest.latency_ms)}ms` : "暂无记录"}</div>
            <div class="kpi-sub">${esc(lastTest ? (lastTest.ok ? `${shortTs(lastTest.tested_at)} · 回复：${lastTest.reply_preview || "OK"}` : `${shortTs(lastTest.tested_at)} · ${lastTest.error || "连接失败"}`) : "填写配置后可点击卡片右下角测试连通")}</div>
          </div>
        </div>
      </div>

      <div class="grid-2">
        <div class="card">
          <div class="card-header">
            <div>
              <div class="card-title">DeepSeek 官方接入</div>
              <div class="card-sub">直连官方 <code>https://api.deepseek.com</code>（固定 HTTPS，不支持重定向劫持）</div>
            </div>
            <label style="display:flex;align-items:center;gap:6px;font-size:13px;font-weight:600;cursor:pointer;">
              <input type="checkbox" id="aiDsEnabledChk" ${ds.enabled ? "checked" : ""} /> 启用
            </label>
          </div>
          <div style="display:flex;flex-direction:column;gap:12px;">
            <label class="card-sub">官方 API 地址（已锁定）
              <input class="input" value="https://api.deepseek.com" disabled style="width:100%;margin-top:4px;opacity:0.75;" />
            </label>
            <label class="card-sub">
              <div style="display:flex;justify-content:space-between;align-items:center;">
                <span>DeepSeek API Key</span>
                ${ds.has_api_key ? `<span class="badge green">已加密保存：${esc(ds.api_key_masked)}</span>` : `<span class="badge">未设置</span>`}
              </div>
              <div style="display:flex;gap:8px;margin-top:4px;">
                <input class="input" type="password" autocomplete="new-password" spellcheck="false" id="aiDsKeyInput" style="flex:1;" placeholder="${ds.has_api_key ? "留空保持现有密钥不变，输入新密钥将覆盖" : "粘贴 DeepSeek 官方 API Key（sk-...）"}" />
                ${ds.has_api_key ? `<button type="button" class="btn btn-ghost" id="aiDsClearKeyBtn">清除密钥</button>` : ""}
              </div>
            </label>
            <label class="card-sub">官方模型（DeepSeek V4 系列；也可点击拉取最新官方列表）
              <div style="display:flex;gap:8px;margin-top:4px;">
                <select class="select" id="aiDsModelSel" style="flex:1;">
                  ${dsMergedModels.map((m) => `<option value="${esc(m.id)}" ${dsCurModel === m.id ? "selected" : ""}>${esc(m.label)}</option>`).join("")}
                  <option value="__custom__" ${dsModelCustom ? "selected" : ""}>自定义模型 ID</option>
                </select>
                <button type="button" class="btn" id="aiDsFetchModelsBtn">拉取模型列表</button>
              </div>
            </label>
            <label class="card-sub ${dsModelCustom ? "" : "hidden"}" id="aiDsCustomModelWrap">自定义 DeepSeek 模型 ID
              <input class="input" id="aiDsCustomModelInput" style="width:100%;margin-top:4px;" value="${esc(dsModelCustom)}" placeholder="例如 deepseek-flash / deepseek-v4-pro" />
            </label>
            <div class="grid-3" style="gap:10px;">
              <label class="card-sub">思考模式（Thinking）
                <select class="select" id="aiDsThinkingSel" style="width:100%;margin-top:4px;">
                  <option value="enabled" ${dsThinkingMode === "enabled" ? "selected" : ""}>开启（官方默认）</option>
                  <option value="disabled" ${dsThinkingMode === "disabled" ? "selected" : ""}>关闭（快速直出）</option>
                </select>
              </label>
              <label class="card-sub">思考强度（Effort）
                <select class="select" id="aiDsEffortSel" style="width:100%;margin-top:4px;" ${dsThinkingMode === "disabled" ? "disabled" : ""}>
                  <option value="low" ${dsEffort === "low" ? "selected" : ""}>low（快速省Token）</option>
                  <option value="high" ${dsEffort === "high" ? "selected" : ""}>high（官方默认）</option>
                  <option value="max" ${dsEffort === "max" ? "selected" : ""}>max（极限深度）</option>
                </select>
              </label>
              <label class="card-sub">超时时间（秒，5~120）
                <input class="input" type="number" min="5" max="120" id="aiDsTimeoutInput" style="width:100%;margin-top:4px;" value="${esc(ds.timeout_sec || 60)}" />
              </label>
            </div>
            <div class="toolbar" style="justify-content:flex-end;margin-top:4px;">
              <button type="button" class="btn" id="aiDsTestBtn">测试 DeepSeek 连通</button>
              <button type="button" class="btn btn-primary" id="aiDsSaveBtn">保存 DeepSeek 配置</button>
            </div>
          </div>
        </div>

        <div class="card">
          <div class="card-header">
            <div>
              <div class="card-title">自定义 OpenAI 兼容接入</div>
              <div class="card-sub">兼容所有 <code>/v1/chat/completions</code> 协议接入商、中转站与局域网自建网关</div>
            </div>
            <label style="display:flex;align-items:center;gap:6px;font-size:13px;font-weight:600;cursor:pointer;">
              <input type="checkbox" id="aiOcEnabledChk" ${oc.enabled ? "checked" : ""} /> 启用
            </label>
          </div>
          <div style="display:flex;flex-direction:column;gap:12px;">
            <div class="grid-2" style="gap:10px;">
              <label class="card-sub">接入商名称（备注）
                <input class="input" id="aiOcNameInput" style="width:100%;margin-top:4px;" value="${esc(oc.provider_name || "自定义 OpenAI 兼容")}" placeholder="例如 OpenRouter / OneAPI / 局域网网关" />
              </label>
              <label class="card-sub">超时时间（秒，5~120）
                <input class="input" type="number" min="5" max="120" id="aiOcTimeoutInput" style="width:100%;margin-top:4px;" value="${esc(oc.timeout_sec || 30)}" />
              </label>
            </div>
            <label class="card-sub">API Base URL（公网强制 HTTPS；本机或局域网私有 IP 允许 HTTP）
              <input class="input" id="aiOcUrlInput" spellcheck="false" style="width:100%;margin-top:4px;" value="${esc(oc.base_url || "")}" placeholder="例如 https://api.openai.com/v1 或 http://10.10.10.3:8317/v1" />
            </label>
            <label class="card-sub">
              <div style="display:flex;justify-content:space-between;align-items:center;">
                <span>API Key</span>
                ${oc.has_api_key ? `<span class="badge green">已加密保存：${esc(oc.api_key_masked)}</span>` : `<span class="badge">未设置</span>`}
              </div>
              <div style="display:flex;gap:8px;margin-top:4px;">
                <input class="input" type="password" autocomplete="new-password" spellcheck="false" id="aiOcKeyInput" style="flex:1;" placeholder="${oc.has_api_key ? "留空保持现有密钥不变，输入新密钥将覆盖" : "粘贴接入商提供的 API Key"}" />
                ${oc.has_api_key ? `<button type="button" class="btn btn-ghost" id="aiOcClearKeyBtn">清除密钥</button>` : ""}
              </div>
            </label>
            <label class="card-sub">模型名称（Model ID）
              <div style="display:flex;gap:8px;margin-top:4px;">
                <input class="input" id="aiOcModelInput" spellcheck="false" style="flex:1;" value="${esc(oc.model || "")}" placeholder="例如 gpt-4o-mini / claude-sonnet-4-5 / qwen-plus" />
                <button type="button" class="btn" id="aiOcFetchModelsBtn">拉取模型列表</button>
              </div>
              <div id="aiOcModelSelectWrap" class="${state.aiOcModels.length ? "" : "hidden"}" style="margin-top:6px;">
                <select class="select" id="aiOcModelSelect" style="width:100%;">
                  <option value="">-- 从已拉取的 ${state.aiOcModels.length} 个模型中选择 --</option>
                  ${state.aiOcModels.map((id) => `<option value="${esc(id)}" ${oc.model === id ? "selected" : ""}>${esc(id)}</option>`).join("")}
                </select>
              </div>
            </label>
            <div class="toolbar" style="justify-content:flex-end;margin-top:4px;">
              <button type="button" class="btn" id="aiOcTestBtn">测试自定义连通</button>
              <button type="button" class="btn btn-primary" id="aiOcSaveBtn">保存自定义配置</button>
            </div>
          </div>
        </div>
      </div>

      <div class="card" id="aiPromptConfigCard">
        <div class="card-header">
          <div>
            <div class="card-title">AI 分析提示词配置 <span class="badge blue">标题与搜索词优化</span></div>
            <div class="card-sub">自定义「标题与选词 → AI 优化诊断」使用的系统提示词、用户模板、生成参数与额外竞品品牌过滤词（自动持久化保存）</div>
          </div>
          <div class="toolbar">
            <button type="button" class="btn btn-ghost" id="aiPromptResetBtn">恢复默认提示词</button>
            <button type="button" class="btn btn-primary" id="aiPromptSaveBtn">保存提示词配置</button>
          </div>
        </div>
        <div style="display:flex;flex-direction:column;gap:12px;">
          <div class="grid-3" style="gap:10px;">
            <label class="card-sub">Temperature（创造性，0.0~1.0，建议 0.2）
              <input class="input" type="number" step="0.05" min="0" max="1" id="aiPromptTempInput" style="width:100%;margin-top:4px;" value="${esc(promptsCfg.title_search_temperature ?? 0.2)}" />
            </label>
            <label class="card-sub">最大输出 Token（512~32768，思考模型建议 ≥16384）
              <input class="input" type="number" step="512" min="512" max="32768" id="aiPromptMaxTokInput" style="width:100%;margin-top:4px;" value="${esc(promptsCfg.title_search_max_tokens ?? 8192)}" />
            </label>
            <label class="card-sub">额外竞品品牌过滤词（可选，逗号分隔）
              <input class="input" id="aiPromptBrandExclInput" style="width:100%;margin-top:4px;" value="${esc(promptsCfg.title_search_brand_excludes || "")}" placeholder="如：某小众品牌,型号前缀（自动补充到品牌剥离规则）" />
            </label>
          </div>
          <label class="card-sub">
            <div style="display:flex;justify-content:space-between;align-items:center;">
              <span><strong>系统提示词（System Prompt）</strong> — 定义运营专家角色、60 字节合规规则与输出结构</span>
              <span class="badge" id="aiSysPromptLenBadge">${fmtInt((promptsCfg.title_search_system_prompt || defaultPrompts.title_search_system_prompt || "").length)} 字</span>
            </div>
            <textarea class="input ai-prompt-textarea" id="aiSysPromptInput" rows="12" spellcheck="false">${esc(promptsCfg.title_search_system_prompt || defaultPrompts.title_search_system_prompt || "")}</textarea>
          </label>
          <label class="card-sub">
            <div style="display:flex;justify-content:space-between;align-items:center;">
              <span><strong>用户提示词模板（User Prompt）</strong> — 使用 <code>{{DATA_JSON}}</code> 占位符插入精简后的结构化数据（不写也会自动附在末尾）</span>
              <span class="badge" id="aiUserPromptLenBadge">${fmtInt((promptsCfg.title_search_user_prompt || defaultPrompts.title_search_user_prompt || "").length)} 字</span>
            </div>
            <textarea class="input ai-prompt-textarea" id="aiUserPromptInput" rows="5" spellcheck="false">${esc(promptsCfg.title_search_user_prompt || defaultPrompts.title_search_user_prompt || "")}</textarea>
          </label>
          <div class="card-sub" style="line-height:1.6;">
            提示：保持方案标题格式为 <code>- **候选标题**：&#96;完整标题&#96;</code> 时，系统会自动触发 Python 校验（淘宝 60 字节上限、极限违禁词、竞品词与市场覆盖人气增减）并在报告上方展示快捷复制卡片。
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-header" style="margin-bottom:6px;">
          <div class="card-title">安全保护说明</div>
          ${info.password_protected
            ? `<span class="badge green">看板已开启访问密码保护</span>`
            : `<span class="badge amber">局域网/公网部署建议设置 MIAO_PASSWORD</span>`}
        </div>
        <div class="card-sub" style="line-height:1.7;">
          1. <strong>本地加密落库</strong>：API Key 使用本机独立密钥文件（<code>data/.ai_secret.key</code>，仅当前用户可读 <code>0600</code>）经 Encrypt-then-MAC 加密后存入数据库，不在 Git 仓库中留存。<br />
          2. <strong>永不回显明文</strong>：查询接口与前端页面绝不返回明文 API Key，异常日志自动脱敏；修改配置时输入框留空会自动沿用已有加密密钥。<br />
          3. <strong>防 SSRF 与令牌防泄漏</strong>：公网自定义地址强制 <code>https://</code>，禁止云元数据及保留链路地址，请求禁用 301/302 重定向以防 <code>Authorization</code> 令牌被劫持；切换自定义域名时必须重新确认 API Key。
        </div>
      </div>`;

    let selectedActiveProv = activeProv;
    $("aiActiveProvToggle")?.querySelectorAll(".pill").forEach((btn) => btn.addEventListener("click", () => {
      selectedActiveProv = btn.dataset.aiProv;
      $("aiActiveProvToggle").querySelectorAll(".pill").forEach((p) => p.classList.toggle("active", p === btn));
    }));
    $("aiDsModelSel")?.addEventListener("change", (e) => {
      $("aiDsCustomModelWrap")?.classList.toggle("hidden", e.target.value !== "__custom__");
    });
    $("aiDsThinkingSel")?.addEventListener("change", (e) => {
      if ($("aiDsEffortSel")) $("aiDsEffortSel").disabled = e.target.value === "disabled";
    });

    const readDsForm = () => {
      const sel = $("aiDsModelSel")?.value || "deepseek-flash";
      const model = sel === "__custom__" ? ($("aiDsCustomModelInput")?.value || "").trim() : sel;
      const out = {
        enabled: Boolean($("aiDsEnabledChk")?.checked),
        model: model || "deepseek-flash",
        thinking_mode: $("aiDsThinkingSel")?.value || "enabled",
        reasoning_effort: $("aiDsEffortSel")?.value || "high",
        timeout_sec: Number($("aiDsTimeoutInput")?.value || 60),
      };
      const k = ($("aiDsKeyInput")?.value || "").trim();
      if (k) out.api_key = k;
      return out;
    };

    const readOcForm = () => {
      const out = {
        enabled: Boolean($("aiOcEnabledChk")?.checked),
        provider_name: ($("aiOcNameInput")?.value || "").trim() || "自定义 OpenAI 兼容",
        base_url: ($("aiOcUrlInput")?.value || "").trim(),
        model: ($("aiOcModelInput")?.value || "").trim(),
        timeout_sec: Number($("aiOcTimeoutInput")?.value || 30),
      };
      const k = ($("aiOcKeyInput")?.value || "").trim();
      if (k) out.api_key = k;
      return out;
    };

    const readPromptsForm = () => ({
      title_search_system_prompt: ($("aiSysPromptInput")?.value || "").trim(),
      title_search_user_prompt: ($("aiUserPromptInput")?.value || "").trim(),
      title_search_temperature: Number($("aiPromptTempInput")?.value ?? 0.2),
      title_search_max_tokens: Number($("aiPromptMaxTokInput")?.value ?? 8192),
      title_search_brand_excludes: ($("aiPromptBrandExclInput")?.value || "").trim(),
    });

    $("aiSysPromptInput")?.addEventListener("input", (e) => {
      if ($("aiSysPromptLenBadge")) $("aiSysPromptLenBadge").textContent = `${fmtInt(e.target.value.length)} 字`;
    });
    $("aiUserPromptInput")?.addEventListener("input", (e) => {
      if ($("aiUserPromptLenBadge")) $("aiUserPromptLenBadge").textContent = `${fmtInt(e.target.value.length)} 字`;
    });

    const saveAiConfig = async (payload, okMsg) => {
      try {
        await postJson("/api/ai/config", payload);
        if (okMsg) alert(okMsg);
        await renderAiConfig();
      } catch (err) {
        alert("保存 AI 配置失败：" + err.message);
      }
    };

    $("saveAllAiCfgBtn")?.addEventListener("click", () => saveAiConfig({
      active_provider: selectedActiveProv,
      providers: { deepseek: readDsForm(), openai_compat: readOcForm() },
      prompts: readPromptsForm(),
    }, "AI 模型与提示词配置已保存"));

    $("aiPromptSaveBtn")?.addEventListener("click", () => saveAiConfig({
      prompts: readPromptsForm(),
    }, "AI 分析提示词配置已保存"));

    $("aiPromptResetBtn")?.addEventListener("click", () => {
      if (!confirm("确定要恢复为系统默认的标题与搜索词分析提示词吗？")) return;
      saveAiConfig({ reset_prompts: true }, "已恢复默认提示词配置");
    });

    $("aiDsSaveBtn")?.addEventListener("click", () => saveAiConfig({
      active_provider: selectedActiveProv,
      providers: { deepseek: readDsForm() },
    }, "DeepSeek 官方配置已加密保存"));

    $("aiOcSaveBtn")?.addEventListener("click", () => saveAiConfig({
      active_provider: selectedActiveProv,
      providers: { openai_compat: readOcForm() },
    }, "自定义 OpenAI 兼容配置已加密保存"));

    $("aiDsClearKeyBtn")?.addEventListener("click", () => {
      if (!confirm("确定要清除已保存的 DeepSeek API Key 吗？")) return;
      saveAiConfig({ providers: { deepseek: { clear_api_key: true } } }, "已清除 DeepSeek API Key");
    });

    $("aiOcClearKeyBtn")?.addEventListener("click", () => {
      if (!confirm("确定要清除已保存的自定义 API Key 吗？")) return;
      saveAiConfig({ providers: { openai_compat: { clear_api_key: true } } }, "已清除自定义 API Key");
    });

    const runAiTest = async (provKey, btnId) => {
      const btn = $(btnId);
      const oldText = btn ? btn.textContent : "";
      if (btn) { btn.disabled = true; btn.textContent = "测试中..."; }
      try {
        const overrides = provKey === "deepseek" ? readDsForm() : readOcForm();
        const res = await postJson("/api/ai/test", { provider: provKey, overrides });
        alert(`连通成功！\n模型：${res.model}\n耗时：${res.latency_ms}ms\n回复：${res.reply_preview || "OK"}`);
        await renderAiConfig();
      } catch (err) {
        alert("连通测试失败：" + err.message);
        await renderAiConfig();
      } finally {
        if (btn) { btn.disabled = false; btn.textContent = oldText; }
      }
    };

    $("aiDsTestBtn")?.addEventListener("click", () => runAiTest("deepseek", "aiDsTestBtn"));
    $("aiOcTestBtn")?.addEventListener("click", () => runAiTest("openai_compat", "aiOcTestBtn"));

    $("aiDsFetchModelsBtn")?.addEventListener("click", async () => {
      const btn = $("aiDsFetchModelsBtn");
      const oldText = btn.textContent;
      btn.disabled = true;
      btn.textContent = "拉取中...";
      try {
        const res = await postJson("/api/ai/models", { provider: "deepseek", overrides: readDsForm() });
        const list = res.models || [];
        state.aiDsModels = list;
        if (list.length) {
          alert(`已拉取 DeepSeek 官方模型（${list.length} 个）：\n${list.join("\n")}`);
          await renderAiConfig();
        } else {
          alert("未获取到模型列表，请检查 DeepSeek API Key 是否有效。");
        }
      } catch (err) {
        alert("拉取 DeepSeek 官方模型失败：" + err.message);
      } finally {
        btn.disabled = false;
        btn.textContent = oldText;
      }
    });

    $("aiOcModelSelect")?.addEventListener("change", (e) => {
      if (e.target.value && $("aiOcModelInput")) {
        $("aiOcModelInput").value = e.target.value;
      }
    });
    $("aiOcModelInput")?.addEventListener("input", (e) => {
      const sel = $("aiOcModelSelect");
      if (!sel) return;
      const v = e.target.value.trim();
      sel.value = state.aiOcModels.includes(v) ? v : "";
    });

    $("aiOcFetchModelsBtn")?.addEventListener("click", async () => {
      const btn = $("aiOcFetchModelsBtn");
      const oldText = btn.textContent;
      btn.disabled = true;
      btn.textContent = "拉取中...";
      try {
        const res = await postJson("/api/ai/models", { provider: "openai_compat", overrides: readOcForm() });
        const list = res.models || [];
        state.aiOcModels = list;
        const wrap = $("aiOcModelSelectWrap");
        const sel = $("aiOcModelSelect");
        const curVal = ($("aiOcModelInput")?.value || "").trim();
        if (sel && wrap) {
          if (list.length) {
            sel.innerHTML = `<option value="">-- 从已拉取的 ${list.length} 个模型中选择 --</option>`
              + list.map((id) => `<option value="${esc(id)}" ${curVal === id ? "selected" : ""}>${esc(id)}</option>`).join("");
            wrap.classList.remove("hidden");
            if (!curVal && $("aiOcModelInput")) {
              $("aiOcModelInput").value = list[0];
              sel.value = list[0];
            }
            sel.focus();
          } else {
            wrap.classList.add("hidden");
          }
        }
        if (!list.length) {
          alert("接口连通成功，但未返回模型列表，请手动填写模型 ID。");
        }
      } catch (err) {
        alert("拉取模型列表失败：" + err.message);
      } finally {
        btn.disabled = false;
        btn.textContent = oldText;
      }
    });
  }

  async function renderSettings() {
    const [sys, upd] = await Promise.all([
      api("/api/system/status"),
      api("/api/update/status"),
    ]);
    const auto = sys.autostart || {};
    const desk = sys.desktop_shortcut || {};
    const ka = sys.keep_awake || {};
    const platLabel = sys.platform === "windows" ? "Windows" : sys.platform === "macos" ? "macOS" : (sys.platform || "未知");
    const fmtMin = (v) => (v === null || v === undefined ? "未知" : Number(v) === 0 ? "从不休眠" : `${v} 分钟`);
    const isWin = sys.platform === "windows";
    const isMac = sys.platform === "macos";
    const activeMode = ka.mode || "off";

    const autoBadge = auto.enabled
      ? (auto.matches_current_dir ? `<span class="badge green">已开启</span>` : `<span class="badge amber">指向旧目录</span>`)
      : `<span class="badge amber">未开启</span>`;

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
      const btnText = isActive ? "当前已启用" : (isWin ? `一键启用方案 ${esc(m.code)}` : "一键开启保活");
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
          <button class="btn ${isActive ? "" : "btn-primary"} keep-awake-mode-btn" data-mode="${esc(m.id)}" ${isActive ? "disabled" : ""}>
            ${btnText}
          </button>
        </div>
      </div>`;
    }).join("");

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

    const keepAwakeCard = (ka.modes || []).length ? `
      <div class="card">
        <div class="card-header">
          <div>
            <div class="card-title">系统保活 · 防自动休眠（${esc(platLabel)}） ${riskBadge}</div>
            <div class="card-sub">防止电脑长时间无人操作后自动休眠导致定时采集与小时监控中断</div>
          </div>
          <div class="toolbar">
            <button class="btn" id="recheckSleepBtn">检测休眠状态</button>
            ${activeMode !== "off" ? `<button class="btn" id="disableKeepAwakeBtn">${isWin ? "关闭保活并恢复原设置" : "关闭保活"}</button>` : ""}
          </div>
        </div>
        <div class="status-strip ${ka.risk_level === "safe" ? "safe" : (ka.risk_level === "warning" ? "warning" : "")}">
          <span>${esc(ka.summary || "")}</span>
        </div>
        <div class="settings-kv">
          <span>${isWin ? "插电自动睡眠" : "系统空闲休眠"}：<strong>${esc(fmtMin(ka.standby_ac_minutes))}</strong></span>
          ${isWin ? `<span>插电自动休眠：<strong>${esc(fmtMin(ka.hibernate_ac_minutes))}</strong></span>` : ""}
          <span>进程级保活：<strong>${ka.process_active ? "运行中" : "未运行"}</strong></span>
          ${isWin ? `<span>当前方案：<strong>${activeMode === "off" ? "未开启" : activeMode === "process" ? "方案 A（进程级）" : activeMode === "power_plan" ? "方案 B（系统电源）" : "方案 C（双保险）"}</strong></span>` : ""}
        </div>
        <div class="mode-grid">${modeCards}</div>
      </div>` : "";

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
      ${keepAwakeCard}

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
    $("recheckSleepBtn")?.addEventListener("click", () => renderSettings());
    $("settingsCheckUpdateBtn")?.addEventListener("click", () => checkForUpdates(true));

    $("createDesktopShortcutBtn")?.addEventListener("click", async (e) => {
      e.target.disabled = true;
      e.target.textContent = "正在生成...";
      try {
        const res = await postJson("/api/system/desktop_shortcut", { enabled: true });
        showUpdateBanner({ variant: "success", badge: "桌面图标", badgeClass: "green", message: res.message || "已生成桌面图标", showApply: false, dismissText: "知道了" });
        await renderSettings();
      } catch (err) {
        alert("生成桌面图标失败：" + err.message);
        await renderSettings();
      }
    });

    $("removeDesktopShortcutBtn")?.addEventListener("click", async (e) => {
      e.target.disabled = true;
      try {
        const res = await postJson("/api/system/desktop_shortcut", { enabled: false });
        showUpdateBanner({ variant: "info", badge: "桌面图标", badgeClass: "blue", message: res.message || "已移除桌面图标", showApply: false, dismissText: "知道了" });
        await renderSettings();
      } catch (err) {
        alert("移除桌面图标失败：" + err.message);
        await renderSettings();
      }
    });

    $("enableAutostartBtn")?.addEventListener("click", async (e) => {
      e.target.disabled = true;
      try {
        const res = await postJson("/api/system/autostart", { enabled: true });
        showUpdateBanner({ variant: "success", badge: "开机自启", badgeClass: "green", message: res.message || "已开启开机自启", showApply: false, dismissText: "知道了" });
        await renderSettings();
      } catch (err) {
        alert("开启开机自启失败：" + err.message);
        e.target.disabled = false;
      }
    });

    $("disableAutostartBtn")?.addEventListener("click", async (e) => {
      e.target.disabled = true;
      try {
        const res = await postJson("/api/system/autostart", { enabled: false });
        showUpdateBanner({ variant: "info", badge: "开机自启", badgeClass: "blue", message: res.message || "已关闭开机自启", showApply: false, dismissText: "知道了" });
        await renderSettings();
      } catch (err) {
        alert("关闭开机自启失败：" + err.message);
        e.target.disabled = false;
      }
    });

    document.querySelectorAll(".keep-awake-mode-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const mode = btn.dataset.mode;
        btn.disabled = true;
        btn.textContent = "正在启用...";
        try {
          const res = await postJson("/api/system/keep_awake", { mode });
          showUpdateBanner({ variant: "success", badge: "系统保活", badgeClass: "green", message: res.message || "已启用保活", showApply: false, dismissText: "知道了" });
          await renderSettings();
        } catch (err) {
          alert("启用保活失败：" + err.message);
          await renderSettings();
        }
      });
    });

    $("disableKeepAwakeBtn")?.addEventListener("click", async (e) => {
      e.target.disabled = true;
      try {
        const res = await postJson("/api/system/keep_awake", { mode: "off" });
        showUpdateBanner({ variant: "info", badge: "系统保活", badgeClass: "blue", message: res.message || "已关闭保活", showApply: false, dismissText: "知道了" });
        await renderSettings();
      } catch (err) {
        alert("关闭保活失败：" + err.message);
        await renderSettings();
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
      hideUpdateBanner();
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

    let data = await api("/api/watched_campaigns", {
      shop: state.shop,
      start: reqStart,
      end: reqEnd,
      date: state.watchedAdsHourlyDate,
    });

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
      const endObj = new Date(latestDaily + "T00:00:00");
      const daysN = state.watchedAdsRangePreset === "all" ? dailyDates.length : Number(state.watchedAdsRangePreset || 7);
      const startObj = new Date(endObj);
      startObj.setDate(endObj.getDate() - Math.max(0, daysN - 1));
      const isoStart = startObj.toISOString().slice(0, 10);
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
      $("waGotoWatchBtn")?.addEventListener("click", () => {
        state.tab = "sync";
        $("mainNav").querySelectorAll(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.tab === "sync"));
        renderActiveTab();
      });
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
    const q = (state.watchedAdsSearch || "").toLowerCase();
    const filteredCamps = sortCampaignRows(
      allCamps.filter((c) => {
        if (!showAll && !isActiveOrTodaySpend(c)) return false;
        if (state.watchedAdsScene !== "all" && c.scene !== state.watchedAdsScene) return false;
        if (state.watchedAdsStatus !== "all" && (c.display_status || "unknown") !== state.watchedAdsStatus) return false;
        if (q && !(`${c.title} ${c.campaign_id} ${c.scene}`).toLowerCase().includes(q)) return false;
        return true;
      }),
      sortState.key,
      sortState.dir,
    );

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
      const roiVal = isLive ? c.live_roi : c.roi;
      const lowRoi = isNum(spendVal) && Number(spendVal) >= (isHist ? 500 : 100) && (!isNum(roiVal) || Number(roiVal) < 1.5);
      const roiHtml = lowRoi
        ? `<span class="badge red">${isNum(roiVal) ? fmtNum(roiVal, 2) : "0.00"}</span>`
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
    const sumRoi = isLive ? s.live_roi : s.roi;

    const sceneBadges = (activeItem.scenes || []).map((sc) => {
      const scSpend = isLive ? sc.live_spend : sc.spend;
      const scRoi = isLive ? sc.live_roi : sc.roi;
      return `<span class="badge ${sceneBadgeCls(sc.scene)}">${esc(sc.scene)} (${sc.campaign_count}条) · ${fmtCny(scSpend, 2)} · ROI ${isNum(scRoi) ? fmtNum(scRoi, 2) : "—"}</span>`;
    }).join(" ");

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

        <div class="table-wrap" style="max-height:380px;">
          <table>
            <thead><tr>
              ${cols.map((c) => `<th class="sortable ${c.num ? "num" : ""}" data-wa-sort="${c.key}">${esc(c.label)}${sortState.key === c.key ? (sortState.dir === "asc" ? " ▲" : " ▼") : ""}</th>`).join("")}
            </tr></thead>
            <tbody>
              ${filteredCamps.map(renderOverviewRow).join("") || `<tr><td colspan="${cols.length}" class="empty-state">${allCamps.length ? "当前筛选条件下无匹配计划" : "该关注商品暂无关联万相台计划记录"}</td></tr>`}
            </tbody>
          </table>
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
          budgetDiffHtml = `<span class="sub-code" style="color:${diff > 0 ? "var(--green)" : "var(--red)"};">${diff > 0 ? `↑+${fmtInt(diff)}` : `↓${fmtInt(diff)}`}</span>`;
        }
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
          <td class="num">${m && isNum(m.roi) ? fmtNum(m.roi, 2) : "—"}</td>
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
        <td class="num">${isNum(c[`${p}roi`]) ? fmtNum(c[`${p}roi`], 2) : "—"}</td>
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
            const endObj = new Date(latestDaily + "T00:00:00");
            const startObj = new Date(endObj);
            startObj.setDate(endObj.getDate() - (Number(rp) - 1));
            const iso = startObj.toISOString().slice(0, 10);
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
    $("waSearchInput")?.addEventListener("input", (e) => {
      state.watchedAdsSearch = e.target.value;
      const pos = e.target.selectionStart;
      renderWatchedAds().then(() => {
        const el = $("waSearchInput");
        if (el) { el.focus(); el.setSelectionRange(pos, pos); }
      });
    });
    document.querySelectorAll("th[data-wa-sort]").forEach((th) => {
      th.addEventListener("click", () => {
        const k = th.dataset.waSort;
        const cur = state.sort.watched_ads || { key: isLive ? "live_spend" : "spend", dir: "desc" };
        state.sort.watched_ads = { key: k, dir: cur.key === k && cur.dir === "desc" ? "asc" : "desc" };
        renderWatchedAds();
      });
    });
    document.querySelectorAll("tr[data-wa-pick-plan]").forEach((tr) => {
      tr.addEventListener("click", () => {
        state.watchedAdsHourlyView = "by_plan";
        state.watchedAdsHourlyPlanId = tr.dataset.waPickPlan;
        renderWatchedAds().then(() => {
          $("waHourlyCard")?.scrollIntoView({ behavior: "smooth", block: "nearest" });
        });
      });
    });
    $("waDrawerBtn")?.addEventListener("click", () => openProductDrawer(activeItem.item_id, activeItem.title));
    $("waGotoWatchBtn")?.addEventListener("click", () => {
      state.tab = "sync";
      $("mainNav").querySelectorAll(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.tab === "sync"));
      renderActiveTab();
    });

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
      const d = new Date(datePart + "T00:00:00");
      d.setDate(d.getDate() - 1);
      const y = d.getFullYear();
      const m = String(d.getMonth() + 1).padStart(2, "0");
      const day = String(d.getDate()).padStart(2, "0");
      return { date: `${y}-${m}-${day}`, hour: "24" };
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
    $("abGotoWatchBtn")?.addEventListener("click", () => switchToTab("sync"));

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
  async function renderActiveTab() {
    $("pageTitle").textContent = TAB_TITLES[state.tab] || "喵助理";
    $("historyDateControls").classList.toggle("hidden", !["overview", "analysis", "explorer"].includes(state.tab));
    $("viewRoot").innerHTML = `<div class="empty-state">加载中...</div>`;
    try {
      if (state.tab === "watched") await renderWatched();
      else if (state.tab === "watched_daily") await renderWatchedDaily();
      else if (state.tab === "watched_sku") await renderWatchedSku();
      else if (state.tab === "watched_title") await renderWatchedTitle();
      else if (state.tab === "watched_ads") await renderWatchedAds();
      else if (state.tab === "ab_test") await renderAbTest();
      else if (state.tab === "sync") await renderSyncCenter();
      else if (state.tab === "auth") await renderAuth();
      else if (state.tab === "notify") await renderNotify();
      else if (state.tab === "ai") await renderAiConfig();
      else if (state.tab === "overview") await renderOverview();
      else if (state.tab === "analysis") await renderAnalysis();
      else if (state.tab === "explorer") await renderExplorer();
      else if (state.tab === "settings") await renderSettings();
    } catch (err) {
      $("viewRoot").innerHTML = `<div class="card"><div class="empty-state">加载失败：${esc(err.message)}</div></div>`;
    }
  }

  function applyDatePreset(days) {
    const maxD = state.meta?.history_range?.max_date, minD = state.meta?.history_range?.min_date;
    if (!maxD || !minD) return;
    if (days === "all") { state.start = minD; state.end = maxD; }
    else {
      const end = new Date(maxD + "T00:00:00");
      const start = new Date(end);
      start.setDate(end.getDate() - (Number(days) - 1));
      const iso = start.toISOString().slice(0, 10);
      state.start = iso < minD ? minD : iso; state.end = maxD;
    }
    $("startDate").value = state.start; $("endDate").value = state.end;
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

  async function init() {
    if (localStorage.getItem("miao_theme") === "dark") document.documentElement.setAttribute("data-theme", "dark");
    $("themeToggle").addEventListener("click", () => {
      const dark = document.documentElement.getAttribute("data-theme") === "dark";
      document.documentElement.setAttribute("data-theme", dark ? "light" : "dark");
      localStorage.setItem("miao_theme", dark ? "light" : "dark");
    });
    $("watchedGroupToggle")?.addEventListener("click", () => {
      $("watchedNavGroup")?.classList.toggle("open");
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
    $("refreshBtn").addEventListener("click", async () => { await loadMeta(false); await renderActiveTab(); });
    $("syncNowBtn").addEventListener("click", () => triggerSync("watched_hourly"));
    $("syncPanelCloseBtn")?.addEventListener("click", () => $("syncPanel")?.classList.add("hidden"));
    api("/api/sync/status").then((st) => {
      if (st && st.running) {
        renderSyncPanel(st);
        startSyncPolling();
      }
    }).catch(() => {});
    const closeDrawer = () => { $("drawerBackdrop").classList.add("hidden"); $("detailDrawer").classList.add("hidden"); };
    $("drawerClose").addEventListener("click", closeDrawer);
    $("drawerBackdrop").addEventListener("click", closeDrawer);

    initUpdater();
    initGuide();
    refreshAuthConnections();
    setInterval(refreshAuthConnections, 15000);
    window.addEventListener("focus", refreshAuthConnections);

    await loadMeta(true);
    await renderActiveTab();
  }

  let guideStep = 0;
  let guideExtPath = "";
  let guideBuiltinBrowser = null;

  function _guideStepsData() {
    const extPath = guideExtPath || "解压目录\\alimama\\extension\\unpacked";
    const guideBrowserUrl = resolveBuiltinBrowserUrl(guideBuiltinBrowser);
    const guideAlimamaHref = guideBrowserUrl || "https://one.alimama.com";
    const guideSycmHref = guideBrowserUrl || "https://sycm.taobao.com";
    return [
      {
        tab: "1. 装取数桥插件",
        title: "第一步：在 Edge 或 Chrome 加载「取数桥」插件（只需 1 次）",
        svg: `<svg viewBox="0 0 680 215" xmlns="http://www.w3.org/2000/svg">
          <rect x="2" y="2" width="676" height="211" rx="10" fill="#f8fafc" stroke="#cbd5e1"/>
          <rect x="2" y="2" width="676" height="36" rx="10" fill="#e2e8f0"/>
          <circle cx="22" cy="20" r="6" fill="#ef4444"/><circle cx="40" cy="20" r="6" fill="#f59e0b"/><circle cx="58" cy="20" r="6" fill="#22c55e"/>
          <rect x="82" y="8" width="420" height="24" rx="12" fill="#ffffff" stroke="#2563eb" stroke-width="2"/>
          <text x="98" y="24" font-size="12" fill="#1e293b" font-family="monospace">edge://extensions  或  chrome://extensions</text>
          <text x="515" y="24" font-size="11" fill="#2563eb" font-weight="700">① 地址栏输入回车</text>
          <rect x="18" y="52" width="180" height="145" rx="8" fill="#ffffff" stroke="#e2e8f0"/>
          <text x="34" y="80" font-size="12" fill="#64748b">扩展管理侧边栏</text>
          <rect x="28" y="138" width="160" height="42" rx="8" fill="#fef3c7" stroke="#d97706" stroke-width="2"/>
          <text x="38" y="158" font-size="12" fill="#92400e" font-weight="700">② 打开开发人员模式</text>
          <rect x="148" y="150" width="30" height="16" rx="8" fill="#2563eb"/><circle cx="170" cy="158" r="6" fill="#fff"/>
          <rect x="214" y="52" width="448" height="145" rx="8" fill="#ffffff" stroke="#e2e8f0"/>
          <rect x="232" y="68" width="175" height="34" rx="7" fill="#dbeafe" stroke="#2563eb" stroke-width="2"/>
          <text x="246" y="89" font-size="12" fill="#1d4ed8" font-weight="700">③ 加载解压缩的扩展</text>
          <path d="M412 85 L445 85" stroke="#2563eb" stroke-width="2" marker-end="url(#arr)"/>
          <rect x="448" y="62" width="198" height="46" rx="7" fill="#ecfdf5" stroke="#059669" stroke-width="1.5"/>
          <text x="460" y="82" font-size="11.5" fill="#065f46" font-weight="700">选择 extension\\unpacked</text>
          <text x="460" y="99" font-size="10.5" fill="#047857">支持 Win 自带 Edge / Chrome</text>
          <rect x="232" y="122" width="414" height="58" rx="8" fill="#f8fafc" stroke="#e2e8f0"/>
          <text x="248" y="146" font-size="13" fill="#0f172a" font-weight="700">taobao-cli 取数桥  ✓ 已启用</text>
          <text x="248" y="166" font-size="11" fill="#64748b">仅读取本店数据，绝不做任何写操作 / 调价 / 改开关</text>
        </svg>`,
        html: `
          <ol class="guide-checklist">
            <li>打开电脑自带的 <strong>Microsoft Edge</strong>（有 <strong>Chrome</strong> 也可以），在地址栏输入 <code>edge://extensions</code>（Chrome 输入 <code>chrome://extensions</code>）回车。</li>
            <li>打开页面里的 <strong>「开发人员模式」</strong> 开关（Edge 在左下角，Chrome 在右上角）。</li>
            <li>点击 <strong>「加载解压缩的扩展」</strong>，选择下面这个文件夹：</li>
          </ol>
          <div class="guide-path-box">
            <code id="guideExtPathCode">${esc(extPath)}</code>
            <button class="btn" id="guideCopyPathBtn">复制路径</button>
          </div>`,
      },
      {
        tab: "2. 扫码登录平台",
        title: "第二步：在同一个浏览器里登录万相台与生意参谋",
        svg: `<svg viewBox="0 0 680 185" xmlns="http://www.w3.org/2000/svg">
          <rect x="2" y="2" width="676" height="181" rx="10" fill="#f8fafc" stroke="#cbd5e1"/>
          <rect x="28" y="28" width="286" height="128" rx="10" fill="#ffffff" stroke="#2563eb" stroke-width="1.5"/>
          <text x="48" y="60" font-size="15" fill="#1d4ed8" font-weight="700">① 万相台无界版</text>
          <text x="48" y="84" font-size="12" fill="#475569">one.alimama.com</text>
          <text x="48" y="110" font-size="11.5" fill="#0f172a">• 手机千牛 / 淘宝 App 扫码登录</text>
          <text x="48" y="132" font-size="11.5" fill="#059669">• 读取直通车 / 人群 / 全站实时花费</text>
          <rect x="366" y="28" width="286" height="128" rx="10" fill="#ffffff" stroke="#059669" stroke-width="1.5"/>
          <text x="386" y="60" font-size="15" fill="#047857" font-weight="700">② 生意参谋</text>
          <text x="386" y="84" font-size="12" fill="#475569">sycm.taobao.com</text>
          <text x="386" y="110" font-size="11.5" fill="#0f172a">• 同一个浏览器新标签页打开登录</text>
          <text x="386" y="132" font-size="11.5" fill="#059669">• 读取单品小时流量 / 日结 / SKU / 标题</text>
        </svg>`,
        html: `
          <ol class="guide-checklist">
            <li>在刚才装好插件的<strong>同一个浏览器</strong>中，分别打开下方两个后台并扫码登录：</li>
            <li><strong>安全建议</strong>：建议使用仅带查看权限的<strong>子账号</strong>登录；工具所有接口均严格只读，不会改动任何计划或出价。</li>
          </ol>
          <div class="toolbar">
            <a class="btn btn-primary" href="${esc(guideAlimamaHref)}" target="_blank" rel="noopener"${guideBrowserUrl ? ` title="打开 NAS 内置浏览器 (${esc(guideBrowserUrl)})"` : ""}>打开万相台 ↗</a>
            <a class="btn btn-primary" href="${esc(guideSycmHref)}" target="_blank" rel="noopener"${guideBrowserUrl ? ` title="打开 NAS 内置浏览器 (${esc(guideBrowserUrl)})"` : ""}>打开生意参谋 ↗</a>
          </div>`,
      },
      {
        tab: "3. 检测并添加商品",
        title: "第三步：检测连接，并添加你的主推关注商品",
        svg: `<svg viewBox="0 0 680 185" xmlns="http://www.w3.org/2000/svg">
          <rect x="2" y="2" width="676" height="181" rx="10" fill="#f8fafc" stroke="#cbd5e1"/>
          <rect x="24" y="34" width="190" height="116" rx="10" fill="#ecfdf5" stroke="#059669" stroke-width="1.5"/>
          <text x="40" y="64" font-size="13" fill="#065f46" font-weight="700">① 账号与连接</text>
          <text x="40" y="90" font-size="11.5" fill="#047857">万相台：✓ 已连通</text>
          <text x="40" y="112" font-size="11.5" fill="#047857">生意参谋：✓ 已连通</text>
          <text x="40" y="134" font-size="11" fill="#64748b">点击「重新检测」变双绿</text>
          <text x="225" y="96" font-size="20" fill="#94a3b8">→</text>
          <rect x="250" y="34" width="190" height="116" rx="10" fill="#eff6ff" stroke="#2563eb" stroke-width="1.5"/>
          <text x="266" y="64" font-size="13" fill="#1d4ed8" font-weight="700">② 采集中心</text>
          <text x="266" y="90" font-size="11.5" fill="#1e293b">输入主推商品 ID</text>
          <text x="266" y="112" font-size="11.5" fill="#1e293b">起个简称（如 188主推）</text>
          <text x="266" y="134" font-size="11" fill="#64748b">点右上角「立即采集」</text>
          <text x="451" y="96" font-size="20" fill="#94a3b8">→</text>
          <rect x="476" y="34" width="180" height="116" rx="10" fill="#fffbeb" stroke="#d97706" stroke-width="1.5"/>
          <text x="492" y="64" font-size="13" fill="#92400e" font-weight="700">③ 关注商品看板</text>
          <text x="492" y="90" font-size="11.5" fill="#1e293b">• 小时报 / 往日日报</text>
          <text x="492" y="112" font-size="11.5" fill="#1e293b">• SKU 销量与库存</text>
          <text x="492" y="134" font-size="11.5" fill="#1e293b">• 标题词根透视分析</text>
        </svg>`,
        html: `
          <ol class="guide-checklist">
            <li>点左侧 <strong>「账号与连接」</strong> → 点 <strong>「重新检测」</strong>，看到万相台和生意参谋都变成绿色即可。</li>
            <li>点左侧 <strong>「采集中心」</strong> 添加你要盯的主推商品 ID，再点右上角 <strong>「立即采集」</strong> 就能看到实时数据。</li>
          </ol>
          <div class="toolbar">
            <button class="btn btn-primary" id="guideGoAuthBtn">去「账号与连接」检测</button>
            <button class="btn" id="guideGoSyncBtn">去「采集中心」加商品</button>
          </div>`,
      },
      {
        tab: "4. 桌面图标与自动更新",
        title: "第四步：在「设置」开启桌面图标、开机自启与防休眠",
        svg: `<svg viewBox="0 0 680 185" xmlns="http://www.w3.org/2000/svg">
          <rect x="2" y="2" width="676" height="181" rx="10" fill="#f8fafc" stroke="#cbd5e1"/>
          <rect x="24" y="26" width="198" height="132" rx="10" fill="#ffffff" stroke="#cbd5e1"/>
          <text x="40" y="54" font-size="13" fill="#0f172a" font-weight="700">🖥️ 桌面快捷图标</text>
          <text x="40" y="80" font-size="11.5" fill="#475569">一键生成桌面猫猫图标</text>
          <text x="40" y="102" font-size="11.5" fill="#475569">双击直接打开网页看板</text>
          <text x="40" y="124" font-size="11.5" fill="#059669">无黑框 · 不重复启动</text>
          <rect x="241" y="26" width="198" height="132" rx="10" fill="#ffffff" stroke="#cbd5e1"/>
          <text x="257" y="54" font-size="13" fill="#0f172a" font-weight="700">⚡ 开机自启 &amp; 保活</text>
          <text x="257" y="80" font-size="11.5" fill="#475569">重启电脑自动后台拉起</text>
          <text x="257" y="102" font-size="11.5" fill="#475569">防休眠保活避免断采</text>
          <text x="257" y="124" font-size="11.5" fill="#059669">支持方案 A/B/C 一键切</text>
          <rect x="458" y="26" width="198" height="132" rx="10" fill="#eff6ff" stroke="#2563eb" stroke-width="1.5"/>
          <text x="474" y="54" font-size="13" fill="#1d4ed8" font-weight="700">🚀 网页一键更新</text>
          <text x="474" y="80" font-size="11.5" fill="#1e293b">有新版本顶部自动提示</text>
          <text x="474" y="102" font-size="11.5" fill="#1e293b">点一下自动升级并重启</text>
          <text x="474" y="124" font-size="11.5" fill="#059669">绝不覆盖本地 data/ 数据</text>
        </svg>`,
        html: `
          <ol class="guide-checklist">
            <li>点左侧 <strong>「设置」</strong>，可一键生成 <strong>桌面快捷图标</strong>、开启 <strong>Windows 开机自启</strong> 和 <strong>系统防休眠保活</strong>。</li>
            <li>以后发布新功能时，页面顶部会自动弹出「发现新版本」，点 <strong>「一键更新」</strong> 几秒完成升级，随时可从左下角「新手图文教程」重看本指南。</li>
          </ol>
          <div class="toolbar">
            <button class="btn btn-primary" id="guideGoSettingsBtn">去「设置」一键开启</button>
          </div>`,
      },
    ];
  }

  function renderGuideStep() {
    const steps = _guideStepsData();
    guideStep = Math.max(0, Math.min(guideStep, steps.length - 1));
    const cur = steps[guideStep];
    $("guideStepsBar").innerHTML = steps.map((s, idx) =>
      `<button class="guide-step-pill ${idx === guideStep ? "active" : ""}" data-gstep="${idx}">${esc(s.tab)}</button>`
    ).join("");
    $("guideBody").innerHTML = `
      <div style="font-size:15px;font-weight:700;">${esc(cur.title)}</div>
      <div class="guide-illus">${cur.svg}</div>
      ${cur.html}`;
    $("guidePrevBtn").disabled = guideStep === 0;
    $("guideNextBtn").textContent = guideStep === steps.length - 1 ? "完成，开始使用" : "下一步";

    $("guideStepsBar").querySelectorAll("[data-gstep]").forEach((b) => b.addEventListener("click", () => {
      guideStep = Number(b.dataset.gstep);
      renderGuideStep();
    }));
    $("guideCopyPathBtn")?.addEventListener("click", async (e) => {
      const txt = $("guideExtPathCode")?.textContent || "";
      try {
        await navigator.clipboard.writeText(txt);
        e.target.textContent = "已复制 ✓";
        setTimeout(() => { e.target.textContent = "复制路径"; }, 1800);
      } catch {
        prompt("请手动复制插件文件夹路径：", txt);
      }
    });
    const jumpTab = (tabName) => {
      closeGuideModal();
      state.tab = tabName;
      $("mainNav").querySelectorAll(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.tab === tabName));
      renderActiveTab();
    };
    $("guideGoAuthBtn")?.addEventListener("click", () => jumpTab("auth"));
    $("guideGoSyncBtn")?.addEventListener("click", () => jumpTab("sync"));
    $("guideGoSettingsBtn")?.addEventListener("click", () => jumpTab("settings"));
  }

  function openGuideModal(startStep = 0) {
    guideStep = startStep;
    $("guideDontShowChk").checked = localStorage.getItem("miao_guide_dismissed") === "1";
    $("guideBackdrop").classList.remove("hidden");
    renderGuideStep();
  }

  function closeGuideModal() {
    if ($("guideDontShowChk")?.checked) {
      localStorage.setItem("miao_guide_dismissed", "1");
    }
    $("guideBackdrop").classList.add("hidden");
  }

  function initGuide() {
    $("openGuideBtn")?.addEventListener("click", () => openGuideModal(0));
    $("guideCloseBtn")?.addEventListener("click", () => closeGuideModal());
    $("guideBackdrop")?.addEventListener("click", (e) => { if (e.target === $("guideBackdrop")) closeGuideModal(); });
    $("guidePrevBtn")?.addEventListener("click", () => { if (guideStep > 0) { guideStep -= 1; renderGuideStep(); } });
    $("guideNextBtn")?.addEventListener("click", () => {
      const total = _guideStepsData().length;
      if (guideStep < total - 1) { guideStep += 1; renderGuideStep(); }
      else { localStorage.setItem("miao_guide_dismissed", "1"); closeGuideModal(); }
    });

    // Fetch real extension path & auto-open guide on first visit (when not dismissed and auth not yet ready)
    api("/api/auth/config").then((d) => {
      if (d?.extension_path) guideExtPath = d.extension_path;
      if (d?.builtin_browser) guideBuiltinBrowser = d.builtin_browser;
      const dismissed = localStorage.getItem("miao_guide_dismissed") === "1";
      const ready = ["alimama", "sycm"].every((platform) => d?.connections?.[platform]?.ok);
      if (!dismissed && !ready) {
        openGuideModal(0);
      }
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
