"""喵助理通知渠道管理与小时报推送（支持 Bark 与飞书机器人，预留多渠道扩展）。"""
from __future__ import annotations

import base64
from contextlib import ExitStack
from datetime import datetime, timedelta
import hashlib
import hmac
import json
from pathlib import Path
import re
import sqlite3
import socket
import time
from typing import Any, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import quote_plus, urlparse
from urllib.request import Request, urlopen
import uuid

from .db import immediate_transaction, read_connection, write_connection
from . import query as mq
from . import reviews
from .review_exclusions import order_status_sql, shop_exclusion_lock
from .collector import FAILURE_LABELS, PLATFORM_LABELS, _infer_shop, daily_batch_coverage
from .config import CN, DEFAULT_DB
from .report_metrics import calculate_paid_metrics, round_roi
from .schema import ensure_miao_schema

CHANNELS_META: list[dict[str, Any]] = [
    {
        "id": "bark",
        "name": "Bark",
        "label": "Bark（iOS / macOS）",
        "status": "supported",
        "description": "通过 Bark App 秒级推送到 iPhone / Mac，支持官方 api.day.app 与自建服务端。",
    },
    {
        "id": "feishu",
        "name": "飞书",
        "label": "飞书（自建应用 / 群机器人）",
        "status": "supported",
        "description": "支持飞书自建应用私聊直推个人（App ID + Secret）与群自定义机器人 Webhook，安卓不杀后台 100% 必达。",
    },
    {
        "id": "dingtalk",
        "name": "钉钉",
        "label": "钉钉机器人（群 Webhook）",
        "status": "supported",
        "description": "通过钉钉群自定义机器人 Webhook 推送 Markdown/卡片消息，支持加签（SEC）与自定义关键词，免企业认证。",
    },
]

NOTIFY_SCENES: list[dict[str, Any]] = [
    {
        "id": "hourly_report",
        "name": "小时简报",
        "short": "整点增量与日累计",
        "description": "每整点抓取成功后推送各关注商品的本时增量、当日累计、付费渠道花费与费比/ROI。",
        "tone": "blue",
    },
    {
        "id": "daily_summary",
        "name": "日报总结",
        "short": "昨日正式日结汇总",
        "description": "每日自动补全昨日正式日结后，汇总推送各关注商品昨日支付额、访客、转化、付费花费与 ROI。",
        "tone": "green",
    },
    {
        "id": "hourly_alert",
        "name": "异动告警",
        "short": "流量/转化/费比阈值触发",
        "description": "当关注商品出现手淘搜索起量、转化骤降或广告费比超标等异动时，立即单独推送异动明细。",
        "tone": "amber",
    },
    {
        "id": "sync_failure",
        "name": "采集失败 / 掉登录",
        "short": "抓取异常第一时间提醒",
        "description": "整点采集失败、部分接口报错或 Cookie 失效需要重新登录时，自动提权标红提醒。",
        "tone": "red",
    },
    {
        "id": "negative_review",
        "name": "评价待审提醒",
        "short": "带图待审 / 非正面即时提醒",
        "description": "关注商品出现带图或带视频、需要人工审图，或被判为非正面的评价（含追评）时，"
                       "直接把买家原文推给你（超过 120 字截断，正文里的手机号与长订单号自动遮盖），"
                       "同一次采集的多条合成一条；不补发切换前的历史旧批次，也不带昵称、订单号与图片链接。",
        "tone": "red",
    },
]

ALL_SCENE_IDS: list[str] = [s["id"] for s in NOTIFY_SCENES]
DEFAULT_INSTANCE_SCENES: list[str] = ["hourly_report", "sync_failure", "daily_summary"]

DEFAULT_NOTIFY_CONFIG: dict[str, Any] = {
    "enabled": False,
    "hourly_report": {
        "enabled": True,
        "notify_on_success": True,
        "notify_on_failure": True,
        "only_scheduled": False,
        "include_alerts": False,
    },
    "channel_instances": [],
    "channels": {
        "bark": {
            "enabled": False,
            "server_url": "https://api.day.app",
            "device_key": "",
            "group": "喵助理",
            "sound": "",
            "level": "active",
            "icon": "",
            "url": "http://127.0.0.1:4320/",
        },
        "feishu": {
            "enabled": False,
            "mode": "app",
            "app_id": "",
            "app_secret": "",
            "receive_id": "",
            "receive_id_type": "auto",
            "webhook_url": "",
            "secret": "",
            "url": "",
        },
        "dingtalk": {
            "enabled": False,
            "webhook_url": "",
            "secret": "",
            "keyword": "",
            "url": "",
        },
    },
}


def _normalize_bark_cfg(bark_in: dict[str, Any] | None) -> dict[str, Any]:
    b = dict(DEFAULT_NOTIFY_CONFIG["channels"]["bark"])
    if not isinstance(bark_in, dict):
        return b
    if "enabled" in bark_in:
        b["enabled"] = bool(bark_in["enabled"])
    for k in ("server_url", "device_key", "group", "sound", "level", "icon", "url"):
        if k in bark_in and bark_in[k] is not None:
            b[k] = str(bark_in[k]).strip()
    if not b["server_url"]:
        b["server_url"] = "https://api.day.app"
    if b["level"] not in ("active", "timeSensitive", "passive", "critical"):
        b["level"] = "active"
    if b["device_key"].startswith(("http://", "https://")):
        parsed = urlparse(b["device_key"])
        parts = [p for p in parsed.path.split("/") if p]
        if parsed.scheme and parsed.netloc and parts:
            b["server_url"] = f"{parsed.scheme}://{parsed.netloc}"
            b["device_key"] = parts[0]
    return b


def _normalize_feishu_cfg(feishu_in: dict[str, Any] | None) -> dict[str, Any]:
    f = dict(DEFAULT_NOTIFY_CONFIG["channels"]["feishu"])
    if not isinstance(feishu_in, dict):
        return f
    if "enabled" in feishu_in:
        f["enabled"] = bool(feishu_in["enabled"])
    for k in ("mode", "app_id", "app_secret", "receive_id", "receive_id_type", "webhook_url", "secret", "url"):
        if k in feishu_in and feishu_in[k] is not None:
            f[k] = str(feishu_in[k]).strip()
    if f["mode"] not in ("app", "webhook"):
        f["mode"] = "webhook" if (f["webhook_url"] and not f["app_id"]) else "app"
    if f["receive_id_type"] not in ("auto", "open_id", "user_id", "union_id", "email", "chat_id"):
        f["receive_id_type"] = "auto"
    return f


def _normalize_dingtalk_cfg(dt_in: dict[str, Any] | None) -> dict[str, Any]:
    dt = dict(DEFAULT_NOTIFY_CONFIG["channels"]["dingtalk"])
    if not isinstance(dt_in, dict):
        return dt
    if "enabled" in dt_in:
        dt["enabled"] = bool(dt_in["enabled"])
    for k in ("webhook_url", "secret", "keyword", "url"):
        if k in dt_in and dt_in[k] is not None:
            dt[k] = str(dt_in[k]).strip()
    return dt


def _normalize_channel_instance(raw: dict[str, Any], fallback_id: str) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    ctype = str(raw.get("type") or "").strip().lower()
    if ctype not in ("bark", "feishu", "dingtalk"):
        return None
    cid = str(raw.get("id") or "").strip() or fallback_id
    default_names = {"bark": "Bark 推送", "feishu": "飞书通知", "dingtalk": "钉钉机器人"}
    name = str(raw.get("name") or "").strip() or default_names[ctype]
    enabled = bool(raw.get("enabled", True))
    raw_scenes = raw.get("scenes")
    if isinstance(raw_scenes, list):
        scenes = [str(s) for s in raw_scenes if str(s) in ALL_SCENE_IDS]
    else:
        scenes = list(DEFAULT_INSTANCE_SCENES)
    raw_cfg = raw.get("config") if isinstance(raw.get("config"), dict) else {}
    if ctype == "bark":
        norm_cfg = _normalize_bark_cfg({**raw_cfg, "enabled": enabled})
    elif ctype == "feishu":
        norm_cfg = _normalize_feishu_cfg({**raw_cfg, "enabled": enabled})
    else:
        norm_cfg = _normalize_dingtalk_cfg({**raw_cfg, "enabled": enabled})
    norm_cfg.pop("enabled", None)
    return {
        "id": cid,
        "name": name,
        "type": ctype,
        "enabled": enabled,
        "scenes": scenes,
        "config": norm_cfg,
    }


def _migrate_legacy_channels_to_instances(channels: dict[str, Any], hr: dict[str, Any]) -> list[dict[str, Any]]:
    instances: list[dict[str, Any]] = []
    default_scenes: list[str] = []
    if hr.get("notify_on_success", True):
        default_scenes.append("hourly_report")
    if hr.get("include_alerts", False):
        default_scenes.append("hourly_alert")
    if hr.get("notify_on_failure", True):
        default_scenes.append("sync_failure")
    default_scenes.append("daily_summary")

    b = channels.get("bark") or {}
    if b.get("device_key") or b.get("enabled"):
        b_cfg = dict(b); b_cfg.pop("enabled", None)
        instances.append({
            "id": "bark_default",
            "name": b.get("group") or "Bark 推送",
            "type": "bark",
            "enabled": bool(b.get("enabled")),
            "scenes": list(default_scenes),
            "config": b_cfg,
        })
    f = channels.get("feishu") or {}
    if f.get("app_id") or f.get("webhook_url") or f.get("enabled"):
        f_cfg = dict(f); f_cfg.pop("enabled", None)
        instances.append({
            "id": "feishu_default",
            "name": "飞书个人应用" if f.get("mode", "app") == "app" else "飞书群机器人",
            "type": "feishu",
            "enabled": bool(f.get("enabled")),
            "scenes": list(default_scenes),
            "config": f_cfg,
        })
    dt = channels.get("dingtalk") or {}
    if dt.get("webhook_url") or dt.get("enabled"):
        dt_cfg = dict(dt); dt_cfg.pop("enabled", None)
        instances.append({
            "id": "dingtalk_default",
            "name": "钉钉机器人",
            "type": "dingtalk",
            "enabled": bool(dt.get("enabled")),
            "scenes": list(default_scenes),
            "config": dt_cfg,
        })
    return instances


