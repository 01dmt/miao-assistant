"""Explicit per-platform shop account source bindings backed by SQLite settings.

Each shop binding maps one local shop name on the current OS platform to a
fixed main seller UID (``shop_uid``), the verified bridge operator UID
(``operator_uid``; may be a subaccount), and a pinned bridge ``instance_id``.
Records are stored in ``miao_settings`` under ``account_sources:<platform>``
with strict storage ``version`` checking and zero credential persistence.

All mutations run under the database collection lease (``session_operation``),
validate all existing rows and build the response view inside the same
``BEGIN IMMEDIATE`` transaction before writing, and use atomic CAS versioning.
Read helpers are strictly read-only and distinguish genuinely missing legacy
tables from real SQLite read failures, corruption, and conflicts (raising safe
``ValueError``; ``binding_lookup`` fails closed by returning ``None``).
"""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from typing import Any

from . import auth
from .collection_lock import session_operation
from .config import CN, DEFAULT_DB, DEFAULT_EXTENSION_ID
from .db import immediate_transaction, read_connection, write_connection
from .schema import ensure_miao_schema

DEFAULT_EGRESS_PROFILE_ID = "default"
_SETTINGS_KEY_PREFIX = "account_sources"
_STORAGE_VERSION = 1

_UID_RE = re.compile(r"^[0-9]{1,32}$")
_REF_RE = re.compile(r"^[A-Za-z0-9_-]{1,96}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_MAX_INSTANCE_LEN = 128
_MAX_SHOP_LEN = 256
_MAX_NICK_LEN = 128

_BIND_KEYS = frozenset({"action", "shop", "shop_uid", "instance_id", "expected_version"})
_DISABLE_KEYS = frozenset({"action", "shop", "expected_version"})
_PUBLIC_FIELDS = (
    "shop",
    "shop_uid",
    "operator_uid",
    "instance_id",
    "account_source_id",
    "version",
    "egress_profile_id",
    "enabled",
    "verified_at",
    "nickname",
)


def _db_path(db_path: Path | str) -> Path:
    return Path(db_path).expanduser().resolve()


def _platform_name(platform_name: str | None = None) -> str:
    plat = platform_name or auth.current_platform()
    if plat not in auth.SUPPORTED_PLATFORMS:
        raise ValueError("不支持的系统平台")
    return plat


def _storage_key(platform_name: str | None = None) -> str:
    return f"{_SETTINGS_KEY_PREFIX}:{_platform_name(platform_name)}"


def _uid_fingerprint(uid: str) -> str:
    return hashlib.sha256(uid.encode("utf-8")).hexdigest()


def _shop_source_id(platform_name: str, shop: str) -> str:
    digest = hashlib.sha256(f"shop\0{platform_name}\0{shop}".encode("utf-8")).hexdigest()[:24]
    return f"shop_{digest}"


def _buyer_source_id(instance_id: str, buyer_fingerprint: str) -> str:
    digest = hashlib.sha256(f"buyer\0{instance_id}\0{buyer_fingerprint}".encode("utf-8")).hexdigest()[:24]
    return f"buyer_{digest}"


def _valid_instance_id(value: object) -> bool:
    """Match the unified bridge instance contract across reviews and competitors."""
    from .reviews import _valid_key

    return _valid_key(value, _MAX_INSTANCE_LEN) and not any(ch.isspace() for ch in value)


def _clean_shop(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("店铺名称无效")
    shop = value.strip()
    if not shop or len(shop) > _MAX_SHOP_LEN or not shop.isprintable():
        raise ValueError("店铺名称无效")
    return shop


def _clean_uid(value: object, label: str = "shop_uid") -> str:
    if not isinstance(value, str) or not _UID_RE.fullmatch(value):
        raise ValueError(f"{label} 必须是数字 ID")
    return value


def _clean_instance_id(value: object) -> str:
    if not _valid_instance_id(value):
        raise ValueError("浏览器实例 ID 无效")
    return value


def _clean_expected_version(value: object) -> int:
    if type(value) is not int or value < 0:
        raise ValueError("expected_version 必须是非负整数")
    return value


def _format_display_nickname(value: object) -> str:
    """Sanitize/truncate only for the stored display field, never for identity checks."""
    if not isinstance(value, str):
        return ""
    text = "".join(ch for ch in auth._sanitize(value).strip() if ch.isprintable())
    return text[:_MAX_NICK_LEN]


def _validate_subaccount_format(raw_nick: str) -> None:
    if not raw_nick.isprintable():
        raise ValueError("登录账号格式无效")
    for sep in (":", "："):
        if sep in raw_nick:
            head, _, tail = raw_nick.partition(sep)
            if not head.strip() or not tail.strip():
                raise ValueError("登录账号格式无效，无法区分主账号与子账号")
            return


def _collection_binding(
    *,
    account_source_id: str,
    role: str,
    shop: str | None,
    egress_profile_id: str,
    version: int,
):
    from .task_queue import CollectionBinding

    return CollectionBinding(
        account_source_id=account_source_id,
        role=role,
        shop=shop,
        egress_profile_id=egress_profile_id,
        version=version,
    )


def _public_record(record: dict[str, Any]) -> dict[str, Any]:
    return {field: record[field] for field in _PUBLIC_FIELDS}


def _build_list_response(
    parsed: dict[str, dict[str, Any]],
    watched: dict[str, int],
    platform_name: str,
) -> dict[str, Any]:
    return {
        "shops": [
            {**_public_record(parsed[shop_key]), "watched_count": int(watched.get(shop_key, 0))}
            for shop_key in sorted(parsed)
        ],
        "platform": platform_name,
    }


def _table_exists(conn: sqlite3.Connection, table: str, *, error_msg: str) -> bool:
    try:
        return (
            conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (table,),
            ).fetchone()
            is not None
        )
    except sqlite3.Error:
        raise ValueError(error_msg) from None


def _parse_record(
    raw: object,
    *,
    expected_shop: str | None = None,
    platform_name: str,
) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    shop = raw.get("shop")
    shop_uid = raw.get("shop_uid")
    operator_uid = raw.get("operator_uid")
    instance_id = raw.get("instance_id")
    source_id = raw.get("account_source_id")
    version = raw.get("version")
    egress = raw.get("egress_profile_id")
    enabled = raw.get("enabled")
    verified_at = raw.get("verified_at")
    nickname = raw.get("nickname", "")

    if not isinstance(shop, str) or not shop or shop.strip() != shop or len(shop) > _MAX_SHOP_LEN or not shop.isprintable():
        return None
    if expected_shop is not None and shop != expected_shop:
        return None
    if not isinstance(shop_uid, str) or not _UID_RE.fullmatch(shop_uid):
        return None
    if not isinstance(operator_uid, str) or not _UID_RE.fullmatch(operator_uid):
        return None
    if not _valid_instance_id(instance_id):
        return None
    if not isinstance(source_id, str) or not _REF_RE.fullmatch(source_id):
        return None
    if source_id != _shop_source_id(platform_name, shop):
        return None
    if type(version) is not int or version < 1:
        return None
    if egress != DEFAULT_EGRESS_PROFILE_ID:
        return None
    if type(enabled) is not bool:
        return None
    if not isinstance(verified_at, str) or not verified_at.strip():
        return None
    try:
        datetime.fromisoformat(verified_at)
    except ValueError:
        return None
    if not isinstance(nickname, str):
        return None

    return {
        "shop": shop,
        "shop_uid": shop_uid,
        "operator_uid": operator_uid,
        "instance_id": instance_id,
        "account_source_id": source_id,
        "version": version,
        "egress_profile_id": DEFAULT_EGRESS_PROFILE_ID,
        "enabled": enabled,
        "verified_at": verified_at,
        "nickname": _format_display_nickname(nickname),
    }


def _read_parsed_store(conn: sqlite3.Connection, platform_name: str) -> dict[str, dict[str, Any]]:
    """Return validated records map for one platform.

    Returns ``{}`` only when ``miao_settings`` or the platform key is genuinely
    absent. Raises safe ``ValueError`` on SQLite read failures, unknown storage
    ``version``, platform mismatch, or any corrupted record.
    """
    if not _table_exists(conn, "miao_settings", error_msg="无法读取账号绑定配置，请稍后重试"):
        return {}
    key = _storage_key(platform_name)
    try:
        row = conn.execute(
            "SELECT value_json FROM miao_settings WHERE key = ?",
            (key,),
        ).fetchone()
    except sqlite3.Error:
        raise ValueError("无法读取账号绑定配置，请稍后重试") from None
    if row is None:
        return {}
    try:
        data = json.loads(row[0])
    except (TypeError, ValueError):
        raise ValueError("账号绑定配置已损坏，请核查后重试") from None
    if not isinstance(data, dict):
        raise ValueError("账号绑定配置已损坏，请核查后重试")
    raw_version = data.get("version")
    if type(raw_version) is not int or raw_version != _STORAGE_VERSION:
        raise ValueError("账号绑定配置格式版本不受支持，已拒绝读写")
    saved_plat = data.get("platform")
    if saved_plat is not None and saved_plat != platform_name:
        raise ValueError("账号绑定配置平台标记异常，请核查后重试")
    shops = data.get("shops")
    if not isinstance(shops, dict):
        raise ValueError("账号绑定配置已损坏，请核查后重试")
    parsed: dict[str, dict[str, Any]] = {}
    for shop_key, entry in shops.items():
        if not isinstance(shop_key, str):
            raise ValueError("账号绑定配置已损坏，请核查后重试")
        record = _parse_record(entry, expected_shop=shop_key, platform_name=platform_name)
        if record is None:
            raise ValueError("账号绑定配置中存在损坏记录，请核查后重试")
        parsed[shop_key] = record
    return parsed


def _write_store(
    conn: sqlite3.Connection,
    platform_name: str,
    shops: dict[str, dict[str, Any]],
    stamp: str,
) -> None:
    payload = {
        "version": _STORAGE_VERSION,
        "platform": platform_name,
        "shops": shops,
    }
    conn.execute(
        """INSERT INTO miao_settings(key, value_json, updated_at) VALUES (?, ?, ?)
           ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at""",
        (_storage_key(platform_name), json.dumps(payload, ensure_ascii=False), stamp),
    )


def _read_watched_counts(conn: sqlite3.Connection) -> dict[str, int]:
    if not _table_exists(conn, "watched_items", error_msg="无法读取关注商品数量，请稍后重试"):
        return {}
    try:
        rows = conn.execute(
            "SELECT shop, COUNT(*) FROM watched_items WHERE enabled = 1 GROUP BY shop"
        ).fetchall()
    except sqlite3.Error:
        raise ValueError("无法读取关注商品数量，请稍后重试") from None
    return {str(shop): int(count) for shop, count in rows if shop is not None}


def _read_buyer_config_row(conn: sqlite3.Connection) -> tuple[str, str, int] | None:
    """Read raw buyer config from ``competitor_config``, distinguishing absence vs error."""
    if not _table_exists(conn, "competitor_config", error_msg="无法读取个人竞品买家配置，请稍后重试"):
        return None
    try:
        row = conn.execute(
            "SELECT buyer_instance, buyer_fingerprint, config_generation "
            "FROM competitor_config WHERE id = 1"
        ).fetchone()
    except sqlite3.Error:
        raise ValueError("无法读取个人竞品买家配置，请稍后重试") from None
    if row is None:
        return None
    raw_instance, raw_fp, generation = row
    if not isinstance(raw_instance, str) or not isinstance(raw_fp, str):
        raise ValueError("个人竞品买家配置已损坏，请核查后重试")
    if raw_instance.strip() != raw_instance or raw_fp.strip() != raw_fp:
        raise ValueError("个人竞品买家配置已损坏，请核查后重试")
    if raw_instance and not _valid_instance_id(raw_instance):
        raise ValueError("个人竞品买家配置已损坏，请核查后重试")
    if raw_fp and not (_HEX64_RE.fullmatch(raw_fp) or _REF_RE.fullmatch(raw_fp)):
        raise ValueError("个人竞品买家配置已损坏，请核查后重试")
    if type(generation) is not int or generation < 0:
        raise ValueError("个人竞品买家配置已损坏，请核查后重试")
    return raw_instance, raw_fp, generation


def _check_buyer_conflict(
    conn: sqlite3.Connection,
    *,
    instance_id: str,
    uids: tuple[str, ...],
) -> None:
    row = _read_buyer_config_row(conn)
    if row is None:
        return
    buyer_instance, buyer_fp, _ = row
    if buyer_instance and buyer_instance == instance_id:
        raise ValueError("该浏览器实例已用于个人竞品买家账号，不能用于店铺绑定")
    if buyer_fp:
        for uid in uids:
            if uid and _uid_fingerprint(uid) == buyer_fp:
                raise ValueError("该账号已用于个人竞品买家身份，不能用于店铺绑定")


def _read_shared_login(db_path: Path, platform_name: str) -> dict[str, Any] | None:
    """Read the OS-scoped login recovery state file without triggering recovery."""
    from . import login_recovery

    path = login_recovery._file(db_path, platform_name)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError:
        raise ValueError("共享登录状态文件无法读取，请检查账号与连接") from None
    try:
        data = json.loads(raw)
    except ValueError:
        raise ValueError("共享登录状态文件异常，请检查账号与连接") from None
    if not isinstance(data, dict):
        raise ValueError("共享登录状态文件异常，请检查账号与连接")
    return data if data else None


def _read_review_instance(conn: sqlite3.Connection, platform_name: str, shop: str) -> str | None:
    if not _table_exists(conn, "review_shop_bindings", error_msg="无法读取千牛店铺绑定，请稍后重试"):
        return None
    try:
        row = conn.execute(
            "SELECT instance_id FROM review_shop_bindings WHERE platform = ? AND shop = ?",
            (platform_name, shop),
        ).fetchone()
    except sqlite3.Error:
        raise ValueError("无法读取千牛店铺绑定，请稍后重试") from None
    if row is None:
        return None
    return str(row[0] or "").strip() or None


def _check_shared_login_conflict(
    conn: sqlite3.Connection,
    db_path: Path,
    platform_name: str,
    *,
    action: str,
    shop: str,
    instance_id: str | None = None,
    operator_uid: str | None = None,
) -> None:
    shared = _read_shared_login(db_path, platform_name)
    if not shared:
        return
    shared_shop = shared.get("shop")
    if not isinstance(shared_shop, str) or not shared_shop.strip() or shared_shop != shared_shop.strip():
        raise ValueError("共享登录状态异常，请先检查账号与连接")
    if action == "disable":
        if shared_shop == shop:
            raise ValueError("请先关闭该店铺的四平台共享登录，再停用账号绑定")
        return

    if shared_shop == shop:
        shared_binding = shared.get("binding")
        if not isinstance(shared_binding, str) or not _HEX64_RE.fullmatch(shared_binding):
            raise ValueError("共享登录状态异常，请先检查账号与连接")
        from . import login_recovery, reviews

        try:
            binding = login_recovery.selected(db_path, shop)
        except (login_recovery.Paused, reviews.ReviewFailure, KeyError, TypeError, ValueError, sqlite3.Error, OSError):
            raise ValueError("共享登录绑定校验未通过，请先检查账号与连接") from None
        if (
            binding is None
            or not isinstance(binding.instance_id, str)
            or not binding.instance_id
            or not isinstance(binding.uid, str)
            or not binding.uid
        ):
            raise ValueError("共享登录绑定校验未通过，请先检查账号与连接")
        if instance_id is not None and instance_id != binding.instance_id:
            raise ValueError("该店铺已开启四平台共享登录，实例须与共享登录一致")
        if operator_uid is not None and operator_uid != binding.uid:
            raise ValueError("该店铺已开启四平台共享登录，操作员须与共享登录一致")
        return

    # For other shops, only block if the requested instance is explicitly occupied.
    occupied_instance = _read_review_instance(conn, platform_name, shared_shop)
    if occupied_instance and instance_id is not None and instance_id == occupied_instance:
        raise ValueError("该浏览器实例已用于其他店铺的四平台共享登录")


def _check_shop_uid_uniqueness(
    parsed: dict[str, dict[str, Any]],
    shop: str,
    shop_uid: str,
    existing: dict[str, Any] | None,
) -> None:
    if existing is not None and existing["shop_uid"] != shop_uid:
        raise ValueError("该店铺已固定对应其他主账号 UID，不能改绑")
    for other_shop, other in parsed.items():
        if other_shop != shop and other["shop_uid"] == shop_uid:
            raise ValueError("该主账号 UID 已绑定到其他店铺，不能跨店复用")


def _check_record_safe(
    conn: sqlite3.Connection,
    db_path: Path,
    platform_name: str,
    parsed: dict[str, dict[str, Any]],
    record: dict[str, Any],
) -> None:
    if not record["enabled"]:
        raise ValueError("该店铺账号绑定已停用")
    _check_buyer_conflict(
        conn,
        instance_id=record["instance_id"],
        uids=(record["shop_uid"], record["operator_uid"]),
    )
    for other_shop, other in parsed.items():
        if other_shop != record["shop"] and other["shop_uid"] == record["shop_uid"]:
            raise ValueError("该主账号 UID 在当前平台存在跨店绑定冲突")
    _check_shared_login_conflict(
        conn,
        db_path,
        platform_name,
        action="bind",
        shop=record["shop"],
        instance_id=record["instance_id"],
        operator_uid=record["operator_uid"],
    )


def _probe_env(db_path: Path, instance_id: str) -> dict[str, str]:
    cfg = auth.get_auth_config(db_path)
    env = dict(auth.bridge_discovery_env(db_path))
    env["ALIMAMA_MODE"] = "extension"
    env["SYCM_MODE"] = "extension"
    env["TB_BROWSER"] = instance_id
    ext_id = str(cfg.get("extension_id") or "").strip() or DEFAULT_EXTENSION_ID
    env["SYCM_ONLY_EXTENSION_IDS"] = ext_id
    env["ALIMAMA_ONLY_EXTENSION_IDS"] = ext_id
    for key in ("TB_ACCOUNT", "SYCM_CHROME_PROFILE", "ALIMAMA_CHROME_PROFILE"):
        env.pop(key, None)
    return env


def _verify_bridge_snapshot(listed: object, instance_id: str) -> tuple[str, str]:
    if not isinstance(listed, dict):
        raise ValueError("无法连接指定取数桥实例，请确认浏览器与插件已开启")
    if listed.get("browser_binding") != instance_id:
        raise ValueError("取数桥未返回指定浏览器实例，拒绝绑定")
    current = listed.get("current")
    if not isinstance(current, dict) or current.get("loggedIn") is not True:
        raise ValueError("指定浏览器实例当前未登录")
    uid = str(current.get("uid") or "").strip()
    if not _UID_RE.fullmatch(uid):
        raise ValueError("无法确认指定实例当前操作员 UID")
    raw_nick = current.get("nick")
    if raw_nick is None:
        raw_nick = current.get("name")
    if raw_nick is None:
        raw_nick = ""
    if not isinstance(raw_nick, str):
        raise ValueError("登录账号格式无效")
    raw_nick = raw_nick.strip()
    if raw_nick:
        _validate_subaccount_format(raw_nick)
    return uid, raw_nick


def _verify_live_bind(
    db_path: Path,
    *,
    instance_id: str,
    shop: str,
    shop_uid: str,
    verified_existing: bool,
    other_shop_names: set[str],
) -> tuple[str, str, bool]:
    """Perform live read-only before -> shop identity -> after verification.

    First-time binding requires an exact, untruncated ``runAsShopTitle`` match
    (never ``mainUserName``, nickname, operator UID, or editable ``auth_config``).
    Re-binding an already verified ``(platform, shop, shop_uid)`` record relies
    on that existing record unless ``runAsShopTitle`` collides with another shop.
    Returns ``(operator_uid, display_nickname, used_existing_trust)``.
    """
    env = _probe_env(db_path, instance_id)
    try:
        before = auth._live_list(env)
    except Exception:
        raise ValueError("无法连接指定取数桥实例，请确认浏览器与插件已开启") from None
    before_uid, before_nick = _verify_bridge_snapshot(before, instance_id)

    try:
        identity = auth._fetch_shop_identity(env)
    except Exception:
        raise ValueError("无法从平台核验店铺资料，请稍后重试") from None
    if not isinstance(identity, dict):
        raise ValueError("无法从平台核验店铺资料，请稍后重试")
    main_uid = str(identity.get("main_user_id") or "").strip()
    if not _UID_RE.fullmatch(main_uid):
        raise ValueError("平台未返回有效的店铺主账号 UID")
    if main_uid != shop_uid:
        raise ValueError("平台返回的主账号 UID 与请求不一致")

    raw_title = identity.get("run_as_shop_title", "")
    raw_login = identity.get("login_user_name", "")
    if not isinstance(raw_title, str) or not isinstance(raw_login, str):
        raise ValueError("平台返回的店铺身份字段格式无效")
    live_title = raw_title.strip()
    live_login = raw_login.strip()
    if live_title and not live_title.isprintable():
        raise ValueError("平台返回的店铺名称格式无效")
    if live_login:
        _validate_subaccount_format(live_login)
    if live_title and live_title in other_shop_names:
        raise ValueError("平台返回店铺名称与其他已绑定店铺冲突")

    if live_title == shop:
        used_existing_trust = False
    elif verified_existing:
        used_existing_trust = True
    elif live_title:
        raise ValueError("平台返回店铺名称与目标店铺不一致，拒绝绑定")
    else:
        raise ValueError("平台未返回真实店铺名称 runAsShopTitle，拒绝首次绑定")

    try:
        after = auth._live_list(env)
    except Exception:
        raise ValueError("核验期间无法连接指定取数桥实例，请重试") from None
    after_uid, after_nick = _verify_bridge_snapshot(after, instance_id)
    if after_uid != before_uid:
        raise ValueError("核验期间登录操作员发生变化，已拒绝绑定")
    if before_nick and after_nick and after_nick != before_nick:
        raise ValueError("核验期间登录账号发生变化，已拒绝绑定")

    return before_uid, _format_display_nickname(live_login or before_nick or live_title), used_existing_trust


def get_shop_source(db_path: Path | str = DEFAULT_DB, shop: str = "") -> dict[str, Any] | None:
    """Return the current OS platform's explicit binding record for ``shop``, or None."""
    if not isinstance(shop, str):
        return None
    clean = shop.strip()
    if not clean:
        return None
    path = _db_path(db_path)
    if not path.is_file():
        return None
    plat = _platform_name()
    try:
        with read_connection(path) as conn:
            parsed = _read_parsed_store(conn, plat)
    except ValueError:
        raise
    except (sqlite3.Error, OSError):
        raise ValueError("无法读取账号绑定配置，请稍后重试") from None
    record = parsed.get(clean)
    return _public_record(record) if record is not None else None


def list_sources(db_path: Path | str = DEFAULT_DB) -> dict[str, Any]:
    """Return current OS platform shop bindings (including disabled) with watched counts."""
    plat = _platform_name()
    path = _db_path(db_path)
    if not path.is_file():
        return {"shops": [], "platform": plat}
    try:
        with read_connection(path) as conn:
            parsed = _read_parsed_store(conn, plat)
            watched = _read_watched_counts(conn)
    except ValueError:
        raise
    except (sqlite3.Error, OSError):
        raise ValueError("无法读取账号绑定配置，请稍后重试") from None
    return _build_list_response(parsed, watched, plat)


def shop_binding(db_path: Path | str, shop: str):
    """Return ``CollectionBinding`` for an explicitly bound shop, or ``None`` if never bound."""
    clean = _clean_shop(shop)
    path = _db_path(db_path)
    if not path.is_file():
        return None
    plat = _platform_name()
    try:
        with read_connection(path) as conn:
            parsed = _read_parsed_store(conn, plat)
            record = parsed.get(clean)
            if record is None:
                return None
            _check_record_safe(conn, path, plat, parsed, record)
    except ValueError:
        raise
    except (sqlite3.Error, OSError):
        raise ValueError("无法读取账号绑定配置，请稍后重试") from None
    return _collection_binding(
        account_source_id=record["account_source_id"],
        role="shop",
        shop=record["shop"],
        egress_profile_id=record["egress_profile_id"],
        version=record["version"],
    )


def buyer_binding(db_path: Path | str):
    """Construct a privacy-safe, stable buyer ``CollectionBinding`` from ``competitor_config``."""
    path = _db_path(db_path)
    if not path.is_file():
        return None
    plat = _platform_name()
    try:
        with read_connection(path) as conn:
            parsed = _read_parsed_store(conn, plat)
            row = _read_buyer_config_row(conn)
            if row is None:
                return None
            buyer_instance, buyer_fp, generation = row
            if not buyer_instance:
                if buyer_fp:
                    raise ValueError("个人竞品买家配置已损坏，请核查后重试")
                return None
            if not buyer_fp:
                return None
            for record in parsed.values():
                if not record["enabled"]:
                    continue
                if record["instance_id"] == buyer_instance:
                    raise ValueError("个人竞品买家实例与已启用店铺绑定冲突")
                if _uid_fingerprint(record["shop_uid"]) == buyer_fp:
                    raise ValueError("个人竞品买家身份与已启用店铺主账号冲突")
                if _uid_fingerprint(record["operator_uid"]) == buyer_fp:
                    raise ValueError("个人竞品买家身份与已启用店铺操作员冲突")
    except ValueError:
        raise
    except (sqlite3.Error, OSError):
        raise ValueError("无法读取个人竞品买家配置，请稍后重试") from None
    return _collection_binding(
        account_source_id=_buyer_source_id(buyer_instance, buyer_fp),
        role="buyer",
        shop=None,
        egress_profile_id=DEFAULT_EGRESS_PROFILE_ID,
        version=generation + 1,
    )


def binding_lookup(db_path: Path | str, account_source_id: str):
    """Read-only authorization lookup for ``TaskQueue`` (fails closed to ``None``)."""
    if not isinstance(account_source_id, str) or not _REF_RE.fullmatch(account_source_id):
        return None
    if account_source_id.startswith("buyer_"):
        try:
            binding = buyer_binding(db_path)
        except (ValueError, sqlite3.Error, OSError):
            return None
        return binding if binding is not None and binding.account_source_id == account_source_id else None
    if not account_source_id.startswith("shop_"):
        return None
    path = _db_path(db_path)
    if not path.is_file():
        return None
    try:
        plat = _platform_name()
        with read_connection(path) as conn:
            parsed = _read_parsed_store(conn, plat)
            for record in parsed.values():
                if record["account_source_id"] != account_source_id:
                    continue
                _check_record_safe(conn, path, plat, parsed, record)
                return _collection_binding(
                    account_source_id=record["account_source_id"],
                    role="shop",
                    shop=record["shop"],
                    egress_profile_id=record["egress_profile_id"],
                    version=record["version"],
                )
    except (ValueError, sqlite3.Error, OSError):
        return None
    return None


@session_operation
def save_source(db_path: Path | str, body: object) -> dict[str, Any]:
    """Bind or disable a shop account source using live verification and CAS versioning."""
    if not isinstance(body, dict):
        raise ValueError("请求体必须是 JSON 对象")
    action = body.get("action")
    if action == "bind":
        if set(body) != _BIND_KEYS:
            raise ValueError("绑定请求字段不合法")
        return _bind_source(_db_path(db_path), body)
    if action == "disable":
        if set(body) != _DISABLE_KEYS:
            raise ValueError("停用请求字段不合法")
        return _disable_source(_db_path(db_path), body)
    raise ValueError("action 仅支持 bind 或 disable")


def _disable_source(path: Path, body: dict[str, Any]) -> dict[str, Any]:
    shop = _clean_shop(body["shop"])
    expected_version = _clean_expected_version(body["expected_version"])
    plat = _platform_name()
    stamp = datetime.now(CN).isoformat(timespec="seconds")

    with write_connection(path) as conn:
        ensure_miao_schema(conn)
        with immediate_transaction(conn):
            parsed = _read_parsed_store(conn, plat)
            existing = parsed.get(shop)
            if existing is None:
                raise ValueError("该店铺尚未绑定账号，无法停用")
            if existing["version"] != expected_version:
                raise ValueError("绑定版本已变化，请刷新后重试")
            if not existing["enabled"]:
                raise ValueError("该店铺账号绑定已停用")
            _check_shared_login_conflict(conn, path, plat, action="disable", shop=shop)
            updated = {
                **parsed,
                shop: {**existing, "enabled": False, "version": existing["version"] + 1},
            }
            watched = _read_watched_counts(conn)
            response = _build_list_response(updated, watched, plat)
            _write_store(conn, plat, updated, stamp)
    return response


def _bind_source(path: Path, body: dict[str, Any]) -> dict[str, Any]:
    shop = _clean_shop(body["shop"])
    shop_uid = _clean_uid(body["shop_uid"], "shop_uid")
    instance_id = _clean_instance_id(body["instance_id"])
    expected_version = _clean_expected_version(body["expected_version"])
    plat = _platform_name()

    # Phase 1: pre-probe local validation (read-only if DB already exists).
    verified_existing = False
    other_shop_names: set[str] = set()
    if path.is_file():
        try:
            with read_connection(path) as conn:
                parsed = _read_parsed_store(conn, plat)
                existing = parsed.get(shop)
                current_version = existing["version"] if existing is not None else 0
                if expected_version != current_version:
                    raise ValueError("绑定版本已变化，请刷新后重试")
                _check_shop_uid_uniqueness(parsed, shop, shop_uid, existing)
                _check_buyer_conflict(conn, instance_id=instance_id, uids=(shop_uid,))
                _check_shared_login_conflict(conn, path, plat, action="bind", shop=shop, instance_id=instance_id)
                verified_existing = existing is not None and existing["shop_uid"] == shop_uid
                other_shop_names = {name for name in parsed if name != shop}
        except ValueError:
            raise
        except (sqlite3.Error, OSError):
            raise ValueError("无法读取账号绑定配置，请稍后重试") from None
    elif expected_version != 0:
        raise ValueError("绑定版本已变化，请刷新后重试")

    # Phase 2: live read-only before -> shop identity -> after verification.
    operator_uid, nickname, used_existing_trust = _verify_live_bind(
        path,
        instance_id=instance_id,
        shop=shop,
        shop_uid=shop_uid,
        verified_existing=verified_existing,
        other_shop_names=other_shop_names,
    )

    # Phase 3: validate all rows, build response, and commit CAS atomically.
    stamp = datetime.now(CN).isoformat(timespec="seconds")
    with write_connection(path) as conn:
        ensure_miao_schema(conn)
        with immediate_transaction(conn):
            parsed = _read_parsed_store(conn, plat)
            existing = parsed.get(shop)
            current_version = existing["version"] if existing is not None else 0
            if expected_version != current_version:
                raise ValueError("绑定版本已变化，请刷新后重试")
            _check_shop_uid_uniqueness(parsed, shop, shop_uid, existing)
            _check_buyer_conflict(conn, instance_id=instance_id, uids=(shop_uid, operator_uid))
            _check_shared_login_conflict(
                conn,
                path,
                plat,
                action="bind",
                shop=shop,
                instance_id=instance_id,
                operator_uid=operator_uid,
            )
            if used_existing_trust and (existing is None or existing["shop_uid"] != shop_uid):
                raise ValueError("店铺归属映射已变化，请重新核验后绑定")
            updated = {
                **parsed,
                shop: {
                    "shop": shop,
                    "shop_uid": shop_uid,
                    "operator_uid": operator_uid,
                    "instance_id": instance_id,
                    "account_source_id": _shop_source_id(plat, shop),
                    "version": current_version + 1,
                    "egress_profile_id": DEFAULT_EGRESS_PROFILE_ID,
                    "enabled": True,
                    "verified_at": stamp,
                    "nickname": nickname,
                },
            }
            watched = _read_watched_counts(conn)
            response = _build_list_response(updated, watched, plat)
            _write_store(conn, plat, updated, stamp)
    return response
