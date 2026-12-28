"""Download and read the official Item 360 search-term export."""
from __future__ import annotations

import base64
import csv
import io
import math
from urllib.parse import urlsplit

from ...core.errors import ApiFailed, LoginExpired

TITLE_EXPORT_PATH = "/cc/item/title/word/excel.json"
TITLE_EXPORT_URL = "https://sycm.taobao.com" + TITLE_EXPORT_PATH
BRIDGE_PREFIX = "sycm-title-export;base64,"
XLS_SIGNATURE = bytes.fromhex("D0 CF 11 E0 A1 B1 1A E1")
FIELDS = {
    "keyword": "搜索词",
    "uv": "访客数",
    "pay_buyers": "支付买家数",
    "pay_rate": "支付转化率",
    "collect_buyers": "商品收藏人数",
    "cart_cnt": "加购人数",
}


def _export_cells(data: bytes):
    if data.startswith(XLS_SIGNATURE):
        from xlrd import XLRDError, open_workbook

        try:
            book = open_workbook(file_contents=data, on_demand=True)
            try:
                yield from book.sheet_by_index(0).get_rows()
            finally:
                book.release_resources()
        except (XLRDError, IndexError, UnicodeError) as exc:
            raise ValueError("生意参谋搜索词导出的 XLS 格式无效") from exc
        return

    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("gb18030")
    yield from csv.reader(io.StringIO(text, newline=""), strict=True)


def _metric(value: str) -> float | None:
    if value in ("", "-", "--", "—"):
        return None
    percent = value.endswith("%")
    n = float(value.removesuffix("%").replace(",", ""))
    if not math.isfinite(n):
        raise ValueError("无效指标")
    return n / 100 if percent else n


def parse_title_search_export(data: bytes) -> list[dict]:
    rows = []
    columns = None
    number = 1
    try:
        for number, cells in enumerate(_export_cells(data), 1):
            # The official file starts with an explanatory note and blank rows.
            values = [str(getattr(cell, "value", cell)).strip() for cell in cells]
            if columns is None:
                if set(FIELDS.values()).issubset(values):
                    columns = {field: values.index(label) for field, label in FIELDS.items()}
                continue
            if not any(values):
                continue
            if len(values) <= max(columns.values()) or not values[columns["keyword"]]:
                raise ValueError("字段不完整")
            row = {field: _metric(values[i]) for field, i in columns.items() if field != "keyword"}
            row["keyword"] = values[columns["keyword"]]
            rows.append(row)
    except (ValueError, csv.Error) as exc:
        raise ValueError(f"搜索词导出格式异常（第 {number} 行）") from exc
    if columns is None:
        raise ValueError("搜索词导出格式异常：找不到搜索词、访客、支付、收藏和加购表头")
    return rows


def download_title_search_words(client, *, item_id: str, start: str, end: str, date_type: str) -> list[dict]:
    try:
        response = client.session.get(
            TITLE_EXPORT_URL,
            params={"itemId": item_id, "dateType": date_type, "dateRange": f"{start}|{end}",
                    "device": "0", "kwType": "se_keyword"},
            headers={"Referer": f"https://sycm.taobao.com/cc/item_archives?itemId={item_id}&activeKey=title"},
            timeout=45,
        )
    except OSError:
        raise ApiFailed("下载搜索词时网络请求失败", endpoint=TITLE_EXPORT_PATH) from None
    landed = urlsplit(response.url or TITLE_EXPORT_URL)
    if response.status_code in (401, 403) or "login" in landed.path.lower():
        raise LoginExpired("下载搜索词时登录已失效", endpoint=TITLE_EXPORT_PATH)
    if response.status_code != 200 or landed.netloc != "sycm.taobao.com" or landed.path != TITLE_EXPORT_PATH:
        raise ApiFailed(f"搜索词下载未返回文件（HTTP {response.status_code}）", endpoint=TITLE_EXPORT_PATH)

    data = getattr(response, "content", None)
    if data is None:
        text = response.text
        if text.startswith(BRIDGE_PREFIX):
            data = base64.b64decode(text[len(BRIDGE_PREFIX):], validate=True)
        elif not text.startswith(("{", "<")) and "\ufffd" in text:
            raise ApiFailed("取数桥不支持 XLS 下载，请更新并重新加载取数桥插件", endpoint=TITLE_EXPORT_PATH)
        else:
            data = text.encode("utf-8")
    return parse_title_search_export(data)
