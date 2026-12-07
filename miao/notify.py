"""喵助理通知渠道管理与小时报推送（支持 Bark 与飞书机器人，预留多渠道扩展）。"""
from __future__ import annotations

import base64
from datetime import datetime
import hashlib
import hmac
import json
from pathlib import Path
import sqlite3
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from . import query as mq
from .collector import FAILURE_LABELS, PLATFORM_LABELS
from .config import CN, DEFAULT_DB
from .schema import ensure_miao_schema

CHANNELS_META: list[dict[str, Any]] = [
    {
        "id": "bark",
        "name": "Bark（iOS / macOS 推送）",
        "status": "supported",
        "description": "通过 Bark App 秒级推送到 iPhone / Mac，支持官方 api.day.app 与自建服务端。",
    },
    {
        "id": "wecom",
        "name": "企业微信机器人",
        "status": "planned",
        "description": "预留渠道，后续版本支持群机器人 Webhook。",
    },
    {
        "id": "feishu",
        "name": "飞书推送（自建应用 / 群机器人）",
        "status": "supported",
        "description": "支持飞书自建应用私聊直推个人（App ID + Secret）与群自定义机器人 Webhook，安卓不杀后台 100% 必达。",
    },
    {
        "id": "dingtalk",
        "name": "钉钉机器人",
        "status": "planned",
        "description": "预留渠道，后续版本支持钉钉加签 Webhook。",
    },
]

DEFAULT_NOTIFY_CONFIG: dict[str, Any] = {
    "enabled": False,
    "hourly_report": {
        "enabled": True,
        "notify_on_success": True,
        "notify_on_failure": True,
        "only_scheduled": False,
        "include_alerts": True,
    },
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
    },
}


def _deep_merge_notify_config(raw: dict[str, Any] | None) -> dict[str, Any]:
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
        bark_in = chs.get("bark")
        if isinstance(bark_in, dict):
            b = cfg["channels"]["bark"]
            if "enabled" in bark_in:
                b["enabled"] = bool(bark_in["enabled"])
            for k in ("server_url", "device_key", "group", "sound", "level", "icon", "url"):
                if k in bark_in and bark_in[k] is not None:
                    b[k] = str(bark_in[k]).strip()
            if not b["server_url"]:
                b["server_url"] = "https://api.day.app"
            if b["level"] not in ("active", "timeSensitive", "passive", "critical"):
                b["level"] = "active"
            # Support pasting full Bark URL like https://api.day.app/<device_key>/ into device_key
            if b["device_key"].startswith(("http://", "https://")):
                parsed = urlparse(b["device_key"])
                parts = [p for p in parsed.path.split("/") if p]
                if parsed.scheme and parsed.netloc and parts:
                    b["server_url"] = f"{parsed.scheme}://{parsed.netloc}"
                    b["device_key"] = parts[0]
        feishu_in = chs.get("feishu")
        if isinstance(feishu_in, dict):
            f = cfg["channels"]["feishu"]
            if "enabled" in feishu_in:
                f["enabled"] = bool(feishu_in["enabled"])
            for k in ("mode", "app_id", "app_secret", "receive_id", "receive_id_type", "webhook_url", "secret", "url"):
                if k in feishu_in and feishu_in[k] is not None:
                    f[k] = str(feishu_in[k]).strip()
            if f["mode"] not in ("app", "webhook"):
                f["mode"] = "webhook" if (f["webhook_url"] and not f["app_id"]) else "app"
            if f["receive_id_type"] not in ("auto", "open_id", "user_id", "union_id", "email", "chat_id"):
                f["receive_id_type"] = "auto"
    return cfg


def get_notify_config(db_path: Path = DEFAULT_DB) -> dict[str, Any]:
    if not db_path.exists():
        return _deep_merge_notify_config(None)
    try:
        with sqlite3.connect(db_path) as conn:
            row = conn.execute("SELECT value_json FROM miao_settings WHERE key='notify_config'").fetchone()
            if row:
                return _deep_merge_notify_config(json.loads(row[0]))
    except (sqlite3.OperationalError, ValueError, TypeError):
        pass
    return _deep_merge_notify_config(None)


