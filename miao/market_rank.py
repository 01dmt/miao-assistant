"""生意参谋「市场 → 市场排行」核心查询模块（只读、离线可测）。

本模块只负责请求构造、响应解析、授权类目缓存与关注商品 / 竞品的排名查询，
不直接写业务仓库表；批量落库由采集层（collector）负责。
"""
from __future__ import annotations

from datetime import datetime, timedelta
import inspect
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import time
from typing import Any, Callable

from .config import CN
from .db import read_connection, write_connection

PAGE_REFERER = "https://sycm.taobao.com/mc/free/market_rank"
CATE_INFO_PATH = "/mc/common/free/getCateInfo.json"
LIVE_RANK_PATH = "/mc/mq/mkt/item/live/rank.json"
DAILY_RANK_PATH = "/mc/mq/mkt/item/offline/rank.json"
MARKET_VERSION = "free"
RANK_PAGE_SIZE = 20
RANK_MAX_PAGES = 5
RANK_TIMEOUT_SECONDS = 60
CATE_CACHE_TTL = timedelta(hours=24)

TIMEOUT_ERROR = "生意参谋榜单排名查询超时"
UNAVAILABLE_ERROR = "店铺生意参谋未登录或取数桥未连接"
NOT_AUTHORIZED_ERROR = "该商品类目不在当前店铺生意参谋市场排行权限内"
NO_CATEGORY_ERROR = "未识别商品所属类目"
GENERIC_ERROR = "生意参谋榜单排名查询失败"
INCOMPLETE_SEARCH_ERROR = "市场排行搜索结果分页不完整，无法确认未上榜"

_TIMEOUT_TEXT_RE = re.compile(
    r"timeout|timed\s*out|time\s+out|超时|命令执行超过|超过\s*\d+\s*秒|ETIMEDOUT",
    re.I,
)
_LOGIN_TEXT_RE = re.compile(
    r"请重新登录|请先登录|需要登录|登录(?:态|状态)?(?:已)?失效|未登录|登录页|"
    r"not\s+logged\s+in|login\s+required|you\s+must\s+login|"
    r"session\s*\.?\s*expired|code\s*[=:]?\s*5810",
    re.I,
)
_RISK_TEXT_RE = re.compile(
    r"滑块|验证码|扫码|风控|操作过于频繁|异常请求|captcha|punish|_____tmd_____|risk\s+control",
    re.I,
)
_PERMISSION_TEXT_RE = re.compile(
    r"无权限|没有权限|权限不足|未开通|未授权|无权访问|permission|forbidden|not\s+authorized|access\s+denied",
    re.I,
)
_UNAVAILABLE_TEXT_RE = re.compile(
    r"服务端超时|系统繁忙|服务不可用|HTTP\s*(?:429|5\d{2})|too\s+many\s+requests|service\s+unavailable",
    re.I,
)
_BRIDGE_TEXT_RE = re.compile(
    r"取数桥|浏览器插件|插件桥|未连接|未就绪|无法启动取数命令|no current window|专用浏览器|窗口均已关闭",
    re.I,
)
_CANCEL_CLASS_NAMES = {"TaskCancelled", "Paused"}


class MarketRankTimeoutError(TimeoutError):
    """市场排行接口超时（绝不能被静默当作未上榜）。"""


class MarketRankApiError(RuntimeError):
    """市场排行接口业务 / 传输错误，带分类便于上层展示。"""

    def __init__(
        self,
        message: str = "",
        *,
        category: str = "platform",
        code: Any = None,
        detail: str = "",
    ):
        self.category = str(category or "platform")
        self.code = code
        self.detail = str(detail or message or "")
        super().__init__(message or GENERIC_ERROR)


def is_timeout_error(exc: BaseException) -> bool:
    """识别来自 CLI / 子进程 / 桥接层的超时错误。"""
    if isinstance(exc, (MarketRankTimeoutError, TimeoutError, subprocess.TimeoutExpired)):
        return True
    if str(getattr(exc, "category", "") or "").lower() == "timeout":
        return True
    return bool(_TIMEOUT_TEXT_RE.search(str(exc) or ""))


def _now() -> datetime:
    return datetime.now(CN)


def _now_iso() -> str:
    return _now().isoformat(timespec="seconds")


def _today() -> str:
    return _now().date().isoformat()


def _yesterday() -> str:
    return (_now().date() - timedelta(days=1)).isoformat()


def _parse_dt(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=CN)
    return dt.astimezone(CN)


def _unwrap(value: Any) -> Any:
    """解开生意参谋接口常见的 ``{"value": ...}`` 包装。"""
    if isinstance(value, dict) and "value" in value:
        return value.get("value")
    return value


def _text(value: Any) -> str:
    value = _unwrap(value)
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, dict):
        return _text(_unwrap(value))
    return str(value).strip()


def _id_text(value: Any) -> str:
    return _text(value)


def _to_bool(value: Any) -> bool:
    value = _unwrap(value)
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("true", "1", "y", "yes", "是"):
        return True
    if text in ("false", "0", "n", "no", "", "否"):
        return False
    return bool(text)


def _to_int(value: Any) -> int | None:
    value = _unwrap(value)
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(round(value))
    if isinstance(value, dict):
        return _to_int(_unwrap(value))
    text = str(value).strip().replace(",", "")
    if not text:
        return None
    match = re.search(r"-?\d+", text)
    if not match:
        return None
    try:
        return int(match.group(0))
    except ValueError:
        return None