def _deep_merge_notify_config(raw: dict[str, Any] | None, *, new_ids: bool = False) -> dict[str, Any]:
    cfg = json.loads(json.dumps(DEFAULT_NOTIFY_CONFIG))
    if not isinstance(raw, dict):
        return cfg
    if "enabled" in raw:
        cfg["enabled"] = bool(raw["enabled"])
    hr = raw.get("hourly_report")
    if isinstance(hr, dict):
        for k in cfg["hourly_report"]:
            if k in hr:
                cfg["hourly_report"][k] = bool(hr[k])
    chs = raw.get("channels")
    if isinstance(chs, dict):
        if "bark" in chs:
            cfg["channels"]["bark"] = _normalize_bark_cfg(chs.get("bark"))
        if "feishu" in chs:
            cfg["channels"]["feishu"] = _normalize_feishu_cfg(chs.get("feishu"))
        if "dingtalk" in chs:
            cfg["channels"]["dingtalk"] = _normalize_dingtalk_cfg(chs.get("dingtalk"))

    if "channel_instances" in raw and isinstance(raw["channel_instances"], list):
        insts: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        for index, item in enumerate(raw["channel_instances"]):
            fallback = f"instance_{uuid.uuid4().hex}" if new_ids else f"legacy_instance_{index}"
            norm = _normalize_channel_instance(item, fallback)
            if norm and norm["id"] not in seen_ids:
                seen_ids.add(norm["id"])
                insts.append(norm)
        cfg["channel_instances"] = insts
        # Sync first instance of each type back into legacy channels dict for backwards compatibility
        for ctype in ("bark", "feishu", "dingtalk"):
            first = next((x for x in insts if x["type"] == ctype), None)
            if first:
                cfg["channels"][ctype] = {**first["config"], "enabled": first["enabled"]}
    else:
        cfg["channel_instances"] = _migrate_legacy_channels_to_instances(cfg["channels"], cfg["hourly_report"])
    return cfg


def get_notify_config(db_path: Path = DEFAULT_DB) -> dict[str, Any]:
    if not db_path.exists():
        return _deep_merge_notify_config(None)
    try:
        with read_connection(db_path) as conn:
            row = conn.execute("SELECT value_json FROM miao_settings WHERE key='notify_config'").fetchone()
            if row:
                return _deep_merge_notify_config(json.loads(row[0]))
    except (sqlite3.OperationalError, ValueError, TypeError):
        pass
    return _deep_merge_notify_config(None)


def save_notify_config(db_path: Path, payload: dict[str, Any]) -> dict[str, Any]:
    existing = get_notify_config(db_path)
    merged_in = json.loads(json.dumps(payload)) if isinstance(payload, dict) else {}
    # If caller sends legacy `channels` without `channel_instances`, preserve omitted channels
    if "channel_instances" not in merged_in:
        in_chs = merged_in.get("channels")
        if isinstance(in_chs, dict):
            for ch_key, ch_val in (existing.get("channels") or {}).items():
                if ch_key not in in_chs:
                    in_chs[ch_key] = ch_val
    cfg = _deep_merge_notify_config(merged_in, new_ids=True)
    now = datetime.now(CN).isoformat(timespec="seconds")
    with write_connection(db_path) as conn:
        ensure_miao_schema(conn)
        with conn:
            conn.execute(
                "INSERT INTO miao_settings(key, value_json, updated_at) VALUES('notify_config', ?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                (json.dumps(cfg, ensure_ascii=False), now),
            )
    return cfg


def get_last_notify_result(db_path: Path = DEFAULT_DB) -> dict[str, Any] | None:
    if not db_path.exists():
        return None
    try:
        with read_connection(db_path) as conn:
            row = conn.execute("SELECT value_json FROM miao_settings WHERE key='notify_last_result'").fetchone()
            if row:
                return json.loads(row[0])
    except (sqlite3.OperationalError, ValueError, TypeError):
        pass
    return None


def _save_last_notify_result(db_path: Path, result: dict[str, Any]) -> None:
    now = datetime.now(CN).isoformat(timespec="seconds")
    try:
        with write_connection(db_path) as conn:
            ensure_miao_schema(conn)
            with conn:
                conn.execute(
                    "INSERT INTO miao_settings(key, value_json, updated_at) VALUES('notify_last_result', ?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                    (json.dumps(result, ensure_ascii=False), now),
                )
    except Exception:
        pass


def _http_delivery_uncertain(status: int) -> bool:
    return status == 408 or status >= 500


def _network_delivery_uncertain(exc: URLError) -> bool:
    return not isinstance(exc.reason, (socket.gaierror, ConnectionRefusedError))


def _unconfirmed_response(channel: str, status: int) -> dict[str, Any]:
    return {
        "channel": channel, "ok": False, "http_status": status, "uncertain": True,
        "error": "渠道未返回可解析的确认信息",
    }


def send_bark(
    bark_cfg: dict[str, Any],
    title: str,
    body: str,
    *,
    subtitle: str | None = None,
    level: str | None = None,
    timeout: int = 10,
) -> dict[str, Any]:
    """Send a push notification via Bark v2 POST /push API."""
    server_url = str(bark_cfg.get("server_url") or "https://api.day.app").strip().rstrip("/")
    device_key = str(bark_cfg.get("device_key") or "").strip()
    if not device_key:
        return {"channel": "bark", "ok": False, "error": "未配置 Bark Device Key"}

    endpoint = f"{server_url}/push"
    payload: dict[str, Any] = {
        "device_key": device_key,
        "title": title,
        "body": body,
    }
    if subtitle:
        payload["subtitle"] = str(subtitle)
    if bark_cfg.get("group"):
        payload["group"] = str(bark_cfg["group"])
    if bark_cfg.get("sound"):
        payload["sound"] = str(bark_cfg["sound"])
    eff_level = level or bark_cfg.get("level") or "active"
    if eff_level:
        payload["level"] = str(eff_level)
    if bark_cfg.get("icon"):
        payload["icon"] = str(bark_cfg["icon"])
    if bark_cfg.get("url"):
        payload["url"] = str(bark_cfg["url"])

    req = Request(
        endpoint,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": "miao-assistant/1.0"},
        method="POST",
    )
    try:
        with urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                data = json.loads(raw)
            except ValueError:
                return _unconfirmed_response("bark", resp.status)
            if not isinstance(data, dict) or "code" not in data:
                return _unconfirmed_response("bark", resp.status)
            ok = resp.status == 200 and data["code"] == 200
            return {
                "channel": "bark",
                "ok": ok,
                "http_status": resp.status,
                "message": data.get("message") or "ok",
                "error": None if ok else data.get("message"),
            }
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        return {"channel": "bark", "ok": False, "http_status": exc.code, "uncertain": _http_delivery_uncertain(exc.code), "error": f"HTTP {exc.code}: {detail}"}
    except URLError as exc:
        return {"channel": "bark", "ok": False, "uncertain": _network_delivery_uncertain(exc), "error": f"网络错误：{exc.reason}"}
    except Exception as exc:
        return {"channel": "bark", "ok": False, "uncertain": True, "error": str(exc)}


def _feishu_sign(timestamp: str, secret: str) -> str:
    """Compute Feishu custom bot webhook HMAC-SHA256 signature."""
    string_to_sign = f"{timestamp}\n{secret}"
    hmac_code = hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
    return base64.b64encode(hmac_code).decode("utf-8")


def _infer_feishu_receive_id_type(receive_id: str, configured: str = "auto") -> str:
    if configured and configured != "auto":
        return configured
    rid = receive_id.strip()
    if rid.startswith("ou_"):
        return "open_id"
    if rid.startswith("oc_"):
        return "chat_id"
    if rid.startswith("on_"):
        return "union_id"
    if "@" in rid:
        return "email"
    return "user_id"


def _build_feishu_card(
    title: str,
    body: str,
    *,
    subtitle: str | None = None,
    level: str | None = None,
    jump_url: str = "",
) -> dict[str, Any]:
    is_alert = (level == "timeSensitive") or ("失败" in title) or ("🚨" in title) or ("⚠️" in title)
    header_template = "red" if ("失败" in title or "⚠️" in title) else ("orange" if is_alert else "blue")

    md_parts = []
    if subtitle:
        md_parts.append(f"**{subtitle}**")
    if body:
        md_parts.append(body)
    elements: list[dict[str, Any]] = [
        {"tag": "div", "text": {"tag": "lark_md", "content": "\n\n".join(md_parts) or title}}
    ]
    if jump_url:
        elements.append(
            {
                "tag": "action",
                "actions": [
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "打开喵助理看板"},
                        "type": "primary",
                        "url": jump_url,
                    }
                ],
            }
        )
    return {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": title},
            "template": header_template,
        },
        "elements": elements,
    }