def save_notify_config(db_path: Path, payload: dict[str, Any]) -> dict[str, Any]:
    existing = get_notify_config(db_path)
    merged_in = json.loads(json.dumps(payload)) if isinstance(payload, dict) else {}
    # Preserve any existing channel config omitted by an older client payload
    in_chs = merged_in.get("channels")
    if isinstance(in_chs, dict):
        for ch_key, ch_val in (existing.get("channels") or {}).items():
            if ch_key not in in_chs:
                in_chs[ch_key] = ch_val
    cfg = _deep_merge_notify_config(merged_in)
    now = datetime.now(CN).isoformat(timespec="seconds")
    with sqlite3.connect(db_path) as conn:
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
        with sqlite3.connect(db_path) as conn:
            row = conn.execute("SELECT value_json FROM miao_settings WHERE key='notify_last_result'").fetchone()
            if row:
                return json.loads(row[0])
    except (sqlite3.OperationalError, ValueError, TypeError):
        pass
    return None


def _save_last_notify_result(db_path: Path, result: dict[str, Any]) -> None:
    now = datetime.now(CN).isoformat(timespec="seconds")
    try:
        with sqlite3.connect(db_path) as conn:
            ensure_miao_schema(conn)
            with conn:
                conn.execute(
                    "INSERT INTO miao_settings(key, value_json, updated_at) VALUES('notify_last_result', ?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at",
                    (json.dumps(result, ensure_ascii=False), now),
                )
    except Exception:
        pass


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
                data = {"raw": raw}
            ok = resp.status == 200 and (not isinstance(data, dict) or data.get("code", 200) == 200)
            return {
                "channel": "bark",
                "ok": ok,
                "http_status": resp.status,
                "message": (data.get("message") if isinstance(data, dict) else raw) or "ok",
                "error": None if ok else (data.get("message") if isinstance(data, dict) else raw),
            }
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        return {"channel": "bark", "ok": False, "http_status": exc.code, "error": f"HTTP {exc.code}: {detail}"}
    except URLError as exc:
        return {"channel": "bark", "ok": False, "error": f"网络错误：{exc.reason}"}
    except Exception as exc:
        return {"channel": "bark", "ok": False, "error": str(exc)}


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
                data = {"raw": raw}
            code = data.get("code", 0) if isinstance(data, dict) else 0
            ok = resp.status == 200 and code == 0
            msg = (data.get("msg") or "ok") if isinstance(data, dict) else raw
            return {
                "channel": "feishu",
                "ok": ok,
                "http_status": resp.status,
                "message": f"app({rid_type}): {msg}",
                "error": None if ok else f"code={code}: {msg}",
            }
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        return {"channel": "feishu", "ok": False, "http_status": exc.code, "error": f"发消息 HTTP {exc.code}: {detail}"}
    except URLError as exc:
        return {"channel": "feishu", "ok": False, "error": f"发消息网络错误：{exc.reason}"}
    except Exception as exc:
        return {"channel": "feishu", "ok": False, "error": str(exc)}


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
                data = {"raw": raw}
            code = data.get("code", data.get("StatusCode", 0)) if isinstance(data, dict) else 0
            ok = resp.status == 200 and code == 0
            msg = (data.get("msg") or data.get("StatusMessage") or "ok") if isinstance(data, dict) else raw
            return {
                "channel": "feishu",
                "ok": ok,
                "http_status": resp.status,
                "message": msg,
                "error": None if ok else f"code={code}: {msg}",
            }
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        return {"channel": "feishu", "ok": False, "http_status": exc.code, "error": f"HTTP {exc.code}: {detail}"}
    except URLError as exc:
        return {"channel": "feishu", "ok": False, "error": f"网络错误：{exc.reason}"}
    except Exception as exc:
        return {"channel": "feishu", "ok": False, "error": str(exc)}


def _feishu_is_configured(feishu_cfg: dict[str, Any]) -> bool:
    mode = str(feishu_cfg.get("mode") or "app").strip()
    if mode == "app":
        return bool(feishu_cfg.get("app_id") and feishu_cfg.get("app_secret") and feishu_cfg.get("receive_id"))
    return bool(feishu_cfg.get("webhook_url"))