def _to_count(value: Any) -> int | None:
    number = _to_int(value)
    if number is None or number < 0:
        return None
    return number


def _maybe_json(value: Any) -> Any:
    if isinstance(value, str):
        text = value.strip()
        if text.startswith(("[", "{")):
            try:
                return json.loads(text)
            except ValueError:
                return value
    return value


def _platform_message(payload: dict) -> str:
    for key in ("msg", "message", "errorMsg", "error", "detail"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    data = payload.get("data")
    if isinstance(data, dict):
        for key in ("msg", "message", "errorMsg", "error"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


def _classify_message(message: str, code: Any = None) -> str:
    text = str(message or "")
    code_text = str(code).strip() if code is not None else ""
    if code_text == "5810" or _LOGIN_TEXT_RE.search(text):
        return "login"
    if code_text in ("504", "408"):
        return "timeout"
    if _RISK_TEXT_RE.search(text):
        return "risk"
    if _PERMISSION_TEXT_RE.search(text):
        return "permission"
    if _TIMEOUT_TEXT_RE.search(text):
        return "timeout"
    if _UNAVAILABLE_TEXT_RE.search(text):
        return "unavailable"
    return "platform"


def _check_payload_code(payload: dict) -> None:
    code = payload.get("code")
    success = payload.get("success")
    if success is False or code not in (None, 0, "0", 200, "200"):
        message = _platform_message(payload) or f"生意参谋接口返回 code={code}"
        category = _classify_message(message, code)
        raise MarketRankApiError(message, category=category, code=code, detail=message)


def _cate_entry_to_dict(entry: Any) -> dict | None:
    if isinstance(entry, dict):
        cate_id = _id_text(
            entry.get("cateId") or entry.get("cate_id") or entry.get("id")
        )
        if not cate_id:
            return None
        parent_id = _id_text(
            entry.get("parentCateId") or entry.get("parent_cate_id") or entry.get("parentId")
        )
        cate_name = _text(entry.get("cateName") or entry.get("cate_name") or entry.get("name"))
        cate_flag = _text(entry.get("cateFlag") or entry.get("cate_flag") or entry.get("flag")) or "2"
        version = _text(entry.get("version") or entry.get("marketVersion"))
        is_leaf = _to_bool(
            entry.get("isLeaf") if "isLeaf" in entry else entry.get("is_leaf", entry.get("leaf"))
        )
        root_id = _id_text(
            entry.get("rootCateId") or entry.get("root_cate_id") or entry.get("rootId")
        )
        root_name = _text(entry.get("rootCateName") or entry.get("root_cate_name") or entry.get("rootName"))
    elif isinstance(entry, (list, tuple)) and len(entry) >= 2:
        parent_id = _id_text(entry[0])
        cate_id = _id_text(entry[1])
        if not cate_id:
            return None
        cate_name = _text(entry[2]) if len(entry) > 2 else ""
        cate_flag = (_text(entry[3]) if len(entry) > 3 else "") or "2"
        version = _text(entry[4]) if len(entry) > 4 else ""
        is_leaf = _to_bool(entry[5]) if len(entry) > 5 else False
        root_id = _id_text(entry[6]) if len(entry) > 6 else ""
        root_name = _text(entry[7]) if len(entry) > 7 else ""
    else:
        return None
    full_name = cate_name
    if root_name and cate_name and root_name not in cate_name:
        full_name = f"{root_name} > {cate_name}"
    elif not cate_name:
        full_name = root_name
    return {
        "cate_id": cate_id,
        "cate_name": cate_name or root_name,
        "cate_flag": cate_flag or "2",
        "parent_cate_id": parent_id,
        "root_cate_id": root_id,
        "root_cate_name": root_name,
        "full_name": full_name,
        "is_leaf": is_leaf,
        "version": version,
    }


def parse_cate_info(payload: Any) -> dict[str, dict]:
    """解析 ``getCateInfo.json`` 返回的授权叶子类目列表，按 cate_id 建索引。"""
    if isinstance(payload, dict):
        _check_payload_code(payload)
        data = payload.get("data")
        if isinstance(data, dict):
            data = data.get("data") if "data" in data else data.get("list")
        data = _maybe_json(data)
    elif isinstance(payload, list):
        data = payload
    else:
        raise MarketRankApiError("类目列表返回格式异常", category="response")
    if not isinstance(data, list):
        return {}
    cates: dict[str, dict] = {}
    for entry in data:
        item = _cate_entry_to_dict(entry)
        if item is not None:
            cates[item["cate_id"]] = item
    return cates


def _normalize_rank_row(raw: dict) -> dict | None:
    item_id = _id_text(
        raw.get("itemId")
        if "itemId" in raw
        else (raw.get("item_id") if "item_id" in raw else raw.get("id"))
    )
    if not item_id:
        return None
    rank_field = raw.get("cateRankId") if "cateRankId" in raw else raw.get("cate_rank_id")
    rank = _to_int(rank_field)
    if rank is not None and rank < 1:
        rank = None
    cycle_cqc: int | None = None
    if isinstance(rank_field, dict):
        for key in ("cycleCqc", "cycle_cqc", "cycleCQC", "cycle"):
            if key in rank_field and rank_field[key] is not None:
                cycle_cqc = _to_int(rank_field[key])
                break
    if cycle_cqc is None:
        for key in ("cycleCqc", "cycle_cqc", "cycleCQC"):
            if raw.get(key) is not None:
                cycle_cqc = _to_int(raw.get(key))
                break
    is_self_raw = raw.get("isSelfItem") if "isSelfItem" in raw else raw.get("is_self")
    pay_raw = raw.get("payByrCnt") if "payByrCnt" in raw else raw.get("pay_byr_cnt")
    uv_raw = raw.get("uv")
    item_obj = raw.get("item") if isinstance(raw.get("item"), dict) else {}
    shop_obj = raw.get("shop") if isinstance(raw.get("shop"), dict) else {}
    item_title = ""
    for container, keys in (
        (item_obj, ("title", "itemTitle", "name")),
        (raw, ("itemTitle", "item_title", "title")),
    ):
        for key in keys:
            value = _text(container.get(key))
            if value:
                item_title = value
                break
        if item_title:
            break
    shop_title = ""
    for container, keys in (
        (shop_obj, ("title", "shopName", "shopTitle", "name")),
        (raw, ("shopTitle", "shop_title", "shopName")),
    ):
        for key in keys:
            value = _text(container.get(key))
            if value:
                shop_title = value
                break
        if shop_title:
            break
    return {
        "item_id": item_id,
        "rank": rank,
        "cycle_cqc": cycle_cqc,
        "is_self": _to_bool(is_self_raw),
        "pay_byr_cnt": _text(pay_raw),
        "uv": _text(uv_raw),
        "item_title": item_title,
        "shop_title": shop_title,
    }


_RANK_ROW_KEYS = ("data", "list", "rows")


def _extract_rank_rows(
    node: Any,
    *,
    inherited_count: int | None,
    inherited_time: str,
    depth: int = 0,
) -> tuple[list[Any], int | None, str]:
    """Validate nested envelopes and extract a recognized row list container."""
    node = _maybe_json(node)
    if isinstance(node, list):
        return node, inherited_count, inherited_time
    if not isinstance(node, dict):
        raise MarketRankApiError("市场排行 data 字段格式异常", category="response")
    # Every nested envelope may carry its own business code (e.g. outer code=0
    # wrapping ``{"data": {"code": 504, "message": "timeout"}}``).
    _check_payload_code(node)
    count = inherited_count
    if "recordCount" in node:
        parsed_count = _to_count(node.get("recordCount"))
        if parsed_count is not None:
            count = parsed_count
    update_time = _text(node.get("updateTime")) or inherited_time
    if depth >= 6:
        raise MarketRankApiError("市场排行返回嵌套层级异常", category="response")
    for key in _RANK_ROW_KEYS:
        if key not in node:
            continue
        child = _maybe_json(node.get(key))
        if isinstance(child, list):
            return child, count, update_time
        if isinstance(child, dict):
            return _extract_rank_rows(
                child, inherited_count=count, inherited_time=update_time, depth=depth + 1,
            )
    raise MarketRankApiError("市场排行返回缺少列表数据", category="response")


def parse_rank_rows(payload: Any) -> tuple[list[dict], int | None, str]:
    """解析实时 / 离线榜单响应。

    返回 ``(normalized_rows, record_count, update_time)``。兼容
    ``data.data.data`` 嵌套、``data.data`` 直接为列表、显式空列表与
    ``{"recordCount": 0, "data": []}`` 等形状；缺少可识别的列表容器时抛
    ``MarketRankApiError(category="response")``，绝不静默当作未上榜。
    """
    if isinstance(payload, dict):
        _check_payload_code(payload)
        inherited_count = (
            _to_count(payload.get("recordCount")) if "recordCount" in payload else None
        )
        inherited_time = _text(payload.get("updateTime"))
        root_key = next((key for key in _RANK_ROW_KEYS if key in payload), None)
        if root_key is None:
            raise MarketRankApiError("市场排行返回缺少列表数据", category="response")
        raw_rows, record_count, update_time = _extract_rank_rows(
            payload.get(root_key),
            inherited_count=inherited_count,
            inherited_time=inherited_time,
        )
    elif isinstance(payload, list):
        raw_rows, record_count, update_time = payload, None, ""
    else:
        raise MarketRankApiError("市场排行返回格式异常", category="response")
    rows: list[dict] = []
    for raw in raw_rows:
        if not isinstance(raw, dict):
            raise MarketRankApiError("市场排行返回行格式异常", category="response")
        row = _normalize_rank_row(raw)
        if row is None:
            raise MarketRankApiError("市场排行返回行缺少商品编号", category="response")
        rows.append(row)
    return rows, record_count, update_time


def _invoke_api_caller(
    caller: Callable[..., Any],
    *,
    db_path: Any,
    path: str,
    params: dict[str, Any],
    referer: str,
    timeout: int,
    on_retry: Callable[[int, int, str], None] | None,
) -> Any:
    """以尽量兼容的方式调用测试 / 上层注入的 ``api_caller``。

    支持常见签名：``caller(path, params)``、``caller(db_path, path, params)``、
    ``caller(path, params, *, db_path=..., on_retry=...)`` 以及
    ``caller("sycm", ["api", path, ...])`` 的 CLI 风格。
    """
    try:
        sig = inspect.signature(caller)
    except (TypeError, ValueError):
        return caller(path, params)
    parameters = list(sig.parameters.values())
    names = [p.name for p in parameters]
    has_var_kw = any(p.kind == p.VAR_KEYWORD for p in parameters)
    has_var_pos = any(p.kind == p.VAR_POSITIONAL for p in parameters)
    has_named_positional = any(
        p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD) for p in parameters
    )

    if any(name in ("argv", "argv_tail") for name in names):
        argv = ["api", path, "--referer", referer]
        for key, value in params.items():
            argv.extend(["--param", f"{key}={value}"])
        args: list[Any] = []
        kwargs: dict[str, Any] = {}
        for p in parameters:
            if p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD):
                continue
            if p.name in ("platform", "platform_name"):
                args.append("sycm")
            elif p.name in ("argv", "argv_tail"):
                args.append(argv)
            elif p.name in ("db_path", "db"):
                kwargs[p.name] = db_path
            elif p.name == "on_retry":
                kwargs[p.name] = on_retry
            elif p.name == "timeout":
                kwargs[p.name] = timeout
            elif p.name == "referer":
                kwargs[p.name] = referer
            elif p.name in ("path", "endpoint"):
                kwargs[p.name] = path
            elif p.name in ("params", "parameters"):
                kwargs[p.name] = params
        if has_var_kw:
            kwargs.setdefault("db_path", db_path)
            kwargs.setdefault("on_retry", on_retry)
        return caller(*args, **kwargs)

    known_values = {
        "db_path": db_path,
        "db": db_path,
        "path": path,
        "endpoint": path,
        "url": path,
        "params": params,
        "parameters": params,
        "query": params,
        "referer": referer,
        "timeout": timeout,
        "on_retry": on_retry,
    }
    default_order = [("path", path), ("params", params), ("db_path", db_path)]
    args = []
    kwargs = {}
    provided: set[str] = set()
    fallback_index = 0
    for p in parameters:
        if p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD):
            continue
        if p.name in known_values:
            value = known_values[p.name]
            provided.add(p.name)
            if p.kind == p.KEYWORD_ONLY:
                kwargs[p.name] = value
            else:
                args.append(value)
        elif p.default is not inspect.Parameter.empty:
            continue
        else:
            while fallback_index < len(default_order) and default_order[fallback_index][0] in provided:
                fallback_index += 1
            if fallback_index < len(default_order):
                key, value = default_order[fallback_index]
                fallback_index += 1
                provided.add(key)
                if p.kind == p.KEYWORD_ONLY:
                    kwargs[p.name] = value
                else:
                    args.append(value)
    if has_var_kw:
        extras = {
            "path": path,
            "params": params,
            "db_path": db_path,
            "referer": referer,
            "timeout": timeout,
            "on_retry": on_retry,
        }
        for key, value in extras.items():
            if key not in kwargs and key not in provided:
                kwargs[key] = value
    if has_var_pos and not has_named_positional:
        # ``*args, **kwargs`` style callables (including unittest.mock.Mock)
        # conventionally accept the (path, params) pair.
        return caller(path, params)
    if has_var_kw and not has_named_positional and not has_var_pos:
        kwargs.setdefault("path", path)
        kwargs.setdefault("params", params)
        return caller(**kwargs)
    return caller(*args, **kwargs)


