"""受限的千牛已登录页面导入工具。

当前 Mac 上可用的授权本地取数桥（taobao-cli 取数桥扩展）只允许评价列表等固定
路由，没有 ``trade.taobao.com`` 的订单列表/详情/快照接口；不修改扩展就无法从
Python 直接调用订单接口。本模块提供一条不导出登录凭据、只读固定接口、由用户
主动触发的导入路径：

1. 用户在已登录的千牛「已卖出订单」页面点击固定书签；
2. 书签只在 ``https://qn.taobao.com/home.htm/trade-platform/tp/sold`` 已卖出
   订单页面运行，拒绝重定向，按用户输入的订单号读取固定的已卖出订单列表、
   订单详情和商品快照接口；
3. 独立校验列表/详情订单号与店铺（冲突即停止），结构化解析同一个
   ``itemSnapDO`` 对象，只接受能明确归属当前子单的商品 ID；不跨对象拼接、
   不使用 eval；只输出白名单字段并下载一个 JSON 快照；
4. 用户把 JSON 放入喵助理的千牛导入目录（默认
   ``<db_path 所在目录>/qianniu_exports/``），适配器再读取该快照。

书签不读取/导出 cookie、token、买家昵称、地址、电话，也不接受任意 URL 或脚本；
它不是自动实时查询，快照不会自动刷新，过期需要用户重新生成。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

PAGE_IMPORT_SCHEMA = "miao.qianniu_order_page.v1"
QIANNIU_SOLD_PAGE = "https://qn.taobao.com/home.htm/trade-platform/tp/sold"


_BOOKMARKLET_JS = r"""
(async () => {
  const Q = "https://qn.taobao.com";
  const LIST = "https://trade.taobao.com/trade/itemlist/asyncSold.htm?event_submit_do_query=1&_input_charset=utf8";
  const DETAIL = "https://trade.taobao.com/detail/orderDetailQianNiu.htm";
  const SNAP = "https://trade.taobao.com/trade/detail/tradeSnap.htm";
  if (location.origin !== Q || location.pathname.replace(/\/+$/, "") !== "/home.htm/trade-platform/tp/sold") {
    alert("请先在已登录的千牛已卖出订单页面使用本导入书签。");
    return;
  }
  const orderId = (prompt("请输入要导入的千牛订单号（只读查询，不登记补单）") || "").trim();
  if (!/^[0-9A-Za-z_-]{1,64}$/.test(orderId) || !/\d/.test(orderId)) {
    alert("订单号无效。");
    return;
  }
  const decode = (buf) => new TextDecoder("gbk").decode(buf);
  const textOf = async (r) => {
    if (!r.ok) throw new Error("http");
    return decode(await r.arrayBuffer());
  };
  const form = new URLSearchParams({
    isQnNew: "true",
    isHideNick: "true",
    prePageNo: "1",
    sifg: "0",
    action: "itemlist/SoldQueryAction",
    close: "0",
    pageNum: "1",
    tabCode: "latest3Months",
    useCheckcode: "false",
    errorCheckcode: "false",
    payDateBegin: "0",
    rateStatus: "ALL",
    unionSearch: orderId,
    buyerNick: "",
    orderStatus: "ALL",
    pageSize: "15",
    dateEnd: "0",
    endTimeBegin: "0",
    endTimeEnd: "0",
    rxOldFlag: "0",
    rxSendFlag: "0",
    dateBegin: "0",
    tradeTag: "0",
    rxHasSendFlag: "0",
    auctionType: "0",
    sellerNick: "",
    notifySendGoodsType: "ALL",
    sellerMemoFlag: "0",
    useOrderInfo: "false",
    logisticsService: "ALL",
    o2oDeliveryType: "ALL",
    rxAuditFlag: "0",
    auctionId: "",
    queryOrder: "desc",
    holdStatus: "0",
    rxElectronicAuditFlag: "0",
    bizOrderId: "",
    queryMore: "false",
    payDateEnd: "0",
    rxWaitSendflag: "0",
    sellerMemo: "0",
    queryBizType: "ALL",
    rxElectronicAllFlag: "0",
    rxSuccessflag: "0",
    unionSearchTotalNum: "0",
    refund: "ALL",
    unionSearchPageNum: "0",
    yushouStatus: "ALL",
    deliveryTimeType: "ALL",
    payMethodType: "ALL",
    orderType: "ALL",
    appName: "ALL",
    isRiskOrder: "0"
  });
  const listData = JSON.parse(await textOf(await fetch(LIST, {
    method: "POST",
    credentials: "include",
    redirect: "error",
    headers: { Accept: "application/json, text/plain, */*" },
    body: form
  })));
  const orders = Array.isArray(listData.mainOrders) ? listData.mainOrders : [];
  const orderIdsOf = (o) => {
    const ids = [];
    if (!o || typeof o !== "object") return ids;
    const candidates = [o.id, o.orderId, o.bizOrderId];
    if (o.orderInfo && typeof o.orderInfo === "object") {
      candidates.push(o.orderInfo.id, o.orderInfo.orderId, o.orderInfo.bizOrderId);
    }
    for (const v of candidates) {
      if (v !== undefined && v !== null && String(v).trim()) {
        const s = String(v).trim();
        if (!ids.includes(s)) ids.push(s);
      }
    }
    return ids;
  };
  const orderIdOf = (o) => {
    const ids = orderIdsOf(o);
    return ids.length ? ids[0] : "";
  };
  if (orders.some((o) => {
    const ids = orderIdsOf(o);
    return ids.includes(orderId) && ids.some((id) => id !== orderId);
  })) {
    alert("订单列表订单号与查询订单号不一致，已停止导出。");
    return;
  }
  const order = orders.find((o) => {
    const ids = orderIdsOf(o);
    return ids.length > 0 && ids.every((id) => id === orderId);
  });
  if (!order) {
    alert("当前千牛店铺未找到该订单。");
    return;
  }
  const listOrderId = orderIdOf(order);
  const detailUrl = DETAIL + "?bizOrderId=" + encodeURIComponent(orderId) + "&sifg=0&isQnNew=true&isHideNick=true";
  const detailData = JSON.parse(await textOf(await fetch(detailUrl, {
    method: "GET",
    credentials: "include",
    redirect: "error",
    headers: { Accept: "application/json, text/plain, */*" }
  })));
  const main = detailData && detailData.mainOrder;
  if (!main || typeof main !== "object") {
    alert("订单详情格式异常，请稍后重试。");
    return;
  }
  const nick = (x) => x && x.seller && typeof x.seller.nick === "string" ? x.seller.nick.trim() : "";
  const listShop = nick(order);
  const detailShop = nick(main);
  if (!detailShop) {
    alert("订单详情缺少店铺信息，无法确认归属。");
    return;
  }
  if (listShop && listShop !== detailShop) {
    alert("订单列表与详情的店铺信息不一致，已停止导出。");
    return;
  }
  const shop = detailShop;
  const wanted = { "订单编号": true, "订单号": true, "付款时间": true, "支付时间": true };
  const lines = [];
  const detailOrderIds = [];
  const walk = (v, depth) => {
    if (!v || typeof v !== "object" || depth > 8) return;
    if (typeof v.name === "string" && Object.prototype.hasOwnProperty.call(v, "value")) {
      const label = v.name.replace(/[\s:：]+/g, "");
      const val = v.value;
      if (wanted[label] && (typeof val === "string" || typeof val === "number")) {
        const text = String(val).trim();
        if ((label === "订单编号" || label === "订单号") && text && !detailOrderIds.includes(text)) {
          detailOrderIds.push(text);
        }
        lines.push({ type: "namevalue", value: { name: label.slice(0, 80), value: text.slice(0, 120) } });
      }
    }
    for (const k of Object.keys(v)) walk(v[k], depth + 1);
  };
  walk(main.orderInfo, 0);
  if (!detailOrderIds.length) {
    alert("订单详情缺少订单号，无法确认归属。");
    return;
  }
  if (detailOrderIds.some((id) => id !== orderId)) {
    alert("订单详情订单号与查询订单号不一致，已停止导出。");
    return;
  }
  const orderInfo = { lines: lines.length ? [{ type: "line", content: lines.slice(0, 40) }] : [] };
  const cleanSku = (v, depth) => {
    if (depth > 6) return null;
    if (Array.isArray(v)) {
      return v.slice(0, 30).map((x) => cleanSku(x, depth + 1)).filter((x) => x !== null);
    }
    if (v && typeof v === "object") {
      const out = {};
      if (typeof v.type === "string") out.type = v.type.slice(0, 20);
      if (typeof v.name === "string") out.name = v.name.slice(0, 100);
      if (typeof v.value === "string") out.value = v.value.slice(0, 500);
      if (Array.isArray(v.content)) {
        out.content = v.content.slice(0, 30).map((x) => cleanSku(x, depth + 1)).filter((x) => x !== null);
      }
      return out;
    }
    if (typeof v === "string") return v.slice(0, 500);
    return null;
  };
  const trustedSnap = (raw, sid) => {
    try {
      if (typeof raw !== "string" || !raw || !sid) return null;
      const u = new URL(raw, Q);
      if (u.protocol !== "https:" || u.hostname !== "trade.taobao.com" || u.pathname !== "/trade/detail/tradeSnap.htm") {
        return null;
      }
      const tids = u.searchParams.getAll("tradeID");
      if (tids.length !== 1 || tids[0] !== sid) return null;
      u.searchParams.set("snapShot", "true");
      return u.href;
    } catch (e) {
      return null;
    }
  };
  const cleanSub = (s) => {
    if (!s || typeof s !== "object") return null;
    const info = s.itemInfo && typeof s.itemInfo === "object" ? s.itemInfo : {};
    const sid = s.idStr != null ? String(s.idStr).trim() : "";
    return {
      idStr: /^[0-9A-Za-z_-]{1,64}$/.test(sid) ? sid : "",
      quantity: s.quantity != null ? String(s.quantity).slice(0, 20) : null,
      itemInfo: {
        title: typeof info.title === "string" ? info.title.slice(0, 500) : null,
        skuText: Array.isArray(info.skuText) ? cleanSku(info.skuText, 0) : null,
        itemUrl: trustedSnap(info.itemUrl, sid)
      }
    };
  };
  const listSubs = Array.isArray(order.subOrders)
    ? order.subOrders.slice(0, 100).map(cleanSub).filter(Boolean)
    : [];
  const detailSubs = Array.isArray(main.subOrders)
    ? main.subOrders.slice(0, 100).map(cleanSub).filter(Boolean)
    : [];
  const fee = (x) => x && x.payInfo && (typeof x.payInfo.actualFee === "string" || typeof x.payInfo.actualFee === "number")
    ? String(x.payInfo.actualFee).slice(0, 40)
    : null;
  const status = (x) => x && x.statusInfo && typeof x.statusInfo === "object"
    ? {
        text: typeof x.statusInfo.text === "string" ? x.statusInfo.text.slice(0, 200) : null,
        type: typeof x.statusInfo.type === "string" ? x.statusInfo.type.slice(0, 20) : null
      }
    : null;
  const tradeStatus = (x) => x && typeof x.tradeStatus === "string" ? x.tradeStatus.slice(0, 80) : null;
  const decodeJsString = (raw) => {
    let out = "";
    for (let i = 0; i < raw.length; i++) {
      const ch = raw[i];
      if (ch !== "\\") {
        out += ch;
        continue;
      }
      if (++i >= raw.length) break;
      const esc = raw[i];
      if (esc === "n") out += "\n";
      else if (esc === "r") out += "\r";
      else if (esc === "t") out += "\t";
      else if (esc === "b") out += "\b";
      else if (esc === "f") out += "\f";
      else if (esc === "v") out += "\v";
      else if (esc === "0") out += "\0";
      else if (esc === "u") {
        const hex = raw.slice(i + 1, i + 5);
        if (/^[0-9a-fA-F]{4}$/.test(hex)) {
          out += String.fromCharCode(parseInt(hex, 16));
          i += 4;
        } else {
          out += "u";
        }
      } else if (esc === "x") {
        const hex = raw.slice(i + 1, i + 3);
        if (/^[0-9a-fA-F]{2}$/.test(hex)) {
          out += String.fromCharCode(parseInt(hex, 16));
          i += 2;
        } else {
          out += "x";
        }
      } else if (esc === "\n") {
      } else if (esc === "\r") {
        if (raw[i + 1] === "\n") i++;
      } else {
        out += esc;
      }
    }
    return out;
  };
  const scanBalancedObject = (text, start) => {
    if (text[start] !== "{") return null;
    let depth = 0;
    let inString = false;
    let escaped = false;
    for (let i = start; i < text.length; i++) {
      const ch = text[i];
      if (inString) {
        if (escaped) {
          escaped = false;
        } else if (ch === "\\") {
          escaped = true;
        } else if (ch === "\"") {
          inString = false;
        }
        continue;
      }
      if (ch === "\"") {
        inString = true;
      } else if (ch === "{") {
        depth++;
      } else if (ch === "}") {
        depth--;
        if (depth === 0) return text.slice(start, i + 1);
      }
    }
    return null;
  };
  const parseEmbeddedData = (html) => {
    let pos = 0;
    while (true) {
      pos = html.indexOf("JSON.parse(", pos);
      if (pos < 0) return null;
      let i = pos + "JSON.parse(".length;
      while (i < html.length && /\s/.test(html[i])) i++;
      const quote = html[i];
      if (quote !== "'" && quote !== "\"") {
        pos += "JSON.parse(".length;
        continue;
      }
      i++;
      let raw = "";
      let closed = false;
      while (i < html.length) {
        const ch = html[i];
        if (ch === "\\") {
          if (i + 1 >= html.length) break;
          raw += ch + html[i + 1];
          i += 2;
          continue;
        }
        if (ch === quote) {
          closed = true;
          i++;
          break;
        }
        raw += ch;
        i++;
      }
      if (!closed) {
        pos += "JSON.parse(".length;
        continue;
      }
      try {
        const data = JSON.parse(decodeJsString(raw));
        if (data && typeof data === "object" && data.itemSnapDO && typeof data.itemSnapDO === "object") {
          return data;
        }
      } catch (e) {}
      pos += "JSON.parse(".length;
    }
  };
  const parseObjectAfter = (html, marker) => {
    const pos = html.indexOf(marker);
    if (pos < 0) return null;
    const start = html.indexOf("{", pos + marker.length);
    if (start < 0) return null;
    const direct = scanBalancedObject(html, start);
    if (direct) {
      try {
        return JSON.parse(direct);
      } catch (e) {}
    }
    const decoded = decodeJsString(html.slice(start, start + 30000));
    const nested = scanBalancedObject(decoded, 0);
    if (!nested) return null;
    try {
      return JSON.parse(nested);
    } catch (e) {
      return null;
    }
  };
  const snapshotItem = (html, orderId, sid, urlOwned) => {
    const data = parseEmbeddedData(html);
    let snap = data && data.itemSnapDO && typeof data.itemSnapDO === "object" && !Array.isArray(data.itemSnapDO)
      ? data.itemSnapDO
      : null;
    if (!snap) snap = parseObjectAfter(html, "itemSnapDO");
    if (!snap || typeof snap !== "object" || Array.isArray(snap)) return null;
    const rawItem = snap.itemId;
    let itemId = "";
    if (typeof rawItem === "number" && Number.isInteger(rawItem) && rawItem >= 0) {
      itemId = String(rawItem);
    } else if (typeof rawItem === "string" && /^\d{6,20}$/.test(rawItem.trim())) {
      itemId = rawItem.trim();
    }
    if (!itemId || !/^\d{6,20}$/.test(itemId)) return null;
    const allowed = new Set([orderId, sid].filter(Boolean));
    const ids = new Set();
    const addId = (value) => {
      if (typeof value === "number" && Number.isInteger(value)) value = String(value);
      if (typeof value !== "string") return;
      const text = value.trim();
      if (/^\d{6,30}$/.test(text)) ids.add(text);
    };
    const idKeys = new Set(["tradeID", "tradeId", "bizOrderId", "orderId", "order_id", "biz_order_id"]);
    const visit = (value, depth) => {
      if (!value || typeof value !== "object" || depth > 6) return;
      if (Array.isArray(value)) {
        for (const item of value) visit(item, depth + 1);
        return;
      }
      for (const key of Object.keys(value)) {
        const child = value[key];
        if (idKeys.has(key)) addId(child);
        if (typeof child === "string") {
          for (const param of ["biz_order_id", "bizOrderId", "tradeID", "tradeId", "orderId", "order_id"]) {
            const match = child.match(
              new RegExp("(?:[?&]|^|[^A-Za-z0-9_])" + param + "=([0-9]{6,30})(?:[^0-9]|$)")
            );
            if (match) addId(match[1]);
          }
        } else if (child && typeof child === "object") {
          visit(child, depth + 1);
        }
      }
    };
    visit(snap, 0);
    if (!ids.size) return null;
    for (const id of ids) {
      if (!allowed.has(id)) return null;
    }
    return ids.has(sid) || (urlOwned === true && ids.has(orderId)) ? itemId : null;
  };
  const responseOwned = (resp, sid) => {
    if (!resp || typeof resp.url !== "string" || !resp.url) return null;
    try {
      const u = new URL(resp.url);
      if (u.protocol !== "https:" || u.hostname !== "trade.taobao.com" || u.pathname !== "/trade/detail/tradeSnap.htm") {
        return false;
      }
      const tids = u.searchParams.getAll("tradeID");
      return tids.length === 1 && tids[0] === sid;
    } catch (e) {
      return false;
    }
  };
  const snapshots = {};
  const triedSnapshots = new Set();
  for (const sub of listSubs.concat(detailSubs)) {
    const sid = sub.idStr;
    if (!sid || triedSnapshots.has(sid)) continue;
    triedSnapshots.add(sid);
    const url = sub.itemInfo.itemUrl || (SNAP + "?tradeID=" + encodeURIComponent(sid) + "&snapShot=true");
    try {
      const resp = await fetch(url, {
        credentials: "include",
        redirect: "error",
        headers: { Accept: "text/html" }
      });
      const urlOwned = responseOwned(resp, sid);
      if (urlOwned === false) continue;
      const html = await textOf(resp);
      const itemId = snapshotItem(html, orderId, sid, urlOwned);
      if (itemId) {
        snapshots[sid] = { item_id: itemId, trade_id: sid, order_id: orderId, source: "itemSnapDO" };
      }
    } catch (e) {}
  }
  const nodes = detailData.orderBar && Array.isArray(detailData.orderBar.nodes)
    ? detailData.orderBar.nodes.slice(0, 20).map((n) => ({
        text: n && typeof n.text === "string" ? n.text.slice(0, 80) : null,
        date: n && typeof n.date === "string" ? n.date.slice(0, 40) : null
      }))
    : [];
  const publicSub = (s) => ({
    idStr: s.idStr,
    quantity: s.quantity,
    itemInfo: { title: s.itemInfo.title, skuText: s.itemInfo.skuText }
  });
  const payload = {
    schema: "miao.qianniu_order_page.v1",
    captured_at: new Date().toISOString(),
    order_id: orderId,
    shop: shop,
    order: {
      id: listOrderId,
      seller: listShop ? { nick: listShop } : null,
      statusInfo: status(order),
      tradeStatus: tradeStatus(order),
      payInfo: { actualFee: fee(order) },
      subOrders: listSubs.map(publicSub)
    },
    detail: {
      mainOrder: {
        seller: { nick: shop },
        statusInfo: status(main),
        tradeStatus: tradeStatus(main),
        orderInfo: orderInfo,
        payInfo: { actualFee: fee(main) },
        subOrders: detailSubs.map(publicSub)
      },
      orderBar: { nodes: nodes }
    },
    snapshots: snapshots
  };
  const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "qianniu-order-" + orderId + ".json";
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
  alert("已生成受限查单快照。请把下载的 JSON 放入喵助理的千牛导入目录，再点击查单。");
})().catch(() => alert("千牛页面导入失败，请确认已登录当前店铺且页面可正常查单后重试。"));
"""


def bookmarklet() -> str:
    """返回完整 ``javascript:`` 书签字符串；不含任意 URL 参数或外部脚本加载。"""
    compact = " ".join(line.strip() for line in _BOOKMARKLET_JS.splitlines() if line.strip())
    return "javascript:" + compact


def build_bookmarklet() -> str:
    """兼容旧调用名，等同于 :func:`bookmarklet`。"""
    return bookmarklet()


def _default_import_dir() -> Path:
    try:
        from .config import DEFAULT_DB

        return DEFAULT_DB.parent / "qianniu_exports"
    except Exception:
        return Path("data") / "qianniu_exports"


def instructions(import_dir: Path | None = None) -> str:
    directory = import_dir if import_dir is not None else _default_import_dir()
    return "\n".join(
        [
            "千牛已登录页面受限查单导入（只读，不导出登录凭据）",
            "",
            "限制：",
            "1. 不是全自动实时查询；每次需要你在已登录的千牛页面主动点击一次书签。",
            "2. 书签只在 qn.taobao.com 已卖出订单页面运行，只调用固定的列表/详情/快照只读接口；",
            "   拒绝重定向，独立校验列表/详情订单号与店铺，冲突时停止导出；结构化解析",
            "   同一个 itemSnapDO 对象，不跨对象拼接、不使用 eval，只接受明确属于当前子单的商品 ID。",
            "3. 只输出订单号、店铺名、商品标题/规格/数量/金额、付款时间和商品 ID；",
            "   不读取或导出 cookie/token、买家昵称、地址、电话等隐私凭据。",
            "4. 生成的是当时快照，不会自动刷新；过期或订单状态变化后需要重新生成。",
            "5. 不开放任意 URL、任意脚本或写操作；不降低安全设置，不启用调试端口。",
            "6. 当前只查询千牛已卖出订单近 3 个月列表；更早订单或非已卖出订单不支持。",
            "",
            "使用步骤：",
            f"1. 在已登录千牛店铺的 Chrome 打开：{QIANNIU_SOLD_PAGE}",
            "2. 新建一个书签，名称例如“喵助理千牛查单”，把下面整段 javascript: 链接粘贴为网址。",
            "3. 在千牛已卖出订单页面点击该书签，输入订单号；浏览器会下载 qianniu-order-<订单号>.json。",
            f"4. 把下载的 JSON 放到：{directory}",
            "   （也可以设置 MIAO_QIANNIU_ORDER_EXPORT 指向该 JSON 文件或所在目录）",
            "5. 回到喵助理点击查单；适配器只读取并校验该受限快照，不会自动登记补单。",
            "",
            "书签（复制整段）：",
            bookmarklet(),
        ]
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="输出千牛页面受限查单导入书签和使用说明")
    parser.add_argument("--bookmarklet", action="store_true", help="只输出 javascript: 书签链接")
    parser.add_argument("--import-dir", type=Path, help="覆盖说明中显示的导入目录")
    args = parser.parse_args(argv)
    if args.bookmarklet:
        print(bookmarklet())
    else:
        print(instructions(args.import_dir))
    return 0


if __name__ == "__main__":
    sys.exit(main())