def dispatch_notification(
    db_path: Path,
    title: str,
    body: str,
    *,
    subtitle: str | None = None,
    level: str | None = None,
    event: str = "manual",
    force: bool = False,
) -> dict[str, Any]:
    """Dispatch a notification to all enabled channels."""
    cfg = get_notify_config(db_path)
    if not force and not cfg.get("enabled"):
        return {"ok": False, "skipped": True, "reason": "全局通知开关未开启", "results": []}

    results: list[dict[str, Any]] = []
    channels = cfg.get("channels") or {}
    bark_cfg = channels.get("bark") or {}
    feishu_cfg = channels.get("feishu") or {}

    if bark_cfg.get("enabled") or (force and bark_cfg.get("device_key") and not feishu_cfg.get("enabled")):
        results.append(send_bark(bark_cfg, title, body, subtitle=subtitle, level=level))
    if feishu_cfg.get("enabled") or (force and _feishu_is_configured(feishu_cfg) and not bark_cfg.get("enabled")):
        results.append(send_feishu(feishu_cfg, title, body, subtitle=subtitle, level=level))

    if not results:
        out = {
            "ok": False,
            "skipped": True,
            "reason": "未启用任何通知渠道（请先开启并配置 Bark 或飞书机器人）",
            "event": event,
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
        "sent_at": datetime.now(CN).isoformat(timespec="seconds"),
        "title": title,
        "subtitle": subtitle or "",
        "body": body,
        "results": results,
    }
    _save_last_notify_result(db_path, out)
    return out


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
    include_alerts: bool = True,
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

    with mq.connect_ro(db_path) as conn:
        hourly = mq.get_hourly_live(conn, all_snapshots=False)
        watched_with_rows = [b for b in (hourly.get("link_hourly_board") or []) if b.get("watched") and b.get("rows")]
        if not watched_with_rows:
            hourly = mq.get_hourly_live(conn, all_snapshots=True)

    board = [b for b in (hourly.get("link_hourly_board") or []) if b.get("watched")]
    alerts = hourly.get("alerts") or []
    latest_hour = ""

    # Totals across watched items for the compact subtitle
    tot_d_gmv = 0.0
    tot_d_uv = 0
    tot_d_pay = 0
    tot_d_paid = 0.0
    has_d_gmv = False
    has_d_uv = False
    has_d_pay = False
    has_d_paid = False

    compact_lines: list[str] = []
    detail_blocks: list[str] = []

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

        d_gmv = d.get("pay_amt")
        d_uv = d.get("uv")
        d_pay = d.get("pay_buyers")
        d_ztc, d_crowd, d_site = d.get("ztc_spend"), d.get("crowd_spend"), d.get("site_spend")
        d_paid_vals = [x for x in (d_ztc, d_crowd, d_site) if x is not None]
        d_paid = sum(d_paid_vals) if d_paid_vals else None

        if d_gmv is not None:
            tot_d_gmv += float(d_gmv)
            has_d_gmv = True
        if d_uv is not None:
            tot_d_uv += int(round(float(d_uv)))
            has_d_uv = True
        if d_pay is not None:
            tot_d_pay += int(round(float(d_pay)))
            has_d_pay = True
        if d_paid is not None:
            tot_d_paid += float(d_paid)
            has_d_paid = True

        c_ztc, c_crowd, c_site = c.get("ztc_spend"), c.get("crowd_spend"), c.get("site_spend")
        c_paid_vals = [x for x in (c_ztc, c_crowd, c_site) if x is not None]
        c_paid = sum(c_paid_vals) if c_paid_vals else None
        c_gmv = c.get("pay_amt")
        c_fee_ratio = (c_paid / c_gmv) if (c_paid is not None and c_gmv and c_gmv > 0) else None
        c_roi = (c_gmv / c_paid) if (c_gmv is not None and c_paid and c_paid > 0) else None

        # Tier 1: Ultra-compact 2 lines per item (fits iOS lockscreen banner cleanly)
        compact_lines.append(
            f"▸ {label}  {_fm(d_gmv)} · {_fi(d_uv)}访 · {_fi(d_pay)}付 · 费{_fm(d_paid)}"
        )
        fee_str = f"{c_fee_ratio * 100:.0f}%" if c_fee_ratio is not None else "—"
        roi_str = f"{c_roi:.1f}" if c_roi is not None else "—"
        compact_lines.append(
            f"  日累{_fm(c_gmv)} · 费比{fee_str} · ROI {roi_str}"
        )

        # Tier 2: Expanded details shown on long-press
        ch_parts = []
        if d_ztc is not None:
            ch_parts.append(f"直{_fm(d_ztc)}")
        if d_crowd is not None:
            ch_parts.append(f"人{_fm(d_crowd)}")
        if d_site is not None:
            ch_parts.append(f"全{_fm(d_site)}")
        ch_text = " · ".join(ch_parts) if ch_parts else "无付费"
        detail_blocks.append(
            "\n".join([
                f"📌 {label} 明细",
                f"本时：支付{_fi(d.get('pay_units'))}件 · 加购{_fi(d.get('cart_cnt'))} · 搜访{_fi(d.get('search_item_uv'))}",
                f"付费：{ch_text}（日累{_fm(c_paid)}）",
                f"日累：{_fi(c.get('uv'))}访 · {_fi(c.get('pay_buyers'))}人({_fi(c.get('pay_units'))}件)",
            ])
        )

    hr_label = latest_hour or now_hm
    alert_tag = f" · 🚨{len(alerts)}异动" if (include_alerts and alerts) else ""
    if status == "partial":
        reason_suffix = f" · {failure_label}" if failure_label else ""
        title = f"⚠️ {hr_label} 小时报(部分失败){reason_suffix}{alert_tag}"
    else:
        title = f"🐱 {hr_label} 小时报{alert_tag}"

    sub_parts = []
    if has_d_gmv:
        sub_parts.append(f"本时 {_fm(tot_d_gmv)}")
    if has_d_uv:
        sub_parts.append(f"{tot_d_uv:,}访")
    if has_d_pay:
        sub_parts.append(f"{tot_d_pay:,}付")
    if has_d_paid:
        sub_parts.append(f"费{_fm(tot_d_paid)}")
    subtitle = " · ".join(sub_parts) if sub_parts else (summary[:36] or "关注商品实时简报")

    body_sections: list[str] = []
    if compact_lines:
        body_sections.append("\n".join(compact_lines))
    else:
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

    if detail_blocks:
        body_sections.append("──────────\n" + "\n\n".join(detail_blocks))

    if include_alerts and alerts:
        al_lines = [f"🚨 异动提醒 ({len(alerts)})"]
        for a in alerts[:3]:
            al_lines.append(f"• {a.get('title')}")
        body_sections.append("\n".join(al_lines))

    level_override = "timeSensitive" if status == "partial" else None
    return title, subtitle, "\n\n".join(body_sections), level_override