def _default_api_caller(
    db_path: Any,
    path: str,
    params: dict[str, Any],
    *,
    referer: str = PAGE_REFERER,
    timeout: int = RANK_TIMEOUT_SECONDS,
    on_retry: Callable[[int, int, str], None] | None = None,
) -> Any:
    from .collector import _call_json_cli

    argv = ["api", path, "--referer", referer]
    for key, value in params.items():
        argv.extend(["--param", f"{key}={value}"])
    return _call_json_cli(
        "sycm", argv, db_path=db_path, timeout=timeout, on_retry=on_retry,
    )


def _wrap_transport_error(exc: BaseException) -> BaseException:
    class_name = exc.__class__.__name__
    if class_name in _CANCEL_CLASS_NAMES:
        return exc
    category = str(getattr(exc, "category", "") or "").lower()
    detail = str(getattr(exc, "detail", "") or str(exc) or class_name)
    if isinstance(exc, (FileNotFoundError, ConnectionError)):
        return MarketRankApiError(UNAVAILABLE_ERROR, category="bridge", detail=detail)
    if isinstance(exc, PermissionError):
        return MarketRankApiError(NOT_AUTHORIZED_ERROR, category="permission", detail=detail)
    if category in ("login", "bridge"):
        return MarketRankApiError(UNAVAILABLE_ERROR, category=category, detail=detail)
    if category == "permission":
        return MarketRankApiError(NOT_AUTHORIZED_ERROR, category="permission", detail=detail)
    if category == "unavailable":
        return MarketRankApiError(detail or "生意参谋平台服务暂不可用", category="unavailable", detail=detail)
    if category == "risk":
        return MarketRankApiError(detail or "生意参谋触发平台验证或限制", category="risk", detail=detail)
    if not category:
        guessed = _classify_message(detail)
        if guessed == "login":
            return MarketRankApiError(UNAVAILABLE_ERROR, category="login", detail=detail)
        if guessed == "permission":
            return MarketRankApiError(NOT_AUTHORIZED_ERROR, category="permission", detail=detail)
        if guessed == "risk":
            return MarketRankApiError(detail or "生意参谋触发平台验证或限制", category="risk", detail=detail)
        if guessed == "unavailable":
            return MarketRankApiError(detail or "生意参谋平台服务暂不可用", category="unavailable", detail=detail)
        if _BRIDGE_TEXT_RE.search(detail):
            return MarketRankApiError(UNAVAILABLE_ERROR, category="bridge", detail=detail)
    if category in ("unknown", "") and _BRIDGE_TEXT_RE.search(detail):
        return MarketRankApiError(UNAVAILABLE_ERROR, category="bridge", detail=detail)
    if category:
        return MarketRankApiError(detail or GENERIC_ERROR, category=category, detail=detail)
    return MarketRankApiError(detail or GENERIC_ERROR, category="unknown", detail=detail)


