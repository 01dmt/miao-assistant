(() => {
  const state = {
    meta: null,
    tab: "overview",
    shop: "",
    start: "",
    end: "",
    explorerDataset: "",
    explorerScope: "",
    explorerSearch: "",
    explorerOffset: 0,
    explorerLimit: 200,
    hourlyDate: "",
    hourlyMode: "cumulative", // "cumulative" | "delta"
    hourlySelectedAd: "",
    hourlySelectedItem: "",
    hourlySelectedFlow: "",
    hourlyFocusItemId: "",
    showWatchManager: false,
    watchedAdsMode: "live", // "live" | "history"
    watchedAdsItemId: "all",
    watchedAdsScene: "all",
    watchedAdsStatus: "all",
    watchedAdsSearch: "",
    sort: {},
  };

  const TAB_TITLES = {
    overview: "经营总览",
    live: "盘中实时",
    hourly: "关注商品 · 小时粒度",
    watched_ads: "关注商品 · 投流",
    products: "商品全览",
    campaigns: "广告投放",
    explorer: "全量数据浏览器",
    health: "数据质量与采集",
  };

  const $ = (id) => document.getElementById(id);

  function esc(v) {
    return String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }
  function isNum(v) { return v !== null && v !== undefined && v !== "" && Number.isFinite(Number(v)); }
  function fmtCny(v, d = 0) {
    if (!isNum(v)) return "—";
    return "¥" + Number(v).toLocaleString("zh-CN", { minimumFractionDigits: d, maximumFractionDigits: d });
  }
  function fmtInt(v) {
    if (!isNum(v)) return "—";
    return Math.round(Number(v)).toLocaleString("zh-CN");
  }
  function fmtNum(v, d = 2) {
    if (!isNum(v)) return "—";
    return Number(v).toLocaleString("zh-CN", { minimumFractionDigits: d, maximumFractionDigits: d });
  }
  function fmtPct(v, d = 1) {
    if (!isNum(v)) return "—";
    return (Number(v) * 100).toFixed(d) + "%";
  }
  function fmtCell(v, fmt) {
    if (v === null || v === undefined || v === "") return "—";
    if (fmt === "amt") return fmtCny(v, 2);
    if (fmt === "pct") return fmtPct(v, 2);
    if (fmt === "int") return fmtInt(v);
    if (fmt === "num") return fmtNum(v, 2);
    return esc(v);
  }
  function fmtDelta(cur, prev) {
    if (!isNum(cur) || !isNum(prev) || Number(prev) === 0) return "";
    const diff = Number(cur) / Number(prev) - 1;
    const cls = diff >= 0 ? "delta-up" : "delta-down";
    return `<span class="${cls}">${diff >= 0 ? "+" : ""}${(diff * 100).toFixed(1)}%</span>`;
  }
  function shortTs(ts) {
    if (!ts) return "—";
    return String(ts).replace("T", " ").replace("+08:00", "");
  }

  async function api(path, params = {}) {
    const usp = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => { if (v !== undefined && v !== null && v !== "") usp.set(k, v); });
    const url = usp.toString() ? `${path}?${usp}` : path;
    const res = await fetch(url);
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }

  function sortRows(rows, key, dir) {
    if (!key) return rows;
    return [...rows].sort((a, b) => {
      const av = a[key], bv = b[key];
      const an = isNum(av), bn = isNum(bv);
      if (av === null || av === undefined || av === "") return 1;
      if (bv === null || bv === undefined || bv === "") return -1;
      const cmp = an && bn ? Number(av) - Number(bv) : String(av).localeCompare(String(bv), "zh-CN");
      return dir === "asc" ? cmp : -cmp;
    });
  }

  function renderComboChart(rows, xKey, barKey, lineKey, barLabel, lineLabel) {
    if (!rows.length) return `<div class="empty-state">当前区间暂无趋势数据</div>`;
    const W = Math.max(680, rows.length * 28), H = 240, padL = 56, padR = 56, padT = 18, padB = 34;
    const innerW = W - padL - padR, innerH = H - padT - padB;
    const maxBar = Math.max(...rows.map((r) => Number(r[barKey]) || 0), 1);
    const maxLine = Math.max(...rows.map((r) => Number(r[lineKey]) || 0), 1);
    const step = innerW / rows.length;
    const barW = Math.max(6, Math.min(20, step * 0.55));

    const grid = [0, 0.25, 0.5, 0.75, 1].map((t) => {
      const y = padT + innerH * (1 - t);
      return `<line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="var(--border)" stroke-dasharray="3 3" />
              <text x="${padL - 6}" y="${y + 4}" text-anchor="end" font-size="10" fill="var(--muted)">${fmtInt(maxBar * t)}</text>
              <text x="${W - padR + 6}" y="${y + 4}" text-anchor="start" font-size="10" fill="var(--muted)">${fmtInt(maxLine * t)}</text>`;
    }).join("");

    const bars = rows.map((r, i) => {
      const v = Number(r[barKey]) || 0;
      const h = (v / maxBar) * innerH;
      const x = padL + i * step + (step - barW) / 2;
      const y = padT + innerH - h;
      const label = `${r[xKey]} | ${barLabel}: ${fmtCny(v, 2)} | ${lineLabel}: ${fmtCny(r[lineKey], 2)}`;
      return `<rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${barW.toFixed(1)}" height="${h.toFixed(1)}" rx="2" fill="var(--chart-1)" opacity="0.78"><title>${esc(label)}</title></rect>`;
    }).join("");

    const pts = rows.map((r, i) => {
      const v = Number(r[lineKey]) || 0;
      const x = padL + i * step + step / 2;
      const y = padT + innerH - (v / maxLine) * innerH;
      return { x, y, r, v };
    });
    const poly = pts.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
    const dots = pts.map((p) => `<circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="3" fill="var(--chart-2)"><title>${esc(p.r[xKey])} ${lineLabel}: ${fmtCny(p.v, 2)}</title></circle>`).join("");

    const every = Math.max(1, Math.ceil(rows.length / 10));
    const xTicks = rows.map((r, i) => {
      if (i % every !== 0 && i !== rows.length - 1) return "";
      const x = padL + i * step + step / 2;
      return `<text x="${x.toFixed(1)}" y="${H - 10}" text-anchor="middle" font-size="10" fill="var(--muted)">${esc(String(r[xKey]).slice(5))}</text>`;
    }).join("");

    return `
      <div class="chart-legend">
        <span><i class="legend-dot" style="background:var(--chart-1)"></i>${esc(barLabel)}（左轴）</span>
        <span><i class="legend-dot" style="background:var(--chart-2)"></i>${esc(lineLabel)}（右轴）</span>
      </div>
      <div class="chart-box">
        <svg viewBox="0 0 ${W} ${H}" style="width:100%;min-width:${Math.min(W, 680)}px;height:240px;">
          ${grid}${bars}
          <polyline fill="none" stroke="var(--chart-2)" stroke-width="2" points="${poly}" />
          ${dots}${xTicks}
        </svg>
      </div>`;
  }

  function renderSimpleBarChart(rows, xKey, yKey, label) {
    if (!rows.length) return `<div class="empty-state">暂无分时数据</div>`;
    const W = Math.max(560, rows.length * 32), H = 190, padL = 48, padR = 16, padT = 16, padB = 30;
    const innerW = W - padL - padR, innerH = H - padT - padB;
    const maxV = Math.max(...rows.map((r) => Number(r[yKey]) || 0), 1);
    const step = innerW / rows.length;
    const barW = Math.max(8, Math.min(24, step * 0.6));
    const bars = rows.map((r, i) => {
      const v = Number(r[yKey]) || 0;
      const h = (v / maxV) * innerH;
      const x = padL + i * step + (step - barW) / 2;
      const y = padT + innerH - h;
      return `<rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${barW.toFixed(1)}" height="${h.toFixed(1)}" rx="3" fill="var(--chart-2)"><title>${esc(r.title || r[xKey])} ${label}: ${fmtCny(v, 2)}</title></rect>
              <text x="${(x + barW / 2).toFixed(1)}" y="${H - 10}" text-anchor="middle" font-size="10" fill="var(--muted)">${esc(r[xKey])}时</text>`;
    }).join("");
    return `<div class="chart-box"><svg viewBox="0 0 ${W} ${H}" style="width:100%;height:190px;">${bars}</svg></div>`;
  }

  async function renderOverview() {
    const data = await api("/api/overview", { shop: state.shop, start: state.start, end: state.end });
    const s = data.summary || {};
    const p = data.previous_summary || {};
    const prevHint = data.previous_period ? `较上期 (${data.previous_period.start_date}~${data.previous_period.end_date})` : "无上期可比";

    const maxChan = Math.max(...(data.channels || []).map((c) => Number(c.spend) || 0), 1);
    const chanHtml = (data.channels || []).length
      ? `<div class="bar-list">${data.channels.map((c) => `
          <div class="bar-row">
            <div class="bar-row-top"><span>${esc(c.label)}</span><strong>${fmtCny(c.spend, 2)}</strong></div>
            <div class="bar-track"><div class="bar-fill" style="width:${(c.spend / maxChan * 100).toFixed(1)}%"></div></div>
          </div>`).join("")}</div>`
      : `<div class="empty-state">无渠道花费分项</div>`;

    $("viewRoot").innerHTML = `
      <div class="notice">${(data.warnings || []).map((w) => `<div>• ${esc(w)}</div>`).join("")}</div>
      <div class="kpi-grid">
        <div class="kpi-card">
          <div class="kpi-label"><span>全店支付额</span>${fmtDelta(s.revenue, p.revenue)}</div>
          <div class="kpi-value">${fmtCny(s.revenue, 0)}</div>
          <div class="kpi-sub">${s.days || 0} 天 · ${prevHint}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label"><span>万相台总花费</span>${fmtDelta(s.ad_spend, p.ad_spend)}</div>
          <div class="kpi-value">${fmtCny(s.ad_spend, 0)}</div>
          <div class="kpi-sub">广告费比 ${fmtPct(s.ad_ratio, 1)}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label"><span>综合 ROAS</span>${fmtDelta(s.roas, p.roas)}</div>
          <div class="kpi-value">${isNum(s.roas) ? fmtNum(s.roas, 2) + "x" : "—"}</div>
          <div class="kpi-sub">全店支付额 ÷ 总花费</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label"><span>成交订单 / 件数</span>${fmtDelta(s.orders, p.orders)}</div>
          <div class="kpi-value">${fmtInt(s.orders)} / ${fmtInt(s.units)}</div>
          <div class="kpi-sub">平均订单额 ${fmtCny(s.avg_order_value, 1)}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label"><span>累计访客 / 买家</span>${fmtDelta(s.uv_sum, p.uv_sum)}</div>
          <div class="kpi-value">${fmtInt(s.uv_sum)}</div>
          <div class="kpi-sub">买家日加总 ${fmtInt(s.buyers_sum)}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label"><span>成功退款额</span>${fmtDelta(s.refund_amt, p.refund_amt)}</div>
          <div class="kpi-value">${fmtCny(s.refund_amt, 0)}</div>
          <div class="kpi-sub">退款占比 ${fmtPct(s.refund_ratio, 1)}</div>
        </div>
      </div>

      <div class="grid-2">
        <div class="card">
          <div class="card-header">
            <div class="card-title">每日支付额与广告花费趋势</div>
            <div class="card-sub">${esc(data.period.start_date)} ~ ${esc(data.period.end_date)}</div>
          </div>
          ${renderComboChart(data.daily, "report_date", "revenue", "ad_spend", "全店支付额", "万相台花费")}
        </div>
        <div class="card">
          <div class="card-header">
            <div class="card-title">万相台花费渠道分布</div>
            <div class="card-sub">alimama.daily_charge 分项</div>
          </div>
          ${chanHtml}
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <div class="card-title">每日大盘明细（${data.daily.length} 天）</div>
          <div class="card-sub">sycm.daily_shop × alimama.daily_charge</div>
        </div>
        <div class="table-wrap">
          <table>
            <thead><tr>
              <th>日期</th><th class="num">支付额</th><th class="num">净支付</th><th class="num">万相台花费</th>
              <th class="num">综合ROAS</th><th class="num">费比</th><th class="num">访客UV</th>
              <th class="num">买家数</th><th class="num">订单数</th><th class="num">件数</th>
              <th class="num">转化率</th><th class="num">客单价</th><th class="num">退款额</th><th class="num">退款率</th>
            </tr></thead>
            <tbody>
              ${[...data.daily].reverse().map((r) => `<tr>
                <td>${esc(r.report_date)}</td>
                <td class="num">${fmtCny(r.revenue, 2)}</td>
                <td class="num">${fmtCny(r.net_revenue, 2)}</td>
                <td class="num">${fmtCny(r.ad_spend, 2)}</td>
                <td class="num">${isNum(r.roas) ? fmtNum(r.roas, 2) + "x" : "—"}</td>
                <td class="num">${fmtPct(r.ad_ratio, 1)}</td>
                <td class="num">${fmtInt(r.uv)}</td>
                <td class="num">${fmtInt(r.buyers)}</td>
                <td class="num">${fmtInt(r.orders)}</td>
                <td class="num">${fmtInt(r.units)}</td>
                <td class="num">${fmtPct(r.pay_rate, 2)}</td>
                <td class="num">${fmtCny(r.pay_pct, 2)}</td>
                <td class="num">${fmtCny(r.refund_amt, 2)}</td>
                <td class="num">${fmtPct(r.refund_rate, 2)}</td>
              </tr>`).join("")}
            </tbody>
          </table>
        </div>
      </div>`;
  }

  async function renderLive() {
    const data = await api("/api/live", { shop: state.shop });
    const sl = data.sycm_live_shop || {};
    const sm = sl.metrics || {};
    const al = data.alimama_live_total || {};
    const am = al.metrics || {};
    const itemsMeta = data.sycm_live_items?.meta;
    const liveItems = data.sycm_live_items?.rows || [];
    const liveCamps = data.alimama_live_campaigns?.rows || [];

    $("viewRoot").innerHTML = `
      <div class="notice">${(data.warnings || []).map((w) => `<div>• ${esc(w)}</div>`).join("")}</div>
      <div class="kpi-grid">
        <div class="kpi-card">
          <div class="kpi-label"><span>生意参谋全店实时支付</span><span class="badge blue">${esc(shortTs(sl.observed_at))}</span></div>
          <div class="kpi-value">${fmtCny(sm.payAmt, 2)}</div>
          <div class="kpi-sub">UV ${fmtInt(sm.itmUv)} · 买家 ${fmtInt(sm.payByrCnt)} · 转化 ${fmtPct(sm.payRate, 2)}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label"><span>万相台实时累计花费</span><span class="badge amber">${esc(shortTs(al.observed_at))}</span></div>
          <div class="kpi-value">${fmtCny(am.charge, 2)}</div>
          <div class="kpi-sub">归因成交 ${fmtCny(am.alipayInshopAmt, 2)} · 实时 ROI ${fmtNum(am.roi, 2)}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label"><span>实时计划有消耗数</span><span class="badge green">${esc(shortTs(data.alimama_live_campaigns?.observed_at))}</span></div>
          <div class="kpi-value">${liveCamps.filter((c) => (Number(c.spend) || 0) > 0).length} / ${liveCamps.length}</div>
          <div class="kpi-sub">计划实时合计 ${fmtCny(liveCamps.reduce((a, b) => a + (Number(b.spend) || 0), 0), 2)}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-label"><span>实时商品榜覆盖</span><span class="badge blue">${esc(shortTs(itemsMeta?.snapshot_at))}</span></div>
          <div class="kpi-value">${itemsMeta ? `${itemsMeta.row_count} / ${itemsMeta.declared_count}` : "—"}</div>
          <div class="kpi-sub">榜内支付 ${fmtCny(liveItems.reduce((a, b) => a + (Number(b.payAmt) || 0), 0), 2)}</div>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <div class="card-title">万相台账户分时花费</div>
          <div class="card-sub">采集于 ${esc(shortTs(data.alimama_live_hours?.observed_at))}（最后一小时未结束）</div>
        </div>
        ${renderSimpleBarChart(data.alimama_live_hours?.rows || [], "hour", "spend", "分时花费")}
      </div>

      <div class="card">
        <div class="card-header">
          <div class="card-title">生意参谋 · 商品实时榜（${liveItems.length} 款）</div>
          <div class="card-sub">快照时间 ${esc(shortTs(itemsMeta?.snapshot_at))}</div>
        </div>
        <div class="table-wrap">
          <table>
            <thead><tr>
              <th class="num">#</th><th>商品</th><th>主档状态</th><th class="num">主档库存</th>
              <th class="num">访客UV</th><th class="num">浏览量</th><th class="num">支付金额</th>
              <th class="num">买家数</th><th class="num">支付件数</th><th class="num">转化率</th>
              <th class="num">客单价</th><th class="num">加购件数</th><th class="num">收藏人数</th>
              <th class="num">淘内搜索UV</th><th class="num">淘内推荐UV</th>
            </tr></thead>
            <tbody>
              ${liveItems.map((r) => `<tr class="clickable" data-item-id="${esc(r.item_id)}" data-item-title="${esc(r.title)}">
                <td class="num">${fmtInt(r.position)}</td>
                <td><span class="cell-title" title="${esc(r.title)}">${esc(r.title)}</span><span class="sub-code">${esc(r.item_id)}</span></td>
                <td><span class="badge ${r.qn_state === "出售中" ? "green" : ""}">${esc(r.qn_state || "—")}</span></td>
                <td class="num">${fmtInt(r.qn_stock)}</td>
                <td class="num">${fmtInt(r.itmUv)}</td>
                <td class="num">${fmtInt(r.itmPv)}</td>
                <td class="num"><strong>${fmtCny(r.payAmt, 2)}</strong></td>
                <td class="num">${fmtInt(r.payByrCnt)}</td>
                <td class="num">${fmtInt(r.payItmCnt)}</td>
                <td class="num">${fmtPct(r.payRate, 2)}</td>
                <td class="num">${fmtCny(r.payPct, 2)}</td>
                <td class="num">${fmtInt(r.itemCartCnt)}</td>
                <td class="num">${fmtInt(r.itemCltByrCnt)}</td>
                <td class="num">${fmtInt(r.taoSeUv)}</td>
                <td class="num">${fmtInt(r.taoRecUv)}</td>
              </tr>`).join("")}
            </tbody>
          </table>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <div class="card-title">万相台 · 盘中计划实时表现（${liveCamps.length} 条）</div>
          <div class="card-sub">采集于 ${esc(shortTs(data.alimama_live_campaigns?.observed_at))}</div>
        </div>
        <div class="table-wrap">
          <table>
            <thead><tr>
              <th>计划名称</th><th>场景</th><th>开关状态</th><th class="num">日预算</th>
              <th class="num">当日花费</th><th class="num">展现</th><th class="num">点击</th>
              <th class="num">CTR</th><th class="num">CPC</th><th class="num">归因成交</th><th class="num">ROI</th>
            </tr></thead>
            <tbody>
              ${liveCamps.map((c) => `<tr>
                <td><span class="cell-title" title="${esc(c.title)}">${esc(c.title)}</span><span class="sub-code">${esc(c.campaign_id)}</span></td>
                <td>${esc(c.scene || "—")}</td>
                <td><span class="badge ${c.display_status === "start" ? "green" : ""}">${esc(c.display_status || "—")}</span></td>
                <td class="num">${fmtCny(c.day_budget, 0)}</td>
                <td class="num"><strong>${fmtCny(c.spend, 2)}</strong></td>
                <td class="num">${fmtInt(c.impressions)}</td>
                <td class="num">${fmtInt(c.clicks)}</td>
                <td class="num">${fmtPct(c.ctr, 2)}</td>
                <td class="num">${fmtCny(c.cpc, 2)}</td>
                <td class="num">${fmtCny(c.attributed_amount, 2)}</td>
                <td class="num">${isNum(c.roi) ? fmtNum(c.roi, 2) : "—"}</td>
              </tr>`).join("")}
            </tbody>
          </table>
        </div>
      </div>`;

    document.querySelectorAll("tr[data-item-id]").forEach((tr) => {
      tr.addEventListener("click", () => openProductDrawer(tr.dataset.itemId, tr.dataset.itemTitle));
    });
  }

  async function renderHourly() {
    const [data, watchData] = await Promise.all([
      api("/api/hourly", { shop: state.shop, date: state.hourlyDate }),
      api("/api/watched", { shop: state.shop }),
    ]);
    state.hourlyDate = data.report_date || "";
    const board = data.link_hourly_board || [];
    const watchedList = watchData.items || [];
    const candidates = watchData.candidates || [];
    const adRows = data.ad_hourly || [];
    const itemRows = data.item_hourly || [];
    const flowRows = data.flow_hourly || [];
    const dates = data.available_dates || [];
    const isDelta = state.hourlyMode === "delta";
    const modeLabel = isDelta ? "小时增量" : "当日累计";

    if (!state.hourlyFocusItemId || !board.some((b) => b.item_id === state.hourlyFocusItemId)) {
      state.hourlyFocusItemId = board.length ? board[0].item_id : "";
    }
    const activeLink = board.find((b) => b.item_id === state.hourlyFocusItemId) || null;
    const linkRows = activeLink ? activeLink.rows : [];

    if (!state.hourlySelectedFlow || !flowRows.some((r) => r.hour === state.hourlySelectedFlow)) {
      state.hourlySelectedFlow = flowRows.length ? flowRows[flowRows.length - 1].hour : "";
    }
    const focusFlowSeries = activeLink
      ? flowRows.filter((s) => s.items && s.items[activeLink.item_id]).map((s) => ({ ...s, ...s.items[activeLink.item_id] }))
      : [];
    const selFocusFlow = focusFlowSeries.find((r) => r.hour === state.hourlySelectedFlow)
      || (focusFlowSeries.length ? focusFlowSeries[focusFlowSeries.length - 1] : null);

    const uvChartRows = linkRows.filter((r) => isNum(isDelta ? r.delta.uv : r.cumulative.uv)).map((r) => ({
      hour: r.hour.slice(0, 2),
      title: `${r.hour} ${modeLabel}访客`,
      val: Math.max(0, Number(isDelta ? r.delta.uv : r.cumulative.uv) || 0),
    }));
    const spendChartRows = linkRows.filter((r) => isNum(isDelta ? r.delta.ztc_spend : r.cumulative.ztc_spend)).map((r) => ({
      hour: r.hour.slice(0, 2),
      title: `${r.hour} ${modeLabel}直通车花费`,
      val: Math.max(0, Number(isDelta ? r.delta.ztc_spend : r.cumulative.ztc_spend) || 0),
    }));

    const watchManagerHtml = state.showWatchManager ? `
      <div class="card" style="border-color:var(--accent);">
        <div class="card-header">
          <div>
            <div class="card-title">管理关注商品（当前 ${watchedList.length} 款）</div>
            <div class="card-sub">加入列表后，每整点自动按「单品总览 + 流量来源 + 万相台计划」采集；也可在终端运行 <code>./scripts/sync.sh link</code> 立即采集</div>
          </div>
          <button class="btn btn-ghost" id="closeWatchMgrBtn">收起</button>
        </div>
        <div class="toolbar" style="margin-bottom:12px;">
          <select class="select" id="watchCandidateSel" style="max-width:260px;">
            <option value="">从本店商品快速选择...</option>
            ${candidates.map((c) => `<option value="${esc(c.item_id)}">[${esc(c.state || "")}] ${esc((c.title || c.item_id).slice(0, 24))} (${esc(c.item_id)})</option>`).join("")}
          </select>
          <input class="input" id="watchItemIdInput" placeholder="或手动输入商品 ID" style="width:170px;" />
          <input class="input" id="watchAliasInput" placeholder="备注（可选，如 188主推）" style="width:170px;" />
          <button class="btn btn-primary" id="watchAddBtn">添加关注商品</button>
        </div>
        <div class="table-wrap" style="max-height:220px;">
          <table>
            <thead><tr><th>商品 ID</th><th>备注</th><th>商品标题</th><th>主档状态</th><th>添加时间</th><th class="num">操作</th></tr></thead>
            <tbody>
              ${watchedList.map((w) => `<tr>
                <td><strong>${esc(w.item_id)}</strong></td>
                <td>${esc(w.alias || "—")}</td>
                <td><span class="cell-title" title="${esc(w.title)}">${esc(w.title)}</span></td>
                <td><span class="badge ${w.qn_state === "出售中" ? "green" : ""}">${esc(w.qn_state || "—")}</span></td>
                <td>${esc(shortTs(w.added_at))}</td>
                <td class="num"><button class="btn" data-remove-watch="${esc(w.item_id)}">移除</button></td>
              </tr>`).join("") || `<tr><td colspan="6" class="empty-state">暂无关注商品</td></tr>`}
            </tbody>
          </table>
        </div>
      </div>` : "";

    $("viewRoot").innerHTML = `
      <div class="notice">${(data.warnings || []).map((w) => `<div>• ${esc(w)}</div>`).join("")}</div>
      ${watchManagerHtml}

      <div class="card">
        <div class="card-header">
          <div>
            <div class="card-title">关注商品 · 小时粒度经营表 <span class="badge ${isDelta ? "amber" : "blue"}">${modeLabel}</span></div>
            <div class="card-sub">${activeLink ? `${activeLink.watched ? "★ 关注中 · " : ""}${activeLink.alias ? `[${esc(activeLink.alias)}] ` : ""}${esc(activeLink.title)}（ID: ${esc(activeLink.item_id)}）` : "当前日期暂无实时数据"}</div>
          </div>
          <div class="toolbar">
            ${board.length ? `<select class="select" id="focusLinkSelect" style="max-width:280px;">
              ${board.map((b) => `<option value="${esc(b.item_id)}" ${b.item_id === state.hourlyFocusItemId ? "selected" : ""}>${b.watched ? "★ " : ""}${esc((b.alias || b.title).slice(0, 22))} (${esc(b.item_id)})</option>`).join("")}
            </select>` : ""}
            <button class="btn" id="toggleWatchMgrBtn">管理关注商品 (${watchedList.length})</button>
            <div class="preset-group" id="hourlyModeToggle">
              <button class="pill ${!isDelta ? "active" : ""}" data-mode="cumulative">累计数据</button>
              <button class="pill ${isDelta ? "active" : ""}" data-mode="delta">增量模式</button>
            </div>
            <select class="select" id="hourlyDateSelect">
              ${dates.map((d) => `<option value="${esc(d)}" ${d === data.report_date ? "selected" : ""}>${esc(d)}</option>`).join("")}
            </select>
            ${activeLink ? `<button class="btn" id="focusLinkDrawerBtn">历史30天 / SKU</button>` : ""}
          </div>
        </div>

        <div class="table-wrap">
          <table>
            <thead><tr>
              <th>整点</th>
              <th class="num">访客<span class="sub-code">全店单品UV</span></th>
              <th class="num">支付人数<span class="sub-code">单品买家数</span></th>
              <th class="num">加购<span class="sub-code">加购件数</span></th>
              <th class="num">收藏<span class="sub-code">收藏人数</span></th>
              <th class="num">搜索访客<span class="sub-code">手淘搜索-商品及其他</span></th>
              <th class="num">搜索成交<span class="sub-code">手淘搜索-商品及其他</span></th>
              <th class="num">直通车点击<span class="sub-code">万相台</span></th>
              <th class="num">直通车花费<span class="sub-code">万相台</span></th>
              <th class="num">直通车直接成交<span class="sub-code">万相台(笔)</span></th>
              <th class="num">直通车加购<span class="sub-code">万相台</span></th>
              <th class="num">直通车收藏<span class="sub-code">宝贝收藏</span></th>
            </tr></thead>
            <tbody>
              ${[...linkRows].reverse().map((r) => {
                const m = isDelta ? r.delta : r.cumulative;
                return `<tr>
                  <td><strong>${esc(r.hour)}</strong>${isDelta && r.span_hours && r.span_hours > 1.35 ? `<span class="sub-code">${r.span_hours.toFixed(1)}h跨度</span>` : ""}</td>
                  <td class="num"><strong>${fmtInt(m.uv)}</strong></td>
                  <td class="num"><strong>${fmtInt(m.pay_buyers)}</strong></td>
                  <td class="num">${fmtInt(m.cart_cnt)}</td>
                  <td class="num">${fmtInt(m.collect_cnt)}</td>
                  <td class="num"><strong>${fmtInt(m.search_item_uv)}</strong></td>
                  <td class="num"><strong>${fmtInt(m.search_item_pay_buyers)}</strong></td>
                  <td class="num"><strong>${fmtInt(m.ztc_clicks)}</strong></td>
                  <td class="num"><strong>${fmtCny(m.ztc_spend, 2)}</strong></td>
                  <td class="num"><strong>${fmtInt(m.ztc_dir_orders)}</strong></td>
                  <td class="num"><strong>${fmtInt(m.ztc_carts)}</strong></td>
                  <td class="num"><strong>${fmtInt(m.ztc_collects)}</strong></td>
                </tr>`;
              }).join("") || `<tr><td colspan="12" class="empty-state">该链接当日暂无整点数据</td></tr>`}
            </tbody>
          </table>
        </div>

        <div style="margin-top:16px;">
          <div class="card-title" style="margin-bottom:6px;">该链接 · 人群推广 &amp; 全站推广（万相台口径 · 按整点 · ${modeLabel}）</div>
          <div class="card-sub" style="margin-bottom:8px;">成交均为万相台「直接成交笔数 (alipayDirNum)」；全站推广未开启或暂无数据时显示 —</div>
          <div class="table-wrap">
            <table>
              <thead><tr>
                <th>整点</th>
                <th class="num">人群花费</th>
                <th class="num">人群点击</th>
                <th class="num">人群直接成交(笔)</th>
                <th class="num">人群加购</th>
                <th class="num">人群收藏</th>
                <th class="num">全站花费</th>
                <th class="num">全站点击</th>
                <th class="num">全站直接成交(笔)</th>
                <th class="num">全站加购</th>
                <th class="num">全站收藏</th>
              </tr></thead>
              <tbody>
                ${[...linkRows].reverse().map((r) => {
                  const m = isDelta ? r.delta : r.cumulative;
                  return `<tr>
                    <td><strong>${esc(r.hour)}</strong></td>
                    <td class="num"><strong>${fmtCny(m.crowd_spend, 2)}</strong></td>
                    <td class="num"><strong>${fmtInt(m.crowd_clicks)}</strong></td>
                    <td class="num"><strong>${fmtInt(m.crowd_dir_orders)}</strong></td>
                    <td class="num"><strong>${fmtInt(m.crowd_carts)}</strong></td>
                    <td class="num"><strong>${fmtInt(m.crowd_collects)}</strong></td>
                    <td class="num">${fmtCny(m.site_spend, 2)}</td>
                    <td class="num">${fmtInt(m.site_clicks)}</td>
                    <td class="num">${fmtInt(m.site_dir_orders)}</td>
                    <td class="num">${fmtInt(m.site_carts)}</td>
                    <td class="num">${fmtInt(m.site_collects)}</td>
                  </tr>`;
                }).join("") || `<tr><td colspan="11" class="empty-state">该链接当日暂无整点数据</td></tr>`}
              </tbody>
            </table>
          </div>
        </div>

        <div class="grid-2" style="grid-template-columns:1fr 1fr;margin-top:14px;">
          <div>
            <div class="card-sub" style="margin-bottom:6px;">该链接 · 每整点${modeLabel}访客</div>
            ${renderSimpleBarChart(uvChartRows, "hour", "val", `${modeLabel}访客`)}
          </div>
          <div>
            <div class="card-sub" style="margin-bottom:6px;">该链接 · 每整点${modeLabel}直通车花费</div>
            ${renderSimpleBarChart(spendChartRows, "hour", "val", `${modeLabel}直通车花费`)}
          </div>
        </div>
      </div>

      ${selFocusFlow ? `<div class="card">
        <div class="card-header">
          <div>
            <div class="card-title">该链接 · 三级流量来源明细（${esc(selFocusFlow.hour)} · ${modeLabel}）</div>
            <div class="card-sub">手淘搜索拆分为「手淘搜索-商品及其他」和「手淘搜索-短视频」，包含所有渠道的 UV 与成交人数</div>
          </div>
          ${focusFlowSeries.length > 1 ? `<select class="select" id="flowHourSelect">
            ${[...focusFlowSeries].reverse().map((s) => `<option value="${esc(s.hour)}" ${s.hour === selFocusFlow.hour ? "selected" : ""}>${esc(s.hour)} (${esc(s.window)})</option>`).join("")}
          </select>` : ""}
        </div>
        <div class="table-wrap" style="max-height:360px;">
          <table>
            <thead><tr>
              <th>流量来源</th><th class="num">层级</th>
              <th class="num">${isDelta ? "小时UV(近似)" : "访客数 UV"}</th>
              <th class="num">UV占比</th>
              <th class="num">${isDelta ? "小时成交人数" : "成交人数"}</th>
              <th class="num">${isDelta ? "小时支付额" : "支付金额"}</th>
              <th class="num">累计转化率</th>
            </tr></thead>
            <tbody>
              ${(selFocusFlow.channels || []).map((ch) => {
                const indent = Math.max(0, (Number(ch.pageLevel) || 1) - 1) * 16;
                const hi = ch.pageName.includes("手淘搜索") || ch.pageName === "关键词推广";
                return `<tr style="${hi ? "background:var(--amber-soft);" : ""}">
                  <td style="padding-left:${10 + indent}px;">${hi ? `<strong>${esc(ch.pageName)}</strong>` : esc(ch.pageName)}<span class="sub-code">${esc(ch.path)}</span></td>
                  <td class="num">L${esc(ch.pageLevel || "")}</td>
                  <td class="num"><strong>${fmtInt(isDelta ? ch.delta_uv : ch.cum_uv)}</strong></td>
                  <td class="num">${fmtPct(ch.cum_uvRatio, 2)}</td>
                  <td class="num"><strong>${fmtInt(isDelta ? ch.delta_payByrCnt : ch.cum_payByrCnt)}</strong></td>
                  <td class="num">${fmtCny(isDelta ? ch.delta_payAmt : ch.cum_payAmt, 2)}</td>
                  <td class="num">${fmtPct(ch.cum_payRate, 2)}</td>
                </tr>`;
              }).join("")}
            </tbody>
          </table>
        </div>
      </div>` : ""}

      <details class="card">
        <summary style="cursor:pointer;font-weight:600;font-size:13px;">展开全店汇总明细（万相台 ${adRows.length} 个整点 / 商品榜 ${itemRows.length} 个整点）</summary>
        <div style="margin-top:12px;" class="table-wrap">
          <table>
            <thead><tr>
              <th>万相台整点</th><th>${isDelta ? "窗口" : "采集时间"}</th>
              <th class="num">${modeLabel}花费</th><th class="num">${modeLabel}点击</th><th class="num">${modeLabel}归因成交</th><th class="num">ROI</th>
            </tr></thead>
            <tbody>
              ${[...adRows].reverse().map((r) => {
                const m = isDelta ? r.delta : r.cumulative;
                return `<tr>
                  <td>${esc(r.hour)}</td>
                  <td>${esc(isDelta ? r.window : shortTs(r.snapshot_at).slice(11))}</td>
                  <td class="num"><strong>${fmtCny(m.spend, 2)}</strong></td>
                  <td class="num">${fmtInt(m.clicks)}</td>
                  <td class="num">${fmtCny(m.attributed_amount, 2)}</td>
                  <td class="num">${isNum(m.roi) ? fmtNum(m.roi, 2) : "—"}</td>
                </tr>`;
              }).join("")}
            </tbody>
          </table>
        </div>
      </details>`;

    $("hourlyModeToggle").querySelectorAll("button[data-mode]").forEach((btn) => {
      btn.addEventListener("click", () => { state.hourlyMode = btn.dataset.mode; renderHourly(); });
    });
    const dSel = $("hourlyDateSelect");
    if (dSel) dSel.addEventListener("change", (e) => {
      state.hourlyDate = e.target.value;
      state.hourlyFocusItemId = "";
      state.hourlySelectedFlow = "";
      renderHourly();
    });
    const fSel = $("focusLinkSelect");
    if (fSel) fSel.addEventListener("change", (e) => { state.hourlyFocusItemId = e.target.value; renderHourly(); });
    const flSel = $("flowHourSelect");
    if (flSel) flSel.addEventListener("change", (e) => { state.hourlySelectedFlow = e.target.value; renderHourly(); });
    const fBtn = $("focusLinkDrawerBtn");
    if (fBtn && activeLink) fBtn.addEventListener("click", () => openProductDrawer(activeLink.item_id, activeLink.title));

    const toggleWatch = $("toggleWatchMgrBtn");
    if (toggleWatch) toggleWatch.addEventListener("click", () => { state.showWatchManager = !state.showWatchManager; renderHourly(); });
    const closeWatch = $("closeWatchMgrBtn");
    if (closeWatch) closeWatch.addEventListener("click", () => { state.showWatchManager = false; renderHourly(); });
    const candSel = $("watchCandidateSel");
    if (candSel) candSel.addEventListener("change", (e) => { if (e.target.value && $("watchItemIdInput")) $("watchItemIdInput").value = e.target.value; });
    const addBtn = $("watchAddBtn");
    if (addBtn) addBtn.addEventListener("click", async () => {
      const iid = ($("watchItemIdInput")?.value || "").trim();
      const alias = ($("watchAliasInput")?.value || "").trim();
      if (!iid) return alert("请输入或选择商品 ID");
      const res = await fetch("/api/watched", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "add", shop: state.shop, item_id: iid, alias }),
      });
      const out = await res.json();
      if (!res.ok) return alert(out.error || "添加失败");
      state.hourlyFocusItemId = iid;
      renderHourly();
    });
    document.querySelectorAll("button[data-remove-watch]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const iid = btn.dataset.removeWatch;
        const res = await fetch("/api/watched", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ action: "remove", shop: state.shop, item_id: iid }),
        });
        const out = await res.json();
        if (!res.ok) return alert(out.error || "移除失败");
        renderHourly();
      });
    });
  }

  async function renderWatchedAds() {
    const data = await api("/api/watched_campaigns", { shop: state.shop, start: state.start, end: state.end });
    const allItems = data.items || [];
    const candidates = data.candidates || [];
    const isLive = state.watchedAdsMode === "live";
    const sortState = state.sort.watched_ads || { key: isLive ? "live_spend" : "spend", dir: "desc" };

    if (state.watchedAdsItemId !== "all" && !allItems.some((it) => it.item_id === state.watchedAdsItemId)) {
      state.watchedAdsItemId = "all";
    }

    const watchManagerHtml = state.showWatchManager ? `
      <div class="card" style="border-color:var(--accent);">
        <div class="card-header">
          <div>
            <div class="card-title">管理关注商品（当前 ${allItems.length} 款）</div>
            <div class="card-sub">加入关注后，此处自动按商品归集其名下所有万相台推广计划；与「关注商品（小时）」共享同一份关注清单</div>
          </div>
          <button class="btn btn-ghost" id="waCloseWatchMgrBtn">收起</button>
        </div>
        <div class="toolbar" style="margin-bottom:12px;">
          <select class="select" id="waCandidateSel" style="max-width:260px;">
            <option value="">从本店商品快速选择...</option>
            ${candidates.map((c) => `<option value="${esc(c.item_id)}">[${esc(c.state || "")}] ${esc((c.title || c.item_id).slice(0, 24))} (${esc(c.item_id)})</option>`).join("")}
          </select>
          <input class="input" id="waItemIdInput" placeholder="或手动输入商品 ID" style="width:170px;" />
          <input class="input" id="waAliasInput" placeholder="备注（可选，如 188主推）" style="width:170px;" />
          <button class="btn btn-primary" id="waAddBtn">添加关注商品</button>
        </div>
        <div class="table-wrap" style="max-height:220px;">
          <table>
            <thead><tr><th>商品 ID</th><th>备注</th><th>商品标题</th><th>主档状态</th><th>添加时间</th><th class="num">操作</th></tr></thead>
            <tbody>
              ${allItems.map((w) => `<tr>
                <td><strong>${esc(w.item_id)}</strong></td>
                <td>${esc(w.alias || "—")}</td>
                <td><span class="cell-title" title="${esc(w.title)}">${esc(w.title)}</span></td>
                <td><span class="badge ${w.qn_state === "出售中" ? "green" : ""}">${esc(w.qn_state || "—")}</span></td>
                <td>${esc(shortTs(w.added_at))}</td>
                <td class="num"><button class="btn" data-wa-remove="${esc(w.item_id)}">移除</button></td>
              </tr>`).join("") || `<tr><td colspan="6" class="empty-state">暂无关注商品</td></tr>`}
            </tbody>
          </table>
        </div>
      </div>` : "";

    const cols = isLive
      ? [
          { key: "title", label: "计划名称" },
          { key: "scene", label: "场景" },
          { key: "display_status", label: "状态" },
          { key: "day_budget", label: "日预算", num: true },
          { key: "live_spend", label: "实时花费", num: true },
          { key: "live_impressions", label: "实时展现", num: true },
          { key: "live_clicks", label: "实时点击", num: true },
          { key: "live_ctr", label: "CTR", num: true },
          { key: "live_cpc", label: "CPC", num: true },
          { key: "live_carts", label: "实时加购", num: true },
          { key: "live_collects", label: "实时收藏", num: true },
          { key: "live_dir_orders", label: "直接成交(笔)", num: true },
          { key: "live_attributed", label: "实时归因成交", num: true },
          { key: "live_roi", label: "实时ROI", num: true },
          { key: "spend", label: "历史区间花费", num: true },
        ]
      : [
          { key: "title", label: "计划名称" },
          { key: "scene", label: "场景" },
          { key: "display_status", label: "状态" },
          { key: "day_budget", label: "日预算", num: true },
          { key: "active_days", label: "有数天数", num: true },
          { key: "spend", label: "区间花费", num: true },
          { key: "impressions", label: "展现", num: true },
          { key: "clicks", label: "点击", num: true },
          { key: "ctr", label: "CTR", num: true },
          { key: "cpc", label: "CPC", num: true },
          { key: "carts", label: "加购", num: true },
          { key: "collects", label: "收藏", num: true },
          { key: "dir_orders", label: "直接成交(笔)", num: true },
          { key: "attributed_amount", label: "15日归因成交", num: true },
          { key: "roi", label: "广告ROI", num: true },
          { key: "live_spend", label: "最新实时花费", num: true },
        ];

    function filterCampaigns(camps) {
      const q = (state.watchedAdsSearch || "").toLowerCase();
      return camps.filter((c) => {
        if (state.watchedAdsScene !== "all" && c.scene !== state.watchedAdsScene) return false;
        if (state.watchedAdsStatus !== "all" && (c.display_status || "unknown") !== state.watchedAdsStatus) return false;
        if (q && !(`${c.title} ${c.campaign_id} ${c.scene}`).toLowerCase().includes(q)) return false;
        return true;
      });
    }

    function renderRow(c) {
      const spendVal = isLive ? c.live_spend : c.spend;
      const roiVal = isLive ? c.live_roi : c.roi;
      const lowRoi = isNum(spendVal) && Number(spendVal) >= (isLive ? 100 : 500) && (!isNum(roiVal) || Number(roiVal) < 1.5);
      const roiHtml = lowRoi
        ? `<span class="badge red">${isNum(roiVal) ? fmtNum(roiVal, 2) : "0.00"}</span>`
        : (isNum(roiVal) ? fmtNum(roiVal, 2) : "—");
      if (isLive) {
        return `<tr>
          <td><span class="cell-title" title="${esc(c.title)}">${esc(c.title)}</span><span class="sub-code">${esc(c.campaign_id)}</span></td>
          <td><span class="badge">${esc(c.scene || "—")}</span></td>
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
      return `<tr>
        <td><span class="cell-title" title="${esc(c.title)}">${esc(c.title)}</span><span class="sub-code">${esc(c.campaign_id)}</span></td>
        <td><span class="badge">${esc(c.scene || "—")}</span></td>
        <td><span class="badge ${c.display_status === "start" ? "green" : ""}">${esc(c.display_status || "—")}</span></td>
        <td class="num">${fmtCny(c.day_budget, 0)}</td>
        <td class="num">${fmtInt(c.active_days)}</td>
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
    }

    const visibleItems = state.watchedAdsItemId === "all"
      ? allItems
      : allItems.filter((it) => it.item_id === state.watchedAdsItemId);

    const cardsHtml = visibleItems.length
      ? visibleItems.map((it) => {
          const s = it.summary || {};
          const filtered = sortRows(filterCampaigns(it.campaigns || []), sortState.key, sortState.dir);
          const sumSpend = isLive ? s.live_spend : s.spend;
          const sumClicks = isLive ? s.live_clicks : s.clicks;
          const sumCpc = isLive ? s.live_cpc : s.cpc;
          const sumCarts = isLive ? s.live_carts : s.carts;
          const sumAttr = isLive ? s.live_attributed : s.attributed_amount;
          const sumRoi = isLive ? s.live_roi : s.roi;

          const sceneBadges = (it.scenes || []).map((sc) => {
            const scSpend = isLive ? sc.live_spend : sc.spend;
            const scRoi = isLive ? sc.live_roi : sc.roi;
            return `<span class="badge blue">${esc(sc.scene)} (${sc.campaign_count}条) · ${fmtCny(scSpend, 2)} · ROI ${isNum(scRoi) ? fmtNum(scRoi, 2) : "—"}</span>`;
          }).join(" ");

          return `
            <div class="card">
              <div class="card-header">
                <div>
                  <div class="card-title">★ ${it.alias ? `[${esc(it.alias)}] ` : ""}${esc(it.title)}</div>
                  <div class="card-sub">
                    商品 ID: ${esc(it.item_id)}
                    ${it.qn_state ? ` · <span class="badge ${it.qn_state === "出售中" ? "green" : ""}">${esc(it.qn_state)}</span>` : ""}
                    · 所属计划 ${s.campaign_count || 0} 条（投放中 ${s.active_campaign_count || 0} 条）
                    ${filtered.length !== (it.campaigns || []).length ? ` · 当前筛选显示 ${filtered.length} 条` : ""}
                  </div>
                </div>
                <div class="toolbar">
                  <button class="btn" data-wa-drawer="${esc(it.item_id)}" data-wa-title="${esc(it.title)}">历史30天 / SKU</button>
                </div>
              </div>

              <div class="kpi-grid" style="margin-bottom:12px;">
                <div class="kpi-card">
                  <div class="kpi-label"><span>${isLive ? "最新实时总花费" : "区间总花费"}</span></div>
                  <div class="kpi-value">${fmtCny(sumSpend, 2)}</div>
                  <div class="kpi-sub">${isLive ? `快照 ${esc(shortTs(data.latest_live_observed_at).slice(5))}` : `${esc(data.period.start_date)} ~ ${esc(data.period.end_date)}`}</div>
                </div>
                <div class="kpi-card">
                  <div class="kpi-label"><span>${isLive ? "实时点击 / CPC" : "区间点击 / CPC"}</span></div>
                  <div class="kpi-value">${fmtInt(sumClicks)}</div>
                  <div class="kpi-sub">平均 CPC ${fmtCny(sumCpc, 2)}</div>
                </div>
                <div class="kpi-card">
                  <div class="kpi-label"><span>${isLive ? "实时加购" : "区间加购"}</span></div>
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

              <div class="table-wrap">
                <table>
                  <thead><tr>
                    ${cols.map((c) => `<th class="sortable ${c.num ? "num" : ""}" data-wa-sort="${c.key}">${esc(c.label)}${sortState.key === c.key ? (sortState.dir === "asc" ? " ▲" : " ▼") : ""}</th>`).join("")}
                  </tr></thead>
                  <tbody>
                    ${filtered.map(renderRow).join("") || `<tr><td colspan="${cols.length}" class="empty-state">${(it.campaigns || []).length ? "当前筛选条件下无匹配计划" : "该关注商品暂无关联万相台计划记录"}</td></tr>`}
                  </tbody>
                </table>
              </div>
            </div>`;
        }).join("")
      : `<div class="card"><div class="empty-state">尚未设置关注商品，请点击上方「管理关注商品」添加后即可按商品查看所属投流计划。</div></div>`;

    $("viewRoot").innerHTML = `
      <div class="notice">${(data.warnings || []).map((w) => `<div>• ${esc(w)}</div>`).join("")}</div>
      ${watchManagerHtml}

      <div class="card">
        <div class="card-header" style="margin-bottom:0;">
          <div>
            <div class="card-title">关注商品 · 投流计划总览 <span class="badge ${isLive ? "blue" : "amber"}">${isLive ? "盘中实时快照" : "历史区间汇总"}</span></div>
            <div class="card-sub">共 ${allItems.length} 款关注商品 · ${isLive ? `最新实时快照：${esc(shortTs(data.latest_live_observed_at))}` : `历史区间：${esc(data.period.start_date)} ~ ${esc(data.period.end_date)}`}</div>
          </div>
          <div class="toolbar">
            <div class="preset-group" id="waModeToggle">
              <button class="pill ${isLive ? "active" : ""}" data-mode="live">盘中实时</button>
              <button class="pill ${!isLive ? "active" : ""}" data-mode="history">历史区间</button>
            </div>
            ${allItems.length > 1 ? `<select class="select" id="waItemSelect" style="max-width:220px;">
              <option value="all" ${state.watchedAdsItemId === "all" ? "selected" : ""}>全部关注商品 (${allItems.length})</option>
              ${allItems.map((it) => `<option value="${esc(it.item_id)}" ${it.item_id === state.watchedAdsItemId ? "selected" : ""}>★ ${esc((it.alias || it.title).slice(0, 18))} (${esc(it.item_id)})</option>`).join("")}
            </select>` : ""}
            <select class="select" id="waSceneSelect">
              <option value="all" ${state.watchedAdsScene === "all" ? "selected" : ""}>全部场景</option>
              <option value="关键词推广" ${state.watchedAdsScene === "关键词推广" ? "selected" : ""}>关键词推广</option>
              <option value="精准人群推广" ${state.watchedAdsScene === "精准人群推广" ? "selected" : ""}>精准人群推广</option>
              <option value="货品全站推广" ${state.watchedAdsScene === "货品全站推广" ? "selected" : ""}>货品全站推广</option>
            </select>
            <select class="select" id="waStatusSelect">
              <option value="all" ${state.watchedAdsStatus === "all" ? "selected" : ""}>全部状态</option>
              <option value="start" ${state.watchedAdsStatus === "start" ? "selected" : ""}>投放中 (start)</option>
              <option value="pause" ${state.watchedAdsStatus === "pause" ? "selected" : ""}>已暂停 (pause)</option>
            </select>
            <input class="input" id="waSearchInput" value="${esc(state.watchedAdsSearch)}" placeholder="搜索计划名 / ID..." style="width:160px;" />
            <button class="btn" id="waToggleWatchMgrBtn">管理关注商品 (${allItems.length})</button>
          </div>
        </div>
      </div>

      ${cardsHtml}`;

    $("waModeToggle").querySelectorAll("button[data-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.watchedAdsMode = btn.dataset.mode;
        state.sort.watched_ads = { key: state.watchedAdsMode === "live" ? "live_spend" : "spend", dir: "desc" };
        renderWatchedAds();
      });
    });
    const itemSel = $("waItemSelect");
    if (itemSel) itemSel.addEventListener("change", (e) => { state.watchedAdsItemId = e.target.value; renderWatchedAds(); });
    $("waSceneSelect").addEventListener("change", (e) => { state.watchedAdsScene = e.target.value; renderWatchedAds(); });
    $("waStatusSelect").addEventListener("change", (e) => { state.watchedAdsStatus = e.target.value; renderWatchedAds(); });
    $("waSearchInput").addEventListener("input", (e) => {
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
    document.querySelectorAll("button[data-wa-drawer]").forEach((btn) => {
      btn.addEventListener("click", () => openProductDrawer(btn.dataset.waDrawer, btn.dataset.waTitle));
    });

    const toggleWatch = $("waToggleWatchMgrBtn");
    if (toggleWatch) toggleWatch.addEventListener("click", () => { state.showWatchManager = !state.showWatchManager; renderWatchedAds(); });
    const closeWatch = $("waCloseWatchMgrBtn");
    if (closeWatch) closeWatch.addEventListener("click", () => { state.showWatchManager = false; renderWatchedAds(); });
    const candSel = $("waCandidateSel");
    if (candSel) candSel.addEventListener("change", (e) => { if (e.target.value && $("waItemIdInput")) $("waItemIdInput").value = e.target.value; });
    const addBtn = $("waAddBtn");
    if (addBtn) addBtn.addEventListener("click", async () => {
      const iid = ($("waItemIdInput")?.value || "").trim();
      const alias = ($("waAliasInput")?.value || "").trim();
      if (!iid) return alert("请输入或选择商品 ID");
      const res = await fetch("/api/watched", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "add", shop: state.shop, item_id: iid, alias }),
      });
      const out = await res.json();
      if (!res.ok) return alert(out.error || "添加失败");
      renderWatchedAds();
    });
    document.querySelectorAll("button[data-wa-remove]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const iid = btn.dataset.waRemove;
        const res = await fetch("/api/watched", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ action: "remove", shop: state.shop, item_id: iid }),
        });
        const out = await res.json();
        if (!res.ok) return alert(out.error || "移除失败");
        renderWatchedAds();
      });
    });
  }

  async function renderProducts() {
    const data = await api("/api/products", { shop: state.shop, start: state.start, end: state.end });
    let search = "", statusFilter = "all";
    const sortState = state.sort.products || { key: "revenue", dir: "desc" };

    const cols = [
      { key: "title", label: "商品（点击看趋势/SKU）" },
      { key: "state", label: "状态" },
      { key: "price", label: "主档价", num: true, fmt: "amt" },
      { key: "stock", label: "库存", num: true, fmt: "int" },
      { key: "revenue", label: "区间支付额", num: true, fmt: "amt" },
      { key: "units", label: "件数", num: true, fmt: "int" },
      { key: "uv", label: "访客加总", num: true, fmt: "int" },
      { key: "ad_spend", label: "推广花费", num: true, fmt: "amt" },
      { key: "ad_revenue", label: "15日归因成交", num: true, fmt: "amt" },
      { key: "ad_roi", label: "广告ROI", num: true, fmt: "num" },
      { key: "total_roas", label: "综合ROAS", num: true, fmt: "num" },
      { key: "refund_amt", label: "退款额", num: true, fmt: "amt" },
      { key: "refund_share", label: "退款占比", num: true, fmt: "pct" },
      { key: "live_revenue", label: "今日实时支付", num: true, fmt: "amt" },
    ];

    function paint() {
      let rows = data.rows.filter((r) => {
        if (statusFilter !== "all" && r.state !== statusFilter) return false;
        if (search && !(`${r.title} ${r.item_id}`).toLowerCase().includes(search.toLowerCase())) return false;
        return true;
      });
      rows = sortRows(rows, sortState.key, sortState.dir);

      const tbody = rows.map((r) => `
        <tr class="clickable" data-item-id="${esc(r.item_id)}" data-item-title="${esc(r.title)}">
          <td><span class="cell-title" title="${esc(r.title)}">${esc(r.title)}</span><span class="sub-code">${esc(r.item_id)}</span></td>
          <td><span class="badge ${r.state === "出售中" ? "green" : ""}">${esc(r.state)}</span></td>
          <td class="num">${fmtCny(r.price, 2)}</td>
          <td class="num">${fmtInt(r.stock)}</td>
          <td class="num"><strong>${fmtCny(r.revenue, 2)}</strong></td>
          <td class="num">${fmtInt(r.units)}</td>
          <td class="num">${fmtInt(r.uv)}</td>
          <td class="num">${fmtCny(r.ad_spend, 2)}</td>
          <td class="num">${fmtCny(r.ad_revenue, 2)}</td>
          <td class="num">${isNum(r.ad_roi) ? fmtNum(r.ad_roi, 2) : "—"}</td>
          <td class="num">${isNum(r.total_roas) ? fmtNum(r.total_roas, 2) + "x" : "—"}</td>
          <td class="num">${fmtCny(r.refund_amt, 2)}</td>
          <td class="num">${fmtPct(r.refund_share, 1)}</td>
          <td class="num">${fmtCny(r.live_revenue, 2)}</td>
        </tr>`).join("");

      $("prodCount").textContent = `${rows.length} / ${data.count} 款`;
      $("prodBody").innerHTML = tbody || `<tr><td colspan="${cols.length}" class="empty-state">无匹配商品</td></tr>`;
      $("prodBody").querySelectorAll("tr[data-item-id]").forEach((tr) => {
        tr.addEventListener("click", () => openProductDrawer(tr.dataset.itemId, tr.dataset.itemTitle));
      });
    }

    $("viewRoot").innerHTML = `
      <div class="card">
        <div class="card-header">
          <div>
            <div class="card-title">商品全览（千牛主档 × 生意参谋 × 万相台 × 退款 × 实时榜）</div>
            <div class="card-sub" id="prodCount"></div>
          </div>
          <div class="toolbar">
            <select class="select" id="prodStatus">
              <option value="all">全部状态</option>
              <option value="出售中">出售中</option>
              <option value="仓库中">仓库中</option>
              <option value="未在主档">未在主档</option>
            </select>
            <input class="input" id="prodSearch" placeholder="搜索商品标题或 ID..." />
          </div>
        </div>
        <div class="table-wrap">
          <table>
            <thead><tr>
              ${cols.map((c) => `<th class="sortable ${c.num ? "num" : ""}" data-sort="${c.key}">${esc(c.label)}${sortState.key === c.key ? (sortState.dir === "asc" ? " ▲" : " ▼") : ""}</th>`).join("")}
            </tr></thead>
            <tbody id="prodBody"></tbody>
          </table>
        </div>
      </div>`;

    $("prodStatus").addEventListener("change", (e) => { statusFilter = e.target.value; paint(); });
    $("prodSearch").addEventListener("input", (e) => { search = e.target.value; paint(); });
    document.querySelectorAll("th[data-sort]").forEach((th) => {
      th.addEventListener("click", () => {
        const k = th.dataset.sort;
        sortState.dir = sortState.key === k && sortState.dir === "desc" ? "asc" : "desc";
        sortState.key = k;
        state.sort.products = sortState;
        paint();
      });
    });
    paint();
  }

  async function openProductDrawer(itemId, title) {
    $("drawerTitle").textContent = title || itemId;
    $("drawerSub").textContent = `商品 ID: ${itemId} · ${state.start} ~ ${state.end}`;
    $("drawerBody").innerHTML = `<div class="empty-state">加载单品详情中...</div>`;
    $("drawerBackdrop").classList.remove("hidden");
    $("detailDrawer").classList.remove("hidden");
    try {
      const d = await api("/api/product_detail", { shop: state.shop, item_id: itemId, start: state.start, end: state.end });
      $("drawerBody").innerHTML = `
        <div class="card">
          <div class="card-title" style="margin-bottom:8px;">每日支付额 vs 单品广告花费</div>
          ${renderComboChart(d.daily, "report_date", "revenue", "ad_spend", "商品支付额", "单品广告花费")}
        </div>
        <div class="card">
          <div class="card-title" style="margin-bottom:8px;">关联千牛 SKU（${d.skus.length} 条）</div>
          ${d.skus.length ? `<div class="table-wrap" style="max-height:220px;"><table>
            <thead><tr><th>SKU ID</th><th>规格/标题</th><th>属性摘要</th></tr></thead>
            <tbody>${d.skus.map((s) => `<tr>
              <td>${esc(s.sku_id)}</td>
              <td>${esc(s.title)}</td>
              <td>${esc(JSON.stringify(s.attrs))}</td>
            </tr>`).join("")}</tbody></table></div>` : `<div class="card-sub">暂未匹配到 SKU 记录</div>`}
        </div>
        <div class="card">
          <div class="card-title" style="margin-bottom:8px;">关联万相台推广单元（${d.promo_units.length} 条）</div>
          ${d.promo_units.length ? `<div class="table-wrap" style="max-height:220px;"><table>
            <thead><tr><th>单元</th><th>名称</th><th>属性</th></tr></thead>
            <tbody>${d.promo_units.map((u) => `<tr>
              <td>${esc(u.entity_id)}</td>
              <td>${esc(u.title)}</td>
              <td>${esc(JSON.stringify(u.attrs))}</td>
            </tr>`).join("")}</tbody></table></div>` : `<div class="card-sub">暂无关联推广单元</div>`}
        </div>`;
    } catch (err) {
      $("drawerBody").innerHTML = `<div class="empty-state">加载失败：${esc(err.message)}</div>`;
    }
  }

  async function renderCampaigns() {
    const data = await api("/api/campaigns", { shop: state.shop, start: state.start, end: state.end });
    let search = "", statusFilter = "all";
    const sortState = state.sort.campaigns || { key: "spend", dir: "desc" };

    function paint() {
      let rows = data.rows.filter((r) => {
        if (statusFilter !== "all" && (r.display_status || "unknown") !== statusFilter) return false;
        if (search && !(`${r.title} ${r.campaign_id} ${r.scene}`).toLowerCase().includes(search.toLowerCase())) return false;
        return true;
      });
      rows = sortRows(rows, sortState.key, sortState.dir);
      $("campBody").innerHTML = rows.map((r) => {
        const lowRoi = isNum(r.spend) && r.spend >= 500 && (!isNum(r.roi) || r.roi < 1.5);
        return `<tr>
          <td><span class="cell-title" title="${esc(r.title)}">${esc(r.title)}</span><span class="sub-code">${esc(r.campaign_id)}</span></td>
          <td>${esc(r.scene || "—")}</td>
          <td><span class="badge ${r.display_status === "start" ? "green" : ""}">${esc(r.display_status || "—")}</span></td>
          <td class="num">${fmtCny(r.day_budget, 0)}</td>
          <td class="num"><strong>${fmtCny(r.spend, 2)}</strong></td>
          <td class="num">${fmtInt(r.impressions)}</td>
          <td class="num">${fmtInt(r.clicks)}</td>
          <td class="num">${fmtPct(r.ctr, 2)}</td>
          <td class="num">${fmtCny(r.cpc, 2)}</td>
          <td class="num">${fmtInt(r.carts)}</td>
          <td class="num">${fmtCny(r.attributed_amount, 2)}</td>
          <td class="num">${lowRoi ? `<span class="badge red">${isNum(r.roi) ? fmtNum(r.roi, 2) : "0.00"}</span>` : (isNum(r.roi) ? fmtNum(r.roi, 2) : "—")}</td>
          <td class="num">${fmtCny(r.live_spend, 2)}</td>
        </tr>`;
      }).join("") || `<tr><td colspan="13" class="empty-state">无匹配计划</td></tr>`;
    }

    $("viewRoot").innerHTML = `
      <div class="kpi-grid">
        ${(data.scenes || []).map((sc) => `
          <div class="kpi-card">
            <div class="kpi-label"><span>场景：${esc(sc.scene)}</span><span class="badge">${sc.days} 天有数</span></div>
            <div class="kpi-value">${fmtCny(sc.spend, 0)}</div>
            <div class="kpi-sub">归因成交 ${fmtCny(sc.attributed_amount, 0)} · ROI ${fmtNum(sc.roi, 2)}</div>
          </div>`).join("")}
      </div>
      <div class="card">
        <div class="card-header">
          <div>
            <div class="card-title">广告计划全览（${data.count} 条）</div>
            <div class="card-sub">15 天归因口径；花费 ≥ ¥500 且 ROI &lt; 1.5 标红提示</div>
          </div>
          <div class="toolbar">
            <select class="select" id="campStatus">
              <option value="all">全部状态</option>
              <option value="start">投放中 (start)</option>
              <option value="pause">已暂停 (pause)</option>
            </select>
            <input class="input" id="campSearch" placeholder="搜索计划名 / ID / 场景..." />
          </div>
        </div>
        <div class="table-wrap">
          <table>
            <thead><tr>
              <th class="sortable" data-sort="title">计划名称</th>
              <th class="sortable" data-sort="scene">场景</th>
              <th>状态</th>
              <th class="sortable num" data-sort="day_budget">日预算</th>
              <th class="sortable num" data-sort="spend">区间花费</th>
              <th class="sortable num" data-sort="impressions">展现</th>
              <th class="sortable num" data-sort="clicks">点击</th>
              <th class="sortable num" data-sort="ctr">CTR</th>
              <th class="sortable num" data-sort="cpc">CPC</th>
              <th class="sortable num" data-sort="carts">加购</th>
              <th class="sortable num" data-sort="attributed_amount">归因成交</th>
              <th class="sortable num" data-sort="roi">ROI</th>
              <th class="sortable num" data-sort="live_spend">今日实时花费</th>
            </tr></thead>
            <tbody id="campBody"></tbody>
          </table>
        </div>
      </div>`;

    $("campStatus").addEventListener("change", (e) => { statusFilter = e.target.value; paint(); });
    $("campSearch").addEventListener("input", (e) => { search = e.target.value; paint(); });
    document.querySelectorAll("th[data-sort]").forEach((th) => {
      th.addEventListener("click", () => {
        const k = th.dataset.sort;
        sortState.dir = sortState.key === k && sortState.dir === "desc" ? "asc" : "desc";
        sortState.key = k;
        state.sort.campaigns = sortState;
        paint();
      });
    });
    paint();
  }

  async function renderExplorer() {
    const datasets = state.meta?.datasets || [];
    if (!state.explorerDataset && datasets.length) {
      const firstNonEmpty = datasets.find((d) => d.row_count > 0) || datasets[0];
      state.explorerDataset = firstNonEmpty.dataset;
    }

    const listHtml = datasets.map((d) => `
      <button class="dataset-item ${d.dataset === state.explorerDataset ? "active" : ""}" data-ds="${esc(d.dataset)}">
        <span class="dataset-name">${esc(d.dataset)}</span>
        <span class="dataset-meta">
          <span>${esc(d.source || "")}</span>
          <strong>${fmtInt(d.row_count)} 行</strong>
        </span>
      </button>`).join("");

    $("viewRoot").innerHTML = `
      <div class="explorer-layout">
        <div class="card">
          <div class="card-header"><div class="card-title">全部数据集 (${datasets.length})</div></div>
          <div class="dataset-list" id="dsList">${listHtml}</div>
        </div>
        <div class="card" id="dsDetail"><div class="empty-state">正在加载数据集...</div></div>
      </div>`;

    $("dsList").querySelectorAll("button[data-ds]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.explorerDataset = btn.dataset.ds;
        state.explorerScope = "";
        state.explorerOffset = 0;
        renderExplorer();
      });
    });

    await loadExplorerTable();
  }

  async function loadExplorerTable() {
    const ds = state.explorerDataset;
    if (!ds) return;
    const isHistory = ds.includes("daily") || ds === "alimama.campaigns";
    const data = await api("/api/dataset", {
      dataset: ds,
      shop: state.shop,
      start: isHistory ? state.start : "",
      end: isHistory ? state.end : "",
      scope: state.explorerScope,
      q: state.explorerSearch,
      limit: state.explorerLimit,
      offset: state.explorerOffset,
    });

    const csvParams = new URLSearchParams({
      dataset: ds,
      shop: state.shop,
      ...(isHistory && state.start ? { start: state.start } : {}),
      ...(isHistory && state.end ? { end: state.end } : {}),
      ...(state.explorerScope ? { scope: state.explorerScope } : {}),
      ...(state.explorerSearch ? { q: state.explorerSearch } : {}),
    });

    const cols = data.columns || [];
    const rows = data.rows || [];
    const total = data.total || 0;
    const startIdx = total ? data.offset + 1 : 0;
    const endIdx = Math.min(data.offset + rows.length, total);

    $("dsDetail").innerHTML = `
      <div class="card-header">
        <div>
          <div class="card-title">${esc(ds)} · ${esc(data.meta?.source || "")}</div>
          <div class="card-sub">粒度：${esc(data.meta?.grain || "—")} ｜ 口径：${esc(data.meta?.boundary || "—")}</div>
        </div>
        <div class="toolbar">
          ${(data.scopes || []).length > 1 ? `
            <select class="select" id="expScope">
              <option value="">全部批次/范围 (${data.scopes.length})</option>
              ${data.scopes.map((sc) => `<option value="${esc(sc)}" ${sc === state.explorerScope ? "selected" : ""}>${esc(sc)}</option>`).join("")}
            </select>` : ""}
          <input class="input" id="expSearch" value="${esc(state.explorerSearch)}" placeholder="按 ID / 名称 / 属性搜索..." />
          <a class="btn btn-primary" href="/api/dataset.csv?${csvParams}" download>导出 CSV</a>
        </div>
      </div>

      <div class="card-sub" style="margin-bottom:8px;display:flex;justify-content:space-between;align-items:center;">
        <span>共 ${fmtInt(total)} 行，当前显示 ${startIdx}–${endIdx}，共 ${cols.length} 列（含全部指标与属性）</span>
        <span class="toolbar">
          <button class="btn" id="expPrev" ${data.offset <= 0 ? "disabled" : ""}>上一页</button>
          <button class="btn" id="expNext" ${data.offset + data.limit >= total ? "disabled" : ""}>下一页</button>
        </span>
      </div>

      <div class="table-wrap">
        <table>
          <thead><tr>
            ${cols.map((c) => `<th class="${c.kind === "metric" || c.fmt === "int" ? "num" : ""}" title="${esc(c.raw_key || c.key)}">${esc(c.label)}${c.raw_key && c.raw_key !== c.label ? `<span class="sub-code">${esc(c.raw_key)}</span>` : ""}</th>`).join("")}
          </tr></thead>
          <tbody>
            ${rows.map((r) => `<tr>
              ${cols.map((c) => {
                const isNumCol = c.kind === "metric" || c.fmt === "int";
                const val = fmtCell(r[c.key], c.fmt);
                return `<td class="${isNumCol ? "num" : ""}">${c.key === "title" ? `<span class="cell-title" title="${esc(r[c.key])}">${val}</span>` : val}</td>`;
              }).join("")}
            </tr>`).join("") || `<tr><td colspan="${Math.max(cols.length, 1)}" class="empty-state">当前条件下无数据行</td></tr>`}
          </tbody>
        </table>
      </div>`;

    const scEl = $("expScope");
    if (scEl) scEl.addEventListener("change", (e) => { state.explorerScope = e.target.value; state.explorerOffset = 0; loadExplorerTable(); });
    $("expSearch").addEventListener("keydown", (e) => {
      if (e.key === "Enter") { state.explorerSearch = e.target.value.trim(); state.explorerOffset = 0; loadExplorerTable(); }
    });
    $("expPrev").addEventListener("click", () => { state.explorerOffset = Math.max(0, state.explorerOffset - state.explorerLimit); loadExplorerTable(); });
    $("expNext").addEventListener("click", () => { state.explorerOffset += state.explorerLimit; loadExplorerTable(); });
  }

  async function renderHealth() {
    const data = await api("/api/health", { shop: state.shop });
    const shopArg = state.shop ? ` --shop ${state.shop}` : "";
    $("viewRoot").innerHTML = `
      <div class="card">
        <div class="card-header">
          <div class="card-title">脚本化数据采集命令（不依赖 Agent，直接终端运行）</div>
          <div class="card-sub">运行完成后点右上角「重新读取数据库」即可实时更新面板</div>
        </div>
        <div class="code-block"># 查看本地库覆盖状态
./scripts/sync.sh status

# 检查万相台 & 生意参谋登录状态
./scripts/sync.sh doctor

# 一键采集今日盘中实时数据（商品实时榜 + 万相台计划实时/状态）
./scripts/sync.sh live${esc(shopArg)}

# 一键补齐历史日结数据（默认自动从上次入库日期补到昨天，也可用 --days 7）
./scripts/sync.sh history${esc(shopArg)} --days 7

# 一键全量同步（若历史未到昨天则先补历史，再采盘中实时）
./scripts/sync.sh all${esc(shopArg)}</div>
      </div>

      <div class="card">
        <div class="card-header">
          <div class="card-title">数据集覆盖总览（${data.coverage.length} 个）</div>
        </div>
        <div class="table-wrap">
          <table>
            <thead><tr>
              <th>数据集</th><th>来源</th><th>粒度</th><th>起始日</th><th>最新日</th>
              <th class="num">行数</th><th class="num">核对完整</th><th class="num">有返回</th><th class="num">缺口批次</th><th>口径边界</th>
            </tr></thead>
            <tbody>
              ${data.coverage.map((c) => `<tr>
                <td><strong>${esc(c.dataset)}</strong></td>
                <td>${esc(c.source)}</td>
                <td>${esc(c.grain)}</td>
                <td>${esc(c.first_date || "—")}</td>
                <td>${esc(c.last_date || "—")}</td>
                <td class="num">${fmtInt(c.row_count)}</td>
                <td class="num">${fmtInt(c.counted_batches)}</td>
                <td class="num">${fmtInt(c.reported_batches)}</td>
                <td class="num">${c.gap_batches > 0 ? `<span class="badge red">${c.gap_batches}</span>` : `<span class="badge green">0</span>`}</td>
                <td>${esc(c.boundary)}</td>
              </tr>`).join("")}
            </tbody>
          </table>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <div class="card-title">缺口 / 异常批次明细（${data.gaps.length} 条）</div>
          <div class="card-sub">status IN ('partial', 'missing', 'error')</div>
        </div>
        ${data.gaps.length ? `<div class="table-wrap"><table>
          <thead><tr><th>数据集</th><th>日期</th><th>范围</th><th>状态</th><th class="num">入库/源数</th><th>说明</th></tr></thead>
          <tbody>${data.gaps.map((g) => `<tr>
            <td>${esc(g.dataset)}</td><td>${esc(g.report_date)}</td><td>${esc(g.scope)}</td>
            <td><span class="badge amber">${esc(g.status)}</span></td>
            <td class="num">${g.row_count} / ${g.source_count ?? "—"}</td>
            <td>${esc(g.note)}</td>
          </tr>`).join("")}</tbody></table></div>` : `<div class="empty-state">当前无缺口批次</div>`}
      </div>`;
  }

  async function renderActiveTab() {
    $("pageTitle").textContent = TAB_TITLES[state.tab] || "数据看板";
    $("viewRoot").innerHTML = `<div class="empty-state">加载中...</div>`;
    try {
      if (state.tab === "overview") await renderOverview();
      else if (state.tab === "live") await renderLive();
      else if (state.tab === "hourly") await renderHourly();
      else if (state.tab === "watched_ads") await renderWatchedAds();
      else if (state.tab === "products") await renderProducts();
      else if (state.tab === "campaigns") await renderCampaigns();
      else if (state.tab === "explorer") await renderExplorer();
      else if (state.tab === "health") await renderHealth();
    } catch (err) {
      $("viewRoot").innerHTML = `<div class="card"><div class="empty-state">加载失败：${esc(err.message)}</div></div>`;
    }
  }

  function applyDatePreset(days) {
    const maxD = state.meta?.history_range?.max_date;
    const minD = state.meta?.history_range?.min_date;
    if (!maxD || !minD) return;
    if (days === "all") {
      state.start = minD;
      state.end = maxD;
    } else {
      const end = new Date(maxD + "T00:00:00");
      const start = new Date(end);
      start.setDate(end.getDate() - (Number(days) - 1));
      const iso = start.toISOString().slice(0, 10);
      state.start = iso < minD ? minD : iso;
      state.end = maxD;
    }
    $("startDate").value = state.start;
    $("endDate").value = state.end;
  }

  async function init() {
    const savedTheme = localStorage.getItem("shop_dashboard_theme");
    if (savedTheme === "dark") document.documentElement.setAttribute("data-theme", "dark");

    $("themeToggle").addEventListener("click", () => {
      const dark = document.documentElement.getAttribute("data-theme") === "dark";
      document.documentElement.setAttribute("data-theme", dark ? "light" : "dark");
      localStorage.setItem("shop_dashboard_theme", dark ? "light" : "dark");
    });

    $("mainNav").querySelectorAll(".nav-item").forEach((btn) => {
      btn.addEventListener("click", () => {
        $("mainNav").querySelectorAll(".nav-item").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        state.tab = btn.dataset.tab;
        renderActiveTab();
      });
    });

    $("datePresets").querySelectorAll(".pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        $("datePresets").querySelectorAll(".pill").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        applyDatePreset(btn.dataset.days);
        renderActiveTab();
      });
    });

    $("startDate").addEventListener("change", (e) => { state.start = e.target.value; renderActiveTab(); });
    $("endDate").addEventListener("change", (e) => { state.end = e.target.value; renderActiveTab(); });
    $("refreshBtn").addEventListener("click", async () => { await loadMeta(false); await renderActiveTab(); });

    const closeDrawer = () => {
      $("drawerBackdrop").classList.add("hidden");
      $("detailDrawer").classList.add("hidden");
    };
    $("drawerClose").addEventListener("click", closeDrawer);
    $("drawerBackdrop").addEventListener("click", closeDrawer);

    await loadMeta(true);
    await renderActiveTab();
  }

  async function loadMeta(resetDates) {
    state.meta = await api("/api/meta", { shop: state.shop });
    state.shop = state.meta.active_shop || "";
    $("shopTitle").textContent = state.shop || "店铺数据看板";
    $("shopBadge").textContent = state.shop || "本地 SQLite";
    $("latestTs").textContent = shortTs(state.meta.latest_observed_at).slice(5);
    const hr = state.meta.history_range || {};
    $("historyRange").textContent = hr.min_date && hr.max_date ? `${hr.min_date.slice(5)} ~ ${hr.max_date.slice(5)}` : "—";
    if (resetDates) applyDatePreset("all");
  }

  init();
})();