def _send_feishu_app(
    feishu_cfg: dict[str, Any],
    title: str,
    body: str,
    *,
    subtitle: str | None = None,
    level: str | None = None,
    timeout: int = 10,
) -> dict[str, Any]:
    """Send an interactive card via Feishu self-built App Open API (direct to user or chat)."""
    app_id = str(feishu_cfg.get("app_id") or "").strip()
    app_secret = str(feishu_cfg.get("app_secret") or "").strip()
    receive_id = str(feishu_cfg.get("receive_id") or "").strip()
    if not app_id or not app_secret:
        return {"channel": "feishu", "ok": False, "error": "未配置飞书自建应用 App ID 或 App Secret"}
    if not receive_id:
        return {"channel": "feishu", "ok": False, "error": "未配置接收者 ID（open_id / 邮箱 / user_id / chat_id）"}

    # Step 1: Fetch tenant_access_token
    tok_req = Request(
        "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
        data=json.dumps({"app_id": app_id, "app_secret": app_secret}).encode("utf-8"),
        headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": "miao-assistant/1.0"},
        method="POST",
    )
    try:
        with urlopen(tok_req, timeout=timeout) as resp:
            tok_data = json.loads(resp.read().decode("utf-8", errors="replace"))
        if tok_data.get("code", -1) != 0 or not tok_data.get("tenant_access_token"):
            return {
                "channel": "feishu",
                "ok": False,
                "error": f"获取 tenant_access_token 失败 (code={tok_data.get('code')}): {tok_data.get('msg')}",
            }
        token = str(tok_data["tenant_access_token"])
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        return {"channel": "feishu", "ok": False, "http_status": exc.code, "error": f"鉴权 HTTP {exc.code}: {detail}"}
    except URLError as exc:
        return {"channel": "feishu", "ok": False, "error": f"鉴权网络错误：{exc.reason}"}
    except Exception as exc:
        return {"channel": "feishu", "ok": False, "error": f"鉴权异常：{exc}"}

    # Step 2: Send interactive card message
    rid_type = _infer_feishu_receive_id_type(receive_id, str(feishu_cfg.get("receive_id_type") or "auto"))
    card = _build_feishu_card(
        title,
        body,
        subtitle=subtitle,
        level=level,
        jump_url=str(feishu_cfg.get("url") or "").strip(),
    )
    msg_payload = {
        "receive_id": receive_id,
        "msg_type": "interactive",
        "content": json.dumps(card, ensure_ascii=False),
    }
    msg_req = Request(
        f"https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type={rid_type}",
        data=json.dumps(msg_payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "Authorization": f"Bearer {token}",
            "User-Agent": "miao-assistant/1.0",
        },
        method="POST",
    )
    try:
        with urlopen(msg_req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                data = json.loads(raw)
            except ValueError:
                return _unconfirmed_response("feishu", resp.status)
            if not isinstance(data, dict) or "code" not in data:
                return _unconfirmed_response("feishu", resp.status)
            code = data["code"]
            ok = resp.status == 200 and code == 0
            msg = data.get("msg") or "ok"
            return {
                "channel": "feishu",
                "ok": ok,
                "http_status": resp.status,
                "message": f"app({rid_type}): {msg}",
                "error": None if ok else f"code={code}: {msg}",
            }
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        return {"channel": "feishu", "ok": False, "http_status": exc.code, "uncertain": _http_delivery_uncertain(exc.code), "error": f"发消息 HTTP {exc.code}: {detail}"}
    except URLError as exc:
        return {"channel": "feishu", "ok": False, "uncertain": _network_delivery_uncertain(exc), "error": f"发消息网络错误：{exc.reason}"}
    except Exception as exc:
        return {"channel": "feishu", "ok": False, "uncertain": True, "error": str(exc)}


def send_feishu(
    feishu_cfg: dict[str, Any],
    title: str,
    body: str,
    *,
    subtitle: str | None = None,
    level: str | None = None,
    timeout: int = 10,
) -> dict[str, Any]:
    """Send an interactive card notification via Feishu self-built App or custom bot webhook."""
    mode = str(feishu_cfg.get("mode") or "app").strip()
    if mode == "app":
        return _send_feishu_app(feishu_cfg, title, body, subtitle=subtitle, level=level, timeout=timeout)

    webhook_url = str(feishu_cfg.get("webhook_url") or "").strip()
    if not webhook_url:
        return {"channel": "feishu", "ok": False, "error": "未配置飞书机器人 Webhook 地址"}
    if not webhook_url.startswith(("http://", "https://")):
        return {"channel": "feishu", "ok": False, "error": "飞书 Webhook 地址必须以 https:// 开头"}

    card = _build_feishu_card(
        title,
        body,
        subtitle=subtitle,
        level=level,
        jump_url=str(feishu_cfg.get("url") or "").strip(),
    )
    payload: dict[str, Any] = {"msg_type": "interactive", "card": card}
    secret = str(feishu_cfg.get("secret") or "").strip()
    if secret:
        ts = str(int(time.time()))
        payload["timestamp"] = ts
        payload["sign"] = _feishu_sign(ts, secret)

    req = Request(
        webhook_url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": "miao-assistant/1.0"},
        method="POST",
    )
    try:
        with urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                data = json.loads(raw)
            except ValueError:
                return _unconfirmed_response("feishu", resp.status)
            if not isinstance(data, dict) or ("code" not in data and "StatusCode" not in data):
                return _unconfirmed_response("feishu", resp.status)
            code = data.get("code", data.get("StatusCode"))
            ok = resp.status == 200 and code == 0
            msg = data.get("msg") or data.get("StatusMessage") or "ok"
            return {
                "channel": "feishu",
                "ok": ok,
                "http_status": resp.status,
                "message": msg,
                "error": None if ok else f"code={code}: {msg}",
            }
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        return {"channel": "feishu", "ok": False, "http_status": exc.code, "uncertain": _http_delivery_uncertain(exc.code), "error": f"HTTP {exc.code}: {detail}"}
    except URLError as exc:
        return {"channel": "feishu", "ok": False, "uncertain": _network_delivery_uncertain(exc), "error": f"网络错误：{exc.reason}"}
    except Exception as exc:
        return {"channel": "feishu", "ok": False, "uncertain": True, "error": str(exc)}


def _feishu_is_configured(feishu_cfg: dict[str, Any]) -> bool:
    mode = str(feishu_cfg.get("mode") or "app").strip()
    if mode == "app":
        return bool(feishu_cfg.get("app_id") and feishu_cfg.get("app_secret") and feishu_cfg.get("receive_id"))
    return bool(feishu_cfg.get("webhook_url"))


def _dingtalk_sign(timestamp_ms: str, secret: str) -> str:
    """Compute DingTalk custom bot webhook HMAC-SHA256 signature (URL-encoded)."""
    string_to_sign = f"{timestamp_ms}\n{secret}"
    hmac_code = hmac.new(
        secret.encode("utf-8"),
        string_to_sign.encode("utf-8"),
        digestmod=hashlib.sha256,
    ).digest()
    return quote_plus(base64.b64encode(hmac_code))


def send_dingtalk(
    dt_cfg: dict[str, Any],
    title: str,
    body: str,
    *,
    subtitle: str | None = None,
    level: str | None = None,
    timeout: int = 10,
) -> dict[str, Any]:
    """Send a Markdown or ActionCard notification via DingTalk custom bot webhook."""
    webhook_url = str(dt_cfg.get("webhook_url") or "").strip()
    if not webhook_url:
        return {"channel": "dingtalk", "ok": False, "error": "未配置钉钉机器人 Webhook 地址"}
    if not webhook_url.startswith(("http://", "https://")):
        return {"channel": "dingtalk", "ok": False, "error": "钉钉 Webhook 地址必须以 https:// 开头"}

    secret = str(dt_cfg.get("secret") or "").strip()
    endpoint = webhook_url
    if secret:
        ts_ms = str(int(round(time.time() * 1000)))
        sign = _dingtalk_sign(ts_ms, secret)
        sep = "&" if "?" in endpoint else "?"
        endpoint = f"{endpoint}{sep}timestamp={ts_ms}&sign={sign}"

    keyword = str(dt_cfg.get("keyword") or "").strip()
    eff_title = title
    if keyword and keyword not in title and keyword not in body:
        eff_title = f"[{keyword}] {title}"

    md_lines = [f"### {eff_title}"]
    if subtitle:
        md_lines.append(f"**{subtitle}**")
    if body:
        # DingTalk Markdown requires two trailing spaces before single newline for line breaks
        md_lines.append(body.replace("\n", "  \n"))
    md_text = "\n\n".join(md_lines)

    jump_url = str(dt_cfg.get("url") or "").strip()
    if jump_url:
        payload: dict[str, Any] = {
            "msgtype": "actionCard",
            "actionCard": {
                "title": eff_title,
                "text": md_text,
                "singleTitle": "打开喵助理看板",
                "singleURL": jump_url,
            },
        }
    else:
        payload = {
            "msgtype": "markdown",
            "markdown": {
                "title": eff_title,
                "text": md_text,
            },
        }

    req = Request(
        endpoint,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": "miao-assistant/1.0"},
        method="POST",
    )
    try:
        with urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                data = json.loads(raw)
            except ValueError:
                return _unconfirmed_response("dingtalk", resp.status)
            if not isinstance(data, dict) or "errcode" not in data:
                return _unconfirmed_response("dingtalk", resp.status)
            errcode = data["errcode"]
            ok = resp.status == 200 and errcode == 0
            msg = data.get("errmsg") or "ok"
            return {
                "channel": "dingtalk",
                "ok": ok,
                "http_status": resp.status,
                "message": msg,
                "error": None if ok else f"errcode={errcode}: {msg}",
            }
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        return {"channel": "dingtalk", "ok": False, "http_status": exc.code, "uncertain": _http_delivery_uncertain(exc.code), "error": f"HTTP {exc.code}: {detail}"}
    except URLError as exc:
        return {"channel": "dingtalk", "ok": False, "uncertain": _network_delivery_uncertain(exc), "error": f"网络错误：{exc.reason}"}
    except Exception as exc:
        return {"channel": "dingtalk", "ok": False, "uncertain": True, "error": str(exc)}


def _send_instance(
    inst: dict[str, Any],
    title: str,
    body: str,
    *,
    subtitle: str | None = None,
    level: str | None = None,
) -> dict[str, Any]:
    ctype = inst.get("type")
    cfg = inst.get("config") or {}
    if ctype == "bark":
        res = send_bark(cfg, title, body, subtitle=subtitle, level=level)
    elif ctype == "feishu":
        res = send_feishu(cfg, title, body, subtitle=subtitle, level=level)
    elif ctype == "dingtalk":
        res = send_dingtalk(cfg, title, body, subtitle=subtitle, level=level)
    else:
        res = {"channel": str(ctype), "ok": False, "error": f"不支持的渠道类型：{ctype}"}
    res["channel_id"] = inst.get("id")
    res["channel_name"] = inst.get("name") or ctype
    return res


def _instance_is_configured(inst: dict[str, Any]) -> bool:
    ctype = inst.get("type")
    cfg = inst.get("config") or {}
    if ctype == "bark":
        return bool(cfg.get("device_key"))
    if ctype == "feishu":
        return _feishu_is_configured(cfg)
    if ctype == "dingtalk":
        return bool(cfg.get("webhook_url"))
    return False


def dispatch_notification(
    db_path: Path,
    title: str,
    body: str,
    *,
    subtitle: str | None = None,
    level: str | None = None,
    event: str = "manual",
    scene: str | None = None,
    channel_id: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Dispatch a notification to matching enabled channel instances."""
    cfg = get_notify_config(db_path)
    if not force and not cfg.get("enabled"):
        return {"ok": False, "skipped": True, "reason": "全局通知开关未开启", "results": []}

    instances = cfg.get("channel_instances") or []
    targets: list[dict[str, Any]] = []
    if channel_id:
        match = next((x for x in instances if x.get("id") == channel_id), None)
        if match:
            targets.append(match)
    else:
        enabled_list = [x for x in instances if x.get("enabled")]
        for inst in enabled_list:
            if scene and scene not in (inst.get("scenes") or []):
                continue
            targets.append(inst)
        # On manual forced ping when no channel is enabled yet, fallback to any configured channel
        if force and not targets and not scene and not enabled_list:
            targets = [x for x in instances if _instance_is_configured(x)]

    results = [_send_instance(inst, title, body, subtitle=subtitle, level=level) for inst in targets]

    if not results:
        scene_name = next((s["name"] for s in NOTIFY_SCENES if s["id"] == scene), scene or "")
        reason = (
            f"未找到指定渠道（{channel_id}）"
            if channel_id
            else (f"没有已启用的渠道订阅「{scene_name}」" if scene else "未启用任何通知渠道（请先添加并启用渠道）")
        )
        out = {
            "ok": False,
            "skipped": True,
            "reason": reason,
            "event": event,
            "scene": scene or "",
            "sent_at": datetime.now(CN).isoformat(timespec="seconds"),
            "title": title,
            "subtitle": subtitle or "",
            "body": body,
            "results": [],
        }
        _save_last_notify_result(db_path, out)
        return out

    ok_any = any(r.get("ok") for r in results)
    ok_all = all(r.get("ok") for r in results)
    out = {
        "ok": ok_all,
        "partial": ok_any and not ok_all,
        "skipped": False,
        "event": event,
        "scene": scene or "",
        "sent_at": datetime.now(CN).isoformat(timespec="seconds"),
        "title": title,
        "subtitle": subtitle or "",
        "body": body,
        "results": results,
    }
    _save_last_notify_result(db_path, out)
    return out


_DELIVERY_LEASE_SECONDS = 120
_HOURLY_SCENES = {"hourly_report", "hourly_alert", "sync_failure"}
_HOURLY_DELIVERY_AGE = timedelta(minutes=90)
_HOURLY_EXPIRED_REASON = "小时通知已超过推送时限"
# 评价待审提醒：独立按「该批次的首次检测时间」计 90 分钟，和小时报的整点窗口互不影响
_REVIEW_SCENE = "negative_review"
_REVIEW_DELIVERY_AGE = timedelta(minutes=90)
_REVIEW_EXPIRED_REASON = "评价待审提醒已超过 90 分钟推送时限"
_REVIEW_TEXT_LIMIT = 120
_REVIEW_SAMPLE_LIMIT = 5
_REVIEW_EMPTY_TEXT = "（买家未填写文字评价）"
# V1.1：触发原因由后端 alert_reason 给出，通知侧只负责按原因渲染标签（三种新规则取值）
_REVIEW_REASONS = {
    "media": "带图/视频 · 需人工审图",
    "non_positive": "非正面",
    "media_and_non_positive": "带图/视频 + 非正面",
}
_REVIEW_LABEL_FALLBACK = "待人工审阅"
_REVIEW_LEGACY_REASON = "本批次属于切换前的旧规则，已停止补发"
_REVIEW_RISK_TEXT = "（正文含敏感信息，请打开看板查看）"
# 正文隐私兜底：手机号遮盖中间四位、16~20 位纯数字按订单号整体隐藏，仍残留长数字串就整段不出
_REVIEW_MOBILE_RE = re.compile(r"(?<!\d)(1[3-9]\d)\d{4}(\d{4})(?!\d)")
_REVIEW_ORDER_RE = re.compile(r"(?<!\d)\d{16,20}(?!\d)")
_REVIEW_RESIDUAL_RE = re.compile(r"(?<!\d)\d{11,}(?!\d)")
BOARD_URL = "http://127.0.0.1:4320/"
_Message = tuple[str, str, str, Optional[str]]
# 与 reviews 模块同一份动态 SQL：已排除 / 待补单号的行不参与提醒、派发或重试。
_REVIEW_ORDER_STATUS = order_status_sql("r")
_REVIEW_ORDER_NORMAL = f"({_REVIEW_ORDER_STATUS}='normal')"


def _review_window_open(detected_at: str | None) -> bool:
    """差评批次从首次检测时间起 90 分钟内可投递；时间缺失或解析不了就按过期处理。"""
    if not detected_at:
        return False
    try:
        start = datetime.fromisoformat(str(detected_at))
    except (TypeError, ValueError):
        return False
    if start.tzinfo is None:
        start = start.replace(tzinfo=CN)
    try:
        return datetime.now(CN) < start + _REVIEW_DELIVERY_AGE
    except (OverflowError, ValueError):
        return False


def _delivery_window_open(scene: str, day: str, key: str, *, review: dict[str, str] | None = None) -> bool:
    if scene == _REVIEW_SCENE:
        return _review_window_open((review or {}).get(key))
    if scene not in _HOURLY_SCENES:
        return True
    try:
        start = datetime.fromisoformat(f"{day}T{key}").replace(tzinfo=CN)
    except ValueError:
        return False
    return datetime.now(CN) < start + _HOURLY_DELIVERY_AGE


def _review_window_map(conn: sqlite3.Connection, shop: str, event_key: str) -> dict[str, str]:
    """Use the latest still eligible event to decide whether a batch may be claimed."""
    return dict(conn.execute(f"""
        SELECT batch_key, MAX(detected_at)
        FROM review_alert_events e
        JOIN watched_reviews r USING (shop, feed_id, rate_type)
        JOIN review_sync_state s USING (shop)
        JOIN watched_items w USING (shop, item_id)
        WHERE e.shop=? AND e.alert_reason IS NOT NULL AND e.silent_reason IS NULL
          AND {_REVIEW_ORDER_NORMAL}
          AND r.handled_at IS NULL AND s.enabled=1 AND e.detected_at>=s.enabled_at AND w.enabled=1
          AND (batch_key=? OR EXISTS (
            SELECT 1 FROM notification_delivery d
            WHERE d.shop=e.shop AND d.scene=? AND d.event_key=e.batch_key
              AND d.state IN ('pending', 'failed', 'sending')
          ))
        GROUP BY batch_key
    """, (shop, event_key, _REVIEW_SCENE)).fetchall())


def _fresh_review_message(conn: sqlite3.Connection, shop: str, batch_key: str) -> _Message | None:
    rows = [row for row in reviews.eligible_alert_events(conn, shop, batch_key)
            if _review_window_open(row["detected_at"])]
    if not rows:
        return None
    aliases = dict(conn.execute("""
        SELECT item_id, alias FROM watched_items
        WHERE shop=? AND enabled=1 AND COALESCE(alias, '')<>''
    """, (shop,)).fetchall())
    return build_review_message(rows, aliases=aliases)


def _dispatch_automatic(
    db_path: Path,
    cfg: dict[str, Any],
    shop: str,
    business_date: str,
    event_key: str,
    messages: dict[str, _Message],
    scenes: set[str],
    *,
    skip_reason: str = "没有订阅或无需推送",
) -> dict[str, Any]:
    """Record a stable payload before sending and claim each recipient independently."""
    subscribers = {
        (scene, inst["id"]): inst
        for inst in cfg["channel_instances"] if inst["enabled"]
        for scene in inst["scenes"] if scene in scenes
    }
    if not subscribers:
        return {"ok": False, "skipped": True, "reason": skip_reason, "results": []}

    results: list[dict[str, Any]] = []
    changed = False
    now = datetime.now(CN)
    review_windows: dict[str, str] = {}

    def window_open(scene: str, day: str, key: str) -> bool:
        return _delivery_window_open(scene, day, key, review=review_windows)

    with write_connection(db_path, background=True, row_factory=sqlite3.Row) as conn:
        ensure_miao_schema(conn)
        if _REVIEW_SCENE in scenes:
            review_windows = _review_window_map(conn, shop, event_key)
        conn.create_function("delivery_window_open", 3, window_open)
        with immediate_transaction(conn):
            conn.executemany(
                """
                INSERT OR IGNORE INTO notification_delivery
                    (shop, business_date, scene, event_key, instance_id, payload_json, state, updated_at)
                SELECT ?, ?, ?, ?, ?, ?, 'pending', ?
                WHERE delivery_window_open(?, ?, ?)
                """,
                [
                    (shop, business_date, scene, event_key, instance_id, json.dumps(messages[scene], ensure_ascii=False),
                     now.isoformat(timespec="seconds"), scene, business_date, event_key)
                    for scene, instance_id in subscribers if scene in messages
                ],
            )
        scene_params = ", ".join("?" for _ in scenes)
        rows = conn.execute(
            f"""
            SELECT business_date, scene, event_key, instance_id, payload_json, state,
                   attempts, lease_until, result_json
            FROM notification_delivery
            WHERE shop = ? AND scene IN ({scene_params})
              AND ((business_date = ? AND event_key = ?)
                   OR state = 'sending'
                   OR (state IN ('pending', 'failed') AND delivery_window_open(scene, business_date, event_key)))
            ORDER BY business_date, event_key, scene DESC, instance_id
            """,
            (shop, *sorted(scenes), business_date, event_key),
        ).fetchall()
        for day, scene, key, instance_id, payload, state, attempts, lease_until, saved in rows:
            inst = subscribers.get((scene, instance_id))
            if inst is None:
                continue
            identity = (shop, day, scene, key, instance_id)
            current = datetime.now(CN)
            stamp = current.isoformat(timespec="seconds")
            attributes = {
                "channel_id": instance_id, "channel_name": inst["name"], "channel": inst["type"],
                "scene": scene, "business_date": day, "event_key": key,
            }
            claimed = False
            claim_payload = payload
            if state in ("pending", "failed") and window_open(scene, day, key):
                # A writer can wait for SQLite's lock until after the cutoff.
                # Read the clock after taking the lock and recheck inside the UPDATE.
                with immediate_transaction(conn):
                    claim_time = datetime.now(CN)
                    refreshed = _fresh_review_message(conn, shop, key) if scene == _REVIEW_SCENE else None
                    if scene == _REVIEW_SCENE and refreshed is None:
                        review_windows.pop(key, None)
                    if refreshed is not None:
                        claim_payload = json.dumps(refreshed, ensure_ascii=False)
                    claimed = conn.execute(
                        """
                        UPDATE notification_delivery
                        SET state = 'sending', attempts = attempts + 1, lease_until = ?, updated_at = ?, payload_json = ?
                        WHERE (shop, business_date, scene, event_key, instance_id) = (?, ?, ?, ?, ?)
                          AND attempts = ? AND state IN ('pending', 'failed')
                          AND delivery_window_open(scene, business_date, event_key)
                        """,
                        (claim_time.timestamp() + _DELIVERY_LEASE_SECONDS,
                         claim_time.isoformat(timespec="seconds"), claim_payload, *identity, attempts),
                    ).rowcount
            with ExitStack() as claim_stack:
                if claimed and scene == _REVIEW_SCENE:
                    # 领取提交后再持店铺锁做最终核验；锁覆盖到通道调用结束，
                    # 但不持有 SQLite 写事务（排除名单提交必须先拿同一把锁）。
                    claim_stack.enter_context(shop_exclusion_lock(db_path, shop))
                    while True:
                        refreshed = _fresh_review_message(conn, shop, key)
                        if refreshed is None:
                            with immediate_transaction(conn):
                                released = conn.execute(
                                    """
                                    UPDATE notification_delivery
                                    SET state = ?, attempts = ?, lease_until = ?, payload_json = ?, updated_at = ?
                                    WHERE (shop, business_date, scene, event_key, instance_id) = (?, ?, ?, ?, ?)
                                      AND state = 'sending' AND attempts = ?
                                    """,
                                    (state, attempts, lease_until, payload,
                                     datetime.now(CN).isoformat(timespec="seconds"), *identity, attempts + 1),
                                ).rowcount
                            if released:
                                review_windows.pop(key, None)
                            claimed = False
                            break
                        refreshed_payload = json.dumps(refreshed, ensure_ascii=False)
                        if refreshed_payload == claim_payload:
                            break
                        with immediate_transaction(conn):
                            updated = conn.execute(
                                """
                                UPDATE notification_delivery
                                SET payload_json = ?, updated_at = ?
                                WHERE (shop, business_date, scene, event_key, instance_id) = (?, ?, ?, ?, ?)
                                  AND state = 'sending' AND attempts = ?
                                """,
                                (refreshed_payload, datetime.now(CN).isoformat(timespec="seconds"),
                                 *identity, attempts + 1),
                            ).rowcount
                        if not updated:
                            claimed = False
                            break
                        claim_payload = refreshed_payload
                        # 事务提交后可能有同线程回调立即更新名单/处理状态，
                        # 循环重新读取当前可投递内容，直到与账本 payload 一致。
                if claimed:
                    payload = claim_payload
                    title, subtitle, body, level = json.loads(payload)
                    if scene == _REVIEW_SCENE and key == event_key:
                        messages[scene] = (title, subtitle, body, level)
                    try:
                        result = _send_instance(inst, title, body, subtitle=subtitle, level=level)
                    except Exception:
                        result = {"ok": False, "uncertain": True, "error": "发送异常，无法确认渠道是否已接收"}
                    state = "sent" if result.get("ok") else ("uncertain" if result.get("uncertain") else "failed")
                    with conn:
                        conn.execute(
                            """
                            UPDATE notification_delivery
                            SET state = ?, result_json = ?, lease_until = NULL, updated_at = ?
                            WHERE (shop, business_date, scene, event_key, instance_id) = (?, ?, ?, ?, ?)
                              AND attempts = ?
                            """,
                            (state, json.dumps(result, ensure_ascii=False),
                             datetime.now(CN).isoformat(timespec="seconds"), *identity, attempts + 1),
                        )
                    results.append({**result, **attributes, "state": state})
                    changed = True
                    continue

            if state == "sending" and lease_until is not None and lease_until <= current.timestamp():
                lost = {"ok": False, "uncertain": True, "error": "发送占用已超时，无法确认渠道是否已接收"}
                with conn:
                    expired = conn.execute(
                        """
                        UPDATE notification_delivery SET state = 'uncertain', result_json = ?, updated_at = ?
                        WHERE (shop, business_date, scene, event_key, instance_id) = (?, ?, ?, ?, ?)
                          AND state = 'sending' AND attempts = ?
                        """,
                        (json.dumps(lost, ensure_ascii=False), stamp, *identity, attempts),
                    ).rowcount
                changed = changed or bool(expired)
            state, saved = conn.execute(
                """
                SELECT state, result_json FROM notification_delivery
                WHERE (shop, business_date, scene, event_key, instance_id) = (?, ?, ?, ?, ?)
                """,
                identity,
            ).fetchone()
            result = json.loads(saved) if saved and state in ("sent", "failed", "uncertain") else {}
            if state == "sending":
                result["error"] = "渠道正在发送"
            if state in ("pending", "failed") and not window_open(scene, day, key):
                result["skip_reason"] = _REVIEW_EXPIRED_REASON if scene == _REVIEW_SCENE else _HOURLY_EXPIRED_REASON
            results.append({**result, **attributes, "state": state, "ok": state == "sent", "reused": True})

    if not results:
        if messages and all(not window_open(scene, business_date, event_key) for scene in messages):
            skip_reason = _REVIEW_EXPIRED_REASON if _REVIEW_SCENE in messages else _HOURLY_EXPIRED_REASON
        return {"ok": False, "skipped": True, "reason": skip_reason, "results": []}
    all_sent = all(row["ok"] for row in results)
    primary_scene = next(iter(messages), results[0]["scene"])
    title, subtitle, body, _ = messages.get(primary_scene, ("", "", "", None))
    outcome = {
        "ok": all_sent,
        "partial": not all_sent and any(row["ok"] for row in results),
        "skipped": not changed,
        "uncertain": any(row["state"] == "uncertain" for row in results),
        "event": event_key,
        "scene": primary_scene,
        "sent_at": now.isoformat(timespec="seconds"),
        "title": title,
        "subtitle": subtitle,
        "body": body,
        "results": results,
    }
    if not changed:
        # 没有实际发送时也要给出可读原因：优先用账本里记录的过期说明
        expired = next((row.get("skip_reason") for row in results if row.get("skip_reason")), None)
        outcome["reason"] = expired or skip_reason
    if changed:
        _save_last_notify_result(db_path, outcome)
    return outcome


def _fm(v: Any, digits: int = 0) -> str:
    if v is None:
        return "—"
    try:
        num = float(v)
        return f"¥{num:,.{digits}f}" if digits > 0 else f"¥{num:,.0f}"
    except (TypeError, ValueError):
        return "—"


def _fi(v: Any) -> str:
    if v is None:
        return "—"
    try:
        return f"{int(round(float(v))):,}"
    except (TypeError, ValueError):
        return "—"


def _fpct(v: Any) -> str:
    if v is None:
        return "—"
    try:
        return f"{float(v) * 100:.1f}%"
    except (TypeError, ValueError):
        return "—"


def _money(value: float | None) -> str:
    return _fm(value, digits=2 if value is not None and value % 1 else 0)


def _roi(value: float | None) -> str:
    return f"{value:.2f}" if value is not None else "—"


def _frank(rank: Any, status: Any, delta: Any = None) -> str:
    """Format market rank suffix for Bark briefs (empty when not collected)."""
    state = str(status or "").strip().lower()
    if state == "ranked" and rank is not None:
        try:
            value = int(rank)
        except (TypeError, ValueError):
            return ""
        base = f"#{value}"
        delta_value: int | None = None
        if delta is not None and not isinstance(delta, bool):
            try:
                delta_value = int(round(float(delta)))
            except (TypeError, ValueError):
                delta_value = None
        if delta_value:
            base += f"↑{delta_value}" if delta_value > 0 else f"↓{abs(delta_value)}"
        return f"榜{base}"
    if state == "unranked":
        return "榜-"
    if state == "timeout":
        return "榜超时"
    return ""


_PAID_CHANNEL_LABELS = {"ztc": "直通车", "crowd": "人群", "site": "全站", "video": "短视频"}


def _channel_roi_suffix(metrics: dict[str, Any], *, hourly_row: dict[str, Any] | None = None) -> str:
    row = hourly_row or {}
    windows = row.get("ad_channel_windows") or {}
    parts = []
    for key, label in _PAID_CHANNEL_LABELS.items():
        spend = metrics.get(f"{key}_spend")
        attributed = metrics.get(f"{key}_gmv")
        if metrics.get(f"{key}_active", spend is not None or attributed is not None) is False:
            continue
        text = f"{label}ROI {_roi(round_roi(attributed, spend))}"
        if key in windows:
            window = (windows[key] or {}).get("window") or "区间未知"
            if window != row.get("ad_window"):
                text += f"（{window}）"
        parts.append(text)
    return f" · {' / '.join(parts)}" if parts else ""


def _hourly_window(row: dict[str, Any], source: str, *, use_span: bool = True) -> str:
    window = row.get(f"{source}_window")
    if window:
        return str(window)
    span = row.get("span_hours")
    if use_span and span is not None and span > 0:
        return f"跨度 {span:g} 小时"
    return "区间未知"


def _hourly_data(
    db_path: Path, *, shop: str | None = None, report_date: str | None = None, hour: str | None = None,
) -> dict[str, Any]:
    with read_connection(db_path, row_factory=sqlite3.Row) as conn:
        conn.execute("BEGIN")
        for all_snapshots in (False, True):
            hourly = mq.get_hourly_live(conn, shop, report_date, all_snapshots=all_snapshots)
            if report_date and hourly.get("report_date") != report_date:
                return {"report_date": report_date}
            current_rows = any(
                not row.get("missing") and (hour is None or str(row.get("hour", "")).startswith(hour[:2]))
                for item in hourly.get("link_hourly_board") or [] if item.get("watched")
                for row in item.get("rows") or []
            )
            if current_rows:
                break
        if hour is not None:
            hourly["link_hourly_board"] = [
                {**item, "rows": [r for r in item.get("rows") or [] if str(r.get("hour", "")).startswith(hour[:2])]}
                for item in hourly.get("link_hourly_board") or []
            ]
            hourly["alerts"] = [
                alert for alert in hourly.get("alerts") or [] if str(alert.get("hour", "")).startswith(hour[:2])
            ]
        return hourly


def _extract_failure_reasons(sync_result: dict[str, Any]) -> list[str]:
    groups: dict[tuple[str, str], list[dict[str, str]]] = {}
    for failure in sync_result.get("failures") or []:
        key = (failure["category"], failure["platform"])
        groups.setdefault(key, []).append(failure)
    if groups:
        reasons = []
        for (category, platform), rows in sorted(groups.items()):
            endpoints = list(dict.fromkeys(row["endpoint"] for row in rows if row["endpoint"]))
            affected = "、".join(endpoints[:2])
            if len(endpoints) > 2:
                affected += f"等 {len(endpoints)} 个接口"
            detail = rows[0]["detail"].split(" | ", 1)[0]
            context = " · ".join(filter(None, (PLATFORM_LABELS[platform], FAILURE_LABELS[category], affected)))
            reasons.append(f"{context}（{len(rows)} 项失败）：{detail}")
        return reasons

    reasons: list[str] = []
    logs = sync_result.get("logs") or []
    for line in logs:
        s = str(line)
        if "失败" in s or "异常" in s or "错误" in s or "未连接" in s or "未登录" in s or "风控" in s:
            reasons.append(s.strip())
    if not reasons and sync_result.get("summary"):
        reasons.append(str(sync_result["summary"]))
    return list(dict.fromkeys(reasons))


def build_hourly_report_message(
    db_path: Path,
    sync_result: dict[str, Any] | None = None,
    *,
    hourly: dict[str, Any] | None = None,
) -> tuple[str, str, str, str | None]:
    """Build mobile-friendly (title, subtitle, body, bark_level_override) for hourly sync."""
    now_hm = datetime.now(CN).strftime("%H:%M")
    status = (sync_result or {}).get("status", "ok")
    summary = (sync_result or {}).get("summary", "")
    categories = {row["category"] for row in (sync_result or {}).get("failures") or []}
    failure_label = FAILURE_LABELS[next(iter(categories))] if len(categories) == 1 else ""

    if status == "error":
        reason_suffix = f" · {failure_label}" if failure_label else ""
        title = f"⚠️ 小时报抓取失败{reason_suffix} · {now_hm}"
        reasons = _extract_failure_reasons(sync_result or {})
        subtitle = (summary or "采集全部失败")[:40]
        lines: list[str] = []
        if reasons:
            for r in reasons[:6]:
                lines.append(f"• {r[:180]}")
            if len(reasons) > 6:
                lines.append(f"• 另有 {len(reasons) - 6} 组失败，详见采集日志")
        else:
            lines.append("• 未获取到详细报错，请查看采集日志")
        if "login" in categories:
            lines.append("请在取数用的浏览器中重新登录受影响的平台。")
        return title, subtitle, "\n".join(lines), "timeSensitive"

    if hourly is None:
        hourly = _hourly_data(db_path)

    board = [b for b in (hourly.get("link_hourly_board") or []) if b.get("watched")]
    latest_hour = ""

    body_sections: list[str] = []

    for item in board:
        rows = [r for r in (item.get("rows") or []) if not r.get("missing")]
        if not rows:
            continue
        latest = rows[-1]
        hr = str(latest.get("hour") or "")
        if hr and hr > latest_hour:
            latest_hour = hr
        label = str(item.get("alias") or item.get("title") or item.get("item_id"))
        if len(label) > 8:
            label = label[:8] + "…"
        d = latest.get("delta") or {}
        c = latest.get("cumulative") or {}

        d_paid = calculate_paid_metrics(d)
        c_paid = calculate_paid_metrics(c)
        rank_text = _frank(
            latest.get("market_rank"),
            latest.get("market_rank_status"),
            latest.get("market_rank_delta"),
        )
        body_sections.append(
            f"「{label}」\n"
            f"本时 ▸ 花费{_fm(d_paid['spend'])} · ROI {_roi(d_paid['roi'])} · 实付{_fi(d.get('pay_buyers'))}人\n"
            f"今日 ▸ GMV{_fm(c.get('pay_amt'))} · ROI {_roi(c_paid['roi'])} · 费比{_fpct(c_paid['fee_ratio'])}"
            + (f" · {rank_text}" if rank_text else "")
        )

    hr_label = latest_hour or now_hm
    if status == "partial":
        reason_suffix = f" · {failure_label}" if failure_label else ""
        title = f"⚠️ {hr_label} 小时报(部分失败){reason_suffix}"
    else:
        title = f"🐱 {hr_label} 小时报"

    subtitle = "" if body_sections else (summary[:36] or "关注商品实时简报")
    if not body_sections:
        body_sections.append(f"采集完成：{summary or '暂无关注商品小时数据'}")

    if status == "partial":
        reasons = _extract_failure_reasons(sync_result or {})
        warn_lines = [f"⚠️ 部分接口失败：{summary}"]
        if reasons:
            warn_lines.extend(f"• {r[:180]}" for r in reasons[:6])
            if len(reasons) > 6:
                warn_lines.append(f"• 另有 {len(reasons) - 6} 组失败，详见采集日志")
        if "login" in categories:
            warn_lines.append("请在取数用的浏览器中重新登录受影响的平台。")
        body_sections.append("\n".join(warn_lines))

    level_override = "timeSensitive" if status == "partial" else None
    return title, subtitle, "\n\n".join(body_sections), level_override


def _daily_summary(conn: sqlite3.Connection, shop: str, target_date: str) -> _Message:
    daily = mq.get_watched_daily(conn, shop, target_date, target_date)
    board = [item for item in daily.get("link_daily_board") or [] if item.get("watched")]
    rows = [
        (link, next((r.get("metrics") or {} for r in link.get("rows") or [] if r.get("date") == target_date), None))
        for link in board
    ]

    def total(metric: str) -> float | None:
        values = [metrics.get(metric) if metrics is not None else None for _, metrics in rows]
        return sum(values) if values and all(value is not None for value in values) else None

    pay_amt, uv, pay_buyers = (total(key) for key in ("pay_amt", "uv", "pay_buyers"))
    plans = mq.query_watched_daily_ad_totals(conn, target_date, shop)
    spend, attributed = plans.get("spend"), plans.get("attributed_gmv")
    paid = calculate_paid_metrics({"pay_amt": pay_amt, "ztc_spend": spend, "ztc_gmv": attributed})
    channel_metrics = {}
    complete_plans = plans.get("coverage") in ("complete", "empty", "legacy") and not plans.get("unmapped_plan_count")
    for key, channel in (plans.get("channels") or {}).items():
        channel_metrics[f"{key}_active"] = True
        if complete_plans:
            channel_metrics[f"{key}_spend"] = channel.get("spend")
            channel_metrics[f"{key}_gmv"] = channel.get("gmv")
    subtitle = (
        f"合计 {_money(pay_amt)} · {_fi(uv)}访 · {_fi(pay_buyers)}付 · 费{_money(spend)}"
        f" · 费比{_fpct(paid['fee_ratio'])} · ROI {_roi(paid['roi'])}"
        f"{_channel_roi_suffix(channel_metrics)}"
    )

    lines = []
    details = [(link, metrics) for link, metrics in rows if metrics is not None]
    for link, metrics in details[:5]:
        label = link.get("alias") or str(link.get("title") or link.get("item_id"))[:12]
        buyers, visitors = metrics.get("pay_buyers"), metrics.get("uv")
        cvr = buyers / visitors if (
            buyers is not None and visitors is not None and buyers >= 0 and visitors > 0
        ) else None
        item_paid = calculate_paid_metrics(metrics)
        channels = [
            f"{name}{_money(metrics[f'{key}_spend'])}"
            for key, name in (("ztc", "直"), ("crowd", "人"), ("site", "全"), ("video", "视"))
            if metrics.get(f"{key}_spend") is not None
        ]
        channel_text = f"（{' / '.join(channels)}）" if channels else ""
        rank_text = _frank(
            metrics.get("market_rank"),
            metrics.get("market_rank_status"),
            metrics.get("market_rank_cqc"),
        )
        first_line = (
            f"▸ {label}  {_money(metrics.get('pay_amt'))} · {_fi(visitors)}访 · {_fi(buyers)}付(转化{_fpct(cvr)})"
            + (f" · {rank_text}" if rank_text else "")
        )
        lines.append(
            f"{first_line}\n"
            f"  付费{_money(item_paid['spend'])}{channel_text}"
            f" · 费比{_fpct(item_paid['fee_ratio'])} · 综合ROI {_roi(item_paid['roi'])}"
            f"{_channel_roi_suffix(metrics)}"
        )
    if len(details) > 5:
        lines.append(f"另有 {len(details) - 5} 款关注商品，已计入合计。")
    if len(details) < len(rows):
        lines.append(f"{len(rows) - len(details)} 款关注商品缺少当日日结明细。")
    body = "\n\n".join(lines) if lines else f"{target_date} 暂无关注商品日结明细。"
    return f"📅 {target_date} 日报总结", subtitle, body, None


def build_daily_summary_message(
    db_path: Path, report_date: str | None = None, *, shop: str | None = None,
) -> _Message:
    """Build a preview for the requested business day, defaulting to yesterday in China."""
    day = report_date or (datetime.now(CN).date() - timedelta(days=1)).isoformat()
    try:
        with read_connection(db_path, row_factory=sqlite3.Row) as conn:
            conn.execute("BEGIN")
            return _daily_summary(conn, _infer_shop(db_path, shop), day)
    except (FileNotFoundError, sqlite3.OperationalError):
        return f"📅 {day} 日报总结", "暂无正式日结数据", "请先执行日结补全。", None


def _daily_gaps(conn: sqlite3.Connection, shop: str, day: str) -> list[str]:
    watched = [row[0] for row in conn.execute(
        "SELECT item_id FROM watched_items WHERE shop = ? AND enabled = 1", (shop,),
    )]
    if not watched:
        return ["没有启用的关注商品"]
    required = {
        ("sycm.daily_items", "rank"),
        ("alimama.campaigns", "15d"),
        *(("sycm.daily_item_flow", f"day:{day}:{item_id}") for item_id in watched),
    }
    for dataset, scope, status, count, source_count, note in conn.execute(
        """
        SELECT dataset, scope, status, row_count, source_count, note FROM warehouse_batch
        WHERE shop = ? AND report_date = ?
          AND dataset IN ('sycm.daily_items', 'alimama.campaigns', 'sycm.daily_item_flow')
        """,
        (shop, day),
    ):
        if dataset == "sycm.daily_item_flow":
            ready = ((status == "empty" and count == 0) or
                     (status in ("returned", "matched_count") and count > 0)) and (
                source_count is None or source_count <= count
            )
        else:
            ready = daily_batch_coverage(dataset, status, count, source_count, note) in ("complete", "empty")
        if ready:
            required.discard((dataset, scope))
    return [f"{dataset}/{scope}" for dataset, scope in sorted(required)]


def notify_daily_ready(
    db_path: Path, *, shop: str, report_date: str,
) -> dict[str, Any] | None:
    """Check timed and external daily triggers against the same settled source coverage."""
    cfg = get_notify_config(db_path)
    if not cfg["enabled"]:
        return None
    if not any(inst["enabled"] and "daily_summary" in inst["scenes"] for inst in cfg["channel_instances"]):
        return {"ok": False, "skipped": True, "reason": "没有订阅日报的渠道", "results": []}
    with read_connection(db_path, row_factory=sqlite3.Row) as conn:
        conn.execute("BEGIN")
        gaps = _daily_gaps(conn, shop, report_date)
        messages = {"daily_summary": _daily_summary(conn, shop, report_date)} if not gaps else {}
    outcome = _dispatch_automatic(
        db_path, cfg, shop, report_date, "daily", messages, {"daily_summary"},
        skip_reason="日报来源未齐备" if gaps else "没有订阅日报的渠道",
    )
    if gaps:
        outcome["missing_sources"] = gaps
    return outcome


def build_hourly_alert_message(db_path: Path, *, hourly: dict[str, Any] | None = None) -> _Message:
    """Build an alert-only notification for active hourly anomalies."""
    if hourly is None:
        try:
            hourly = _hourly_data(db_path)
        except (FileNotFoundError, sqlite3.OperationalError):
            hourly = {}

    alerts = hourly.get("alerts") or []
    report_date = hourly.get("report_date") or datetime.now(CN).strftime("%Y-%m-%d")
    if not alerts:
        return (
            "🚨 异动告警 · 当前暂无触发异动",
            f"{report_date} 当前未发现达到阈值的异动",
            "示例格式（触发时自动推送）\n• 188主推 · 18:00 手淘搜索-商品及其他起量（+65%）",
            None,
        )
    rows = {
        (item.get("item_id"), row.get("hour")): row
        for item in hourly.get("link_hourly_board") or [] for row in item.get("rows") or []
    }
    lines = []
    for alert in alerts[:8]:
        row = rows.get((alert.get("item_id"), alert.get("hour")), {})
        code = alert.get("code")
        source = "rank" if code == "low_cvr" else "flow" if code == "search_positive" else "ad"
        window = _hourly_window(row, source, use_span=source == "rank" or not row.get("rank_window"))
        detail = (alert.get("detail") or "").replace("本小时", "该区间").replace("上小时", "上一取数区间")
        line = f"• {alert.get('title')}"
        if row:
            line += f"（来源 {window}）"
        if detail:
            line += f"\n  {detail}"
        lines.append(line)
    return (
        f"🚨 异动告警 · 发现 {len(alerts)} 项异常",
        f"{report_date} 关注商品触发阈值提醒",
        "\n".join(lines),
        "timeSensitive",
    )


def build_sync_failure_preview(db_path: Path) -> tuple[str, str, str, str | None]:
    """Build a failure / login-expired alert preview (uses recent failed run if available)."""
    last_fail = None
    try:
        with read_connection(db_path, row_factory=sqlite3.Row) as conn:
            runs = mq.list_sync_runs(conn, limit=15)
            last_fail = next((r for r in runs if r.get("status") in ("error", "partial")), None)
    except Exception:
        last_fail = None

    if last_fail:
        fake_res = {
            "status": last_fail.get("status") or "error",
            "summary": last_fail.get("summary") or "采集任务异常",
            "logs": (last_fail.get("log_text") or "").splitlines(),
        }
        return build_hourly_report_message(db_path, sync_result=fake_res)

    return (
        "🚨 喵助理 · 采集失败 / 掉登录告警（示例）",
        "示例：Cookie 失效或接口异常",
        "任务：关注商品整点核心监控\n失败原因：\n• [万相台计划实时] 失败：阶段：登录检查 | 请在浏览器中重新登录万相台\n\n处理建议：打开「账号与连接」刷新登录态，再点右上角「立即采集」。",
        "timeSensitive",
    )


def _review_excerpt(content: object) -> str:
    """买家原文直出：压平空白 → 正文内手机号/长订单号遮盖 → 超过 120 字截断加省略号。

    遮盖在截断之前做，避免把号码切成两段反而更难识别；遮盖后仍残留 11 位以上数字串（无法安全处理）
    就整段换成提示，请用户打开看板看全文。
    """
    text = " ".join(str(content or "").split())
    if not text:
        return _REVIEW_EMPTY_TEXT
    text = _REVIEW_MOBILE_RE.sub(r"\1****\2", text)
    text = _REVIEW_ORDER_RE.sub("（订单号已隐藏）", text)
    if _REVIEW_RESIDUAL_RE.search(text):
        return _REVIEW_RISK_TEXT
    if len(text) <= _REVIEW_TEXT_LIMIT:
        return text
    return text[:_REVIEW_TEXT_LIMIT] + "…"


def _review_media_label(media_json: object) -> str:
    """只数张数，不带任何图片 / 视频地址（隐私红线）。"""
    try:
        items = json.loads(media_json or "[]")
    except (TypeError, ValueError):
        items = []
    if not isinstance(items, list):
        return ""
    images = sum(1 for item in items if isinstance(item, dict) and item.get("type") == "image")
    videos = sum(1 for item in items if isinstance(item, dict) and item.get("type") == "video")
    parts = []
    if images:
        parts.append(f"{images} 张图")
    if videos:
        parts.append(f"{videos} 个视频")
    return "含 " + "、".join(parts) if parts else ""


def _review_reason_label(row: Any) -> str:
    return _REVIEW_REASONS.get(row["alert_reason"], _REVIEW_LABEL_FALLBACK)


def _review_reason_summary(rows: list[Any]) -> str:
    """同批多条：把三类原因各自计数，如「含 2 条带图待审、1 条非正面」。"""
    counts = {reason: 0 for reason in _REVIEW_REASONS}
    for row in rows:
        reason = row["alert_reason"]
        if reason in counts:
            counts[reason] += 1
    parts = []
    if counts["media"]:
        parts.append(f"{counts['media']} 条带图待审")
    if counts["non_positive"]:
        parts.append(f"{counts['non_positive']} 条非正面")
    if counts["media_and_non_positive"]:
        parts.append(f"{counts['media_and_non_positive']} 条带图且非正面")
    return "含 " + "、".join(parts) if parts else ""


def _review_type_label(row: Any) -> str:
    # V1.1 起带图的好评也会提醒，所以这里只说主评 / 追评，不再预设一定是负面
    return "新追评" if str(row["rate_type"]) == "append" else "新评价"


def _review_time(row: Any) -> str:
    raw = row["occurred_at"] or row["detected_at"]
    try:
        at = datetime.fromisoformat(str(raw))
    except (TypeError, ValueError):
        return "时间未知"
    if at.tzinfo is not None:
        at = at.astimezone(CN)
    return at.strftime("%m-%d %H:%M")


def _review_name(row: Any, aliases: dict[str, str] | None = None) -> str:
    alias = (aliases or {}).get(str(row["item_id"]))
    for value in (alias, row["item_title"], row["item_id"]):
        if value and str(value).strip():
            return str(value).strip()
    return "关注商品"


def _review_order(row: Any) -> str:
    return str(row["occurred_at"] or row["detected_at"] or "")


def build_review_message(events: Any, *, aliases: dict[str, str] | None = None,
                         board_url: str = BOARD_URL) -> _Message:
    """把一次采集里该提醒的评价合成一条消息：单条给全文，多条按商品分组给最多 5 条摘要。

    每条都按 alert_reason 标出触发原因（带图待审 / 非正面 / 两者都有）；
    只输出商品名、类型、触发原因、时间、媒体数量与买家原文；昵称、订单号、图片地址一概不出现。
    """
    rows = list(events)
    if not rows:
        raise ValueError("没有可推送的评价事件")
    names = {str(row["item_id"]): _review_name(row, aliases) for row in rows}
    grouped: dict[str, list[Any]] = {}
    for row in rows:
        grouped.setdefault(str(row["item_id"]), []).append(row)
    for bucket in grouped.values():
        bucket.sort(key=_review_order, reverse=True)
    order = sorted(grouped, key=lambda item_id: (-len(grouped[item_id]), names[item_id]))

    if len(rows) == 1:
        row = rows[0]
        name = names[str(row["item_id"])]
        kind = _review_type_label(row)
        label = _review_reason_label(row)
        lines = [f"商品：{name}", f"类型：{kind}", f"触发：{label}", f"时间：{_review_time(row)}"]
        media = _review_media_label(row["media_json"])
        if media:
            lines.append(media)
        lines += ["—— 买家原文 ——", _review_excerpt(row["content"])]
        if board_url:
            lines.append(f"看板：{board_url}")
        return (f"🚨 评价待审提醒 · {name}", f"{label} · {_review_time(row)}", "\n".join(lines), "timeSensitive")

    lines = [f"{names[item_id]}：{len(grouped[item_id])} 条" for item_id in order]
    lines.append("—— 原文摘要 ——")
    shown = 0
    for item_id in order:
        if shown >= _REVIEW_SAMPLE_LIMIT:
            break
        lines.append(f"「{names[item_id]}」")
        for row in grouped[item_id]:
            if shown >= _REVIEW_SAMPLE_LIMIT:
                break
            shown += 1
            lines.append(f"{shown}. [{_review_reason_label(row)}] {_review_excerpt(row['content'])}")
    rest = len(rows) - shown
    if rest > 0:
        lines.append(f"另有 {rest} 条评价，请打开看板查看全文")
    if board_url:
        lines.append(f"看板：{board_url}")
    newest = _review_time(max(rows, key=_review_order))
    summary = _review_reason_summary(rows)
    subtitle = " · ".join(part for part in (summary, f"{len(order)} 个商品", f"最近一条 {newest}") if part)
    return (f"🚨 评价待审提醒 · 本批 {len(rows)} 条", subtitle, "\n".join(lines), "timeSensitive")


def _review_preview_rows(db_path: Path, shop: str) -> list[Any]:
    """预览用：该店最近的真实差评（已脱敏，只取文案需要的列）。"""
    try:
        with read_connection(db_path, row_factory=sqlite3.Row) as conn:
            return conn.execute(
                f"""
                SELECT r.item_id, r.item_title, r.feed_id, r.rate_type, r.content, r.media_json,
                       r.occurred_at, COALESCE(r.negative_first_seen_at, r.first_seen_at) AS detected_at,
                       r.alert_reason, w.alias AS alias
                FROM watched_reviews r
                JOIN watched_items w USING (shop, item_id)
                WHERE r.shop=? AND w.enabled=1 AND r.alert_reason IS NOT NULL AND {_REVIEW_ORDER_NORMAL}
                ORDER BY COALESCE(r.occurred_at, r.first_seen_at) DESC
                LIMIT ?
                """,
                (shop, _REVIEW_SAMPLE_LIMIT),
            ).fetchall()
    except sqlite3.OperationalError:
        return []


def build_review_preview(db_path: Path, shop: str | None = None) -> _Message:
    """优先用该店最近的真实评价做脱敏预览；没有数据时给一份明确标注的演示样例。"""
    active = shop or _infer_shop(db_path)
    rows = _review_preview_rows(db_path, active) if active else []
    if rows:
        aliases = {str(row["item_id"]): str(row["alias"]) for row in rows if row["alias"]}
        title, subtitle, body, level = build_review_message(rows, aliases=aliases)
        return (title, subtitle,
                body + "\n（预览：该店最近的真实评价，已去掉买家昵称与订单号）",
                level or "timeSensitive")

    now = datetime.now(CN).isoformat(timespec="seconds")
    demo = [
        {"item_id": "demo-a", "item_title": "示例商品 A", "feed_id": "demo-f1", "rate_type": "main",
         "content": None, "media_json": json.dumps([{"type": "image"}, {"type": "image"}]),
         "occurred_at": now, "detected_at": now, "alert_reason": "media"},
        {"item_id": "demo-b", "item_title": "示例商品 B", "feed_id": "demo-f2", "rate_type": "append",
         "content": "追评：用了一周就开线了，客服也一直没回消息。", "media_json": "[]",
         "occurred_at": now, "detected_at": now, "alert_reason": "non_positive"},
    ]
    title, subtitle, body, level = build_review_message(demo)
    return (title, subtitle,
            body + "\n（演示样例：该店暂无真实评价数据，开启监控后按真实原文推送）",
            level or "timeSensitive")


def notify_review_batch(db_path: Path, *, shop: str, batch_key: str) -> dict[str, Any] | None:
    """一次评价采集（batch_key）结束后推送其中的新差评；同一批次每个渠道实例只投递一次。"""
    if not shop or not batch_key:
        return None
    cfg = get_notify_config(db_path)
    if not cfg.get("enabled"):
        return None
    skip_reason = "没有订阅「评价待审提醒」的渠道"
    if not any(inst["enabled"] and _REVIEW_SCENE in inst["scenes"] for inst in cfg["channel_instances"]):
        return {"ok": False, "skipped": True, "reason": skip_reason, "results": []}

    with write_connection(db_path, background=True, row_factory=sqlite3.Row) as conn:
        ensure_miao_schema(conn)
    with read_connection(db_path, row_factory=sqlite3.Row) as conn:
        first_detected, v4_events, legacy_events = conn.execute("""
            SELECT MIN(CASE WHEN alert_reason IS NOT NULL THEN detected_at END),
                   COUNT(alert_reason), COUNT(*)-COUNT(alert_reason)
            FROM review_alert_events WHERE shop=? AND batch_key=?
        """, (shop, batch_key)).fetchone()
        message = _fresh_review_message(conn, shop, batch_key)
    messages = {_REVIEW_SCENE: message} if message is not None else {}
    business_date = (first_detected or datetime.now(CN).isoformat(timespec="seconds"))[:10]
    if legacy_events and not v4_events:
        skip_reason = _REVIEW_LEGACY_REASON
    elif not messages:
        skip_reason = "本次采集没有需要推送的新评价"
    outcome = _dispatch_automatic(
        db_path, cfg, shop, business_date, batch_key, messages, {_REVIEW_SCENE}, skip_reason=skip_reason,
    )
    return outcome


def build_scene_preview(db_path: Path, scene: str, shop: str | None = None) -> dict[str, Any]:
    """Return live preview content (title/subtitle/body) for any notification scene."""
    if scene == "daily_summary":
        title, subtitle, body, level = build_daily_summary_message(db_path)
    elif scene == "hourly_alert":
        title, subtitle, body, level = build_hourly_alert_message(db_path)
    elif scene == "sync_failure":
        title, subtitle, body, level = build_sync_failure_preview(db_path)
    elif scene == _REVIEW_SCENE:
        title, subtitle, body, level = build_review_preview(db_path, shop)
    else:
        scene = "hourly_report"
        title, subtitle, body, level = build_hourly_report_message(db_path)

    meta = next((s for s in NOTIFY_SCENES if s["id"] == scene), NOTIFY_SCENES[0])
    cfg = get_notify_config(db_path)
    subscribers = [
        {"id": x["id"], "name": x["name"], "type": x["type"]}
        for x in (cfg.get("channel_instances") or [])
        if x.get("enabled") and scene in (x.get("scenes") or [])
    ]
    return {
        "scene": scene,
        "meta": meta,
        "title": title,
        "subtitle": subtitle,
        "body": body,
        "level": level,
        "subscribers": subscribers,
    }


def notify_hourly_sync_result(
    db_path: Path,
    sync_result: dict[str, Any],
    *,
    trigger: str = "manual",
    is_hourly_job: bool = True,
    shop: str | None = None,
) -> dict[str, Any] | None:
    """Route success, anomaly and collection failure independently per subscribed instance."""
    if not is_hourly_job:
        return None
    cfg = get_notify_config(db_path)
    if not cfg["enabled"] or (cfg["hourly_report"]["only_scheduled"] and trigger != "schedule"):
        return None

    active_shop = _infer_shop(db_path, shop or sync_result.get("shop"))
    now = datetime.now(CN)
    started_at = sync_result.get("started_at")
    if not started_at and sync_result.get("run_id"):
        with read_connection(db_path, row_factory=sqlite3.Row) as conn:
            row = conn.execute(
                "SELECT started_at FROM sync_runs WHERE run_id = ?", (sync_result["run_id"],),
            ).fetchone()
            started_at = row[0] if row else None
    started = datetime.fromisoformat(started_at) if started_at else now
    started = started.astimezone(CN) if started.tzinfo is not None else started.replace(tzinfo=CN)
    day = started.date().isoformat()
    hour = started.strftime("%H:00")
    status = sync_result.get("status", "ok")
    subscribed = {
        scene for inst in cfg["channel_instances"] if inst["enabled"]
        for scene in inst["scenes"]
    } & _HOURLY_SCENES
    if not subscribed:
        return {"ok": False, "skipped": True, "reason": "没有订阅小时通知的渠道", "results": []}

    messages: dict[str, _Message] = {}
    if status in ("error", "partial") and "sync_failure" in subscribed:
        # A partial collection can still report useful data in the failure message.
        # Anomalies from that collection are held until a successful run.
        hourly = _hourly_data(db_path, shop=active_shop, report_date=day, hour=hour) if status == "partial" else {}
        title, subtitle, body, level = build_hourly_report_message(db_path, sync_result, hourly=hourly)
        messages["sync_failure"] = (title, subtitle, body, level or "timeSensitive")
    elif status == "ok" and subscribed.intersection(("hourly_report", "hourly_alert")):
        hourly = _hourly_data(
            db_path, shop=active_shop, report_date=day if started_at else None, hour=hour if started_at else None,
        )
        if not started_at:
            day = hourly.get("report_date") or day
            hours = [
                row["hour"] for item in hourly.get("link_hourly_board") or [] if item.get("watched")
                for row in item.get("rows") or [] if not row.get("missing") and row.get("hour")
            ]
            if hours:
                hour = f"{max(hours)[:2]}:00"
        if "hourly_report" in subscribed:
            messages["hourly_report"] = build_hourly_report_message(db_path, sync_result, hourly=hourly)
        if "hourly_alert" in subscribed and hourly.get("alerts"):
            messages["hourly_alert"] = build_hourly_alert_message(db_path, hourly=hourly)

    return _dispatch_automatic(db_path, cfg, active_shop, day, hour, messages, _HOURLY_SCENES)


def send_test_notification(
    db_path: Path,
    mode: str = "ping",
    *,
    channel_id: str | None = None,
    scene: str | None = None,
    shop: str | None = None,
) -> dict[str, Any]:
    """Send either a ping test or a real scene preview to all matching channels or one channel."""
    now_str = datetime.now(CN).strftime("%Y-%m-%d %H:%M:%S")
    eff_scene = scene or ("hourly_report" if mode == "hourly_preview" else None)
    if eff_scene and eff_scene in ALL_SCENE_IDS:
        prev = build_scene_preview(db_path, eff_scene, shop)
        return dispatch_notification(
            db_path,
            prev["title"],
            prev["body"],
            subtitle=prev["subtitle"],
            level=prev["level"],
            event=f"test_{eff_scene}",
            scene=None if channel_id else eff_scene,
            channel_id=channel_id,
            force=True,
        )
    return dispatch_notification(
        db_path,
        "🐱 喵助理 · 通知连通成功",
        f"发送时间：{now_str}\n后续将按你订阅的通知类型自动推送简报与异动告警。",
        subtitle="通知推送已就绪",
        event="test_ping",
        channel_id=channel_id,
        force=True,
    )