def _call_market_api(
    db_path: Any,
    path: str,
    params: dict[str, Any],
    *,
    api_caller: Callable[..., Any] | None = None,
    on_retry: Callable[[int, int, str], None] | None = None,
    timeout: int = RANK_TIMEOUT_SECONDS,
) -> Any:
    try:
        if api_caller is None:
            payload = _default_api_caller(
                db_path, path, params, referer=PAGE_REFERER, timeout=timeout, on_retry=on_retry,
            )
        else:
            payload = _invoke_api_caller(
                api_caller, db_path=db_path, path=path, params=params,
                referer=PAGE_REFERER, timeout=timeout, on_retry=on_retry,
            )
    except Exception as exc:
        if exc.__class__.__name__ in _CANCEL_CLASS_NAMES:
            raise
        if isinstance(exc, MarketRankTimeoutError):
            raise
        if is_timeout_error(exc):
            raise MarketRankTimeoutError(TIMEOUT_ERROR) from exc
        if isinstance(exc, MarketRankApiError):
            raise
        wrapped = _wrap_transport_error(exc)
        if isinstance(wrapped, MarketRankTimeoutError):
            raise wrapped from exc
        raise wrapped from exc
    return payload


def _cate_cache_key(shop: str) -> str:
    return f"sycm_market_cates:{shop}"