def notify_hourly_sync_result(
    db_path: Path,
    sync_result: dict[str, Any],
    *,
    trigger: str = "manual",
    is_hourly_job: bool = True,
) -> dict[str, Any] | None:
    """Hook called after a sync job finishes to push hourly report notifications."""
    if not is_hourly_job:
        return None
    cfg = get_notify_config(db_path)
    if not cfg.get("enabled"):
        return None
    hr_cfg = cfg.get("hourly_report") or {}
    if not hr_cfg.get("enabled"):
        return None
    if hr_cfg.get("only_scheduled") and trigger != "schedule":
        return None

    status = sync_result.get("status", "ok")
    if status == "ok" and not hr_cfg.get("notify_on_success", True):
        return None
    if status in ("error", "partial") and not hr_cfg.get("notify_on_failure", True):
        if status == "error" or not hr_cfg.get("notify_on_success", True):
            return None

    title, subtitle, body, level_override = build_hourly_report_message(
        db_path,
        sync_result,
        include_alerts=bool(hr_cfg.get("include_alerts", True)),
    )
    return dispatch_notification(
        db_path,
        title,
        body,
        subtitle=subtitle,
        level=level_override,
        event=f"hourly_{status}",
    )


def send_test_notification(db_path: Path, mode: str = "ping") -> dict[str, Any]:
    """Send either a ping test or a live hourly briefing preview to configured channels."""
    now_str = datetime.now(CN).strftime("%Y-%m-%d %H:%M:%S")
    if mode == "hourly_preview":
        title, subtitle, body, level = build_hourly_report_message(db_path, sync_result=None, include_alerts=True)
        return dispatch_notification(
            db_path,
            title,
            body,
            subtitle=subtitle,
            level=level,
            event="test_hourly_preview",
            force=True,
        )
    return dispatch_notification(
        db_path,
        "🐱 喵助理 · 通知连通成功",
        f"发送时间：{now_str}\n后续小时报抓取成功将推送精简数据简报，失败将第一时间推送原因。",
        subtitle="通知推送已就绪",
        event="test_ping",
        force=True,
    )