def _load_cached_cates(db_path: Any, key: str, now: datetime) -> dict[str, dict] | None:
    if not db_path or str(db_path) == ":memory:":
        return None
    try:
        if not Path(db_path).is_file():
            return None
        with read_connection(db_path) as conn:
            row = conn.execute(
                "SELECT value_json, updated_at FROM miao_settings WHERE key = ?", (key,)
            ).fetchone()
    except (sqlite3.Error, OSError):
        return None
    if not row:
        return None
    updated = _parse_dt(row[1])
    if updated is None or now - updated >= CATE_CACHE_TTL:
        return None
    try:
        data = json.loads(row[0])
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    nested = data.get("cates")
    if isinstance(nested, dict):
        return nested
    return data


def _save_cached_cates(db_path: Any, key: str, cates: dict[str, dict], now: datetime) -> None:
    if not db_path or str(db_path) == ":memory:":
        return
    stamp = now.isoformat(timespec="seconds")
    try:
        with write_connection(db_path) as conn:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='miao_settings'"
            ).fetchone()
            if exists is None:
                from .schema import ensure_miao_schema

                ensure_miao_schema(conn)
            conn.execute(
                "INSERT INTO miao_settings(key, value_json, updated_at) VALUES(?, ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                (key, json.dumps(cates, ensure_ascii=False), stamp),
            )
    except (sqlite3.Error, OSError):
        pass


def get_authorized_cates(
    db_path: Any,
    shop: str,
    *,
    api_caller: Callable[..., Any] | None = None,
    force: bool = False,
) -> dict[str, dict]:
    """获取并缓存当前店铺生意参谋市场排行的授权类目（TTL 24 小时）。"""
    shop_name = str(shop or "").strip()
    key = _cate_cache_key(shop_name)
    now = _now()
    if not force:
        cached = _load_cached_cates(db_path, key, now)
        if cached is not None:
            return cached
    payload = _call_market_api(
        db_path, CATE_INFO_PATH, {"marketVersion": MARKET_VERSION}, api_caller=api_caller,
    )
    cates = parse_cate_info(payload)
    _save_cached_cates(db_path, key, cates, now)
    return cates


def _rank_params(
    cate_id: Any,
    *,
    keyword: Any = "",
    cate_flag: Any = "2",
    day: str,
    date_type: str,
    page: int = 1,
) -> dict[str, str]:
    return {
        "dateRange": f"{day}|{day}",
        "dateType": date_type,
        "pageSize": str(RANK_PAGE_SIZE),
        "page": str(max(1, int(page or 1))),
        "cateId": _id_text(cate_id),
        "cateFlag": _text(cate_flag) or "2",
        "rankType": "gmv",
        "minPrice": "",
        "maxPrice": "",
        "priceSeg": "",
        "sellerType": "-1",
        "keyWord": _text(keyword),
        "indexCode": "payByrCnt,uv",
        "marketVersion": MARKET_VERSION,
    }


def _fetch_rank(
    db_path: Any,
    path: str,
    cate_id: Any,
    *,
    keyword: Any,
    cate_flag: Any,
    day: str | None,
    date_type: str,
    api_caller: Callable[..., Any] | None,
    on_retry: Callable[[int, int, str], None] | None,
    page: int = 1,
) -> tuple[list[dict], int | None, str]:
    if date_type == "today":
        target_day = _text(day) or _today()
    else:
        target_day = _text(day) or _yesterday()
    params = _rank_params(
        cate_id, keyword=keyword, cate_flag=cate_flag, day=target_day, date_type=date_type,
        page=page,
    )
    try:
        payload = _call_market_api(
            db_path, path, params, api_caller=api_caller, on_retry=on_retry,
        )
        return parse_rank_rows(payload)
    except MarketRankTimeoutError:
        raise
    except MarketRankApiError as exc:
        if exc.category == "timeout":
            raise MarketRankTimeoutError(TIMEOUT_ERROR) from exc
        raise


def fetch_live_rank(
    db_path: Any,
    cate_id: Any,
    *,
    keyword: Any = "",
    cate_flag: Any = "2",
    day: str | None = None,
    api_caller: Callable[..., Any] | None = None,
    on_retry: Callable[[int, int, str], None] | None = None,
    page: int = 1,
) -> tuple[list[dict], int | None, str]:
    """查询实时市场排行（默认今日、交易总量、不限价格、全部店铺）。"""
    return _fetch_rank(
        db_path, LIVE_RANK_PATH, cate_id, keyword=keyword, cate_flag=cate_flag,
        day=day, date_type="today", api_caller=api_caller, on_retry=on_retry, page=page,
    )


def fetch_daily_rank(
    db_path: Any,
    cate_id: Any,
    day: str | None,
    *,
    keyword: Any = "",
    cate_flag: Any = "2",
    api_caller: Callable[..., Any] | None = None,
    on_retry: Callable[[int, int, str], None] | None = None,
    page: int = 1,
) -> tuple[list[dict], int | None, str]:
    """查询离线市场排行日榜。"""
    return _fetch_rank(
        db_path, DAILY_RANK_PATH, cate_id, keyword=keyword, cate_flag=cate_flag,
        day=day, date_type="day", api_caller=api_caller, on_retry=on_retry, page=page,
    )


def _result(
    item_id: Any,
    cate_id: Any = "",
    cate_name: Any = "",
    *,
    status: str = "unranked",
    rank: int | None = None,
    cycle_cqc: int | None = None,
    update_time: str = "",
    pay_byr_cnt: str = "",
    uv: str = "",
    error: str = "",
    checked_at: str = "",
) -> dict:
    return {
        "item_id": _text(item_id),
        "status": status,
        "rank": rank,
        "cycle_cqc": cycle_cqc,
        "cate_id": _id_text(cate_id),
        "cate_name": _text(cate_name),
        "update_time": _text(update_time),
        "pay_byr_cnt": _text(pay_byr_cnt),
        "uv": _text(uv),
        "error": _text(error),
        "checked_at": checked_at or _now_iso(),
    }


def _apply_row(result: dict, row: dict, update_time: str) -> None:
    rank = row.get("rank")
    if not isinstance(rank, int) or rank < 1:
        result["status"] = "error"
        result["rank"] = None
        result["error"] = "生意参谋榜单返回缺少排名"
        result["update_time"] = _text(update_time)
        return
    result["status"] = "ranked"
    result["rank"] = rank
    result["cycle_cqc"] = row.get("cycle_cqc")
    result["update_time"] = _text(update_time)
    result["pay_byr_cnt"] = _text(row.get("pay_byr_cnt"))
    result["uv"] = _text(row.get("uv"))
    result["error"] = ""


def _apply_exception(result: dict, exc: BaseException) -> None:
    result["rank"] = None
    result["cycle_cqc"] = None
    if isinstance(exc, MarketRankTimeoutError) or is_timeout_error(exc):
        result["status"] = "timeout"
        result["error"] = TIMEOUT_ERROR
        return
    if isinstance(exc, MarketRankApiError):
        category = str(exc.category or "").lower()
        if category == "timeout":
            result["status"] = "timeout"
            result["error"] = TIMEOUT_ERROR
        elif category in ("login", "bridge"):
            result["status"] = "unavailable"
            result["error"] = UNAVAILABLE_ERROR
        elif category == "permission":
            result["status"] = "not_authorized"
            result["error"] = NOT_AUTHORIZED_ERROR
        elif category == "unavailable":
            result["status"] = "unavailable"
            result["error"] = str(exc) or "生意参谋平台服务暂不可用"
        else:
            result["status"] = "error"
            result["error"] = str(exc) or GENERIC_ERROR
        return
    if isinstance(exc, (FileNotFoundError, ConnectionError)):
        result["status"] = "unavailable"
        result["error"] = UNAVAILABLE_ERROR
        return
    result["status"] = "error"
    result["error"] = str(exc) or GENERIC_ERROR


def _record_complete(record_count: int | None, row_count: int) -> bool:
    """Whether a single page provably covers the declared result count."""
    return record_count is not None and row_count > 0 and record_count == row_count


def _find_rank_row(rows: list[dict], item_id: str) -> dict | None:
    return next((row for row in rows if row.get("item_id") == item_id), None)


def _search_item_with_pagination(
    item_id: str,
    fetch_page: Callable[[int], tuple[list[dict], int | None, str]],
) -> tuple[dict | None, str, bool]:
    """Search an exact item keyword across bounded pages.

    Returns ``(row, update_time, incomplete)``. ``incomplete`` is True when the
    declared ``recordCount`` exceeds what was actually fetched within the page
    cap, or when a flat-list response without ``recordCount`` keeps returning
    full pages up to the cap, meaning "not found" cannot prove the item is
    unranked.
    """
    rows, record_count, update_time = fetch_page(1)
    row = _find_rank_row(rows, item_id)
    if row is not None:
        return row, update_time, False
    seen_ids = {
        str(r.get("item_id") or "")
        for r in rows
        if str(r.get("item_id") or "")
    }
    total_rows = len(seen_ids)
    page = 1
    while page < RANK_MAX_PAGES:
        if record_count is not None:
            if total_rows >= record_count:
                break
        elif len(rows) < RANK_PAGE_SIZE:
            break
        page += 1
        page_rows, page_count, page_update = fetch_page(page)
        if page_count is not None:
            record_count = page_count
        update_time = page_update or update_time
        row = _find_rank_row(page_rows, item_id)
        if row is not None:
            return row, update_time, False
        if not page_rows:
            rows = page_rows
            break
        page_ids = {
            str(r.get("item_id") or "")
            for r in page_rows
            if str(r.get("item_id") or "")
        }
        new_ids = page_ids - seen_ids
        if not new_ids:
            # A repeated page cannot prove coverage; never count duplicates
            # toward the declared recordCount.
            return None, update_time, True
        seen_ids.update(new_ids)
        total_rows = len(seen_ids)
        rows = page_rows
    if record_count is not None:
        incomplete = total_rows < record_count
    else:
        incomplete = len(rows) >= RANK_PAGE_SIZE
    return None, update_time, incomplete


def _check_cancel(cancel_check: Callable[[], None] | None) -> None:
    if cancel_check is not None:
        cancel_check()


def _cate_display_name(info: Any) -> str:
    if not isinstance(info, dict):
        return ""
    return (
        _text(info.get("cate_name"))
        or _text(info.get("cateName"))
        or _text(info.get("name"))
        or _text(info.get("full_name"))
        or _text(info.get("root_cate_name"))
    )


def _cate_flag(info: Any) -> str:
    if not isinstance(info, dict):
        return "2"
    return (
        _text(info.get("cate_flag"))
        or _text(info.get("cateFlag"))
        or _text(info.get("flag"))
        or "2"
    )


def lookup_watched_ranks(
    db_path: Any,
    shop: str,
    items_with_cates: Any,
    *,
    mode: str = "live",
    day: str | None = None,
    delay: float = 0.5,
    api_caller: Callable[..., Any] | None = None,
    cates_map: dict[str, dict] | None = None,
    on_retry: Callable[[int, int, str], None] | None = None,
    cancel_check: Callable[[], None] | None = None,
) -> dict[str, dict]:
    """批量查询关注商品的市场排行。

    ``items_with_cates`` 为 ``(item_id, cate_id, cate_name)`` 列表。返回
    ``{item_id: RankResult}``；超时会被明确标记为 ``timeout``，绝不会误报为
    ``unranked``。
    """
    if mode not in ("live", "daily"):
        raise ValueError(f"不支持的榜单模式：{mode}")
    _check_cancel(cancel_check)
    shop_name = str(shop or "").strip()
    checked_at = _now_iso()
    entries: list[tuple[str, str, str]] = []
    seen: set[str] = set()
    for raw in items_with_cates or []:
        if isinstance(raw, dict):
            item_id = _id_text(raw.get("item_id") or raw.get("itemId") or raw.get("id"))
            cate_id = _id_text(raw.get("cate_id") or raw.get("cateId"))
            cate_name = _text(raw.get("cate_name") or raw.get("cateName"))
        elif isinstance(raw, (tuple, list)) and len(raw) >= 2:
            item_id = _id_text(raw[0])
            cate_id = _id_text(raw[1])
            cate_name = _text(raw[2]) if len(raw) >= 3 else ""
        else:
            continue
        if not item_id or item_id in seen:
            continue
        seen.add(item_id)
        entries.append((item_id, cate_id, cate_name))

    results: dict[str, dict] = {}
    groups: dict[str, list[tuple[str, str, str]]] = {}
    for item_id, cate_id, cate_name in entries:
        info = cates_map.get(cate_id) if isinstance(cates_map, dict) and cate_id else None
        if not cate_name and info is not None:
            cate_name = _cate_display_name(info)
        if not cate_id:
            results[item_id] = _result(
                item_id, cate_id, cate_name, status="no_category",
                error=NO_CATEGORY_ERROR, checked_at=checked_at,
            )
            continue
        if cates_map is not None and cate_id not in cates_map:
            results[item_id] = _result(
                item_id, cate_id, cate_name, status="not_authorized",
                error=NOT_AUTHORIZED_ERROR, checked_at=checked_at,
            )
            continue
        groups.setdefault(cate_id, []).append((item_id, cate_id, cate_name))

    requests_made = 0

    def wait_slot() -> None:
        nonlocal requests_made
        _check_cancel(cancel_check)
        if delay and delay > 0 and requests_made > 0:
            time.sleep(delay)
        requests_made += 1

    def query(
        cate_id: str, cate_flag: str, keyword: str, *, page: int = 1,
    ) -> tuple[list[dict], int | None, str]:
        if mode == "daily":
            return fetch_daily_rank(
                db_path, cate_id, day, keyword=keyword, cate_flag=cate_flag,
                api_caller=api_caller, on_retry=on_retry, page=page,
            )
        return fetch_live_rank(
            db_path, cate_id, keyword=keyword, cate_flag=cate_flag, day=day,
            api_caller=api_caller, on_retry=on_retry, page=page,
        )

    for cate_id, group in groups.items():
        info = cates_map.get(cate_id) if isinstance(cates_map, dict) else None
        cate_name = next((entry[2] for entry in group if entry[2]), "")
        if not cate_name and info is not None:
            cate_name = _cate_display_name(info)
        cate_flag = _cate_flag(info)
        unresolved = list(group)

        if shop_name and len(group) >= 2:
            wait_slot()
            try:
                rows, record_count, update_time = query(cate_id, cate_flag, shop_name)
            except Exception as exc:
                if exc.__class__.__name__ in _CANCEL_CLASS_NAMES:
                    raise
                timeout = isinstance(exc, MarketRankTimeoutError) or is_timeout_error(exc)
                if not timeout and isinstance(exc, MarketRankApiError) and exc.category == "timeout":
                    timeout = True
                if timeout:
                    for item_id, _, item_cate_name in unresolved:
                        results[item_id] = _result(
                            item_id, cate_id, item_cate_name or cate_name,
                            status="timeout", error=TIMEOUT_ERROR, checked_at=checked_at,
                        )
                    unresolved = []
                # 非超时错误回退到逐商品精确查询
            else:
                own_match = any(
                    bool(row.get("is_self"))
                    or (shop_name and _text(row.get("shop_title")) == shop_name)
                    for row in rows
                )
                if own_match and rows:
                    # The shop keyword probe is only used to keep rows it
                    # actually returned.  A miss there never proves the item is
                    # unranked; every remaining item gets an exact-ID search.
                    by_id = {row["item_id"]: row for row in rows}
                    still_unresolved = []
                    for entry in unresolved:
                        item_id, _, item_cate_name = entry
                        row = by_id.get(item_id)
                        if row is None:
                            still_unresolved.append(entry)
                            continue
                        result = _result(
                            item_id, cate_id, item_cate_name or cate_name,
                            update_time=update_time, checked_at=checked_at,
                        )
                        _apply_row(result, row, update_time)
                        results[item_id] = result
                    unresolved = still_unresolved

        for item_id, _, item_cate_name in unresolved:
            wait_slot()

            def fetch_page(
                page: int,
                _cate_id: str = cate_id,
                _cate_flag: str = cate_flag,
                _item_id: str = item_id,
            ) -> tuple[list[dict], int | None, str]:
                if page > 1:
                    wait_slot()
                return query(_cate_id, _cate_flag, _item_id, page=page)

            try:
                row, update_time, incomplete = _search_item_with_pagination(
                    item_id, fetch_page,
                )
            except Exception as exc:
                if exc.__class__.__name__ in _CANCEL_CLASS_NAMES:
                    raise
                result = _result(
                    item_id, cate_id, item_cate_name or cate_name, checked_at=checked_at,
                )
                _apply_exception(result, exc)
                results[item_id] = result
                continue
            result = _result(
                item_id, cate_id, item_cate_name or cate_name,
                update_time=update_time, checked_at=checked_at,
            )
            if row is not None:
                _apply_row(result, row, update_time)
            elif incomplete:
                result["status"] = "error"
                result["rank"] = None
                result["error"] = INCOMPLETE_SEARCH_ERROR
            else:
                result["status"] = "unranked"
                result["rank"] = None
                result["error"] = ""
            results[item_id] = result

    for item_id, cate_id, cate_name in entries:
        results.setdefault(
            item_id,
            _result(item_id, cate_id, cate_name, status="unranked", checked_at=checked_at),
        )
    return results


def lookup_competitor_live_rank(
    db_path: Any,
    item_id: Any,
    cate_id: Any,
    *,
    cate_name: str = "",
    shop: str | None = None,
    day: str | None = None,
    delay: float = 0.5,
    api_caller: Callable[..., Any] | None = None,
    cates_map: dict[str, dict] | None = None,
    cancel_check: Callable[[], None] | None = None,
) -> dict:
    """查询单个竞品商品的实时市场排行（精确按商品 ID 搜索）。"""
    iid = _id_text(item_id)
    cid = _id_text(cate_id)
    cname = _text(cate_name)
    checked_at = _now_iso()
    info = cates_map.get(cid) if isinstance(cates_map, dict) and cid else None
    if not cname and info is not None:
        cname = _cate_display_name(info)
    if not cid:
        return _result(
            iid, cid, cname, status="no_category", error=NO_CATEGORY_ERROR, checked_at=checked_at,
        )
    if cates_map is not None and cid not in cates_map:
        return _result(
            iid, cid, cname, status="not_authorized",
            error=NOT_AUTHORIZED_ERROR, checked_at=checked_at,
        )
    cate_flag = _cate_flag(info)
    _check_cancel(cancel_check)

    def fetch_page(page: int) -> tuple[list[dict], int | None, str]:
        _check_cancel(cancel_check)
        if page > 1 and delay and delay > 0:
            time.sleep(delay)
        return fetch_live_rank(
            db_path, cid, keyword=iid, cate_flag=cate_flag, day=day,
            api_caller=api_caller, page=page,
        )

    try:
        row, update_time, incomplete = _search_item_with_pagination(iid, fetch_page)
    except Exception as exc:
        if exc.__class__.__name__ in _CANCEL_CLASS_NAMES:
            raise
        result = _result(iid, cid, cname, checked_at=checked_at)
        _apply_exception(result, exc)
        return result
    result = _result(iid, cid, cname, update_time=update_time, checked_at=checked_at)
    if row is not None:
        _apply_row(result, row, update_time)
    elif incomplete:
        result["status"] = "error"
        result["rank"] = None
        result["error"] = INCOMPLETE_SEARCH_ERROR
    else:
        result["status"] = "unranked"
        result["rank"] = None
        result["error"] = ""
    return result


def format_rank_display(rank: Any, status: Any) -> str:
    """把排名与状态转成列表页展示文本。"""
    state = str(status or "").strip().lower()
    if state == "ranked":
        try:
            number = int(rank)
        except (TypeError, ValueError):
            return "—"
        return f"#{number}"
    if state == "unranked":
        return "-"
    if state == "timeout":
        return "超时"
    return "—"
