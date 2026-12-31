"""喵助理模块化数据采集引擎与能力边界注册表（严格只读平台，零浏览器弹窗优先）。"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import wraps
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
from typing import Any, Callable
import uuid

from .task_control import TaskCancelled, cancel_log, check_cancel, collection_check, interruptible_wait
from .collection_lock import CollectionBusy, INTERRUPTED_RUN, collection_lock, recover_interrupted_runs
from .db import immediate_transaction, read_connection, write_connection
from . import auth
from . import browser as managed_browser, login_recovery
from . import market_rank
from ._base_query import _ambiguous_campaign_ids, _campaign_channel, _mapped_campaign_items, _promo_item_map
from .auth import build_tb_env, build_tb_subprocess_spec, decode_subprocess_output, record_collection_auth
from .config import ALIMAMA_ROOT, CN, DEFAULT_DB, DEFAULT_EXTENSION_ID, SYCM_ROOT
from .schema import ensure_miao_schema

LOGIN_RE = re.compile(
    r"请重新登录|not logged in|you must login system first|登录(?:态|状态)?(?:已)?失效|未登录|登录页|session.expired",
    re.I,
)
RISK_RE = re.compile(
    r"扫码登录|扫码验证|滑块|验证码|操作过于频繁|异常请求|风控|captcha|risk control|_____tmd_____|/punish\b|rgv587_flag",
    re.I,
)
BRIDGE_RE = re.compile(
    r"阶段：(连接插件|浏览器插件)|(?:取数桥|浏览器插件|插件桥)[^|]*(?:未连接|未连通|连不上|没有返回结果|超时|拒绝)|"
    r"(?:未连接|连不上|没连上|没有连上|未能连接)[^|]*(?:取数桥|浏览器插件)|no current window",
    re.I,
)

TRANSIENT_NET_RE = re.compile(
    r"error resolving dns|failed to lookup address|nodename nor servname|could not resolve host|"
    r"temporary failure in name resolution|name or service not known|getaddrinfo|"
    r"timed out|connection reset|connection refused|connection aborted|"
    r"network is unreachable|broken pipe|eof occurred|remote end closed|"
    r"tls handshake timeout|网络请求失败|DNS 解析失败|net::ERR_(?:NAME_NOT_RESOLVED|INTERNET_DISCONNECTED|CONNECTION_\w+)",
    re.I,
)
PLATFORM_UNAVAILABLE_RE = re.compile(r"HTTP\s*(?:429|5\d{2})\b|服务端超时或繁忙", re.I)
DATA_ERROR_RE = re.compile(r"返回(?:成功，但该有的数据是空的|格式|结构)|响应格式不认识", re.I)
DIAGNOSTIC_SECRET_RE = re.compile(
    r"""(["']?[\w-]*(?:cookie|token|csrf|xsrf|authorization|sessionkey|password|secret|_m_h5_tk)[\w-]*["']?\s*[:=]\s*)(?:"[^"]*"|'[^']*'|[^\s,;]+)""",
    re.I,
)
DIAGNOSTIC_HEADER_RE = re.compile(r"\b(?:set-cookie|cookie|authorization)\s*:\s*[^|]+", re.I)
DIAGNOSTIC_URL_RE = re.compile(r"(https?://[^\s?#<>]+)[?#][^\s<>]*", re.I)
FAILURE_LABELS = {
    "login": "登录失效",
    "bridge": "取数桥连接异常",
    "network": "网络连接异常",
    "timeout": "采集超时",
    "risk": "平台验证或限制",
    "unavailable": "平台服务异常",
    "response": "数据返回异常",
    "platform": "平台业务拒绝",
    "unknown": "采集异常",
}
PLATFORM_LABELS = {"sycm": "生意参谋", "alimama": "万相台"}
_collection = threading.local()
# 日结市场排行补全时只读取本地已缓存的类目，避免在历史补全里为无类目商品额外发请求。
_CATE_API_FALLBACK: ContextVar[bool] = ContextVar("miao_cate_api_fallback", default=True)
_MARKET_RANK_FAILURE_STATUSES = ("timeout", "error", "unavailable")


class CollectionError(RuntimeError):
    def __init__(self, platform: str, category: str, endpoint: str, detail: str):
        self.category = category
        self.endpoint = endpoint
        self.detail = _safe_diagnostic(detail)
        super().__init__(f"{PLATFORM_LABELS[platform]} · {FAILURE_LABELS[category]} · {endpoint}：{self.detail}")


def _get_shop_source(db_path: Path, shop: str | None) -> dict[str, Any] | None:
    if not shop:
        return None
    from . import account_sources
    return account_sources.get_shop_source(db_path, shop)


def _source_snapshot(source: dict[str, Any] | None) -> tuple | None:
    if source is None:
        return None
    if not isinstance(source, dict):
        return ("invalid", type(source).__name__)
    return (
        source.get("account_source_id"),
        source.get("shop"),
        source.get("shop_uid"),
        source.get("operator_uid"),
        source.get("instance_id"),
        source.get("version"),
        source.get("egress_profile_id"),
        source.get("enabled"),
    )


def _validate_shop_source(source: Any, expected_shop: str) -> dict[str, Any]:
    from . import account_sources
    if not isinstance(source, dict):
        raise ValueError("店铺授权记录格式异常")
    if source.get("shop") != expected_shop:
        raise ValueError("店铺授权与目标店铺不符")
    if source.get("enabled") is not True:
        raise ValueError("店铺授权已禁用，不能继续采集或回落默认会话")
    account_sources._clean_uid(source.get("shop_uid"), "主账号 UID")
    account_sources._clean_uid(source.get("operator_uid"), "操作员 UID")
    account_sources._clean_instance_id(source.get("instance_id"))
    source_id = source.get("account_source_id")
    if not isinstance(source_id, str) or not account_sources._REF_RE.fullmatch(source_id):
        raise ValueError("店铺授权缺少有效的来源编号")
    version = source.get("version")
    if type(version) is not int or version < 1:
        raise ValueError("店铺授权版本无效")
    if source.get("egress_profile_id") != account_sources.DEFAULT_EGRESS_PROFILE_ID:
        raise ValueError("店铺授权出口配置无效")
    return dict(source)


def _check_source_safety(db_path: Path, source: dict[str, Any]) -> None:
    from . import account_sources
    binding = account_sources.shop_binding(db_path, source["shop"])
    if binding is None:
        raise ValueError("店铺授权已缺失或已失效，禁止继续采集")
    if (
        binding.account_source_id != source["account_source_id"]
        or binding.version != source["version"]
        or binding.shop != source["shop"]
        or binding.egress_profile_id != source["egress_profile_id"]
    ):
        raise ValueError("店铺授权绑定与安全校验结果不一致")


def _check_legacy_buyer_conflict(db_path: Path, *, instance_id: str, uids: tuple[str, ...]) -> None:
    if not db_path.is_file():
        return
    from . import account_sources
    with read_connection(db_path) as conn:
        account_sources._check_buyer_conflict(conn, instance_id=instance_id, uids=uids)


@dataclass
class _CollectionSession:
    db_path: Path
    shop: str | None = None
    env: dict[str, str] | None = None
    settings: tuple = ()
    profile: dict[str, str] = field(default_factory=dict)
    bridge_identity: dict[str, str] = field(default_factory=dict)
    require_shop_title: bool = False
    invalid: str = ""
    run_id: str | None = None
    remote_rechecked: bool = False
    request_seq: int = 0
    remote_verified_seq: int = 0
    source: dict[str, Any] | None = None
    source_snapshot: tuple | None = None
    use_shared_login: bool = False
    uses_managed_browser: bool = False

    def reject(self, detail: str) -> None:
        self.invalid = detail
        raise CollectionError("sycm", "bridge", "collection_session", detail)

    def _bind_source(self, source: Any, expected_shop: str) -> dict[str, Any]:
        try:
            validated = _validate_shop_source(source, expected_shop)
            _check_source_safety(self.db_path, validated)
        except ValueError as exc:
            self.reject(str(exc))
        self.source = validated
        self.source_snapshot = _source_snapshot(validated)
        return validated

    def _managed_same_instance(self, instance_id: str) -> bool:
        browser_cfg = managed_browser.get_browser_config(self.db_path)
        if not browser_cfg.get("enabled"):
            return False
        mgr = managed_browser.get_manager()
        if mgr.get_effective_binding(self.db_path) == instance_id:
            return True
        profile_dir = managed_browser.get_profile_dir(self.db_path)
        return managed_browser.detect_profile_instance_id(profile_dir) == instance_id

    def _explicit_source_env(self, source: dict[str, Any]) -> dict[str, str]:
        from . import account_sources
        return dict(account_sources._probe_env(self.db_path, source["instance_id"]))

    def _resolve_explicit_shared_login(self, source: dict[str, Any]):
        st = login_recovery.status(self.db_path)
        if not st.get("enabled") or st.get("shop") != self.shop:
            return None
        shared = login_recovery.selected(self.db_path, self.shop)
        if shared is None:
            return None
        if shared.instance_id != source["instance_id"] or shared.uid != source["operator_uid"]:
            self.reject("店铺授权与当前共享登录的实例或操作员不符，请先核对绑定")
        return shared

    def _source_evidence(self) -> tuple | None:
        if self.shop is None:
            return None
        return _source_snapshot(_get_shop_source(self.db_path, self.shop))

    def local_evidence(self) -> tuple:
        source_ev = self._source_evidence()
        if self.source is not None:
            cfg = auth.get_auth_config(self.db_path)
            ext_id = str(cfg.get("extension_id") or "").strip()
            same_managed = self._managed_same_instance(self.source["instance_id"])
            managed_gen = ()
            if same_managed:
                profile_dir = managed_browser.get_profile_dir(self.db_path)
                managed_gen = (
                    profile_dir,
                    managed_browser.detect_profile_instance_id(profile_dir),
                    managed_browser.get_manager().session_generation(self.db_path),
                )
            return ("explicit", source_ev, ext_id, managed_gen)
        cfg = auth.get_auth_config(self.db_path)
        browser_cfg = managed_browser.get_browser_config(self.db_path)
        profile_dir = managed_browser.get_profile_dir(self.db_path)
        instance = managed_browser.detect_profile_instance_id(profile_dir) if browser_cfg["enabled"] else ""
        return (
            cfg, auth.local_revision(self.db_path), browser_cfg, profile_dir,
            instance, managed_browser.get_manager().session_generation(self.db_path) if browser_cfg["enabled"] else (),
            source_ev,
        )

    def _freeze_explicit(self) -> dict[str, str]:
        assert self.shop is not None and self.source is not None
        current_source = _get_shop_source(self.db_path, self.shop)
        if _source_snapshot(current_source) != self.source_snapshot:
            self.reject("采集准备期间店铺授权已变更或被禁用")
        source = self._bind_source(current_source, self.shop)
        shared = self._resolve_explicit_shared_login(source)
        self.use_shared_login = shared is not None
        same_managed = self._managed_same_instance(source["instance_id"])
        self.uses_managed_browser = same_managed
        if same_managed:
            wake = managed_browser.get_manager().ensure_ready_for_collection(self.db_path)
            if not wake.get("ready"):
                raise CollectionError("sycm", "bridge", "collection_session", str(wake.get("error") or "专用浏览器未就绪"))
        env = self._explicit_source_env(source)
        if shared is not None:
            def operator():
                listed_reply = login_recovery.operator(shared)
                if not listed_reply:
                    raise CollectionError("sycm", "login", "account", "共享账号未登录")
                return listed_reply
            from . import reviews
            listed = login_recovery.run(self.db_path, self.shop, "sycm", operator,
                                        (CollectionError, reviews.ReviewFailure), check_cancel)
        else:
            listed = auth._live_list(env)
        binding = str(listed.get("browser_binding") or "")
        if not binding:
            self.reject("取数桥未确认指定浏览器实例，禁止回落或切换实例")
        if binding != source["instance_id"]:
            self.reject("取数桥返回了不同的浏览器实例")
        current = listed.get("current") or {}
        if not current.get("loggedIn"):
            self.invalid = "店铺授权实例未登录"
            raise CollectionError("sycm", "login", "account", self.invalid)
        observed_op_uid = str(auth._account_identity(current).get("uid") or "").strip()
        if observed_op_uid != source["operator_uid"]:
            self.reject("当前操作员 UID 与店铺授权不符，禁止使用其他账号")
        self.bridge_identity = {"uid": source["operator_uid"]}
        if shared is not None:
            def shop_profile():
                data = auth._fetch_shop_profile(env)
                if not data:
                    probe = auth._doctor_result("sycm", env)
                    raise CollectionError("sycm", probe.get("category") if not probe["ok"] and
                                          probe.get("category") in ("risk", "login") else "bridge",
                                          "account", "无法核实店铺")
                return data
            profile = login_recovery.run(self.db_path, self.shop, "sycm", shop_profile,
                                         CollectionError, check_cancel)
        else:
            profile = auth._fetch_shop_profile(env)
        if not profile or profile.get("main_user_id") != source["shop_uid"]:
            self.reject("当前主账号 UID 与店铺授权不符，请确认指定实例登录后重试")
        self.profile = profile
        if self._source_evidence() != self.source_snapshot:
            self.reject("采集准备期间店铺授权已变更或被禁用")
        self.settings = self.local_evidence()
        if self.settings[1] != self.source_snapshot:
            self.reject("采集准备期间店铺授权已变更或被禁用")
        self.env = env
        return env

    def freeze(self) -> dict[str, str]:
        if self.invalid:
            self.reject(self.invalid)
        if self.env is not None:
            return self.env
        if self.source is None and self.shop is not None:
            source = _get_shop_source(self.db_path, self.shop)
            if source is not None:
                self._bind_source(source, self.shop)
        if self.source is not None:
            return self._freeze_explicit()
        cfg = auth.get_auth_config(self.db_path)
        wake = {}
        if cfg["mode"] != "cookies":
            wake = managed_browser.get_manager().ensure_ready_for_collection(self.db_path)
            if not wake.get("ready"):
                raise CollectionError("sycm", "bridge", "collection_session", str(wake.get("error") or "专用浏览器未就绪"))
        env = dict(_tb_env(self.db_path))
        # A collection command must never select a saved account itself.
        env.pop("TB_ACCOUNT", None)
        shared = login_recovery.selected(self.db_path, self.shop)
        self.use_shared_login = bool(shared)
        self.uses_managed_browser = bool(wake.get("managed"))
        if shared:
            def operator():
                listed = login_recovery.operator(shared)
                if not listed:
                    raise CollectionError("sycm", "login", "account", "共享账号未登录")
                return listed
            from . import reviews
            listed = login_recovery.run(self.db_path, self.shop, "sycm", operator,
                                        (CollectionError, reviews.ReviewFailure), check_cancel)
            current = listed["current"]
            self.bridge_identity = {"uid": shared.uid}
            def shop_profile():
                data = auth._fetch_shop_profile(env)
                if not data:
                    probe = auth._doctor_result("sycm", env)
                    raise CollectionError("sycm", probe.get("category") if not probe["ok"] and
                                          probe.get("category") in ("risk","login") else "bridge",
                                          "account", "无法核实店铺")
                return data
            self.profile = login_recovery.run(self.db_path, self.shop, "sycm", shop_profile,
                                              CollectionError, check_cancel)
        else:
            current = {}
            profile = {}
            if cfg["mode"] == "cookies":
                profile = auth._fetch_shop_profile(env)
            elif auth._prefer_chrome_cookies(cfg["mode"], env, wake):
                cookie_env = auth._cookie_env(env)
                profile = auth._fetch_shop_profile(cookie_env)
                if any(profile.get(key) for key in ("main_user_id", "shop_title", "login_user_name")):
                    env = cookie_env
                else:
                    profile = {}
            if cfg["mode"] != "cookies" and not profile:
                pinned = env.get("TB_BROWSER")
                env.update(SYCM_MODE="extension", ALIMAMA_MODE="extension")
                listed = auth._live_list(env)
                current = listed.get("current") or {}
                if listed.get("browser_binding"):
                    binding = str(listed["browser_binding"])
                    if pinned and binding != pinned:
                        self.reject("取数桥返回了不同的浏览器实例")
                    env["TB_BROWSER"] = binding
                elif not pinned:
                    self.reject("取数桥未提供可冻结的浏览器实例，请先确认绑定")
                profile = auth._fetch_shop_profile(env)
                if not profile and not pinned and not wake.get("managed"):
                    for candidate in auth._other_bridge_instances(listed):
                        candidate_env = dict(env, TB_BROWSER=str(candidate["id"]))
                        candidate_profile = auth._fetch_shop_profile(candidate_env)
                        if candidate_profile:
                            env, profile, current = candidate_env, candidate_profile, candidate
                            selected = auth._live_list(env)
                            selected_binding = selected.get("browser_binding")
                            if selected_binding and str(selected_binding) != env["TB_BROWSER"]:
                                self.reject("取数桥返回了不同的浏览器实例")
                            if selected_binding:
                                current = selected.get("current") or current
                            break
                if current.get("loggedIn"):
                    self.bridge_identity = {key: value for key, value in auth._account_identity(current).items() if value}
            self.profile = profile
        if cfg["shop_uid"] and self.profile.get("main_user_id") != cfg["shop_uid"]:
            self.reject("当前账号 UID 与店铺绑定不符，请切换账号后重试")
        if not cfg["shop_uid"] and self.shop not in (None, "默认店铺"):
            title = self.profile.get("shop_title")
            if (title or self.require_shop_title) and title != self.shop:
                self.reject("当前平台店铺与本地店铺不符，请配置 shop 和 shop_uid")
        if cfg["account"]:
            names = {self.profile.get("login_user_name")}
            if cfg["mode"] != "cookies":
                names.update(current.get(key) for key in ("name", "nick"))
            if cfg["account"] not in names:
                self.reject("当前登录账号与配置不符，请先切换浏览器账号")
        self.settings = self.local_evidence()
        if self.settings[0] != cfg:
            self.reject("采集准备期间账号配置已变化")
        if self.settings[-1] != self.source_snapshot:
            self.reject("采集准备期间店铺授权已变化")
        detected_instance = self.settings[4]
        if detected_instance and cfg["mode"] != "cookies" and env.get("TB_BROWSER") != detected_instance:
            self.reject("取数桥实例与专用浏览器 profile 不一致")
        uids = tuple(u for u in (self.profile.get("main_user_id"), self.bridge_identity.get("uid")) if u)
        try:
            _check_legacy_buyer_conflict(self.db_path, instance_id=env.get("TB_BROWSER") or "", uids=uids)
        except ValueError as exc:
            self.reject(str(exc))
        self.env = env
        return env

    def _recheck_remote(self) -> None:
        profile = auth._fetch_shop_profile(self.env)
        if not profile and self.profile:
            time.sleep(1.0)
            profile = auth._fetch_shop_profile(self.env)
        if self.source is not None:
            if not profile or profile.get("main_user_id") != self.source["shop_uid"]:
                self.reject("写入前无法复核生意参谋主账号 UID 或已变化")
        if profile and any(
            profile.get(key) and profile.get(key) != value
            for key, value in self.profile.items()
        ):
            self.reject("采集期间生意参谋账号或店铺已变化")
        if self.bridge_identity:
            if self.use_shared_login:
                shared = login_recovery.selected(self.db_path, self.shop)
                if self.source is not None and (
                    shared is None
                    or shared.instance_id != self.source["instance_id"]
                    or shared.uid != self.source["operator_uid"]
                ):
                    self.reject("采集期间共享登录绑定已变化或与店铺授权冲突")
                listed = (login_recovery.operator(shared) or {}) if shared else {}
            else:
                listed = auth._live_list(self.env)
            current = listed.get("current") or {}
            identity = auth._account_identity(current)
            if not current.get("loggedIn") or any(identity[key] != value for key, value in self.bridge_identity.items()):
                self.reject("采集期间取数桥登录账号已变化")
            binding = str(listed.get("browser_binding") or "")
            if self.source is not None and binding != self.source["instance_id"]:
                self.reject("采集期间取数桥实例已变化或未确认")
            elif binding and binding != self.env.get("TB_BROWSER"):
                self.reject("采集期间取数桥实例已变化")
        if self.source is None:
            uids = tuple(u for u in (self.profile.get("main_user_id"), self.bridge_identity.get("uid")) if u)
            try:
                _check_legacy_buyer_conflict(self.db_path, instance_id=self.env.get("TB_BROWSER") or "", uids=uids)
            except ValueError as exc:
                self.reject(str(exc))
        self.remote_rechecked = True
        self.remote_verified_seq = self.request_seq

    def verify(self, payload=None, *, check_remote: bool = False, after_request: bool = False) -> None:
        if self.invalid:
            self.reject(self.invalid)
        if self.shop is not None and self._source_evidence() != self.source_snapshot:
            self.reject("采集期间店铺授权已变更或被禁用")
        if self.source is not None:
            try:
                _check_source_safety(self.db_path, self.source)
            except ValueError as exc:
                self.reject(str(exc))
        if self.env is None:
            return
        if self.local_evidence() != self.settings:
            self.reject("采集期间账号配置、浏览器实例或 profile 已变化")
        if after_request:
            self.request_seq += 1
        uid = (self.source["shop_uid"] if self.source is not None else self.profile.get("main_user_id")) or self.bridge_identity.get("uid")
        title = self.profile.get("shop_title")
        has_uid_evidence = False
        for obj in (payload, payload.get("data") if isinstance(payload, dict) else None):
            if isinstance(obj, dict):
                raw_observed = obj.get("mainUserId") or obj.get("runAsUserId") or obj.get("shopUid")
                observed = str(raw_observed).strip() if raw_observed is not None else ""
                if uid and observed:
                    if observed != uid:
                        self.reject("平台响应中的店铺 UID 与本次采集不符")
                    has_uid_evidence = True
                if title and obj.get("runAsShopTitle") and str(obj["runAsShopTitle"]).strip() != title:
                    self.reject("平台响应中的店铺名称与本次采集不符")
        if self.source is not None:
            need_remote = (
                (check_remote and self.remote_verified_seq < self.request_seq)
                or (after_request and not has_uid_evidence)
            )
            if need_remote:
                self._recheck_remote()
        elif check_remote and not self.remote_rechecked:
            self._recheck_remote()


def _collection_operation(func=None, *, background: bool = False):
    if func is None:
        return lambda wrapped: _collection_operation(wrapped, background=background)

    @wraps(func)
    def run(db_path=DEFAULT_DB, *args, **kwargs):
        path = Path(db_path).expanduser().resolve()
        with collection_lock(path):
            previous = getattr(_collection, "session", None)
            if previous is not None and previous.db_path == path:
                return func(path, *args, **kwargs)
            with write_connection(path, background=background) as conn:
                ensure_miao_schema(conn)
            session = _CollectionSession(path)
            _collection.session = session
            token = collection_check.set(kwargs.get("cancel_check"))
            try:
                return func(path, *args, **kwargs)
            except TaskCancelled as exc:
                if session.run_id:
                    try:
                        with write_connection(path, background=background) as conn, conn:
                            conn.execute(
                                "UPDATE sync_runs SET status='error',finished_at=?,summary=?,log_text=? "
                                "WHERE run_id=? AND status='running'",
                                (datetime.now(CN).isoformat(timespec="seconds"), exc.marker,
                                 "\n".join(getattr(session, "cancel_logs", ())), session.run_id),
                            )
                    finally:
                        recover_interrupted_runs(path, run_id=session.run_id)
                raise
            except BaseException:
                if session.run_id:
                    recover_interrupted_runs(path, run_id=session.run_id)
                raise
            finally:
                collection_check.reset(token)
                _collection.session = previous

    return run


def _collection_shop(db_path: Path, explicit: str | None = None) -> str:
    return _resolve_collection_shop(_collection.session, explicit)


def submission_shop(db_path: Path, explicit: str | None = None) -> str:
    return _resolve_collection_shop(_CollectionSession(db_path), explicit)


def _resolve_collection_shop(session: _CollectionSession, explicit: str | None) -> str:
    db_path = session.db_path
    if session.shop is not None:
        if explicit and explicit != session.shop:
            session.reject("同一次采集不能切换店铺")
        return session.shop
    if explicit:
        source = _get_shop_source(db_path, explicit)
        if source is not None:
            session._bind_source(source, explicit)
            session.shop = explicit
            return explicit
    cfg = auth.get_auth_config(db_path)
    shops = _known_shops(db_path)
    if cfg["shop_uid"] and cfg["shop"]:
        if explicit and explicit != cfg["shop"]:
            session.reject("请求店铺与已绑定账号不符")
        shop = cfg["shop"]
        source = _get_shop_source(db_path, shop)
        if source is not None:
            session._bind_source(source, shop)
            session.shop = shop
            return shop
    else:
        if len(shops) > 1 or (shops and explicit and explicit not in shops):
            session.reject("请先配置当前账号绑定的 shop 和 shop_uid，再采集该店铺")
        if cfg["shop"] and shops and cfg["shop"] not in shops:
            session.reject("配置店铺与本地店铺不符，请核验 shop 和 shop_uid")
        shop = explicit or next(iter(shops), cfg["shop"] or "默认店铺")
        source = _get_shop_source(db_path, shop)
        if source is not None:
            session._bind_source(source, shop)
            session.shop = shop
            return shop
        session.require_shop_title = not shops and shop != "默认店铺"
    session.shop = shop
    return shop


def _safe_diagnostic(text: str) -> str:
    text = DIAGNOSTIC_URL_RE.sub(r"\1", text)
    text = DIAGNOSTIC_HEADER_RE.sub("[请求头已隐藏]", text)
    return DIAGNOSTIC_SECRET_RE.sub(r"\1[已隐藏]", text)[:240]


def _failure_category(platform: str, detail: str, code: int) -> str:
    if RISK_RE.search(detail.replace("避免触发风控", "").replace("阶段：风控检查", "")):
        return "risk"
    if LOGIN_RE.search(detail) or (platform == "sycm" and re.search(r"\bcode\s*=\s*5810\b", detail)):
        return "login"
    if PLATFORM_UNAVAILABLE_RE.search(detail):
        return "unavailable"
    if BRIDGE_RE.search(detail):
        return "bridge"
    if TRANSIENT_NET_RE.search(detail):
        return "network"
    if code == 2:
        return "login"
    if code == 3:
        return "risk"
    if DATA_ERROR_RE.search(detail):
        return "response"
    if "阶段：平台返回" in detail or "业务失败" in detail:
        return "platform"
    return "unknown"


def _record_collection_failure(
    log: Callable[[str], None],
    failures: list[dict[str, str]],
    platform: str,
    target: str,
    exc: Exception,
) -> None:
    if isinstance(exc, login_recovery.Paused):
        raise exc
    if isinstance(exc, CollectionError):
        category, endpoint, detail = exc.category, exc.endpoint, exc.detail
    elif isinstance(exc, (market_rank.MarketRankTimeoutError, TimeoutError, subprocess.TimeoutExpired)) \
            or market_rank.is_timeout_error(exc):
        category, endpoint, detail = "timeout", "", _safe_diagnostic(str(exc) or "采集超时")
    else:
        category = "response" if DATA_ERROR_RE.search(str(exc)) else "unknown"
        endpoint, detail = "", _safe_diagnostic(str(exc))
    failures.append({"platform": platform, "category": category, "endpoint": endpoint, "detail": detail})
    context = " · ".join(filter(None, (PLATFORM_LABELS[platform], FAILURE_LABELS[category], endpoint)))
    log(f"{target} 失败：{context}：{detail}")

# 探明边界的原子采集能力注册表
CAPABILITIES: dict[str, dict[str, Any]] = {
    "sycm.item_overview": {
        "id": "sycm.item_overview",
        "name": "单品实时总览",
        "platform": "sycm",
        "channel": "纯 API 直调",
        "scope": "per_item",
        "est_seconds": 1.5,
        "dataset": "sycm.live_item_overview",
        "fields": "访客(itmUv)、支付人数(payByrCnt)、加购(itemCartCnt)、收藏(itemCltByrCnt)、支付额、浏览PV、转化率、较昨日同时段对比",
        "boundary": "当日累计快照；无需打开浏览器页面；支持任意在售/仓库中单品 ID。",
    },
    "sycm.item_flow": {
        "id": "sycm.item_flow",
        "name": "单品实时流量来源树（含手淘搜索-商品及其他）",
        "platform": "sycm",
        "channel": "纯 API 直调",
        "scope": "per_item",
        "est_seconds": 1.5,
        "dataset": "sycm.live_item_flow",
        "fields": "一/二/三级无线端来源（手淘搜索-商品及其他、短视频、手淘推荐、人群推广、关键词推广等）的 UV、占比、成交人数、支付额、转化率",
        "boundary": "仅无线端 (device=2) 当日累计；对应旧版商品360流量来源实时接口 /flow/v6/live/item/source/v3.json。",
    },
    "sycm.item_trend": {
        "id": "sycm.item_trend",
        "name": "单品官方 24 小时真分时趋势",
        "platform": "sycm",
        "channel": "纯 API 直调",
        "scope": "per_item",
        "est_seconds": 1.5,
        "dataset": "sycm.live_item_trend",
        "fields": "今日 0~23 时与昨日同小时官方真分时数据（每小时真实去重 UV、PV、支付额、支付人数、加购、收藏、转化率）",
        "boundary": "接口 /cc/live/item/sale/trend.json，当前未结束小时为实时滚动值。",
    },
    "sycm.item_sku_live": {
        "id": "sycm.item_sku_live",
        "name": "单品 SKU 实时销量与库存",
        "platform": "sycm",
        "channel": "纯 API 直调",
        "scope": "per_item",
        "est_seconds": 1.5,
        "dataset": "sycm.live_item_sku",
        "fields": "各 SKU 加购件数、支付金额、支付件数、支付买家数、现有库存、售罄率、可售天数",
        "boundary": "对应 /cc/live/v2/item/sale/sku/list.json，实时库存快照。",
    },
    "alimama.live_campaigns": {
        "id": "alimama.live_campaigns",
        "name": "万相台当日计划实时表现",
        "platform": "alimama",
        "channel": "纯 API 直调",
        "scope": "shop",
        "est_seconds": 2.0,
        "dataset": "alimama.live_campaigns",
        "fields": "全店直通车(关键词推广)、人群推广、全站推广的花费、展现、点击、直接成交笔数(alipayDirNum)、加购(cartInshopNum)、宝贝收藏(itemColInshopNum)、归因成交/ROI",
        "boundary": "全店仅需 1 次请求；通过 promo_units 映射到单条关注链接；未开启的全站推广无行不填 0。",
    },
    "alimama.campaign_status": {
        "id": "alimama.campaign_status",
        "name": "万相台计划开关状态与日预算",
        "platform": "alimama",
        "channel": "纯 API 直调",
        "scope": "shop",
        "est_seconds": 2.5,
        "dataset": "alimama.campaign_status",
        "fields": "关键词/人群/全站三类场景下全部计划的当前开关状态（start/pause/end）与日预算",
        "boundary": "每小时随小时报同步刷新，保证「投流」页展示最新开启状态与日预算。",
    },
    "alimama.promo_units": {
        "id": "alimama.promo_units",
        "name": "万相台推广单元与商品映射刷新",
        "platform": "alimama",
        "channel": "纯 API 直调",
        "scope": "shop",
        "est_seconds": 2.5,
        "dataset": "alimama.promo_units",
        "fields": "计划 ID ↔ 单元 ID ↔ 商品 ID 关联关系（支持直通车/人群/全站新开计划自动归属到单条链接）",
        "boundary": "随小时报自动刷新，新开计划当小时即可归属到对应关注商品。",
    },
    "sycm.market_rank_live": {
        "id": "sycm.market_rank_live",
        "name": "市场排行（实时）",
        "platform": "sycm",
        "channel": "纯 API 直调",
        "scope": "per_item",
        "est_seconds": 2.0,
        "dataset": "sycm.live_market_rank",
        "description": "生意参谋「市场 → 市场排行」实时类目交易总量榜 Top 300 中的商品排名（cateRankId）、支付买家数、UV、更新时间",
        "fields": "商品所属叶子类目实时交易总量榜 Top 300 的排名(cateRankId)、支付买家数(payByrCnt)、访客(uv)、榜单更新时间",
        "boundary": "市场普惠版实时类目交易总量榜（不限价格·全部店铺·Top 300）；按商品所属叶子类目查询，类目未授权标记 not_authorized，超时明确标记 timeout。",
    },
}


def list_capabilities() -> list[dict[str, Any]]:
    return list(CAPABILITIES.values())


def _tb_launcher(platform: str) -> Path:
    base = SYCM_ROOT if platform == "sycm" else ALIMAMA_ROOT
    script = base / "scripts" / ("tb.cmd" if os.name == "nt" else "tb.sh")
    if not script.is_file():
        raise FileNotFoundError(f"未找到 {platform} 底层取数入口：{script}")
    return script


def _tb_env(db_path: Path = DEFAULT_DB) -> dict[str, str]:
    return build_tb_env(db_path)


def _platform_message(payload: dict) -> str:
    info = payload.get("info")
    info = info if isinstance(info, dict) else {}
    return " ".join(str(x) for x in (payload.get("message"), payload.get("msg"), info.get("message")) if x)


def _is_punish_payload(payload: dict) -> bool:
    """Detect Taobao/Alibaba Baxia TMD slider-verification intercept payloads."""
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    for container in (payload, data):
        if container.get("rgv587_flag"):
            return True
        for k in ("url", "redirect", "redirectUrl"):
            val = container.get(k)
            if isinstance(val, str) and ("_____tmd_____" in val or "/punish" in val.lower()):
                return True
    return False


def _num(v: Any) -> float | None:
    if isinstance(v, dict):
        v = v.get("value")
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).strip())
    except ValueError:
        return None


def _previous_batch_state(dataset: str, previous: tuple) -> tuple[int, bool, bool]:
    """Return (row_count, resists_degraded_refresh, resists_empty_refresh)."""
    prev_status, row_count, source_count, note = previous
    prev_status = str(prev_status or "")
    row_count = int(row_count or 0)
    if dataset in ("sycm.daily_items", "alimama.campaigns"):
        coverage = daily_batch_coverage(dataset, prev_status, row_count, source_count, note)
        strong = coverage in ("complete", "empty", "legacy")
        rows_valid = row_count > 0 and prev_status in ("matched_count", "returned")
        return row_count, strong or rows_valid, strong and (row_count > 0 or coverage == "empty")
    if dataset in ("sycm.daily_item_flow", "alimama.promo_units", "sycm.daily_market_rank"):
        strong = prev_status in ("matched_count", "returned", "empty")
        return row_count, strong or row_count > 0, strong and (row_count > 0 or prev_status == "empty")
    return row_count, False, False


def _should_preserve_batch(dataset: str, status: str, row_count: int, previous: tuple | None) -> bool:
    """Never replace already valid rows with an empty or degraded refresh."""
    if previous is None or dataset not in (
        "sycm.daily_items", "alimama.campaigns", "sycm.daily_item_flow", "alimama.promo_units",
        "sycm.daily_market_rank",
    ):
        return False
    previous_rows, resists_degraded, resists_empty = _previous_batch_state(dataset, previous)
    if status in ("partial", "missing", "error"):
        return resists_degraded
    if row_count == 0 and status in ("empty", "returned", "matched_count"):
        return resists_empty and previous_rows > 0
    return False


@contextmanager
def _batch_transaction(conn: sqlite3.Connection):
    """Commit standalone writes; nest as a savepoint inside an outer transaction."""
    if conn.in_transaction:
        name = f"miao_batch_{uuid.uuid4().hex[:12]}"
        conn.execute(f"SAVEPOINT {name}")
        try:
            yield
        except BaseException:
            try:
                conn.execute(f"ROLLBACK TO SAVEPOINT {name}")
                conn.execute(f"RELEASE SAVEPOINT {name}")
            except sqlite3.Error:
                pass
            raise
        else:
            conn.execute(f"RELEASE SAVEPOINT {name}")
    else:
        with immediate_transaction(conn):
            yield


def _save_wh_batch(
    conn: sqlite3.Connection,
    shop: str,
    dataset: str,
    report_date: str,
    scope: str,
    observed_at: str,
    rows: list[tuple[str, str, dict, dict[str, Any]]],
    *,
    status: str = "matched_count",
    note: str = "",
    source_count: int | None = -1,
    expected_count: int | None = None,
    failed_items: list[str] | None = None,
    replace_scope: bool = False,
) -> bool:
    session = getattr(_collection, "session", None)
    if session is not None:
        if shop != session.shop:
            session.reject("写入店铺与本次采集不符")
        if rows or status not in ("error", "missing"):
            session.verify(check_remote=True)
    check_cancel()
    # Deduplicate by entity_id (keep latest entry) so repeated platform rows never trigger UNIQUE error
    dedup: dict[str, tuple[str, str, dict, dict[str, Any]]] = {}
    for item in rows:
        dedup[str(item[0])] = item
    clean_rows = list(dedup.values())
    row_count = sum(not row[2].get("empty_response") for row in clean_rows)
    encoded_failures = json.dumps(failed_items, ensure_ascii=False) if failed_items is not None else None
    daily_counted = dataset in ("sycm.daily_items", "alimama.campaigns")
    daily_flow = dataset == "sycm.daily_item_flow"
    row_records = []
    metric_records = []
    for entity_id, title, attrs, metrics in clean_rows:
        key = (shop, dataset, report_date, scope, entity_id)
        row_records.append((*key, title, json.dumps(attrs, ensure_ascii=False)))
        for metric, value in metrics.items():
            numeric = _num(value)
            if numeric is not None:
                cycle = value.get("cycleCrc") if isinstance(value, dict) else None
                metric_records.append((*key, metric, numeric, _num(cycle), None, None))
    check_cancel()
    with _batch_transaction(conn):
        if (dataset in ("sycm.daily_items", "alimama.campaigns", "sycm.daily_item_flow", "alimama.promo_units",
                        "sycm.daily_market_rank")
                and (status in ("partial", "missing", "error") or row_count == 0)):
            previous = conn.execute(
                "SELECT status, row_count, source_count, note FROM warehouse_batch "
                "WHERE shop=? AND dataset=? AND report_date=? AND scope=?",
                (shop, dataset, report_date, scope),
            ).fetchone()
            if previous and _should_preserve_batch(dataset, status, row_count, tuple(previous)):
                return False
        where = "shop=? AND dataset=? AND scope=?"
        params = (shop, dataset, scope)
        if not replace_scope:
            where += " AND report_date=?"
            params += (report_date,)
        for table in ("warehouse_metric", "warehouse_row", "warehouse_batch"):
            conn.execute(f"DELETE FROM {table} WHERE {where}", params)
        conn.execute(
            """
            INSERT INTO warehouse_batch(
                shop, dataset, report_date, observed_at, scope, row_count, source_count, status, note,
                expected_count, failed_items_json
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
            """,
            (shop, dataset, report_date, observed_at, scope, row_count,
             row_count if source_count == -1 else source_count, status, note, expected_count, encoded_failures),
        )
        conn.executemany("INSERT INTO warehouse_row VALUES(?,?,?,?,?,?,?)", row_records)
        conn.executemany("INSERT INTO warehouse_metric VALUES(?,?,?,?,?,?,?,?,?,?)", metric_records)
        check_cancel()
    check_cancel()
    return True


def _save_item_batch(conn, shop, dataset, day, scope, stamp, rows, targets, failed, *, note, unit):
    expected_count = len(targets)
    if not failed:
        status = "matched_count" if any(not row[2].get("empty_response") for row in rows) else "empty"
    elif len(failed) == expected_count and not rows:
        status = "error"
    else:
        status = "partial"
    _save_wh_batch(
        conn, shop, dataset, day, scope, stamp, rows, status=status,
        note=f"{note}；预期数单位：商品；行数单位：{unit}",
        expected_count=expected_count, failed_items=failed,
    )


def _call_json_cli(
    platform: str,
    argv_tail: list[str],
    *,
    db_path: Path | None = None,
    timeout: int = 60,
    out_file: Path | None = None,
    max_retries: int = 2,
    retry_delay: float = 5.0,
    on_retry: Callable[[int, int, str], None] | None = None,
) -> dict | list:
    check_cancel()
    checked_at = datetime.now(CN).isoformat()
    effective_db = db_path or DEFAULT_DB
    session = getattr(_collection, "session", None)
    endpoint = argv_tail[1].split("?", 1)[0] if argv_tail and argv_tail[0] == "api" and len(argv_tail) > 1 else (argv_tail[0] if argv_tail else "")
    mgr = managed_browser.get_manager()
    def _should_record_auth() -> bool:
        if db_path is None:
            return False
        if session is not None and session.source is not None:
            return auth.get_auth_config(effective_db).get("shop") == session.shop
        return True

    try:
        with collection_lock(effective_db):
            if session is not None and session.db_path == effective_db.expanduser().resolve():
                env = session.freeze()
                if session.source is not None:
                    session.verify()
            else:
                wake = mgr.ensure_ready_for_collection(effective_db)
                if not wake.get("ready"):
                    raise CollectionError(platform, "bridge", endpoint, str(wake.get("error") or "专用后台浏览器未就绪"))
                env = _tb_env(effective_db)
            def request():
                return _run_json_cli(
                    platform, argv_tail, dict(env), timeout=timeout, out_file=out_file,
                    max_retries=max_retries, retry_delay=retry_delay, on_retry=on_retry,
                )
            autofill_recovered = False
            if session is not None and session.source is not None and not session.use_shared_login:
                payload = request()
            else:
                try:
                    payload = login_recovery.run(effective_db, session.shop if session else None, platform,
                                                 request, CollectionError, check_cancel)
                except CollectionError as exc:
                    can_autofill = (
                        exc.category == "login"
                        and (session is None or session.source is None or session.uses_managed_browser)
                        and hasattr(mgr, "attempt_autofill_relogin")
                    )
                    if not can_autofill:
                        raise
                    # Defer vault snapshot save until after session.verify confirms shop identity.
                    relogin = mgr.attempt_autofill_relogin(effective_db, save_vault=(session is None))
                    if not isinstance(relogin, dict) or not relogin.get("ok"):
                        raise
                    autofill_recovered = True
                    payload = request()
            check_cancel()
            if session is not None:
                session.verify(payload, after_request=True)
                if autofill_recovered and hasattr(mgr, "save_vault_snapshot"):
                    try:
                        mgr.save_vault_snapshot(effective_db)
                    except Exception:
                        pass
    except CollectionError as exc:
        if _should_record_auth():
            record_collection_auth(db_path, platform, exc.category, checked_at)
        raise
    finally:
        if session is None or session.source is None or session.uses_managed_browser:
            mgr.mark_activity()
    if _should_record_auth():
        info = payload if isinstance(payload, dict) else {}
        code = info.get("code")
        if info.get("success") is not False and code in (None, 0, "0", 200, "200"):
            record_collection_auth(db_path, platform, "ok", checked_at)
    return payload


def _run_json_cli(
    platform: str,
    argv_tail: list[str],
    env: dict[str, str],
    *,
    timeout: int,
    out_file: Path | None,
    max_retries: int,
    retry_delay: float,
    on_retry: Callable[[int, int, str], None] | None,
) -> dict | list:
    endpoint = argv_tail[1].split("?", 1)[0] if argv_tail[0] == "api" else argv_tail[0]
    try:
        launcher = _tb_launcher(platform)
    except FileNotFoundError as exc:
        raise CollectionError(platform, "unknown", endpoint, str(exc)) from None
    base = SYCM_ROOT if platform == "sycm" else ALIMAMA_ROOT
    tb_args = [platform, *argv_tail]
    if out_file is not None:
        tb_args.extend(["--out", str(out_file)])
    cmd, run_env, extra_kwargs = build_tb_subprocess_spec(base, launcher, tb_args, env)

    proc = None
    for attempt in range(max_retries + 1):
        check_cancel()
        try:
            if out_file is not None:
                out_file.unlink(missing_ok=True)
            proc = subprocess.run(
                cmd,
                cwd=str(base),
                env=run_env,
                capture_output=True,
                timeout=timeout,
                check=False,
                **extra_kwargs,
            )
        except subprocess.TimeoutExpired:
            check_cancel()
            if attempt < max_retries:
                if on_retry is not None:
                    on_retry(attempt + 1, max_retries, f"命令超时（>{timeout}s）")
                interruptible_wait(retry_delay)
                continue
            raise CollectionError(platform, "timeout", endpoint, f"命令执行超过 {timeout} 秒") from None
        except OSError as exc:
            raise CollectionError(platform, "unknown", endpoint, f"无法启动取数命令：{exc.strerror}") from None

        check_cancel()
        if proc.returncode != 0:
            error_output = decode_subprocess_output(proc.stderr).strip()
            if endpoint == "item-title-export" and "invalid choice: 'item-title-export'" in error_output:
                raise CollectionError(platform, "response", endpoint, "请更新 sycm-cli 至支持商品搜索词导出的版本")
            stdout = decode_subprocess_output(proc.stdout).strip()
            if not error_output and not stdout.startswith(("{", "[", "<")):
                error_output = stdout
            lines = error_output.splitlines()
            error_start = next((i for i, line in enumerate(lines) if line.lstrip().startswith("✗")), None)
            if error_start is not None:
                lines = lines[error_start:]
            lines = [line.strip().removeprefix("✗ ") for line in lines if not line.strip().startswith("建议：")]
            diagnostic = " | ".join(lines)
            category = _failure_category(platform, diagnostic, proc.returncode)
            reported_endpoint = re.search(r"接口：(?:[\w-]+ )?(/[\w./-]+)", diagnostic)
            failure_endpoint = reported_endpoint.group(1) if reported_endpoint else endpoint
            reason = " | ".join(line for line in lines if not line.startswith("接口："))
            if re.search(r"no current window", diagnostic, re.I):
                reason = "浏览器所有窗口均已关闭（Error: No current window），请保持至少一个 Chrome/Edge 窗口打开后重试"
            reason = reason or f"取数命令退出码 {proc.returncode}"
            if category == "network" and attempt < max_retries:
                if on_retry is not None:
                    on_retry(attempt + 1, max_retries, _safe_diagnostic(reason))
                interruptible_wait(retry_delay)
                continue
            raise CollectionError(platform, category, failure_endpoint, reason)
        break

    assert proc is not None
    if out_file is not None:
        if not out_file.is_file():
            raise CollectionError(platform, "response", endpoint, "未生成输出文件")
        try:
            raw = out_file.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            raise CollectionError(platform, "response", endpoint, "输出文件不是有效的 UTF-8") from None
    else:
        raw = decode_subprocess_output(proc.stdout)
        idx = min([i for i in (raw.find("{"), raw.find("[")) if i >= 0], default=-1)
        if idx < 0:
            raise CollectionError(platform, "response", endpoint, "输出不含 JSON")
        raw = raw[idx:]
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise CollectionError(platform, "response", endpoint, f"JSON 格式异常（第 {exc.lineno} 行）") from None
    if not isinstance(payload, (dict, list)):
        raise CollectionError(platform, "response", endpoint, "JSON 根节点应为对象或列表")
    if isinstance(payload, dict):
        message = _platform_message(payload)
        if _is_punish_payload(payload):
            site = "生意参谋" if platform == "sycm" else "万相台"
            raise CollectionError(
                platform,
                "risk",
                endpoint,
                f"触发平台滑块验证（_____tmd_____/punish），请在 Chrome/Edge 打开{site}完成滑块验证后重试",
            )
        if RISK_RE.search(message):
            raise CollectionError(platform, "risk", endpoint, message)
        if platform == "sycm" and str(payload.get("code")) == "5810":
            raise CollectionError(platform, "login", endpoint, "平台要求重新登录（code=5810）")
        if LOGIN_RE.search(message):
            raise CollectionError(platform, "login", endpoint, message)
    return payload


def _known_shops(db_path: Path) -> set[str]:
    shops = set()
    if db_path.is_file():
        with read_connection(db_path) as conn:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for table, column in (("watched_items", "shop"), ("warehouse_batch", "shop"), ("live_item_batch", "shop_name")):
                if table in tables:
                    shops.update(str(r[0]) for r in conn.execute(f"SELECT DISTINCT {column} FROM {table}") if r[0])
    return shops


def _infer_shop(db_path: Path, explicit: str | None = None) -> str:
    if explicit:
        return explicit
    shops = _known_shops(db_path)
    if len(shops) > 1:
        configured = auth.get_auth_config(db_path).get("shop")
        if configured not in shops:
            raise ValueError("数据库含多个店铺，请指定 shop")
        return configured
    return next(iter(shops), "默认店铺")


def _normalize_img_url(url: str | None) -> str:
    u = str(url or "").strip()
    if u.startswith("//"):
        return "https:" + u
    return u


def _collect_item_dicts(obj: Any, depth: int = 0) -> list[dict[str, Any]]:
    if depth > 4 or obj is None:
        return []
    if isinstance(obj, list):
        found: list[dict[str, Any]] = []
        for el in obj:
            if isinstance(el, dict) and (el.get("itemId") is not None or el.get("id") is not None):
                found.append(el)
            elif isinstance(el, (dict, list)):
                found.extend(_collect_item_dicts(el, depth + 1))
        return found
    if isinstance(obj, dict):
        if obj.get("itemId") is not None or obj.get("id") is not None:
            return [obj]
        found = []
        for v in obj.values():
            if isinstance(v, (dict, list)):
                found.extend(_collect_item_dicts(v, depth + 1))
        return found
    return []


def _extract_sycm_search_rows(payload: Any) -> list[dict[str, Any]]:
    endpoint = "/cc/common/item/search.json"
    if isinstance(payload, list):
        return _collect_item_dicts(payload)
    if not isinstance(payload, dict):
        raise CollectionError("sycm", "response", endpoint, "接口返回格式异常（预期对象或列表）")
    code = payload.get("code")
    if code not in (None, 0, "0", 200, "200"):
        msg = _platform_message(payload) or f"平台返回 code={code}"
        category = _failure_category("sycm", msg, 1)
        if category == "unknown":
            category = "platform"
        raise CollectionError("sycm", category, endpoint, msg)

    raw_data = payload.get("data")
    if isinstance(raw_data, str):
        text = raw_data.strip()
        if text.startswith(("[", "{")):
            try:
                raw_data = json.loads(text)
            except json.JSONDecodeError:
                raise CollectionError("sycm", "response", endpoint, f"返回数据格式异常：{text[:80]}") from None
        else:
            category = _failure_category("sycm", text, 1)
            if category == "unknown":
                category = "response"
            raise CollectionError("sycm", category, endpoint, text or "返回数据为空")

    if isinstance(raw_data, list):
        return _collect_item_dicts(raw_data)
    if isinstance(raw_data, dict):
        if not raw_data:
            return []
        found = _collect_item_dicts(raw_data)
        if found:
            return found
        # Non-empty dict with no item objects: surface actual keys/message instead of silently returning []
        keys = ",".join(str(k) for k in list(raw_data.keys())[:6])
        hint_msg = _platform_message(raw_data) or str(raw_data.get("errorMsg") or raw_data.get("url") or "").strip()
        detail = f"返回非列表对象（keys=[{keys}]）" + (f"：{hint_msg[:120]}" if hint_msg else "")
        category = _failure_category("sycm", detail, 1)
        if category == "unknown":
            category = "response"
        raise CollectionError("sycm", category, endpoint, detail)
    return []


def _has_metric_value(value: Any) -> bool:
    if isinstance(value, dict):
        if "value" in value:
            value = value.get("value")
        else:
            return any(_has_metric_value(v) for v in value.values())
    if isinstance(value, list):
        return any(_has_metric_value(v) for v in value)
    if value is None or isinstance(value, bool):
        return False
    if isinstance(value, str):
        return bool(value.strip())
    return True


def _overview_confirms_item(ov: Any, item_id: str) -> bool:
    """Require explicit item evidence from overview.json; bare code=0 empty responses do not prove ownership."""
    if not isinstance(ov, dict) or ov.get("success") is False or ov.get("code") not in (0, "0"):
        return False
    outer = ov.get("data")
    if not isinstance(outer, dict) or not outer:
        return False
    inner = outer.get("data") if isinstance(outer.get("data"), dict) else None
    matched_id = False
    for container in (outer, inner):
        if not isinstance(container, dict):
            continue
        for key in ("itemId", "id"):
            val = container.get(key)
            if isinstance(val, dict):
                val = val.get("value")
            if val is not None and str(val).strip():
                if str(val).strip() != item_id:
                    return False
                matched_id = True
        item_obj = container.get("item")
        if isinstance(item_obj, dict):
            val = item_obj.get("itemId") or item_obj.get("id")
            if val is not None and str(val).strip():
                if str(val).strip() != item_id:
                    return False
                matched_id = True
    if matched_id:
        return True
    if isinstance(inner, dict):
        return any(
            _has_metric_value(v)
            for k, v in inner.items()
            if k not in ("empty", "message", "msg", "errorMsg", "updateTime")
        )
    return False


def _verify_item_via_sycm(db_path: Path, item_id: str) -> dict[str, Any] | None:
    """Call /cc/common/item/search.json to verify item_id and fetch title + main image URL.

    Falls back to /cc/live/item/sale/overview.json if search.json returns empty (e.g. brand-new or
    warehouse items not yet indexed in SYCM search). Requires explicit item evidence in the response.
    """
    payload = _call_json_cli(
        "sycm",
        [
            "api",
            "/cc/common/item/search.json",
            "--param",
            f"keyword={item_id}",
            "--referer",
            "https://sycm.taobao.com/cc/item_archives",
        ],
        db_path=db_path,
        timeout=25,
    )
    for r in _extract_sycm_search_rows(payload):
        rid = str(r.get("itemId") or r.get("id") or "").strip()
        if rid == item_id:
            return {
                "item_id": rid,
                "title": str(r.get("title") or "").strip(),
                "pict_url": _normalize_img_url(r.get("pictUrl") or r.get("pict_url")),
                "price": r.get("price"),
                "stock": r.get("stockCnt"),
            }

    # Fallback: check whether SYCM returns explicit item evidence under the current shop via live overview
    day = datetime.now(CN).date().isoformat()
    try:
        ov = _call_json_cli(
            "sycm",
            [
                "api",
                "/cc/live/item/sale/overview.json",
                "--param",
                f"itemId={item_id}",
                "--param",
                "device=0",
                "--param",
                "dateType=today",
                "--param",
                f"dateRange={day}|{day}",
            ],
            db_path=db_path,
            timeout=20,
            max_retries=0,
        )
        if _overview_confirms_item(ov, item_id):
            return {
                "item_id": item_id,
                "title": item_id,
                "pict_url": "",
                "price": None,
                "stock": None,
            }
    except (TaskCancelled, login_recovery.Paused):
        raise
    except CollectionError as exc:
        session = getattr(_collection, "session", None)
        if (session is not None and session.invalid) or exc.category in ("login", "bridge", "risk"):
            raise
    except Exception:
        pass
    return None


@_collection_operation
def watch_add(
    db_path: Path,
    shop: str | None,
    item_id: str,
    alias: str = "",
    *,
    verify_live: bool = True,
) -> dict[str, str]:
    iid = item_id.strip()
    if not iid.isascii() or not iid.isdigit():
        raise ValueError(f"商品 ID 必须为纯数字：{item_id}")
    explicit_shop = shop.strip() if isinstance(shop, str) else ""
    active_shop = _collection_shop(db_path, shop) if verify_live else _infer_shop(db_path, shop)
    now = datetime.now(CN).isoformat(timespec="seconds")
    title = ""
    pict_url = ""
    verified_by = "local_catalog"
    catalog_hit = False

    with write_connection(db_path) as conn:
        ensure_miao_schema(conn)
        try:
            r = conn.execute("SELECT title FROM latest_qn_catalog WHERE shop=? AND item_id=?", (active_shop, iid)).fetchone()
            if r is not None:
                catalog_hit = True
                if r[0]:
                    title = str(r[0])
        except sqlite3.OperationalError:
            pass
        try:
            wr = conn.execute("SELECT pict_url FROM watched_items WHERE shop=? AND item_id=?", (active_shop, iid)).fetchone()
            if wr and wr[0]:
                pict_url = str(wr[0])
        except sqlite3.OperationalError:
            pass

    # A caller that explicitly names the shop may add an item already present in
    # that same shop's trusted local catalog without touching the online bridge.
    # Keep the normal shop/binding resolution above intact so this cannot bypass
    # a configured tenant boundary or read another shop's catalog row.
    # 已指定采集账号的店铺仍需沿用原有的在线身份核验流程。
    offline_catalog = bool(
        verify_live and explicit_shop and active_shop == explicit_shop and catalog_hit
        and _collection.session.source is None
    )
    if verify_live and not offline_catalog and (not title or not pict_url):
        try:
            found = _verify_item_via_sycm(db_path, iid)
        except (TaskCancelled, login_recovery.Paused):
            raise
        except CollectionError as exc:
            session = getattr(_collection, "session", None)
            if session is not None and session.invalid:
                raise
            if not title:
                raise ValueError(f"本地主档未找到商品 {iid}，现场校验接口调用失败：{exc}") from None
            found = None
        except Exception as exc:
            if not title:
                raise ValueError(f"本地主档未找到商品 {iid}，现场校验接口调用失败：{exc}") from None
            found = None
        if not title and not found:
            raise ValueError(f"未在当前生意参谋登录店铺找到商品 ID：{iid}（请核对商品 ID 是否正确，以及浏览器当前登录的是否为该商品所属店铺）。")
        if found:
            if found["title"]:
                title = found["title"]
            if found["pict_url"]:
                pict_url = found["pict_url"]
            verified_by = "sycm_live_api"
    elif not title and not offline_catalog:
        raise ValueError(f"本地商品主档中未找到商品 ID：{iid}")

    _collection.session.verify(check_remote=True)
    with write_connection(db_path) as conn:
        ensure_miao_schema(conn)
        with conn:
            conn.execute(
                """
                INSERT INTO watched_items(shop, item_id, alias, title, pict_url, enabled, added_at, sort_order)
                VALUES(?, ?, ?, ?, ?, 1, ?,
                       (SELECT COALESCE(MAX(sort_order) + 1, 0) FROM watched_items WHERE shop=?))
                ON CONFLICT(shop, item_id) DO UPDATE SET
                  alias = CASE WHEN excluded.alias != '' THEN excluded.alias ELSE watched_items.alias END,
                  title = CASE WHEN excluded.title != '' THEN excluded.title ELSE watched_items.title END,
                  pict_url = CASE WHEN excluded.pict_url != '' THEN excluded.pict_url ELSE watched_items.pict_url END,
                  enabled = 1
                """,
                (active_shop, iid, alias.strip(), title, pict_url, now, active_shop),
            )
    return {
        "shop": active_shop,
        "item_id": iid,
        "alias": alias.strip(),
        "title": title or iid,
        "pict_url": pict_url,
        "verified_by": verified_by,
        "added_at": now,
    }


def watch_remove(db_path: Path, shop: str | None, item_id: str) -> bool:
    active_shop = _infer_shop(db_path, shop)
    with write_connection(db_path) as conn:
        ensure_miao_schema(conn)
        with conn:
            cur = conn.execute("DELETE FROM watched_items WHERE shop=? AND item_id=?", (active_shop, item_id.strip()))
            return cur.rowcount > 0


def watch_update_alias(db_path: Path, shop: str | None, item_id: str, alias: str) -> dict[str, str]:
    iid = item_id.strip()
    if not iid:
        raise ValueError("缺少商品 ID")
    active_shop = _infer_shop(db_path, shop)
    clean_alias = alias.strip()
    with write_connection(db_path) as conn:
        ensure_miao_schema(conn)
        with conn:
            cur = conn.execute(
                "UPDATE watched_items SET alias=? WHERE shop=? AND item_id=? AND enabled=1",
                (clean_alias, active_shop, iid),
            )
            if cur.rowcount == 0:
                raise ValueError(f"关注列表中未找到商品 ID：{iid}")
    return {"shop": active_shop, "item_id": iid, "alias": clean_alias}


def watch_reorder(db_path: Path, item_ids: list[str], shop: str | None = None) -> list[str]:
    """Apply a manual order to one shop's enabled watched items and return the new order.

    Submitted IDs are trimmed and de-duplicated in submission order, unknown or disabled
    IDs are ignored, and every enabled item that was not submitted keeps its relative
    order after them. The shop's enabled items are then compacted to ``0..n-1``.
    """
    if not isinstance(item_ids, list):
        raise ValueError("item_ids 必须为商品 ID 数组")
    requested: list[str] = []
    seen: set[str] = set()
    for raw in item_ids:
        if not isinstance(raw, str):
            raise ValueError("item_ids 必须为商品 ID 字符串数组")
        iid = raw.strip()
        if iid and iid not in seen:
            seen.add(iid)
            requested.append(iid)
    if not requested:
        raise ValueError("item_ids 不能为空")
    active_shop = _infer_shop(db_path, shop)
    ordered: list[str] = []
    with write_connection(db_path) as conn:
        ensure_miao_schema(conn)
        with immediate_transaction(conn):
            current = [
                str(row[0]) for row in conn.execute(
                    "SELECT item_id FROM watched_items WHERE shop = ? AND enabled = 1"
                    " ORDER BY sort_order ASC, added_at ASC, item_id ASC",
                    (active_shop,),
                )
            ]
            known = set(current)
            submitted = [iid for iid in requested if iid in known]
            if not submitted:
                return current
            ordered = submitted + [iid for iid in current if iid not in seen]
            conn.executemany(
                "UPDATE watched_items SET sort_order = ? WHERE shop = ? AND item_id = ? AND enabled = 1",
                ((position, active_shop, iid) for position, iid in enumerate(ordered)),
            )
    return ordered


def save_sync_job(db_path: Path, payload: dict[str, Any]) -> dict[str, Any]:
    job_id = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(payload.get("job_id") or f"job_{uuid.uuid4().hex[:6]}")).strip("_")
    name = str(payload.get("name") or "").strip()
    if not name:
        raise ValueError("任务名称不能为空")
    caps = [c for c in (payload.get("capabilities") or []) if c in CAPABILITIES]
    if not caps:
        raise ValueError("请至少勾选 1 项采集能力")
    target_mode = str(payload.get("target_mode") or "watched")
    if target_mode not in ("watched", "custom", "shop"):
        raise ValueError("target_mode 只能是 watched / custom / shop")
    custom_items = ",".join(x.strip() for x in str(payload.get("custom_items") or "").split(",") if x.strip())
    schedule_hourly = 1 if payload.get("schedule_hourly") else 0
    enabled = 1 if payload.get("enabled", True) else 0
    desc = str(payload.get("description") or "").strip()
    now = datetime.now(CN).isoformat(timespec="seconds")

    with write_connection(db_path) as conn:
        ensure_miao_schema(conn)
        with conn:
            conn.execute(
                """
                INSERT INTO sync_jobs(job_id, name, description, capabilities_json, target_mode, custom_items, schedule_hourly, enabled, updated_at)
                VALUES(?,?,?,?,?,?,?,?,?)
                ON CONFLICT(job_id) DO UPDATE SET
                  name=excluded.name, description=excluded.description,
                  capabilities_json=excluded.capabilities_json, target_mode=excluded.target_mode,
                  custom_items=excluded.custom_items, schedule_hourly=excluded.schedule_hourly,
                  enabled=excluded.enabled, updated_at=excluded.updated_at
                """,
                (job_id, name, desc, json.dumps(caps, ensure_ascii=False), target_mode, custom_items, schedule_hourly, enabled, now),
            )
    return {
        "job_id": job_id, "name": name, "description": desc, "capabilities": caps,
        "target_mode": target_mode, "custom_items": custom_items,
        "schedule_hourly": bool(schedule_hourly), "enabled": bool(enabled), "updated_at": now,
    }


def delete_sync_job(db_path: Path, job_id: str) -> bool:
    if job_id == "watched_hourly":
        raise ValueError("内置整点监控任务不可删除，可编辑其采集能力或取消勾选整点调度。")
    with write_connection(db_path) as conn:
        ensure_miao_schema(conn)
        with conn:
            cur = conn.execute("DELETE FROM sync_jobs WHERE job_id=?", (job_id,))
            return cur.rowcount > 0


def save_alert_thresholds(db_path: Path, thresholds: dict[str, Any]) -> dict[str, float]:
    now = datetime.now(CN).isoformat(timespec="seconds")
    clean = {k: float(v) for k, v in thresholds.items() if v is not None and v != ""}
    with write_connection(db_path) as conn:
        ensure_miao_schema(conn)
        with conn:
            conn.execute(
                """
                INSERT INTO miao_settings(key, value_json, updated_at) VALUES('alert_thresholds', ?, ?)
                ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at
                """,
                (json.dumps(clean, ensure_ascii=False), now),
            )
    return clean


def save_title_analysis_roots(
    db_path: Path,
    shop: str | None,
    item_id: str,
    roots: list[str] | None,
) -> list[str] | None:
    iid = str(item_id or "").strip()
    if not iid:
        raise ValueError("缺少商品 ID")
    active_shop = _infer_shop(db_path, shop)
    key = f"title_analysis_roots:{active_shop}:{iid}"
    now = datetime.now(CN).isoformat(timespec="seconds")
    with write_connection(db_path) as conn:
        ensure_miao_schema(conn)
        with conn:
            if roots is None:
                conn.execute("DELETE FROM miao_settings WHERE key = ?", (key,))
                return None
            clean: list[str] = []
            seen: set[str] = set()
            for raw in roots:
                rw = str(raw or "").strip()
                if rw and rw.lower() not in seen:
                    seen.add(rw.lower())
                    clean.append(rw)
            conn.execute(
                """
                INSERT INTO miao_settings(key, value_json, updated_at) VALUES(?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at
                """,
                (key, json.dumps(clean, ensure_ascii=False), now),
            )
            return clean


def _resolve_targets(conn: sqlite3.Connection, shop: str, target_mode: str, custom_items: str) -> list[tuple[str, str]]:
    if target_mode == "custom":
        ids = dict.fromkeys(x.strip() for x in custom_items.split(",") if x.strip())
        titles = {}
        try:
            for r in conn.execute("SELECT item_id, title FROM latest_qn_catalog WHERE shop=?", (shop,)):
                titles[r[0]] = r[1]
        except sqlite3.OperationalError:
            pass
        return [(iid, titles.get(iid, iid)) for iid in ids]
    rows = conn.execute(
        """
        SELECT w.item_id, COALESCE(NULLIF(w.alias, ''), NULLIF(w.title, ''), c.title, w.item_id)
        FROM watched_items w
        LEFT JOIN latest_qn_catalog c ON c.shop = w.shop AND c.item_id = w.item_id
        WHERE w.shop = ? AND w.enabled = 1
        ORDER BY w.sort_order ASC, w.added_at ASC, w.item_id ASC
        """,
        (shop,),
    ).fetchall()
    return [(str(r[0]), str(r[1])) for r in rows]


def _fetch_live_item_trend(db_path, iid, day, on_retry):
    endpoint = "/cc/live/item/sale/trend.json"
    payload = _call_json_cli(
        "sycm",
        ["api", endpoint, "--param", "type=1", "--param", "dateType=today",
         "--param", f"dateRange={day}|{day}", "--param", "indexCode=payAmt",
         "--param", "device=0", "--param", f"itemId={iid}"],
        on_retry=on_retry, db_path=db_path,
    )
    outer = payload.get("data") if isinstance(payload, dict) else None
    if (not isinstance(outer, dict) or str(payload.get("code")) != "0" or payload.get("success") is False
            or outer.get("success") is False or str(outer.get("code", 0)) != "0"
            or not isinstance(outer.get("data"), dict)):
        raise CollectionError("sycm", "response", endpoint, "分时趋势返回格式异常")
    today = outer["data"].get("today")
    if not isinstance(today, dict) or not isinstance(today.get("statDate"), list):
        raise CollectionError("sycm", "response", endpoint, "分时趋势缺少 statDate")
    dates = today["statDate"]
    series = [values for key, values in today.items() if key != "statDate"]
    if dates and (not series or any(not isinstance(v, list) or len(v) != len(dates) for v in series)):
        raise CollectionError("sycm", "response", endpoint, "分时趋势各指标长度与时点不一致")
    return outer.get("updateTime", ""), today


def _zero_traffic_metrics(today, day, observed):
    """Only a complete, all-zero, all-device series proves a zero cumulative value."""
    midnight = observed.replace(hour=0, minute=0, second=0, microsecond=0)
    expected = [int((midnight + timedelta(hours=h)).timestamp() * 1000) for h in range(observed.hour + 1)]
    if observed.date().isoformat() != day or today["statDate"] != expected:
        return None
    if not {"itmUv", "itmPv", "payByrCnt", "payAmt"}.issubset(today):
        return None
    if any(_num(v) != 0 for key, values in today.items() if key != "statDate" for v in values):
        return None
    # Do not infer rates or sum hourly unique visitors. Preserve only verified counts and amounts.
    fields = ("itmUv", "itmPv", "payByrCnt", "payAmt", "payItmCnt", "netPaymentAmount",
              "itemCartByrCnt", "itemCartCnt", "itemCltByrCnt")
    return {key: 0 for key in fields if key in today}


def _flatten_flow_rows(item_id: str, item_title: str, payload: dict) -> list[tuple[str, str, dict, dict[str, Any]]]:
    if payload.get("code") != 0:
        raise RuntimeError(f"流量来源返回 code={payload.get('code')}")
    data_obj = payload.get("data")
    update_time = data_obj.get("updateTime") if isinstance(data_obj, dict) else ""
    nodes = data_obj if isinstance(data_obj, list) else (data_obj.get("data") if isinstance(data_obj, dict) else [])

    def _val(obj, key):
        v = obj.get(key)
        return v.get("value") if isinstance(v, dict) else v

    out: list[tuple[str, str, dict, dict[str, Any]]] = []

    def walk(children: list, path_parts: list[str]) -> None:
        for n in children or []:
            pid = str(_val(n, "pageId") or "").strip()
            pname = str(_val(n, "pageName") or pid).strip()
            if not pid:
                raise RuntimeError("流量来源节点缺少 pageId")
            cur_path = [*path_parts, pname]
            uv_obj = n.get("uv") if isinstance(n.get("uv"), dict) else {}
            metrics = {
                "uv": _val(n, "uv"),
                "uvRatio": uv_obj.get("ratio"),
                "payByrCnt": _val(n, "payByrCnt"),
                "payAmt": _val(n, "payAmt"),
                "payRate": _val(n, "payRate"),
                "orderByrCnt": _val(n, "orderByrCnt"),
                "orderAmt": _val(n, "orderAmt"),
                "crtRate": _val(n, "crtRate"),
            }
            attrs = {
                "item_id": item_id, "item_title": item_title,
                "pageId": pid, "pPageId": str(_val(n, "pPageId") or ""),
                "pageLevel": _val(n, "pageLevel"), "pageName": pname,
                "path": " > ".join(cur_path), "device": "mobile", "updateTime": update_time,
            }
            out.append((f"{item_id}:{pid}", f"{item_title} | {pname}", attrs, metrics))
            children = n.get("children")
            if children is not None and not isinstance(children, list):
                raise RuntimeError("流量来源子节点格式异常")
            walk(children or [], cur_path)

    walk(nodes, [])
    return out


@_collection_operation(background=True)
def run_sync_job(
    db_path: Path = DEFAULT_DB,
    job_id: str = "watched_hourly",
    *,
    trigger: str = "manual",
    shop: str | None = None,
    delay: float = 1.2,
    dry_run: bool = False,
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
    cancel_check: Callable[[], None] | None = None,
    seal_commit: Callable[[], None] | None = None,
    on_run_id: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Execute a configured sync job and persist run log into sync_runs."""
    check_cancel(cancel_check)
    active_shop = _collection_shop(db_path, shop)
    started = datetime.now(CN)
    day = started.date().isoformat()
    run_id = f"run_{started.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:4]}"
    started_at = started.isoformat(timespec="seconds")
    live_scope = started.isoformat(timespec="microseconds")
    live_note = f"喵助理任务 {job_id} [实时任务时槽]"
    logs: list[str] = []
    prog = {"job_name": job_id, "step_done": 0, "step_total": 0, "current_step": "正在准备采集..."}

    def emit(step_text: str | None = None, *, done_delta: int = 0) -> None:
        if done_delta:
            prog["step_done"] = min(prog["step_total"], prog["step_done"] + done_delta)
        if step_text is not None:
            prog["current_step"] = step_text
        if progress_cb is not None:
            try:
                progress_cb({
                    "job_id": job_id,
                    "job_name": prog["job_name"],
                    "step_done": prog["step_done"],
                    "step_total": prog["step_total"],
                    "current_step": prog["current_step"],
                    "logs": list(logs[-30:]),
                })
            except TaskCancelled:
                raise
            except Exception:
                pass

    def log(msg: str) -> None:
        line = f"[{datetime.now(CN).strftime('%H:%M:%S')}] {msg}"
        logs.append(line)
        if cancel_check is not None:
            _collection.session.cancel_logs = tuple(cancel_log(line) for line in logs[-30:])
        print(line, flush=True)
        emit()

    def make_retry_cb(label: str) -> Callable[[int, int, str], None]:
        def _on_retry(attempt: int, total: int, reason: str) -> None:
            log(f"{label} 请求超时或网络异常，5 秒后自动重试（第 {attempt}/{total} 次）：{reason}")
            emit(f"等待重试 {label}（{attempt}/{total}）...")
        return _on_retry

    with write_connection(db_path, background=True) as conn:
        conn.row_factory = sqlite3.Row
        ensure_miao_schema(conn)
        jrow = conn.execute("SELECT * FROM sync_jobs WHERE job_id=?", (job_id,)).fetchone()
        if not jrow:
            raise ValueError(f"未找到采集任务：{job_id}")
        prog["job_name"] = str(jrow["name"])
        caps = json.loads(jrow["capabilities_json"])
        targets = _resolve_targets(conn, active_shop, jrow["target_mode"], jrow["custom_items"])
        per_item_caps = [c for c in ("sycm.item_overview", "sycm.item_flow", "sycm.item_trend", "sycm.item_sku_live") if c in caps]
        shop_caps = [
            c for c in (
                "alimama.live_campaigns", "alimama.campaign_status", "alimama.promo_units",
                "sycm.market_rank_live",
            ) if c in caps
        ]
        prog["step_total"] = len(per_item_caps) * len(targets) + len(shop_caps)
        if not dry_run:
            _collection.session.run_id = run_id
            with conn:
                conn.execute(
                    "INSERT INTO sync_runs(run_id, job_id, trigger, started_at, status, summary, log_text) VALUES(?,?,?,?,?,?,?)",
                    (run_id, job_id, trigger, started_at, "running", f"开始执行：{jrow['name']}", ""),
                )

    if not dry_run and on_run_id is not None:
        on_run_id(run_id)
    check_cancel()
    emit(f"开始执行：{jrow['name']}")
    log(f"任务：{jrow['name']} ({job_id}) | 能力={caps} | 目标商品={[t[0] for t in targets]}")
    ok_parts: list[str] = []
    err_parts: list[str] = []
    failures: list[dict[str, str]] = []

    if dry_run:
        return {"run_id": run_id, "job_id": job_id, "status": "ok", "summary": f"[DRY-RUN] {caps} on {[t[0] for t in targets]}", "logs": logs}

    with TemporaryDirectory(prefix="miao-sync-") as tmp:
        stage = Path(tmp).resolve()
        stamp = datetime.now(CN).isoformat(timespec="seconds")

        with write_connection(db_path, background=True) as conn:
            ensure_miao_schema(conn)

            checked_trends = {}
            # 1. sycm.item_overview
            if "sycm.item_overview" in caps and targets:
                ov_rows = []
                ov_failed = []
                for iid, title in targets:
                    check_cancel()
                    emit(f"正在采集：[单品实时总览] {title} ({iid})")
                    try:
                        payload = _call_json_cli(
                            "sycm",
                            ["api", "/cc/live/item/sale/overview.json", "--param", f"itemId={iid}", "--param", "device=0", "--param", "dateType=today", "--param", f"dateRange={day}|{day}"],
                            on_retry=make_retry_cb(f"[单品实时总览] {iid}"),
                            db_path=db_path,
                        )
                        if not isinstance(payload, dict):
                            raise CollectionError("sycm", "response", "/cc/live/item/sale/overview.json", "预期返回对象")
                        if type(payload.get("code")) is not int or payload["code"] != 0 or payload.get("success") is False:
                            code = payload.get("code")
                            raise CollectionError("sycm", "platform", "/cc/live/item/sale/overview.json", f"平台返回 code={code}")
                        dobj = payload.get("data")
                        if (not isinstance(dobj, dict) or not isinstance(dobj.get("data"), dict)
                                or dobj.get("success") is False or str(dobj.get("code", 0)) != "0"):
                            raise CollectionError("sycm", "response", "/cc/live/item/sale/overview.json", "data 字段格式异常")
                        metrics = dobj["data"]
                        attrs = {"item_id": iid, "updateTime": dobj.get("updateTime", "")}
                        observed = datetime.now(CN)
                        if not metrics:
                            # Wireless flow alone cannot rule out desktop visitors.
                            prior = conn.execute(
                                "SELECT 1 FROM warehouse_metric WHERE shop=? AND dataset='sycm.live_item_overview' "
                                "AND report_date=? AND entity_id=? AND value<>0 LIMIT 1",
                                (active_shop, day, iid),
                            ).fetchone()
                            if prior:
                                raise CollectionError("sycm", "response", "/cc/live/item/sale/overview.json",
                                                      "总览为空，与当日已有数据冲突")
                            emit(f"正在核对：[全端分时访客] {title} ({iid})")
                            interruptible_wait(delay)
                            updated, today = _fetch_live_item_trend(
                                db_path, iid, day, make_retry_cb(f"[全端分时访客] {iid}"),
                            )
                            if "sycm.item_trend" in caps:
                                checked_trends[iid] = updated, today
                            observed = datetime.now(CN)
                            metrics = _zero_traffic_metrics(today, day, observed)
                            if not metrics:
                                raise CollectionError("sycm", "response", "/cc/live/item/sale/overview.json",
                                                      "总览为空，今日全端分时数据未能确认零流量")
                            attrs.update(updateTime=updated, zero_traffic_source="sycm.live_item_trend")
                        attrs["observed_at"] = observed.isoformat(timespec="seconds")
                        ov_rows.append((iid, title, attrs, metrics))
                        emit(done_delta=1)
                        note = "（全端分时确认今日零流量）" if "zero_traffic_source" in attrs else ""
                        log(f"[单品实时总览] {iid} 成功{note}")
                    except TaskCancelled:
                        raise
                    except Exception as exc:
                        ov_failed.append(iid)
                        err_parts.append(f"overview:{iid}")
                        emit(done_delta=1)
                        _record_collection_failure(log, failures, "sycm", f"[单品实时总览] {iid}", exc)
                    interruptible_wait(delay)
                _save_item_batch(conn, active_shop, "sycm.live_item_overview", day, live_scope,
                                 ov_rows[-1][2]["observed_at"] if ov_rows else stamp, ov_rows, targets, ov_failed, note=live_note, unit="商品")
                if len(ov_failed) < len(targets):
                    ok_parts.append(f"单品总览 {len(ov_rows)}条")

            # 2. sycm.item_flow
            if "sycm.item_flow" in caps and targets:
                fl_rows = []
                fl_failed = []
                for iid, title in targets:
                    check_cancel()
                    emit(f"正在采集：[实时流量来源] {title} ({iid})")
                    try:
                        payload = _call_json_cli(
                            "sycm",
                            [
                                "api", "/flow/v6/live/item/source/v3.json",
                                "--param", f"itemId={iid}", "--param", "device=2", "--param", "dateType=today",
                                "--param", f"dateRange={day}|{day}", "--param", "page=1", "--param", "pageSize=50",
                                "--param", "order=desc", "--param", "orderBy=uv",
                                "--param", "indexCode=uv,orderByrCnt,orderAmt,crtRate,payByrCnt,payAmt,payRate",
                            ],
                            on_retry=make_retry_cb(f"[实时流量来源] {iid}"),
                            db_path=db_path,
                        )
                        observed_at = datetime.now(CN).isoformat(timespec="seconds")
                        data_obj = payload.get("data")
                        nodes = data_obj.get("data") if isinstance(data_obj, dict) else data_obj
                        if not isinstance(nodes, list):
                            raise CollectionError("sycm", "response", "item_flow", "data 字段格式异常")
                        item_rows = _flatten_flow_rows(iid, title, payload)
                        _, count = _page_data("sycm", payload)
                        if not nodes and count in (None, 0):
                            item_rows.append((f"empty:{iid}", title, {
                                "item_id": iid, "item_title": title, "empty_response": True,
                            }, {}))
                        for _, _, attrs, _ in item_rows:
                            attrs["observed_at"] = observed_at
                        fl_rows.extend(item_rows)
                        if (count is None and len(nodes) >= 50) or (count is not None and (count != len(nodes) or not nodes and count)):
                            raise RuntimeError("实时流量来源分页覆盖不完整")
                        emit(done_delta=1)
                        log(f"[实时流量来源] {iid} 成功")
                    except TaskCancelled:
                        raise
                    except Exception as exc:
                        fl_failed.append(iid)
                        err_parts.append(f"flow:{iid}")
                        emit(done_delta=1)
                        _record_collection_failure(log, failures, "sycm", f"[实时流量来源] {iid}", exc)
                    interruptible_wait(delay)
                _save_item_batch(conn, active_shop, "sycm.live_item_flow", day, live_scope,
                                 fl_rows[-1][2]["observed_at"] if fl_rows else stamp, fl_rows, targets, fl_failed, note=live_note, unit="流量来源节点")
                if len(fl_failed) < len(targets):
                    ok_parts.append(f"流量来源 {len(fl_rows)}行")

            # 3. sycm.item_trend
            if "sycm.item_trend" in caps and targets:
                tr_rows = []
                tr_failed = []
                for iid, title in targets:
                    check_cancel()
                    emit(f"正在采集：[官方24h分时] {title} ({iid})")
                    try:
                        updated, today_obj = checked_trends.pop(iid, None) or _fetch_live_item_trend(
                            db_path, iid, day, make_retry_cb(f"[官方24h分时] {iid}"),
                        )
                        dates = today_obj["statDate"]
                        item_rows = []
                        for i, ts_ms in enumerate(dates):
                            hh = datetime.fromtimestamp(ts_ms / 1000, CN).strftime("%H:00")
                            metrics = {k: today_obj[k][i] for k in today_obj if k != "statDate" and i < len(today_obj[k]) and today_obj[k][i] is not None}
                            if metrics:
                                item_rows.append((f"{iid}:{hh}", f"{title} ({hh})", {"item_id": iid, "hour": hh, "updateTime": updated}, metrics))
                        tr_rows.extend(item_rows)
                        emit(done_delta=1)
                        log(f"[官方24h分时] {iid} 成功")
                    except TaskCancelled:
                        raise
                    except Exception as exc:
                        tr_failed.append(iid)
                        err_parts.append(f"trend:{iid}")
                        emit(done_delta=1)
                        _record_collection_failure(log, failures, "sycm", f"[官方24h分时] {iid}", exc)
                    interruptible_wait(delay)
                _save_item_batch(conn, active_shop, "sycm.live_item_trend", day, live_scope,
                                 stamp, tr_rows, targets, tr_failed, note=live_note, unit="商品小时")
                if len(tr_failed) < len(targets):
                    ok_parts.append(f"官方分时 {len(tr_rows)}行")

            # 4. sycm.item_sku_live
            if "sycm.item_sku_live" in caps and targets:
                sku_rows = []
                sku_failed = []
                for iid, title in targets:
                    check_cancel()
                    emit(f"正在采集：[SKU实时库存] {title} ({iid})")
                    try:
                        _, entries, complete = _fetch_live_sku_pages(
                            db_path, iid, out_file=stage / f"sku-{iid}.json",
                            on_retry=make_retry_cb(f"[SKU实时库存] {iid}"),
                        )
                        for idx, r in enumerate(entries):
                            skuid = str((r.get("skuId") or {}).get("value") if isinstance(r.get("skuId"), dict) else (r.get("skuId") or idx))
                            skuname = str((r.get("skuName") or {}).get("value") if isinstance(r.get("skuName"), dict) else (r.get("skuName") or skuid))
                            metrics = {k: r.get(k) for k in ("cartCnt", "payAmt", "payItmCnt", "payByrCnt", "currentStockCnt", "sellRate", "stockDays") if k in r}
                            sku_rows.append((f"{iid}:{skuid}", f"{title} | {skuname}", {"item_id": iid, "sku_id": skuid, "sku_name": skuname}, metrics))
                        if not complete:
                            raise RuntimeError("SKU实时库存分页覆盖不完整")
                        emit(done_delta=1)
                        log(f"[SKU实时库存] {iid} 成功 ({len(entries)} SKU)")
                    except TaskCancelled:
                        raise
                    except Exception as exc:
                        sku_failed.append(iid)
                        err_parts.append(f"sku:{iid}")
                        emit(done_delta=1)
                        _record_collection_failure(log, failures, "sycm", f"[SKU实时库存] {iid}", exc)
                    interruptible_wait(delay)
                _save_item_batch(conn, active_shop, "sycm.live_item_sku", day, live_scope,
                                 stamp, sku_rows, targets, sku_failed, note=live_note, unit="SKU")
                if len(sku_failed) < len(targets):
                    ok_parts.append(f"SKU实时 {len(sku_rows)}行")

            # 4b. sycm.market_rank_live（生意参谋「市场 → 市场排行」实时类目交易总量榜 Top 300）
            if "sycm.market_rank_live" in caps:
                if not targets:
                    emit(done_delta=1)
                else:
                    check_cancel()
                    emit("正在采集：[市场排行实时]")
                    rank_rows: list[tuple[str, str, dict[str, Any], dict[str, Any]]] = []
                    rank_failed: list[str] = []
                    rank_titles = {iid: title for iid, title in targets}
                    items_with_cates: list[tuple[str, str, str]] = []
                    cate_timeouts: dict[str, BaseException] = {}
                    rank_results: dict[str, dict[str, Any]] = {}
                    rank_hard_failure: BaseException | None = None
                    try:
                        for iid, _title in targets:
                            check_cancel()
                            try:
                                cate_id, cate_name = _resolve_item_cate(
                                    db_path, active_shop, iid, propagate_timeout=True,
                                )
                            except market_rank.MarketRankTimeoutError as exc:
                                cate_timeouts[iid] = exc
                                continue
                            items_with_cates.append((iid, cate_id, cate_name))
                        if items_with_cates:
                            market_api_caller = _market_rank_api_caller(
                                db_path, default_on_retry=make_retry_cb("[市场排行实时]"),
                            )
                            cates_map = None
                            if any(cate_id for _, cate_id, _ in items_with_cates):
                                cates_map = market_rank.get_authorized_cates(
                                    db_path, active_shop, api_caller=market_api_caller,
                                )
                            rank_results = market_rank.lookup_watched_ranks(
                                db_path, active_shop, items_with_cates,
                                mode="live", day=day, delay=max(0.3, delay * 0.5),
                                api_caller=market_api_caller, cates_map=cates_map,
                                on_retry=make_retry_cb("[市场排行实时]"), cancel_check=check_cancel,
                            )
                    except (TaskCancelled, login_recovery.Paused):
                        raise
                    except Exception as exc:
                        rank_hard_failure = exc
                        rank_results = {}
                        resolved = {iid: (cid, cname) for iid, cid, cname in items_with_cates}
                        for iid, _title in targets:
                            if iid in cate_timeouts:
                                continue
                            cid, cname = resolved.get(iid, ("", ""))
                            rank_results[iid] = _market_rank_failure_result(exc, iid, cid, cname)
                    for iid, exc in cate_timeouts.items():
                        rank_results.setdefault(iid, _market_rank_failure_result(exc, iid))
                    rank_observed_at = datetime.now(CN).isoformat(timespec="seconds")
                    for iid, title in targets:
                        res = rank_results.get(iid)
                        if not isinstance(res, dict):
                            res = _market_rank_failure_result(
                                RuntimeError("市场排行查询无结果"), iid,
                            )
                        status, attrs, metrics = _market_rank_row_payload(
                            iid, res, rank_observed_at,
                        )
                        rank_rows.append((iid, rank_titles.get(iid, title), attrs, metrics))
                        if status in _MARKET_RANK_FAILURE_STATUSES or rank_hard_failure is not None:
                            rank_failed.append(iid)
                            err_parts.append(f"market_rank:{iid}")
                            _record_collection_failure(
                                log, failures, "sycm", f"[市场排行实时] {iid}",
                                market_rank.MarketRankTimeoutError(
                                    attrs["error"] or market_rank.TIMEOUT_ERROR
                                ) if status == "timeout" else RuntimeError(
                                    attrs["error"] or "市场排行查询失败"
                                ),
                            )
                    _save_item_batch(
                        conn, active_shop, "sycm.live_market_rank", day, live_scope,
                        rank_observed_at, rank_rows, targets, rank_failed,
                        note=live_note, unit="商品",
                    )
                    if len(rank_failed) < len(targets):
                        ok_parts.append(f"市场排行 {len(rank_rows)}条")
                    log(f"[市场排行实时] 完成：{len(rank_rows)} 条，失败 {len(rank_failed)} 条")
                    emit(done_delta=1)

            # 5. alimama.live_campaigns (universalBP: 关键词+人群 + onebpSite: 货品全站推广)
            seen_cids_this_run: set[tuple[str, str]] = set()
            if "alimama.live_campaigns" in caps:
                check_cancel()
                emit("正在采集：[万相台计划实时]")
                try:
                    def fetch_live(page: int):
                        check_cancel()
                        if page > 1 and delay > 0:
                            interruptible_wait(delay)
                        return _call_json_cli(
                            "alimama",
                            ["report-realtime", "--date", day, "--dim", "campaign", "--limit", "100",
                             "--offset", str((page - 1) * 100), "--window", "15", "--all-fields"],
                            out_file=stage / f"adliveplan-{page}.json",
                            on_retry=make_retry_cb("[万相台计划实时]"), db_path=db_path,
                        )

                    rows, universal_count, universal_status, universal_detail = _collect_pages(
                        fetch_live, _parse_alimama_daily_campaigns, platform="alimama", page_size=100,
                    )
                    ad_observed_at = datetime.now(CN).isoformat(timespec="seconds")
                    if delay > 0:
                        interruptible_wait(max(delay, 1.8))

                    def fetch_site(page: int):
                        check_cancel()
                        if page > 1 and delay > 0:
                            interruptible_wait(delay)
                        body = json.dumps({
                            "bizCode": "onebpSite", "fromRealTime": True, "source": "baseReport",
                            "from": "pcBaseReport", "byPage": True, "byPageWithoutCount": False,
                            "totalTag": True, "needCountAccelerate": True, "rptType": "real_time",
                            "queryDomains": ["campaign"], "queryFieldIn": list(_ALIMAMA_LIVE_AD_METRICS),
                            "startTime": day, "endTime": day, "splitType": "hour", "effectEqual": 15,
                            "havingList": [], "pageSize": 100, "pageNo": page, "offset": (page - 1) * 100,
                            "orderField": "charge", "orderBy": "desc", "unifyType": "zhai",
                        })
                        return _call_json_cli(
                            "alimama",
                            ["api", "/report/query.json?bizCode=onebpSite", "--method", "POST", "--body", body],
                            on_retry=make_retry_cb("[万相台全站实时]"), db_path=db_path,
                        )

                    may_query_site = not (
                        isinstance(universal_detail, CollectionError)
                        and universal_detail.category in ("login", "risk", "bridge")
                    )
                    if may_query_site:
                        site_rows, site_count, site_status, site_detail = _collect_pages(
                            fetch_site, lambda payload: _parse_alimama_daily_campaigns(payload, biz="onebpSite"),
                            platform="alimama", page_size=100,
                        )
                    else:
                        site_rows, site_count, site_status, site_detail = [], None, "missing", None
                    site_observed_at = datetime.now(CN).isoformat(timespec="seconds")
                    statuses = (
                        ("alimama.live_campaigns", "[万相台计划实时]", universal_status, universal_detail),
                        ("alimama.live_campaigns.onesite", "[万相台全站实时]", site_status, site_detail),
                    )
                    ad_rows = {}
                    for shard_rows, observed_at in ((rows, ad_observed_at), (site_rows, site_observed_at)):
                        for entity_id, title, attrs, metrics in shard_rows:
                            ad_rows[entity_id] = (entity_id, title, {**attrs, "observed_at": observed_at}, metrics)
                    overlap = len(ad_rows) != len(rows) + len(site_rows)
                    complete = not overlap
                    if overlap:
                        err_parts.append("alimama.live_campaigns.overlap")
                    for cap, label, coverage, detail in statuses:
                        if coverage in ("matched_count", "empty"):
                            continue
                        complete = False
                        if detail is None:
                            continue
                        err_parts.append(cap)
                        _record_collection_failure(
                            log, failures, "alimama", label, detail if isinstance(detail, Exception) else RuntimeError(detail),
                        )
                    if complete:
                        status = "matched_count" if ad_rows else "empty"
                        ok_parts.append(f"万相台计划 {len(ad_rows)}条")
                    else:
                        any_verified = any(s in ("matched_count", "empty") for s in (universal_status, site_status))
                        status = "partial" if ad_rows or any_verified else "error"
                    note = f"{live_note} 实时分页：universalBP={universal_status} onebpSite={site_status}"
                    if site_status not in ("matched_count", "empty"):
                        note += " [全站实时缺失]"
                    _save_wh_batch(
                        conn, active_shop, "alimama.live_campaigns", day, live_scope, ad_observed_at, list(ad_rows.values()),
                        status=status, source_count=len(ad_rows) if complete else None, note=note,
                        expected_count=universal_count + site_count if universal_count is not None and site_count is not None else None,
                        failed_items=[shard for shard, coverage in (("universalBP", universal_status), ("onebpSite", site_status))
                                      if coverage not in ("matched_count", "empty")] + (["overlap"] if overlap else []),
                    )
                    seen_cids_this_run.update(
                        (_campaign_channel(attrs, title), str(attrs["campaign_id"]))
                        for _, title, attrs, _ in ad_rows.values()
                    )
                    emit(done_delta=1)
                    log(f"[万相台计划实时] {status}（{len(ad_rows)} 条）")
                except TaskCancelled:
                    raise
                except Exception as exc:
                    err_parts.append("alimama.live_campaigns")
                    emit(done_delta=1)
                    _record_collection_failure(log, failures, "alimama", "[万相台计划实时]", exc)
                if delay > 0:
                    interruptible_wait(max(delay, 2.5))

            # 5b. alimama.campaign_status (wholesite + keyword + crowd + shortvideo plan status & dayBudget)
            if "alimama.campaign_status" in caps:
                check_cancel()
                emit("正在采集：[万相台计划状态]")
                try:
                    st_total = 0
                    st_scenes_ok = 0
                    for scene_idx, (scene_key, biz) in enumerate((
                        ("wholesite", "onebpSite"),
                        ("keyword", "onebpSearch"),
                        ("crowd", "onebpDisplay"),
                        ("shortvideo", "onebpShortVideo"),
                    )):
                        check_cancel()
                        if scene_idx > 0 and delay > 0:
                            interruptible_wait(max(delay, 2.0))
                        label = f"[计划状态:{scene_key}]"

                        def fetch_status(page: int, _scene_key=scene_key, _biz=biz):
                            if page > 1 and delay > 0:
                                interruptible_wait(delay)
                            if _scene_key == "shortvideo":
                                body = json.dumps({
                                    "bizCode": _biz,
                                    "mx_bizCode": _biz,
                                    "offset": (page - 1) * 100,
                                    "pageSize": 100,
                                    "statusList": ["start", "pause", "end"],
                                })
                                return _call_json_cli(
                                    "alimama",
                                    ["api", f"/campaign/horizontal/findPage.json?bizCode={_biz}", "--method", "POST", "--body", body],
                                    on_retry=make_retry_cb(label), db_path=db_path,
                                )
                            return _call_json_cli(
                                "alimama",
                                [f"promo-{_scene_key}", "--status", "start", "pause", "end", "--limit", "100", "--page", str(page)],
                                out_file=stage / f"status_{_scene_key}-{page}.json",
                                on_retry=make_retry_cb(label), db_path=db_path,
                            )

                        entries, count, st_status, detail = _collect_pages(
                            fetch_status, lambda payload, _biz=biz: _parse_alimama_daily_campaigns(payload, biz=_biz),
                            platform="alimama", page_size=100,
                        )
                        st_stamp = datetime.now(CN).isoformat(timespec="seconds")
                        st_rows = []
                        for entity_id, title, attrs, _ in entries:
                            # Normalize dayBudget to float when present
                            raw_b = attrs.get("dayBudget")
                            if isinstance(raw_b, dict):
                                raw_b = raw_b.get("value")
                            if isinstance(raw_b, str):
                                cleaned = raw_b.replace(",", "").replace("¥", "").replace("元", "").strip()
                                try:
                                    attrs["dayBudget"] = float(cleaned)
                                except ValueError:
                                    attrs.pop("dayBudget", None)
                            elif isinstance(raw_b, (int, float)):
                                attrs["dayBudget"] = float(raw_b)
                            st_rows.append((entity_id, title, attrs, {}))
                            seen_cids_this_run.add((_campaign_channel(attrs, title), str(attrs["campaign_id"])))
                        _save_wh_batch(
                            conn, active_shop, "alimama.campaign_status", day,
                            f"{scene_key}/{st_stamp}", st_stamp, st_rows,
                            status=st_status, source_count=count, note=f"实时计划状态分页：{st_status}",
                            expected_count=count, failed_items=[] if st_status in ("matched_count", "empty") else [scene_key],
                        )
                        if st_status in ("matched_count", "empty"):
                            st_total += len(st_rows)
                            st_scenes_ok += 1
                        else:
                            err_parts.append(f"alimama.campaign_status.{scene_key}")
                            _record_collection_failure(
                                log, failures, "alimama", label, detail if isinstance(detail, Exception) else RuntimeError(detail),
                            )
                    if st_scenes_ok:
                        ok_parts.append(f"计划状态 {st_total}条")
                    emit(done_delta=1)
                    log(f"[万相台计划状态] 成功 ({st_scenes_ok} 场景，共 {st_total} 条)")
                except TaskCancelled:
                    raise
                except Exception as exc:
                    err_parts.append("alimama.campaign_status")
                    emit(done_delta=1)
                    _record_collection_failure(log, failures, "alimama", "[万相台计划状态]", exc)
                if delay > 0:
                    interruptible_wait(max(delay, 2.5))

            # 6. alimama.promo_units (on-demand during hourly sync: only fetch when new unmapped campaign IDs appear)
            if "alimama.promo_units" in caps:
                check_cancel()
                skip_pu = False
                if job_id == "watched_hourly" and seen_cids_this_run:
                    mapping = _promo_item_map(conn, active_shop, day)
                    ambiguous = _ambiguous_campaign_ids(seen_cids_this_run)
                    skip_pu = all(_mapped_campaign_items(mapping, key, ambiguous) for key in seen_cids_this_run)
                if skip_pu:
                    emit(done_delta=1)
                    log("[万相台单元映射] 无新增未映射计划，跳过本次拉取（降低请求频次）")
                else:
                    emit("正在采集：[万相台单元映射]")
                    try:
                        out_p = stage / "promo_units.json"
                        payload = _call_json_cli(
                            "alimama",
                            ["promo-units", "--status", "start", "pause", "end"],
                            out_file=out_p,
                            on_retry=make_retry_cb("[万相台单元映射]"),
                            db_path=db_path,
                        )
                        expected = None
                        if isinstance(payload, list):
                            items = payload
                        elif isinstance(payload, dict):
                            if payload.get("success") is False or payload.get("code") not in (None, 0, "0", 200, "200"):
                                raise RuntimeError("推广单元接口返回失败")
                            items = next((payload[key] for key in ("units", "data", "list") if key in payload), None)
                            declared = payload.get("unitCount")
                            if declared is not None:
                                if not str(declared).isascii() or not str(declared).isdigit():
                                    raise RuntimeError("推广单元声明总数格式异常")
                                expected = int(declared)
                        else:
                            items = None
                        if not isinstance(items, list):
                            raise RuntimeError("推广单元接口未返回明细列表")
                        pu_rows = []
                        for r in items:
                            check_cancel()
                            if not isinstance(r, dict):
                                continue
                            biz = str(r.get("biz") or r.get("scene") or "unit")
                            agid = str(r.get("adgroup_id") or r.get("adgroupId") or "")
                            iid = str(r.get("item_id") or r.get("itemId") or "")
                            cid = str(r.get("campaign_id") or r.get("campaignId") or "")
                            if not agid or not iid or not cid:
                                continue
                            eid = f"{biz}:{agid}:{iid}"
                            attrs = {"item_id": iid, "campaign_id": cid, "adgroup_id": agid, "campaignName": r.get("campaignName") or "", "biz": biz}
                            pu_rows.append((eid, str(r.get("title") or r.get("itemName") or iid), attrs, {}))
                        unique_count = len({row[0] for row in pu_rows})
                        if len(pu_rows) != len(items) or (expected is not None and unique_count != expected):
                            pu_status = "partial" if unique_count else "error"
                        elif unique_count:
                            pu_status = "matched_count" if expected is not None else "returned"
                        else:
                            pu_status = "empty" if expected == 0 else "missing"
                        if pu_status in ("returned", "matched_count", "empty"):
                            try:
                                sv_rows = _fetch_shortvideo_promo_units(
                                    db_path,
                                    delay=delay,
                                    on_retry=make_retry_cb("[万相台短视频单元映射]"),
                                )
                            except (TaskCancelled, login_recovery.Paused):
                                raise
                            except Exception as sv_exc:
                                _record_collection_failure(log, failures, "alimama", "[万相台短视频单元映射]", sv_exc)
                            else:
                                if sv_rows:
                                    seen_eids = {row[0] for row in pu_rows}
                                    added_sv = [row for row in sv_rows if row[0] not in seen_eids]
                                    pu_rows.extend(added_sv)
                                    if expected is not None:
                                        expected += len(added_sv)
                                    if pu_status == "empty":
                                        pu_status = "matched_count" if expected is not None else "returned"
                    except TaskCancelled:
                        raise
                    except Exception as exc:
                        expected, pu_rows, pu_status = None, [], "error"
                        err_parts.append("alimama.promo_units")
                        _record_collection_failure(log, failures, "alimama", "[万相台单元映射]", exc)
                    if pu_status in ("returned", "matched_count", "empty"):
                        ok_parts.append(f"推广单元映射 {len(pu_rows)}条")
                    elif "alimama.promo_units" not in err_parts:
                        err_parts.append("alimama.promo_units")
                        _record_collection_failure(log, failures, "alimama", "[万相台单元映射]", RuntimeError("无法验证完整覆盖"))
                    _save_wh_batch(
                        conn, active_shop, "alimama.promo_units", day, live_scope, stamp, pu_rows,
                        status=pu_status, expected_count=expected, source_count=expected,
                        failed_items=[] if pu_status in ("returned", "matched_count", "empty") else ["promo_units"],
                        note=f"喵助理任务 {job_id}；预期数和行数单位：单元映射",
                    )
                    emit(done_delta=1)

            check_cancel()
            if seal_commit is not None:
                seal_commit()
            status = "ok" if not err_parts else ("partial" if ok_parts else "error")
            summary = "；".join([*ok_parts, *([f"失败({len(err_parts)}): {', '.join(err_parts)}"] if err_parts else [])]) or "无数据写入"
            finished_at = datetime.now(CN).isoformat(timespec="seconds")
            with conn:
                conn.execute(
                    "UPDATE sync_runs SET finished_at=?, status=?, summary=?, log_text=? WHERE run_id=?",
                    (finished_at, status, summary, "\n".join(logs), run_id),
                )

    emit(f"采集结束：{summary}")
    result = {"run_id": run_id, "job_id": job_id, "status": status, "summary": summary, "logs": logs, "failures": failures}

    # Dispatch hourly report notification if configured (never fails the sync job itself)
    try:
        from . import notify as _notify

        is_hourly = (job_id == "watched_hourly") or bool(jrow["schedule_hourly"])
        nres = _notify.notify_hourly_sync_result(
            db_path,
            result,
            trigger=trigger,
            is_hourly_job=is_hourly,
            shop=active_shop,
        )
        if nres and not nres.get("skipped"):
            result["notify"] = nres
            log(f"[通知推送] {'成功' if nres.get('ok') else '失败'} ({nres.get('title', '')})")
    except TaskCancelled:
        raise
    except Exception as exc:
        log(f"[通知推送] 异常：{exc}")

    return result


def _parse_sycm_daily_items(payload: dict) -> list[tuple[str, str, dict, dict[str, Any]]]:
    """Parse `sycm item-list` JSON into warehouse rows."""
    entries, _ = _page_data("sycm", payload)

    metric_keys = (
        "payAmt", "itmUv", "itmPv", "payItmCnt", "payByrCnt", "itemCartCnt", "itemCartByrCnt",
        "itemCltByrCnt", "seGuideUv", "seGuidePayByrCnt", "seGuidePayRate", "payRate",
        "crtAmt", "crtByrCnt", "crtItmQty", "crtRate", "visitCartRate", "visitCltRate",
        "uvAvgValue", "payPct", "itmBounceRate", "itmStayTime", "stayTimeAvg",
        "newPayByrCnt", "payOldByrCnt", "olderPayAmt", "sucRefundAmt", "rfdSucGoodsAmt",
        "subPayOrdAmt", "subPayOrdItmQty", "juPayAmt", "mtdPayAmt", "mtdPayItmCnt", "ytdPayAmt",
    )
    rows: list[tuple[str, str, dict, dict[str, Any]]] = []
    for r in entries:
        if not isinstance(r, dict):
            continue
        item = r.get("item") if isinstance(r.get("item"), dict) else {}
        raw_id = item.get("itemId")
        if raw_id is None:
            rid_obj = r.get("itemId")
            raw_id = rid_obj.get("value") if isinstance(rid_obj, dict) else rid_obj
        iid = str(raw_id or "").strip()
        if not iid:
            continue
        title = str(item.get("title") or iid).strip()
        attrs: dict[str, Any] = {}
        for k in ("cateId", "cateLevel1Id", "cateLevel2Id", "itemStatus", "hasSku"):
            if k in r and r[k] is not None:
                v = r[k]
                attrs[k] = v.get("value") if isinstance(v, dict) else v
        if "online" in item:
            attrs["reported_online"] = item.get("online")
        metrics = {k: r[k] for k in metric_keys if k in r and r[k] is not None}
        rows.append((iid, title, attrs, metrics))
    return rows


_ALIMAMA_LIVE_AD_METRICS = (
    "charge", "adPv", "click", "ctr", "ecpc", "cartInshopNum", "cartDirNum", "cartIndirNum",
    "itemColInshopNum", "shopColDirNum", "colCartNum", "alipayInshopAmt", "alipayInshopNum",
    "alipayDirAmt", "alipayDirNum", "alipayIndirAmt", "alipayIndirNum", "roi", "cvr",
    "cartRate", "cartCost",
)
_ALIMAMA_AD_METRICS = _ALIMAMA_LIVE_AD_METRICS + (
    "alipayInshopUv", "alipayInshopCost", "colCartCost", "itemColCartCost",
    "gmvInshopNum", "inshopUv", "inshopPotentialUv", "inshopPotentialUvRate",
    "newAlipayInshopUv", "newAlipayInshopUvRate", "leadsNum", "lzNum",
)


def _parse_alimama_daily_campaigns(payload: dict, *, biz: str | None = None) -> list[tuple[str, str, dict, dict[str, Any]]]:
    """Parse `alimama report-campaign` JSON into warehouse rows."""
    entries, _ = _page_data("alimama", payload)

    attr_keys = ("sceneId", "originalSceneId", "originalSceneName", "scene1Name", "bizCode", "originalBizCode",
                 "displayStatus", "onlineStatus", "gmtCreate", "gmtModified", "dayBudget", "totalBudget",
                 "launchPeriodDisplayTime")
    rows: list[tuple[str, str, dict, dict[str, Any]]] = []
    for r in entries:
        if not isinstance(r, dict) or not str(r.get("campaignId") or "").strip():
            continue
        cid = str(r["campaignId"]).strip()
        title = str(r.get("campaignName") or cid)
        attrs = {k: r[k] for k in attr_keys if k in r and r[k] is not None}
        if biz is not None:
            attrs["bizCode"] = biz
        attrs["campaign_id"] = cid
        metrics = {k: r[k] for k in _ALIMAMA_AD_METRICS if k in r and r[k] is not None}
        rows.append((_campaign_entity_id(cid, title, attrs), title, attrs, metrics))
    return rows


def _campaign_entity_id(cid: str, title: str, attrs: dict[str, Any]) -> str:
    channel = _campaign_channel(attrs, title)
    return f"{channel}:{cid}" if channel else cid


def _page_data(platform: str, payload: Any) -> tuple[list, int | None]:
    list_key, count_key = ("data", "recordCount") if platform == "sycm" else ("list", "count")
    envelope = payload
    count = None
    while isinstance(envelope, dict):
        if envelope.get("success") is False or envelope.get("code") not in (None, 0, "0", 200, "200"):
            raise RuntimeError("分页接口返回失败")
        raw_count = envelope.get(count_key)
        if raw_count is not None:
            if isinstance(raw_count, bool) or not str(raw_count).isascii() or not str(raw_count).isdigit():
                raise RuntimeError("分页接口声明总数格式异常")
            declared = int(raw_count)
            if count is not None and declared != count:
                raise RuntimeError("分页接口声明总数不一致")
            count = declared
        entries = envelope.get(list_key)
        if isinstance(entries, list):
            return entries, count
        envelope = envelope.get("data")
    if isinstance(envelope, list):
        return envelope, count
    raise RuntimeError("分页接口返回结构不含列表")


def _collect_pages(fetch, parse, *, platform: str, page_size: int, max_pages: int = 100, short_page_ends: bool = False):
    """Return unique rows, declared count, warehouse status and stop reason."""
    rows = {}
    expected = None
    for page in range(1, max_pages + 1):
        try:
            check_cancel()
            payload = fetch(page)
            check_cancel()
            if payload is None:
                return list(rows.values()), expected, "missing", "分页接口无响应"
            entries, count = _page_data(platform, payload)
            parsed = parse(payload)
        except (TaskCancelled, login_recovery.Paused):
            raise
        except Exception as exc:
            return list(rows.values()), expected, "error", exc
        if expected is None:
            expected = count
        page_rows = {row[0]: row for row in parsed}
        overlap = rows.keys() & page_rows.keys()
        for key, row in page_rows.items():
            rows.setdefault(key, row)
        if (count is not None and count != expected) or overlap or len(page_rows) != len(entries):
            break
        if expected is not None and len(rows) == expected:
            return list(rows.values()), expected, "matched_count" if rows else "empty", "已匹配声明总数"
        if expected is None and short_page_ends and len(entries) < page_size:
            return list(rows.values()), None, "returned" if rows else "empty", "已返回末页"
        if len(entries) != page_size or (expected is not None and len(rows) > expected):
            break
    return list(rows.values()), expected, "partial", "无法验证完整覆盖"


def _parse_daily_flow_roots(payload: dict) -> list[tuple[str, dict]]:
    entries, _ = _page_data("sycm", payload)
    roots = []
    for node in entries:
        if not isinstance(node, dict):
            continue
        page_id = node.get("pageId")
        if isinstance(page_id, dict):
            page_id = page_id.get("value")
        if page_id:
            roots.append((str(page_id), node))
    return roots


def daily_batch_coverage(dataset: str, status: str, row_count: int, source_count: int | None, note: str) -> str:
    status = str(status or "")
    note = str(note or "")
    row_count = int(row_count or 0)
    if isinstance(source_count, bool):
        return "truncated"
    if status == "error":
        return "failed"
    if status == "missing":
        return "unavailable"
    if status == "partial" or (source_count is not None and source_count != row_count):
        return "truncated"
    legacy_note = note.startswith("喵助理往日日结补全")
    if status == "empty" and row_count == 0 and source_count == 0 and not legacy_note:
        return "empty"
    if status == "matched_count" and row_count > 0 and source_count == row_count and not legacy_note:
        return "complete"
    limit = 50 if dataset == "sycm.daily_items" else 100
    if row_count >= limit:
        return "truncated"
    return "legacy" if row_count > 0 else "unavailable"


def _load_daily_campaign_rows(
    conn: sqlite3.Connection, shop: str, day: str,
) -> list[tuple[str, str, dict[str, Any], dict[str, Any]]]:
    rows = conn.execute(
        "SELECT entity_id, title, attrs FROM warehouse_row "
        "WHERE shop = ? AND dataset = 'alimama.campaigns' AND scope = '15d' AND report_date = ?",
        (shop, day),
    ).fetchall()
    if not rows:
        return []
    metrics: dict[str, dict[str, Any]] = {}
    for entity_id, metric, value in conn.execute(
        "SELECT entity_id, metric, value FROM warehouse_metric "
        "WHERE shop = ? AND dataset = 'alimama.campaigns' AND scope = '15d' AND report_date = ?",
        (shop, day),
    ):
        metrics.setdefault(str(entity_id), {})[str(metric)] = value
    out: list[tuple[str, str, dict[str, Any], dict[str, Any]]] = []
    for entity_id, title, raw_attrs in rows:
        try:
            attrs = json.loads(raw_attrs)
        except (TypeError, ValueError):
            continue
        if not isinstance(attrs, dict):
            continue
        out.append((str(entity_id), str(title or entity_id), attrs, metrics.get(str(entity_id), {})))
    return out


def _mapping_missing_daily_days(
    conn: sqlite3.Connection, shop: str, days: list[str], watched_iids: list[str],
) -> set[str]:
    if not watched_iids:
        return set()
    day_set = set(days)
    ready_days: set[str] = set()
    for dt, sc, st, rc, source_count, note in conn.execute(
        "SELECT report_date, scope, status, row_count, source_count, note FROM warehouse_batch "
        "WHERE shop = ? AND dataset = 'alimama.campaigns' AND scope = '15d'",
        (shop,),
    ):
        day = str(dt)
        if day in day_set and daily_batch_coverage("alimama.campaigns", st, rc, source_count, note) in ("complete", "empty"):
            ready_days.add(day)
    missing: set[str] = set()
    for day in ready_days:
        rows = _load_daily_campaign_rows(conn, shop, day)
        if rows and _unmapped_daily_campaign_keys(conn, shop, day, rows):
            missing.add(day)
    return missing


def _ad_batch_has_complete_rows(conn: sqlite3.Connection, shop: str, day: str) -> bool:
    row = conn.execute(
        "SELECT status, row_count, source_count, note FROM warehouse_batch "
        "WHERE shop = ? AND dataset = 'alimama.campaigns' AND scope = '15d' AND report_date = ?",
        (shop, day),
    ).fetchone()
    if not row:
        return False
    return (
        daily_batch_coverage("alimama.campaigns", *row) == "complete"
        and int(row[1] or 0) > 0
    )


def find_missing_daily_dates(
    db_path: Path = DEFAULT_DB,
    shop: str | None = None,
    lookback_days: int = 30,
) -> list[tuple[str, bool, bool, list[str]]]:
    """Return [(date_str, missing_sycm, missing_alimama, missing_flow_item_ids), ...] within [yesterday-(lookback-1) .. yesterday]."""
    active_shop = _infer_shop(db_path, shop)
    yesterday = datetime.now(CN).date() - timedelta(days=1)
    days = [(yesterday - timedelta(days=i)).isoformat() for i in range(max(1, int(lookback_days)) - 1, -1, -1)]
    has_sycm: set[str] = set()
    has_ad: set[str] = set()
    has_flow: set[tuple[str, str]] = set()
    empty_sycm: set[str] = set()
    empty_ad: set[str] = set()
    empty_flow: set[tuple[str, str]] = set()
    watched_iids: list[str] = []
    mapping_missing: set[str] = set()
    if db_path.is_file():
        with read_connection(db_path) as conn:
            watched_iids = [
                str(r[0]) for r in conn.execute(
                    "SELECT item_id FROM watched_items WHERE shop = ? AND enabled = 1"
                    " ORDER BY sort_order ASC, added_at ASC, item_id ASC",
                    (active_shop,),
                ).fetchall()
            ]
            for ds, dt, sc, rc, st, source_count, note in conn.execute(
                """
                SELECT dataset, report_date, scope, row_count, status, source_count, note
                FROM warehouse_batch
                WHERE shop = ? AND dataset IN ('sycm.daily_items', 'alimama.campaigns', 'sycm.daily_item_flow')
                """,
                (active_shop,),
            ):
                day = str(dt)
                if ds == "sycm.daily_items" and sc == "rank":
                    coverage = daily_batch_coverage(ds, st, rc, source_count, note)
                    if coverage in ("complete", "empty"):
                        has_sycm.add(day)
                        if coverage == "empty":
                            empty_sycm.add(day)
                elif ds == "alimama.campaigns" and sc == "15d":
                    coverage = daily_batch_coverage(ds, st, rc, source_count, note)
                    if coverage in ("complete", "empty"):
                        has_ad.add(day)
                        if coverage == "empty":
                            empty_ad.add(day)
                elif ds == "sycm.daily_item_flow" and st in ("matched_count", "returned", "empty"):
                    parts = str(sc or "").split(":", 2)
                    if len(parts) == 3 and parts[:2] == ["day", day]:
                        key = (day, parts[2])
                        has_flow.add(key)
                        if st == "empty" and int(rc or 0) == 0:
                            empty_flow.add(key)
            mapping_missing = _mapping_missing_daily_days(conn, active_shop, days, watched_iids)
    yesterday_s = yesterday.isoformat()
    pending_all_empty = bool(watched_iids) and (
        yesterday_s in empty_sycm
        and yesterday_s in empty_ad
        and all((yesterday_s, iid) in empty_flow for iid in watched_iids)
    )
    out: list[tuple[str, bool, bool, list[str]]] = []
    for d in days:
        ms = d not in has_sycm
        ma = d not in has_ad
        mf = [iid for iid in watched_iids if (d, iid) not in has_flow]
        if d in mapping_missing:
            ma = True
        if d == yesterday_s and pending_all_empty:
            ms = True
            ma = True
            mf = list(watched_iids)
        if ms or ma or mf:
            out.append((d, ms, ma, mf))
    return out


_DAILY_RANK_VALID_STATUSES = ("matched_count", "returned", "empty")
_DAILY_RANK_RETRY_STATUSES = ("timeout", "error", "unavailable")


def _known_watched_cate_ids(
    conn: sqlite3.Connection,
    active_shop: str,
    watched_iids: list[str],
) -> set[str]:
    """Watched item ids whose category is already known locally or from cache."""
    watched = set(watched_iids)
    known: set[str] = set()
    try:
        for eid, attrs_raw in conn.execute(
            "SELECT entity_id, attrs FROM warehouse_row "
            "WHERE shop = ? AND dataset = 'sycm.daily_items' AND scope = 'rank'",
            (active_shop,),
        ):
            iid = str(eid)
            if iid not in watched:
                continue
            try:
                attrs = json.loads(attrs_raw or "{}")
            except (TypeError, ValueError):
                attrs = {}
            if isinstance(attrs, dict) and (attrs.get("cateId") or attrs.get("cateLevel2Id")):
                known.add(iid)
    except sqlite3.OperationalError:
        pass
    prefix = f"item_cate:{active_shop}:"
    try:
        for key, value_raw in conn.execute(
            "SELECT key, value_json FROM miao_settings WHERE key LIKE ?",
            (f"{prefix}%",),
        ):
            iid = str(key)[len(prefix):]
            if iid not in watched:
                continue
            try:
                saved = json.loads(value_raw or "{}")
            except (TypeError, ValueError):
                saved = {}
            if isinstance(saved, dict) and saved.get("cate_id"):
                known.add(iid)
    except sqlite3.OperationalError:
        pass
    return known


def _find_missing_daily_rank_dates(
    db_path: Path,
    active_shop: str,
    lookback_days: int = 30,
    *,
    plan_dates: set[str] | None = None,
) -> dict[str, list[str]]:
    """Return ``{date_str: missing_item_ids}`` needing daily market rank backfill.

    Only dates that already have settled daily data (or are already in the
    caller's ``plan_dates``) are considered.  A date is returned when its
    ``sycm.daily_market_rank`` batch is absent/invalid (``partial`` / ``error``)
    or when any enabled watched item is missing or has a retryable failed
    status.  A persisted ``no_category`` row is also retried once that item
    now has a known local category.  Dates with no rank batch at all are only
    included when at least one watched item already has a known category (from
    local ``sycm.daily_items`` attrs or the ``item_cate:{shop}:{iid}`` cache),
    which keeps legacy fixtures without category evidence untouched while
    letting upgraded databases receive their first rank backfill.
    """
    if not db_path.is_file():
        return {}
    yesterday = datetime.now(CN).date() - timedelta(days=1)
    days = [
        (yesterday - timedelta(days=i)).isoformat()
        for i in range(max(1, int(lookback_days)) - 1, -1, -1)
    ]
    day_set = set(days)
    if not day_set:
        return {}
    planned = set(plan_dates or ())
    out: dict[str, list[str]] = {}
    try:
        with read_connection(db_path) as conn:
            watched_iids = [
                str(r[0]) for r in conn.execute(
                    "SELECT item_id FROM watched_items WHERE shop = ? AND enabled = 1"
                    " ORDER BY sort_order ASC, added_at ASC, item_id ASC",
                    (active_shop,),
                ).fetchall()
            ]
            if not watched_iids:
                return {}
            settled_daily: set[str] = set()
            try:
                for ds, dt, sc, rc, st, source_count, note in conn.execute(
                    "SELECT dataset, report_date, scope, row_count, status, source_count, note "
                    "FROM warehouse_batch WHERE shop = ? AND dataset = 'sycm.daily_items' "
                    "AND scope = 'rank'",
                    (active_shop,),
                ):
                    day = str(dt)
                    if day not in day_set:
                        continue
                    if daily_batch_coverage(ds, st, rc, source_count, note) in ("complete", "empty"):
                        settled_daily.add(day)
            except sqlite3.OperationalError:
                pass
            candidates = [day for day in days if day in settled_daily or day in planned]
            if not candidates:
                return {}
            rank_batch_status: dict[str, str] = {}
            try:
                for dt, st in conn.execute(
                    "SELECT report_date, status FROM warehouse_batch "
                    "WHERE shop = ? AND dataset = 'sycm.daily_market_rank' AND scope = 'rank'",
                    (active_shop,),
                ):
                    day = str(dt)
                    if day in day_set:
                        rank_batch_status[day] = str(st or "")
            except sqlite3.OperationalError:
                pass
            rank_row_status: dict[str, dict[str, str]] = {}
            try:
                for dt, eid, attrs_raw in conn.execute(
                    "SELECT report_date, entity_id, attrs FROM warehouse_row "
                    "WHERE shop = ? AND dataset = 'sycm.daily_market_rank' AND scope = 'rank'",
                    (active_shop,),
                ):
                    day = str(dt)
                    if day not in day_set:
                        continue
                    try:
                        attrs = json.loads(attrs_raw or "{}")
                    except (TypeError, ValueError):
                        attrs = {}
                    status = str((attrs or {}).get("status") or "").strip().lower()
                    rank_row_status.setdefault(day, {})[str(eid)] = status
            except sqlite3.OperationalError:
                pass
            known_cate_items = _known_watched_cate_ids(conn, active_shop, watched_iids)
            for day in candidates:
                batch_status = rank_batch_status.get(day)
                if batch_status is None:
                    if known_cate_items:
                        out[day] = list(watched_iids)
                    continue
                if batch_status not in _DAILY_RANK_VALID_STATUSES:
                    out[day] = list(watched_iids)
                    continue
                rows = rank_row_status.get(day, {})
                missing = [
                    iid for iid in watched_iids
                    if iid not in rows
                    or rows[iid] in _DAILY_RANK_RETRY_STATUSES
                    or (rows[iid] == "no_category" and iid in known_cate_items)
                ]
                if missing:
                    out[day] = missing
    except sqlite3.OperationalError:
        return out
    return out


_PROMO_DATE_KEYS = (
    "statDate", "stat_date", "reportDate", "report_date", "reportDay", "report_day",
    "date", "day", "bizDate", "biz_date", "theDate", "dt",
    "statDateStr", "dateStr", "dayStr", "bizDateStr",
)
_PROMO_MAX_SPAN_DAYS = 31
_PROMO_MAX_PAGES = 50
_PROMO_PAGE_SIZE = 100


def _plan_metrics_zero_impact(metrics: dict[str, Any]) -> bool:
    """True only for an explicit all-zero delivery row (not unknown/missing fields)."""
    if not isinstance(metrics, dict) or not metrics:
        return False
    if "charge" not in metrics or metrics.get("charge") is None:
        return False
    values: list[float] = []
    for value in metrics.values():
        if value is None:
            continue
        numeric = _num(value)
        if numeric is None:
            return False
        values.append(numeric)
    return bool(values) and all(value == 0 for value in values)


def _unmapped_daily_campaign_keys(
    conn: sqlite3.Connection,
    shop: str,
    day: str,
    rows: list[tuple[str, str, dict, dict[str, Any]]],
) -> set[tuple[str, str]]:
    keys: list[tuple[str, str]] = []
    for entity_id, title, attrs, metrics in rows:
        if _plan_metrics_zero_impact(metrics):
            continue
        cid = str(attrs.get("campaign_id") or entity_id).strip()
        if not cid:
            continue
        channel = _campaign_channel(attrs, title or "")
        if channel not in ("ztc", "crowd", "site", "video"):
            continue
        keys.append((channel, cid))
    unique = list(dict.fromkeys(keys))
    if not unique:
        return set()
    mapping = _promo_item_map(
        conn, shop, day, f"{day}T23:59:59.999999+08:00", allow_future_fallback=True,
    )
    ambiguous = _ambiguous_campaign_ids(unique)
    return {key for key in unique if not _mapped_campaign_items(mapping, key, ambiguous)}


def _chunk_dates_by_span(dates: list[str], max_span_days: int = _PROMO_MAX_SPAN_DAYS) -> list[list[str]]:
    ordered = sorted({date.fromisoformat(day) for day in dates})
    chunks: list[list[date]] = []
    for day in ordered:
        if not chunks or (day - chunks[-1][0]).days + 1 > max_span_days:
            chunks.append([day])
        else:
            chunks[-1].append(day)
    return [[day.isoformat() for day in chunk] for chunk in chunks]


@_collection_operation(background=True)
def backfill_daily_settled(
    db_path: Path = DEFAULT_DB,
    *,
    shop: str | None = None,
    dates: list[str] | None = None,
    lookback_days: int = 30,
    delay: float = 1.5,
    trigger: str = "ui",
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
    cancel_check: Callable[[], None] | None = None,
    seal_commit: Callable[[], None] | None = None,
    on_run_id: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Backfill missing settled daily data (`sycm.daily_items` + `alimama.campaigns` + `sycm.daily_item_flow`) for past dates."""
    check_cancel(cancel_check)
    active_shop = _collection_shop(db_path, shop)
    now = datetime.now(CN)
    report_date = (now.date() - timedelta(days=1)).isoformat()
    run_id = f"daily_{now.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:4]}"
    started_at = now.isoformat(timespec="seconds")
    logs: list[str] = []

    watched_titles: dict[str, str] = {}
    if db_path.is_file():
        with write_connection(db_path, background=True) as conn:
            ensure_miao_schema(conn)
            for iid, title in _resolve_targets(conn, active_shop, "watched", ""):
                watched_titles[iid] = title

    check_cancel()
    if dates:
        all_watched = list(watched_titles.keys())
        cleaned_dates: set[str] = set()
        for raw_date in dates:
            text = str(raw_date or "").strip()
            if not text:
                continue
            normalized = _normalize_promo_day(text)
            if normalized is None:
                raise ValueError(f"补全日期格式应为 YYYY-MM-DD：{text}")
            if normalized <= report_date:
                cleaned_dates.add(normalized)
        plan = [(d, True, True, list(all_watched), True) for d in sorted(cleaned_dates)]
    else:
        base_plan = find_missing_daily_dates(db_path, active_shop, lookback_days=lookback_days)
        plan_dates = {d for d, *_ in base_plan}
        rank_missing = _find_missing_daily_rank_dates(
            db_path, active_shop, lookback_days=lookback_days, plan_dates=plan_dates,
        )
        plan = [
            (d, need_sycm, need_ad, flow_iids, d in rank_missing)
            for d, need_sycm, need_ad, flow_iids in base_plan
        ]
        for d in sorted(rank_missing):
            if d not in plan_dates:
                plan.append((d, False, False, [], True))
        plan.sort(key=lambda entry: entry[0])

    check_cancel()
    step_total = sum(
        (1 if ms else 0) + (1 if ma else 0) + len(mf)
        for _, ms, ma, mf, *_ in plan
    )
    prog = {"job_name": "关注商品-日报", "step_done": 0, "step_total": step_total, "current_step": "正在扫描缺失日结日期..."}

    def emit(step_text: str | None = None, *, done_delta: int = 0) -> None:
        if done_delta:
            prog["step_done"] = min(prog["step_total"], prog["step_done"] + done_delta)
        if step_text is not None:
            prog["current_step"] = step_text
        if progress_cb is not None:
            try:
                progress_cb({
                    "job_id": "daily_backfill",
                    "job_name": prog["job_name"],
                    "step_done": prog["step_done"],
                    "step_total": prog["step_total"],
                    "current_step": prog["current_step"],
                    "logs": list(logs[-40:]),
                })
            except TaskCancelled:
                raise
            except Exception:
                pass

    def log(msg: str) -> None:
        line = f"[{datetime.now(CN).strftime('%H:%M:%S')}] {msg}"
        logs.append(line)
        if cancel_check is not None:
            _collection.session.cancel_logs = tuple(cancel_log(line) for line in logs[-30:])
        print(line, flush=True)
        emit()

    def make_retry_cb(label: str) -> Callable[[int, int, str], None]:
        def _on_retry(attempt: int, total: int, reason: str) -> None:
            log(f"{label} 请求超时或网络异常，5 秒后自动重试（第 {attempt}/{total} 次）：{reason}")
            emit(f"等待重试 {label}（{attempt}/{total}）...")
        return _on_retry

    def deliver_daily_report() -> dict[str, Any] | None:
        check_cancel()
        # Explicit historical-only requests do not trigger yesterday's delivery.
        if dates and not any(d.strip() == report_date for d in dates):
            return None
        try:
            from .notify import notify_daily_ready

            return notify_daily_ready(db_path, shop=active_shop, report_date=report_date)
        except TaskCancelled:
            raise
        except Exception as exc:
            log(f"[日报通知] 异常：{exc}")
            return None

    if not plan:
        check_cancel()
        if seal_commit is not None:
            seal_commit()
        msg = f"近 {lookback_days} 天（截至昨日）的日结数据已全部完整，无需补抓。"
        log(msg)
        result = {"run_id": run_id, "job_id": "daily_backfill", "status": "ok", "summary": msg, "filled_dates": [], "logs": logs}
        notification = deliver_daily_report()
        if notification is not None:
            result["notify"] = notification
        return result

    # An unrelated historical gap should not delay a ready report for yesterday.
    yesterday_in_plan = any(day == report_date for day, *_ in plan)
    notification = None if yesterday_in_plan else deliver_daily_report()

    _collection.session.run_id = run_id
    with write_connection(db_path, background=True) as conn:
        with conn:
            conn.execute(
                "INSERT INTO sync_runs(run_id, job_id, trigger, started_at, status, summary, log_text) VALUES(?,?,?,?,?,?,?)",
                (run_id, "daily_backfill", trigger, started_at, "running", f"补全 {len(plan)} 天往日日结", ""),
            )

    if on_run_id is not None:
        on_run_id(run_id)
    check_cancel()
    log(f"开始补全往日日结：共 {len(plan)} 天（{plan[0][0]} ~ {plan[-1][0]}），共 {step_total} 个接口请求")
    ok_count = 0
    err_parts: list[str] = []
    failures: list[dict[str, str]] = []
    filled_dates: list[str] = []
    mapping_candidates: dict[str, set[tuple[str, str]]] = {}
    mapping_failed_dates: set[str] = set()
    mapping_only_days: set[str] = set()
    mapping_filled = 0
    mapping_attempted = False

    with TemporaryDirectory(prefix="miao-daily-") as tmp:
        stage = Path(tmp).resolve()
        with write_connection(db_path, background=True) as conn:
            ensure_miao_schema(conn)
            with conn:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO dataset_catalog
                    VALUES('sycm.daily_item_flow', '生意参谋 / 单品日结流量来源', '店铺 × 日期 × 单品 × 来源节点', '无线端已结算单品流量来源树（含手淘搜索-商品及其他）')
                    """
                )
            for d, need_sycm, need_ad, flow_iids, need_rank in plan:
                check_cancel()
                day_ok = True
                day_sycm_empty: bool | None = None
                day_ad_empty: bool | None = None
                flow_empty_flags: list[bool] = []
                ad_mapping_only = (
                    not dates and need_ad and _ad_batch_has_complete_rows(conn, active_shop, d)
                )
                stamp = datetime.now(CN).isoformat(timespec="seconds")
                for needed, platform, dataset, scope, page_size, parser, label in (
                    (need_sycm, "sycm", "sycm.daily_items", "rank", 20, _parse_sycm_daily_items, "日结单品"),
                    (need_ad, "alimama", "alimama.campaigns", "15d", 100, _parse_alimama_daily_campaigns, "日结计划"),
                ):
                    check_cancel()
                    if not needed:
                        continue
                    if dataset == "alimama.campaigns" and ad_mapping_only:
                        rows = _load_daily_campaign_rows(conn, active_shop, d)
                        unmapped = _unmapped_daily_campaign_keys(conn, active_shop, d, rows) if watched_titles else set()
                        if unmapped:
                            mapping_candidates[d] = unmapped
                            mapping_only_days.add(d)
                            emit(f"正在重试 {d} 历史计划商品映射...")
                            log(f"[日结计划] {d} 已有完整计划数据，仅重试商品映射")
                        else:
                            ok_count += 1
                            log(f"[{label}] {d} 已完成（无需重试映射）")
                        emit(done_delta=1)
                        interruptible_wait(delay)
                        continue
                    emit(f"正在补全 {d} {label}...")
                    on_retry = make_retry_cb(f"[{label}] {d}")

                    def fetch(page: int):
                        if page > 1 and delay > 0:
                            interruptible_wait(delay)
                        if platform == "sycm":
                            args = ["item-list", "--date", d, "--limit", str(page_size), "--page", str(page)]
                        else:
                            args = ["report-campaign", "--date", d, "--limit", str(page_size),
                                    "--offset", str((page - 1) * page_size), "--window", "15", "--all-fields"]
                        return _call_json_cli(
                            platform, args, out_file=stage / f"{platform}-{d}-{page}.json",
                            on_retry=on_retry, db_path=db_path,
                        )

                    try:
                        rows, count, coverage, detail = _collect_pages(fetch, parser, platform=platform, page_size=page_size)
                        written = _save_wh_batch(
                            conn, active_shop, dataset, d, scope, stamp, rows, status=coverage,
                            source_count=count, expected_count=count,
                            failed_items=[] if coverage in ("matched_count", "empty") else [scope],
                            note=f"日结分页：{detail}" if isinstance(detail, str) else "日结分页：分片请求失败",
                        )
                        if coverage not in ("matched_count", "empty"):
                            if isinstance(detail, Exception):
                                raise detail
                            raise RuntimeError(detail)
                        if not written:
                            raise RuntimeError("本次空结果未覆盖已有有效日结数据")
                        if dataset == "sycm.daily_items":
                            day_sycm_empty = coverage == "empty" and len(rows) == 0
                        elif dataset == "alimama.campaigns":
                            day_ad_empty = coverage == "empty" and len(rows) == 0
                        if dataset == "alimama.campaigns" and watched_titles:
                            unmapped = _unmapped_daily_campaign_keys(conn, active_shop, d, rows)
                            if unmapped:
                                mapping_candidates[d] = unmapped
                        ok_count += 1
                        log(f"[{label}] {d} 成功 ({len(rows)} 条)")
                    except TaskCancelled:
                        raise
                    except Exception as exc:
                        day_ok = False
                        err_parts.append(f"{platform}:{d}")
                        _record_collection_failure(log, failures, platform, f"[{label}] {d}", exc)
                    emit(done_delta=1)
                    interruptible_wait(delay)

                for iid in flow_iids:
                    check_cancel()
                    title = watched_titles.get(iid, iid)
                    emit(f"正在补全 {d} 手淘搜索-商品及其他 ({title})...")
                    try:
                        def fetch_flow(page: int):
                            if page > 1 and delay > 0:
                                interruptible_wait(delay)
                            return _call_json_cli(
                                "sycm",
                                [
                                    "api", "/flow/v3/item/source/v3.json",
                                    "--param", f"itemId={iid}", "--param", "device=2", "--param", "belong=all",
                                    "--param", "dateType=day", "--param", f"dateRange={d}|{d}",
                                    "--param", f"page={page}", "--param", "pageSize=50",
                                    "--param", "order=desc", "--param", "orderBy=uv",
                                    "--param", "indexCode=uv,payByrCnt,payAmt,payRate",
                                ],
                                on_retry=make_retry_cb(f"[日结流量来源] {d} {iid}"),
                                db_path=db_path,
                            )

                        roots, count, coverage, detail = _collect_pages(
                            fetch_flow, _parse_daily_flow_roots, platform="sycm", page_size=50,
                            short_page_ends=True,
                        )
                        try:
                            rows = _flatten_flow_rows(iid, title, {"code": 0, "data": [node for _, node in roots]})
                        except (AttributeError, RuntimeError, TypeError) as exc:
                            rows, coverage, detail = [], "error", exc
                        written = _save_wh_batch(
                            conn, active_shop, "sycm.daily_item_flow", d, f"day:{d}:{iid}", stamp, rows,
                            status=coverage, source_count=count,
                            note="喵助理日结流量来源（预期数单位：商品；source_count 为根节点，行数含子节点）",
                            expected_count=1, failed_items=[] if coverage in ("matched_count", "returned", "empty") else [iid],
                        )
                        if coverage not in ("matched_count", "returned", "empty"):
                            if isinstance(detail, Exception):
                                raise detail
                            raise RuntimeError(detail)
                        if not written:
                            raise RuntimeError("本次空结果未覆盖已有有效流量来源数据")
                        flow_empty_flags.append(coverage == "empty" and len(rows) == 0)
                        ok_count += 1
                        emit(done_delta=1)
                        log(f"[日结流量来源] {d} {iid} 成功 ({len(rows)} 节点)")
                    except TaskCancelled:
                        raise
                    except Exception as exc:
                        day_ok = False
                        err_parts.append(f"flow:{d}:{iid}")
                        emit(done_delta=1)
                        _record_collection_failure(log, failures, "sycm", f"[日结流量来源] {d} {iid}", exc)
                    interruptible_wait(max(0.4, delay * 0.5))

                # 日结市场排行（生意参谋「市场 → 市场排行」离线类目交易总量日榜）
                if watched_titles and (
                    need_rank or (not dates and not _daily_market_rank_settled(conn, active_shop, d))
                ):
                    check_cancel()
                    emit(f"正在补全 {d} 日结市场排行...")
                    rank_rows: list[tuple[str, str, dict[str, Any], dict[str, Any]]] = []
                    rank_failed: list[str] = []
                    watched_iids = list(watched_titles.keys())
                    items_with_cates: list[tuple[str, str, str]] = []
                    cate_timeouts: dict[str, BaseException] = {}
                    rank_results: dict[str, dict[str, Any]] = {}
                    rank_hard_failure: BaseException | None = None
                    try:
                        token = _CATE_API_FALLBACK.set(False)
                        try:
                            for iid in watched_iids:
                                check_cancel()
                                try:
                                    cate_id, cate_name = _resolve_item_cate(
                                        db_path, active_shop, iid, propagate_timeout=True,
                                    )
                                except market_rank.MarketRankTimeoutError as exc:
                                    cate_timeouts[iid] = exc
                                    continue
                                items_with_cates.append((iid, cate_id, cate_name))
                        finally:
                            _CATE_API_FALLBACK.reset(token)
                        if items_with_cates:
                            market_api_caller = _market_rank_api_caller(
                                db_path, default_on_retry=make_retry_cb(f"[日结市场排行] {d}"),
                            )
                            cates_map = None
                            if any(cate_id for _, cate_id, _ in items_with_cates):
                                cates_map = market_rank.get_authorized_cates(
                                    db_path, active_shop, api_caller=market_api_caller,
                                )
                            rank_results = market_rank.lookup_watched_ranks(
                                db_path, active_shop, items_with_cates,
                                mode="daily", day=d, delay=max(0.3, delay * 0.5),
                                api_caller=market_api_caller, cates_map=cates_map,
                                on_retry=make_retry_cb(f"[日结市场排行] {d}"),
                                cancel_check=check_cancel,
                            )
                    except (TaskCancelled, login_recovery.Paused):
                        raise
                    except Exception as exc:
                        rank_hard_failure = exc
                        rank_results = {}
                        resolved = {iid: (cid, cname) for iid, cid, cname in items_with_cates}
                        for iid in watched_iids:
                            if iid in cate_timeouts:
                                continue
                            cid, cname = resolved.get(iid, ("", ""))
                            rank_results[iid] = _market_rank_failure_result(exc, iid, cid, cname)
                    for iid, exc in cate_timeouts.items():
                        rank_results.setdefault(iid, _market_rank_failure_result(exc, iid))
                    rank_stamp = datetime.now(CN).isoformat(timespec="seconds")
                    for iid in watched_iids:
                        res = rank_results.get(iid)
                        if not isinstance(res, dict):
                            res = _market_rank_failure_result(
                                RuntimeError("市场排行查询无结果"), iid,
                            )
                        status, attrs, metrics = _market_rank_row_payload(
                            iid, res, rank_stamp, daily=True,
                        )
                        rank_rows.append((iid, watched_titles.get(iid, iid), attrs, metrics))
                        if status in _MARKET_RANK_FAILURE_STATUSES or rank_hard_failure is not None:
                            rank_failed.append(iid)
                            day_ok = False
                            err_parts.append(f"market_rank:{d}:{iid}")
                            _record_collection_failure(
                                log, failures, "sycm", f"[日结市场排行] {d} {iid}",
                                market_rank.MarketRankTimeoutError(
                                    attrs["error"] or market_rank.TIMEOUT_ERROR
                                ) if status == "timeout" else RuntimeError(
                                    attrs["error"] or "市场排行查询失败"
                                ),
                            )
                    if not rank_failed:
                        rank_status = "matched_count" if rank_rows else "empty"
                    elif len(rank_failed) == len(watched_iids) and not rank_rows:
                        rank_status = "error"
                    else:
                        rank_status = "partial"
                    written = _save_wh_batch(
                        conn, active_shop, "sycm.daily_market_rank", d, "rank", rank_stamp, rank_rows,
                        status=rank_status, expected_count=len(watched_iids),
                        failed_items=rank_failed,
                        note="日结市场排行（预期数单位：商品；行数单位：商品）",
                    )
                    if written and rank_rows and not rank_failed:
                        log(f"[日结市场排行] {d} 成功 ({len(rank_rows)} 条)")
                    elif not written and rank_failed:
                        log(f"[日结市场排行] {d} 本次失败结果未覆盖已有有效榜单数据")

                if (
                    day_ok and d == report_date and watched_titles
                    and day_sycm_empty is True and day_ad_empty is True
                    and len(flow_empty_flags) == len(watched_titles) and all(flow_empty_flags)
                ):
                    day_ok = False
                    err_parts.append(f"待出数:{d}")
                    _record_collection_failure(
                        log, failures, "sycm", f"[日结待出数] {d}",
                        RuntimeError("昨日单品、计划、流量均返回 0，待平台出数"),
                    )
                    log(f"[日结待出数] {d} 单品、计划、流量均返回 0，待平台出数")
                if day_ok:
                    filled_dates.append(d)

            if mapping_candidates:
                mapping_attempted = True
                emit("正在补全历史计划商品映射...")
                for day in sorted(mapping_candidates):
                    check_cancel()
                    keys = mapping_candidates.get(day) or set()
                    try:
                        mres = backfill_historical_promo_units(
                            db_path, day, day, shop=active_shop, delay=delay,
                        )
                    except TaskCancelled:
                        raise
                    except Exception as exc:
                        mapping_failed_dates.add(day)
                        err_parts.append(f"promo_units:{day}")
                        _record_collection_failure(
                            log, failures, "alimama", f"[历史计划映射] {day}", exc,
                        )
                        log(f"[历史计划映射] {day} 失败，保留未知归因")
                    else:
                        mstatus = str(mres.get("status") or ("ok" if mres.get("ok") else "partial"))
                        still_failed = False
                        if mstatus == "ok" and mres.get("verified"):
                            mapping = _promo_item_map(
                                conn, active_shop, day, f"{day}T23:59:59.999999+08:00",
                                allow_future_fallback=True,
                            )
                            ambiguous = _ambiguous_campaign_ids(keys)
                            if any(not _mapped_campaign_items(mapping, key, ambiguous) for key in keys):
                                still_failed = True
                        elif mstatus != "ok":
                            still_failed = True
                        if still_failed:
                            mapping_failed_dates.add(day)
                            err_parts.append(f"promo_units:{day}")
                            _record_collection_failure(
                                log, failures, "alimama", f"[历史计划映射] {day}",
                                RuntimeError(str(mres.get("detail") or "历史计划商品映射不完整")),
                            )
                            log(f"[历史计划映射] {day} 未完整覆盖，标记为部分完成")
                        else:
                            mapping_filled += 1
                            if day in mapping_only_days:
                                ok_count += 1
                            log(f"[历史计划映射] {day} 成功")
                    if delay > 0:
                        time.sleep(delay)
                if mapping_failed_dates:
                    filled_dates = [day for day in filled_dates if day not in mapping_failed_dates]

            check_cancel()
            if seal_commit is not None:
                seal_commit()
            status = "ok" if not err_parts else (
                "partial" if (ok_count > 0 or mapping_attempted) else "error"
            )
            summary = f"日结补全：成功 {ok_count}/{step_total} 项（完整补齐 {len(filled_dates)}/{len(plan)} 天）"
            if err_parts:
                summary += f"；失败: {', '.join(err_parts[:6])}"
            finished_at = datetime.now(CN).isoformat(timespec="seconds")
            with conn:
                conn.execute(
                    "UPDATE sync_runs SET finished_at=?, status=?, summary=?, log_text=? WHERE run_id=?",
                    (finished_at, status, summary, "\n".join(logs), run_id),
                )

    emit(f"补全结束：{summary}")
    result = {
        "run_id": run_id,
        "job_id": "daily_backfill",
        "status": status,
        "summary": summary,
        "filled_dates": filled_dates,
        "logs": logs,
        "failures": failures,
        "mapping_filled_dates": mapping_filled,
    }
    if yesterday_in_plan:
        notification = deliver_daily_report()
    if notification is not None:
        result["notify"] = notification
    return result


def _normalize_promo_day(value: Any) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, dict):
        return _normalize_promo_day(value.get("value"))
    if isinstance(value, (int, float)):
        ts = float(value)
        if ts != ts or ts in (float("inf"), float("-inf")):
            return None
        if ts.is_integer() and 19000101 <= int(ts) <= 29991231:
            compact = str(int(ts))
            try:
                return date(int(compact[:4]), int(compact[4:6]), int(compact[6:8])).isoformat()
            except ValueError:
                return None
        if ts > 1e12:
            ts /= 1000.0
        try:
            return datetime.fromtimestamp(ts, CN).date().isoformat()
        except (OverflowError, OSError, ValueError):
            return None
    raw = str(value).strip()
    if not raw:
        return None
    if raw.isdigit():
        if len(raw) == 8:
            try:
                return date(int(raw[:4]), int(raw[4:6]), int(raw[6:8])).isoformat()
            except ValueError:
                return None
        if len(raw) in (10, 13):
            try:
                ts = int(raw) / (1000.0 if len(raw) == 13 else 1.0)
                return datetime.fromtimestamp(ts, CN).date().isoformat()
            except (OverflowError, OSError, ValueError):
                return None
        if len(raw) >= 8 and raw[:8].isdigit():
            try:
                return date(int(raw[:4]), int(raw[4:6]), int(raw[6:8])).isoformat()
            except ValueError:
                return None
        return None
    match = re.match(r"^(\d{4})[-/.]?(\d{1,2})[-/.]?(\d{1,2})", raw)
    if match:
        try:
            return date(int(match.group(1)), int(match.group(2)), int(match.group(3))).isoformat()
        except ValueError:
            return None
    return None


def _promo_row_day(row: dict) -> str | None:
    for key in _PROMO_DATE_KEYS:
        if key in row:
            day = _normalize_promo_day(row.get(key))
            if day:
                return day
    return None


def _promo_text_id(value: Any) -> str:
    if isinstance(value, dict):
        value = value.get("value", value.get("id"))
    if value is None or isinstance(value, (dict, list, bool)):
        return ""
    return str(value).strip()


def _item_id_from_promo_link(link: str) -> str:
    match = re.search(r"item\.htm\?[^#]*\bid=(\d+)", link)
    if not match:
        match = re.search(r"[?&]id=(\d+)", link)
    return match.group(1) if match else ""


def _parse_campaign_promotion_units_detail(
    payload: dict,
    *,
    start_date: str | None = None,
    end_date: str | None = None,
    allow_missing_date: bool | None = None,
) -> tuple[list[tuple[str, str, dict, dict[str, Any]]], int, int, int]:
    """Parse report rows, keeping each row on its actual report date.

    Returns (rows, invalid_row_count, duplicate_row_count, non_item_row_count).
    Rows with an explicit date outside the requested range are rejected instead
    of leaking across days. Missing dates are only accepted for a single-day
    request; unparseable dates are always rejected. Non-item promotions (e.g.
    SHORT_VIDEO / SHOP / LIVE without item.htm) are counted in non_item so they
    do not falsely fail campaign-to-item coverage checks.
    """
    if allow_missing_date is None:
        allow_missing_date = (
            start_date is None or end_date is None or start_date == end_date
        )
    data = payload.get("data") if isinstance(payload, dict) else None
    items = data.get("list") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return [], 0, 0, 0
    out: list[tuple[str, str, dict, dict[str, Any]]] = []
    seen: set[tuple[str, str, str, str]] = set()
    invalid = 0
    duplicate = 0
    non_item = 0
    for r in items:
        if not isinstance(r, dict):
            invalid += 1
            continue
        cid = _promo_text_id(r.get("campaignId"))
        if not cid:
            invalid += 1
            continue
        explicit_day = _promo_row_day(r)
        date_key_present = any(key in r for key in _PROMO_DATE_KEYS)
        if explicit_day is not None:
            if (start_date and explicit_day < start_date) or (end_date and explicit_day > end_date):
                invalid += 1
                continue
            day = explicit_day
        elif date_key_present or not allow_missing_date:
            invalid += 1
            continue
        else:
            day = start_date or ""
        biz = str(r.get("originalBizCode") or r.get("bizCode") or "").strip()
        scene_name = str(r.get("originalSceneName") or r.get("scene1Name") or "").strip()
        cname = str(r.get("campaignName") or "").strip()
        promos = r.get("promotions") if isinstance(r.get("promotions"), list) else []
        candidates: list[tuple[str, str]] = []
        non_item_types: list[str] = []
        for promo in promos:
            if not isinstance(promo, dict):
                continue
            link = str(promo.get("linkUrl") or "")
            pid = _promo_text_id(promo.get("promotionId"))
            if not pid and "item.htm" in link:
                pid = _item_id_from_promo_link(link)
            ptype = str(promo.get("subPromotionTypeStr") or "").upper()
            if pid and (ptype == "ITEM" or "item.htm" in link):
                candidates.append((pid, str(promo.get("promotionName") or "").strip()))
            elif ptype and ptype != "ITEM" and "item.htm" not in link:
                non_item_types.append(ptype)
        if not candidates:
            link = str(r.get("linkUrl") or "")
            pid = _promo_text_id(r.get("promotionId"))
            if not pid and "item.htm" in link:
                pid = _item_id_from_promo_link(link)
            top_ptype = str(r.get("subPromotionTypeStr") or "").upper()
            if pid and "item.htm" in link:
                candidates.append((pid, str(r.get("promotionName") or cname).strip()))
            elif (top_ptype and top_ptype != "ITEM" and "item.htm" not in link) or (
                promos and len(non_item_types) == len(promos)
            ):
                non_item += 1
                continue
        for iid, title in candidates:
            key = (day, biz, cid, iid)
            if key in seen:
                duplicate += 1
                continue
            seen.add(key)
            entity_id = (
                f"report:{day}:{biz or 'unit'}:{cid}:{iid}" if day
                else f"report:{biz or 'unit'}:{cid}:{iid}"
            )
            attrs: dict[str, Any] = {
                "item_id": iid,
                "campaign_id": cid,
                "bizCode": biz,
                "originalBizCode": biz,
                "originalSceneName": scene_name,
                "campaignName": cname,
                "source": "report_campaign_promotion",
            }
            if day:
                attrs["report_date"] = day
            out.append((entity_id, title or iid, attrs, {}))
    return out, invalid, duplicate, non_item


def _parse_campaign_promotion_units_meta(
    payload: dict,
    *,
    start_date: str | None = None,
    end_date: str | None = None,
    allow_missing_date: bool | None = None,
) -> tuple[list[tuple[str, str, dict, dict[str, Any]]], int, int]:
    rows, invalid, duplicate, _ = _parse_campaign_promotion_units_detail(
        payload,
        start_date=start_date,
        end_date=end_date,
        allow_missing_date=allow_missing_date,
    )
    return rows, invalid, duplicate


def _parse_campaign_promotion_units(
    payload: dict,
    *,
    start_date: str | None = None,
    end_date: str | None = None,
) -> list[tuple[str, str, dict, dict[str, Any]]]:
    """Extract official (campaign_id -> item_id) rows from /report/query.json (campaign x promotion)."""
    rows, _, _, _ = _parse_campaign_promotion_units_detail(payload, start_date=start_date, end_date=end_date)
    return rows


def _validate_promo_date(value: str, label: str) -> date:
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"{label} 不能为空")
    day = _normalize_promo_day(text)
    if day is None:
        raise ValueError(f"{label}格式应为 YYYY-MM-DD")
    return date.fromisoformat(day)


def _parse_shortvideo_adgroups(
    payload: Any,
    *,
    day: str = "",
    campaign_ids: set[str] | None = None,
    campaign_names: dict[str, str] | None = None,
) -> list[tuple[str, str, dict, dict[str, Any]]]:
    """Extract (campaign_id -> item_id) rows from onebpShortVideo adgroup findPage response."""
    if not isinstance(payload, dict):
        return []
    data = payload.get("data")
    items = data.get("list") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return []
    out: list[tuple[str, str, dict, dict[str, Any]]] = []
    seen: set[tuple[str, str, str]] = set()
    for ag in items:
        if not isinstance(ag, dict):
            continue
        cid = _promo_text_id(ag.get("campaignId"))
        agid = _promo_text_id(ag.get("adgroupId"))
        if not cid:
            continue
        if campaign_ids is not None and cid not in campaign_ids:
            continue
        cname = str(
            ag.get("campaignName")
            or (campaign_names or {}).get(cid)
            or ""
        ).strip()
        mat = ag.get("material") if isinstance(ag.get("material"), dict) else {}
        short_items = mat.get("shortVItems") if isinstance(mat.get("shortVItems"), list) else []
        candidates: list[tuple[str, str]] = []
        for entry in short_items:
            if not isinstance(entry, dict):
                continue
            iid = _promo_text_id(entry.get("id") or entry.get("itemId") or entry.get("materialId"))
            if iid:
                candidates.append((iid, str(entry.get("title") or ag.get("adgroupName") or "").strip()))
        if not candidates:
            fallback_iid = _promo_text_id(ag.get("itemId"))
            if fallback_iid:
                candidates.append((fallback_iid, str(ag.get("adgroupName") or "").strip()))
        for iid, title in candidates:
            if day:
                dedup_key = (day, cid, iid)
                if dedup_key in seen:
                    continue
                seen.add(dedup_key)
                eid = f"report:{day}:onebpShortVideo:{cid}:{iid}"
                attrs: dict[str, Any] = {
                    "item_id": iid,
                    "campaign_id": cid,
                    "bizCode": "onebpShortVideo",
                    "originalBizCode": "onebpShortVideo",
                    "originalSceneName": "超级短视频",
                    "campaignName": cname,
                    "source": "shortvideo_adgroup",
                    "report_date": day,
                }
            else:
                unit_key = agid or cid
                dedup_key = (unit_key, cid, iid)
                if dedup_key in seen:
                    continue
                seen.add(dedup_key)
                eid = f"onebpShortVideo:{unit_key}:{iid}"
                attrs = {
                    "item_id": iid,
                    "campaign_id": cid,
                    "adgroup_id": agid,
                    "campaignName": cname,
                    "biz": "onebpShortVideo",
                    "bizCode": "onebpShortVideo",
                    "originalBizCode": "onebpShortVideo",
                    "source": "shortvideo_adgroup",
                }
                if ag.get("onlineStatus") is not None:
                    attrs["online_status"] = ag.get("onlineStatus")
            out.append((eid, title or iid, attrs, {}))
    return out


def _fetch_shortvideo_promo_units(
    db_path: Path,
    *,
    delay: float = 0.5,
    on_retry: Callable[[int, int, str], None] | None = None,
    campaign_ids: set[str] | None = None,
    day: str = "",
    campaign_names: dict[str, str] | None = None,
) -> list[tuple[str, str, dict, dict[str, Any]]]:
    """Fetch onebpShortVideo adgroups and extract bound item IDs via material.shortVItems."""
    page_size = 50
    offset = 0
    total: int | None = None
    rows_by_id: dict[str, tuple[str, str, dict, dict[str, Any]]] = {}
    seen_raw: set[str] = set()
    for page in range(1, _PROMO_MAX_PAGES + 1):
        check_cancel()
        if page > 1 and delay > 0:
            time.sleep(delay)
        body: dict[str, Any] = {
            "bizCode": "onebpShortVideo",
            "mx_bizCode": "onebpShortVideo",
            "offset": offset,
            "pageSize": page_size,
            "statusList": ["start", "pause", "end"],
        }
        if campaign_ids and len(campaign_ids) == 1:
            only_cid = next(iter(campaign_ids))
            if only_cid.isdigit():
                body["campaignId"] = int(only_cid)
        payload = _call_json_cli(
            "alimama",
            ["api", "/adgroup/horizontal/findPage.json?bizCode=onebpShortVideo", "--method", "POST", "--body", json.dumps(body, ensure_ascii=False)],
            on_retry=on_retry,
            db_path=db_path,
        )
        if not isinstance(payload, dict) or payload.get("success") is False:
            break
        data = payload.get("data")
        raw_list = data.get("list") if isinstance(data, dict) else None
        if not isinstance(raw_list, list) or not raw_list:
            break
        sigs = [json.dumps(item, ensure_ascii=False, sort_keys=True, default=str) for item in raw_list]
        if any(sig in seen_raw for sig in sigs):
            break
        seen_raw.update(sigs)
        raw_count = data.get("count")
        if raw_count is not None and not isinstance(raw_count, bool) and str(raw_count).strip().isdigit():
            total = int(str(raw_count).strip())
        for row in _parse_shortvideo_adgroups(
            payload, day=day, campaign_ids=campaign_ids, campaign_names=campaign_names,
        ):
            rows_by_id.setdefault(row[0], row)
        offset += len(raw_list)
        if len(raw_list) < page_size or (total is not None and offset >= total):
            break
    return list(rows_by_id.values())


def _fetch_campaign_promotion_day(
    db_path: Path,
    day: str,
    *,
    delay: float,
    page_size: int,
    allow_missing_date: bool,
) -> dict[str, Any]:
    rows_by_id: dict[str, tuple[str, str, dict, dict[str, Any]]] = {}
    seen_entities: set[str] = set()
    seen_raw_rows: set[str] = set()
    total: int | None = None
    raw_entries = 0
    invalid_rows = 0
    duplicate_rows = 0
    non_item_rows = 0
    shortvideo_cids: dict[str, str] = {}
    status = "partial"
    detail = ""
    offset = 0
    for page in range(1, _PROMO_MAX_PAGES + 1):
        check_cancel()
        if page > 1 and delay > 0:
            time.sleep(delay)
        body = {
            "bizCode": "universalBP",
            "fromRealTime": False,
            "source": "baseReport",
            "from": "pcBaseReport",
            "byPage": True,
            "byPageWithoutCount": False,
            "totalTag": True,
            "needCountAccelerate": True,
            "rptType": "campaign",
            "queryDomains": ["campaign", "promotion"],
            "queryFieldIn": ["charge"],
            "startTime": day,
            "endTime": day,
            "splitType": "day",
            "effectEqual": 15,
            "havingList": [],
            "pageSize": page_size,
            "pageNo": page,
            "offset": offset,
            "orderField": "charge",
            "orderBy": "desc",
            "unifyType": "zhai",
        }
        payload = _call_json_cli(
            "alimama",
            ["api", "/report/query.json", "--method", "POST", "--body", json.dumps(body, ensure_ascii=False)],
            db_path=db_path,
        )
        if not isinstance(payload, dict) or payload.get("success") is False:
            raise RuntimeError("万相台历史计划商品报表返回失败")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise RuntimeError("万相台历史计划商品报表未返回数据对象")
        raw_list = data.get("list")
        if not isinstance(raw_list, list):
            raise RuntimeError("万相台历史计划商品报表未返回列表")
        raw_signatures = [
            json.dumps(item, ensure_ascii=False, sort_keys=True, default=str) for item in raw_list
        ]
        if len(set(raw_signatures)) != len(raw_signatures):
            status, detail = "partial", "单页返回重复行"
            break
        if any(signature in seen_raw_rows for signature in raw_signatures):
            status, detail = "partial", "分页返回重复行"
            break
        seen_raw_rows.update(raw_signatures)
        raw_count = data.get("count")
        if raw_count is not None:
            if isinstance(raw_count, bool) or not str(raw_count).strip().isdigit():
                raise RuntimeError("万相台历史计划商品报表声明总数格式异常")
            page_total = int(str(raw_count).strip())
            if total is None:
                total = page_total
            elif total != page_total:
                status, detail = "partial", "分页声明总数不一致"
                break
        parsed, invalid, duplicate, non_item = _parse_campaign_promotion_units_detail(
            payload,
            start_date=day,
            end_date=day,
            allow_missing_date=allow_missing_date,
        )
        invalid_rows += invalid
        duplicate_rows += duplicate
        non_item_rows += non_item
        raw_entries += len(raw_list)
        page_ids = {row[0] for row in parsed}
        if page_ids & seen_entities:
            status, detail = "partial", "分页返回重复计划商品"
            break
        seen_entities.update(page_ids)
        for row in parsed:
            rows_by_id.setdefault(row[0], row)
        for raw_item in raw_list:
            if not isinstance(raw_item, dict):
                continue
            raw_cid = _promo_text_id(raw_item.get("campaignId"))
            if not raw_cid:
                continue
            raw_cname = str(raw_item.get("campaignName") or "").strip()
            if _campaign_channel(raw_item, raw_cname) == "video":
                shortvideo_cids.setdefault(raw_cid, raw_cname)
        if invalid_rows:
            status, detail = "partial", "报表含无法识别日期或计划的行"
            break
        if duplicate_rows:
            status, detail = "partial", "报表含重复计划商品行"
            break
        if raw_entries and (len(rows_by_id) + non_item_rows) < raw_entries:
            status, detail = "partial", "解析后的计划商品行数少于原始行数"
            break
        if not raw_list:
            if total is None:
                status, detail = "partial", "未声明总数且返回空列表"
            elif total == 0 and raw_entries == 0:
                status, detail = "empty", "已匹配声明总数"
            elif raw_entries >= total:
                status, detail = "matched_count", "已匹配声明总数"
            else:
                status, detail = "partial", "返回行数少于声明总数"
            break
        if total is not None:
            if raw_entries > total:
                status, detail = "partial", "返回行数超过声明总数"
                break
            if raw_entries == total:
                status, detail = "matched_count", "已匹配声明总数"
                break
            if len(raw_list) < page_size:
                status, detail = "partial", "末页行数少于声明总数"
                break
        elif len(raw_list) < page_size:
            status, detail = ("returned", "已返回末页") if raw_entries else ("partial", "未返回有效行")
            break
        if page >= _PROMO_MAX_PAGES:
            status, detail = "partial", "超出分页调用预算"
            break
        offset += page_size
    if status in ("matched_count", "returned") and shortvideo_cids:
        try:
            sv_rows = _fetch_shortvideo_promo_units(
                db_path,
                delay=delay,
                campaign_ids=set(shortvideo_cids),
                day=day,
                campaign_names=shortvideo_cids,
            )
        except (TaskCancelled, login_recovery.Paused):
            raise
        except Exception:
            sv_rows = []
        for row in sv_rows:
            rows_by_id.setdefault(row[0], row)
    if status in ("matched_count", "returned") and not rows_by_id:
        if raw_entries > 0:
            status, detail = "partial", "报表行未包含可用商品映射"
        else:
            status, detail = "empty", "无可用商品映射"
    return {
        "status": status,
        "detail": detail,
        "rows": list(rows_by_id.values()),
        "raw_entries": raw_entries,
        "total": total,
    }


@_collection_operation
def backfill_historical_promo_units(
    db_path: Path = DEFAULT_DB,
    start_date: str = "",
    end_date: str = "",
    *,
    shop: str | None = None,
    delay: float = 0.5,
) -> dict[str, Any]:
    """Fetch official historical (campaign_id -> item_id) mapping via Alimama campaign x promotion report.

    Each report date is fetched as its own single-day query, then stored on that
    actual report date. Rows with missing dates are only accepted for single-day
    reports; partial, empty or failed responses never overwrite existing valid
    mapping rows.
    """
    active_shop = _collection_shop(db_path, shop)
    start = _validate_promo_date(start_date, "start_date")
    end = _validate_promo_date(end_date, "end_date")
    if end < start:
        raise ValueError("end_date 不能早于 start_date")
    span = (end - start).days + 1
    if span > _PROMO_MAX_SPAN_DAYS:
        raise ValueError(f"历史计划商品映射单次最多查询 {_PROMO_MAX_SPAN_DAYS} 天（当前 {span} 天）")
    start_s, end_s = start.isoformat(), end.isoformat()
    day_results: list[tuple[str, dict[str, Any]]] = []
    for index in range(span):
        check_cancel()
        if index > 0 and delay > 0:
            time.sleep(delay)
        day = (start + timedelta(days=index)).isoformat()
        result = _fetch_campaign_promotion_day(
            db_path,
            day,
            delay=delay,
            page_size=_PROMO_PAGE_SIZE,
            allow_missing_date=(span == 1),
        )
        day_results.append((day, result))
        if result["status"] == "partial":
            break

    parsed_total = sum(len(result["rows"]) for _, result in day_results)
    partial = next(((day, result) for day, result in day_results if result["status"] == "partial"), None)
    saved_dates: list[str] = []
    saved_rows = 0
    if partial is not None:
        status = "partial"
        detail = partial[1].get("detail") or "历史计划商品映射不完整"
    elif all(result["status"] == "empty" for _, result in day_results):
        status = "empty"
        detail = "无可用商品映射"
    else:
        with write_connection(db_path) as conn:
            ensure_miao_schema(conn)
            for day, result in day_results:
                if not result["rows"]:
                    continue
                written = _save_wh_batch(
                    conn,
                    active_shop,
                    "alimama.promo_units",
                    day,
                    f"report:campaign_promotion:{day}:{day}",
                    f"{day}T00:00:00+08:00",
                    result["rows"],
                    status="matched_count" if result["total"] is not None else "returned",
                    source_count=len(result["rows"]),
                    note=f"万相台历史计划×商品官方归属补全（{start_s} ~ {end_s}）",
                )
                if written:
                    saved_rows += len(result["rows"])
                    saved_dates.append(day)
        status = "ok"
        detail = "已按单日写入官方归属"
    return {
        "ok": status in ("ok", "empty"),
        "status": status,
        "detail": detail,
        "shop": active_shop,
        "start_date": start_s,
        "end_date": end_s,
        "row_count": saved_rows,
        "parsed_row_count": parsed_total,
        "dates": saved_dates,
        "scope": f"report:campaign_promotion:{start_s}:{end_s}",
        "verified": True,
    }


def _fetch_live_sku_pages(db_path: Path, iid: str, *, out_file=None, on_retry=None):
    """实时库存接口可能将大页限制为 10 行。按实际页长翻页并校验总数与 SKU 唯一性。"""
    page_size = 10
    update_time = ""

    def fetch(page):
        nonlocal update_time
        payload = _call_json_cli(
            "sycm", ["item-sku-list", "--live", "--item-id", iid,
                     "--page", str(page), "--limit", str(page_size), "--raw"],
            db_path=db_path, out_file=out_file, on_retry=on_retry,
        )
        outer = payload.get("data") if isinstance(payload, dict) else None
        if page == 1 and isinstance(outer, dict):
            update_time = str(outer.get("updateTime") or "")
        return payload

    def parse(payload):
        entries, _ = _page_data("sycm", payload)
        # _collect_pages compares parsed and raw counts, including malformed or duplicate rows.
        return [(str(_sku_field(row, "skuId")).strip(), row) for row in entries
                if isinstance(row, dict) and str(_sku_field(row, "skuId") or "").strip()]

    rows, _, status, reason = _collect_pages(
        fetch, parse, platform="sycm", page_size=page_size, short_page_ends=True,
    )
    if isinstance(reason, Exception):
        raise reason
    return update_time, [row for _, row in rows], status in ("matched_count", "returned", "empty")


def _parse_sku_list_entries(payload: dict, *, limit: int) -> tuple[str, list[dict[str, Any]], bool]:
    """Return identifiable SKU rows and whether the response verifies item coverage."""
    entries, count = _page_data("sycm", payload)
    outer = payload.get("data")
    update_time = str(outer.get("updateTime") or "") if isinstance(outer, dict) else ""
    by_id = {
        str(_sku_field(row, "skuId")): row for row in entries
        if isinstance(row, dict) and _sku_field(row, "skuId")
    }
    valid = all(isinstance(row, dict) and _sku_field(row, "skuId") for row in entries)
    if count is not None:
        complete = valid and len(by_id) == count
    else:
        complete = valid and len(entries) < limit
    return update_time, list(by_id.values()), complete


def _sku_field(entry: dict[str, Any], key: str) -> Any:
    v = entry.get(key)
    return v.get("value") if isinstance(v, dict) else v


def make_sku_scope(item_id: str, mode: str, start_date: str | None = None, end_date: str | None = None) -> str:
    iid = str(item_id).strip()
    if mode == "live":
        return f"live:{iid}"
    s = str(start_date or "").strip()
    e = str(end_date or s).strip()
    if s == e:
        return f"day:{s}:{iid}"
    return f"range:{s}_{e}:{iid}"


@_collection_operation
def fetch_item_sku_sales(
    db_path: Path = DEFAULT_DB,
    item_id: str = "",
    *,
    mode: str = "live",
    start_date: str | None = None,
    end_date: str | None = None,
    shop: str | None = None,
    delay: float = 0.8,
) -> dict[str, Any]:
    """Fetch SKU sales/inventory from SYCM item-360 (`item-sku-list`) and persist to `sycm.sku_sales`."""
    iid = str(item_id or "").strip()
    if not iid:
        raise ValueError("缺少商品 ID")
    active_shop = _collection_shop(db_path, shop)
    now_dt = datetime.now(CN)
    today_iso = now_dt.date().isoformat()
    stamp = now_dt.isoformat(timespec="seconds")

    mode = "live" if str(mode or "live").strip().lower() == "live" else "range"
    failed = []
    covered = []

    def fetch_entries(failure_key, argv=None):
        try:
            if mode == "live":
                update_time, entries, complete = _fetch_live_sku_pages(db_path, iid)
            else:
                payload = _call_json_cli("sycm", argv, db_path=db_path)
                update_time, entries, complete = _parse_sku_list_entries(payload, limit=100)
        except (TaskCancelled, login_recovery.Paused):
            raise
        except Exception:
            if _collection.session.invalid:
                raise
            failed.append(failure_key)
            return "", []
        (covered if complete else failed).append(failure_key)
        return update_time, entries

    if mode == "live":
        report_date = today_iso
        scope = make_sku_scope(iid, "live")
        update_time, entries = fetch_entries(iid)
        rows: list[tuple[str, str, dict, dict[str, Any]]] = []
        for idx, r in enumerate(entries):
            if not isinstance(r, dict):
                continue
            skuid = str(_sku_field(r, "skuId") or idx).strip()
            skuname = str(_sku_field(r, "skuName") or skuid).strip()
            attrs = {
                "item_id": iid,
                "sku_id": skuid,
                "sku_name": skuname,
                "mode": "live",
                "start_date": today_iso,
                "end_date": today_iso,
                "update_time": update_time,
            }
            metrics = {
                k: _sku_field(r, k)
                for k in ("payAmt", "payItmCnt", "payByrCnt", "cartCnt", "currentStockCnt", "recent7PayCnt", "sellRate", "stockDays")
                if k in r
            }
            rows.append((f"{iid}:{skuid}", skuname, attrs, metrics))
        note = f"商品360 SKU实时快照 ({update_time or stamp})"
    else:
        yesterday_iso = (now_dt.date() - timedelta(days=1)).isoformat()
        s_str = str(start_date or yesterday_iso).strip()
        e_str = str(end_date or s_str).strip()
        try:
            s_dt = date.fromisoformat(s_str)
            e_dt = date.fromisoformat(e_str)
        except ValueError:
            raise ValueError(f"日期格式无效：{s_str} ~ {e_str}") from None
        if e_dt < s_dt:
            raise ValueError("结束日期不能早于开始日期")
        span = (e_dt - s_dt).days + 1
        report_date = e_str
        scope = make_sku_scope(iid, "range", s_str, e_str)

        if span in (1, 7, 15, 30):
            argv = ["item-sku-list", "--item-id", iid, "--date", s_str, "--limit", "100", "--raw"]
            if span > 1:
                argv.extend(["--end-date", e_str])
            update_time, entries = fetch_entries(iid, argv)
            rows = []
            for idx, r in enumerate(entries):
                if not isinstance(r, dict):
                    continue
                skuid = str(_sku_field(r, "skuId") or idx).strip()
                skuname = str(_sku_field(r, "skuName") or skuid).strip()
                attrs = {
                    "item_id": iid,
                    "sku_id": skuid,
                    "sku_name": skuname,
                    "mode": "single" if span == 1 else "window",
                    "start_date": s_str,
                    "end_date": e_str,
                    "update_time": update_time,
                }
                metrics = {k: _sku_field(r, k) for k in ("payAmt", "payItmCnt", "payByrCnt", "cartCnt") if k in r}
                rows.append((f"{iid}:{skuid}", skuname, attrs, metrics))
            note = f"商品360 SKU销量 ({s_str} ~ {e_str}, {span}天)"
        else:
            if span > 14:
                raise ValueError(f"非标自定义区间（当前 {span} 天）单次最多支持 14 天逐日汇总；如需更长周期请直接选择近 15 天或近 30 天。")
            agg: dict[str, dict[str, Any]] = {}
            for offset in range(span):
                d_iso = (s_dt + timedelta(days=offset)).isoformat()
                _, entries = fetch_entries(
                    d_iso, ["item-sku-list", "--item-id", iid, "--date", d_iso, "--limit", "100", "--raw"],
                )
                for idx, r in enumerate(entries):
                    if not isinstance(r, dict):
                        continue
                    skuid = str(_sku_field(r, "skuId") or idx).strip()
                    skuname = str(_sku_field(r, "skuName") or skuid).strip()
                    b = agg.setdefault(
                        skuid,
                        {"sku_name": skuname, "payAmt": 0.0, "payItmCnt": 0.0, "payByrCnt": 0.0, "cartCnt": 0.0},
                    )
                    if skuname and skuname != skuid:
                        b["sku_name"] = skuname
                    for mk in ("payAmt", "payItmCnt", "payByrCnt", "cartCnt"):
                        val = _num(_sku_field(r, mk))
                        if val is not None:
                            b[mk] += val
                if offset < span - 1 and delay > 0:
                    time.sleep(delay)
            rows = []
            for skuid, b in agg.items():
                attrs = {
                    "item_id": iid,
                    "sku_id": skuid,
                    "sku_name": b["sku_name"],
                    "mode": "custom_sum",
                    "start_date": s_str,
                    "end_date": e_str,
                    "update_time": "",
                }
                metrics = {
                    "payAmt": round(b["payAmt"], 2),
                    "payItmCnt": b["payItmCnt"],
                    "payByrCnt": b["payByrCnt"],
                    "cartCnt": b["cartCnt"],
                }
                rows.append((f"{iid}:{skuid}", b["sku_name"], attrs, metrics))
            note = f"商品360 SKU自定义区间按日汇总 ({s_str} ~ {e_str}, {span}天)"

    if failed:
        status = "partial" if rows or covered else "error"
    else:
        status = "returned" if rows else "empty"
    with write_connection(db_path) as conn:
        ensure_miao_schema(conn)
        with conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO dataset_catalog
                VALUES('sycm.sku_sales', '生意参谋 / 商品360 SKU销量', '店铺 × 窗口 × SKU', '支持实时库存及单日/7/15/30天/自定义区间汇总')
                """
            )
        _save_wh_batch(
            conn,
            active_shop,
            "sycm.sku_sales",
            report_date,
            scope,
            stamp,
            rows,
            status=status,
            note=f"{note}；预期数单位：商品；行数单位：SKU",
            expected_count=1, failed_items=[iid] if failed else [], replace_scope=True,
        )

    return {
        "ok": not failed,
        **({"failed_windows": failed} if failed else {}),
        "shop": active_shop,
        "item_id": iid,
        "scope": scope,
        "row_count": len(rows),
        "observed_at": stamp,
        "note": note,
    }


def _parse_title_word_list(payload: dict) -> list[dict[str, Any]]:
    """Parse `/cc/item/title/v2/word/list.json` response into flat keyword rows."""
    if not isinstance(payload, dict) or payload.get("code") not in (0, None):
        return []
    outer = payload.get("data")
    entries = outer.get("data") if isinstance(outer, dict) else (outer if isinstance(outer, list) else [])
    out: list[dict[str, Any]] = []
    for r in entries or []:
        if not isinstance(r, dict):
            continue
        kw = str(_sku_field(r, "keywd") or "").strip()
        if not kw:
            continue
        out.append({
            "keyword": kw,
            "is_title": bool(r.get("isTitle")),
            "uv": _num(_sku_field(r, "uv")),
            "pay_buyers": _num(_sku_field(r, "payOrderByrCnt")),
            "pay_rate": _num(_sku_field(r, "payConveRate")),
            "collect_buyers": _num(_sku_field(r, "seItemCltByrCnt")),
            "cart_cnt": _num(_sku_field(r, "seCartNum")),
        })
    return out


def _market_rank_api_caller(db_path: Path, *, default_on_retry=None):
    """Build a market_rank api_caller that delegates to collector._call_json_cli.

    Reusing the collector transport keeps retry callbacks, task cancellation and
    collection-session validation identical to every other capability (and lets
    tests mock ``_call_json_cli`` uniformly).
    """
    fallback_db = db_path

    def _caller(path, params, *, db_path=None, referer="", timeout=60, on_retry=None):
        argv = ["api", str(path), "--referer", str(referer or market_rank.PAGE_REFERER)]
        for key, value in (params or {}).items():
            argv.extend(["--param", f"{key}={value}"])
        kwargs: dict[str, Any] = {
            "db_path": db_path or fallback_db,
            "on_retry": on_retry if on_retry is not None else default_on_retry,
        }
        if timeout and int(timeout) != market_rank.RANK_TIMEOUT_SECONDS:
            kwargs["timeout"] = int(timeout)
        return _call_json_cli("sycm", argv, **kwargs)

    return _caller


def _market_rank_failure_result(
    exc: BaseException,
    item_id: str,
    cate_id: str = "",
    cate_name: str = "",
) -> dict[str, Any]:
    """Translate an exception escaping market_rank into a RankResult-like dict."""
    if market_rank.is_timeout_error(exc):
        status, error = "timeout", market_rank.TIMEOUT_ERROR
    else:
        category = str(getattr(exc, "category", "") or "").lower()
        if category == "permission":
            status, error = "not_authorized", market_rank.NOT_AUTHORIZED_ERROR
        elif category in ("login", "bridge"):
            status, error = "unavailable", market_rank.UNAVAILABLE_ERROR
        elif category == "unavailable":
            status, error = "unavailable", str(exc) or market_rank.GENERIC_ERROR
        else:
            status, error = "error", str(exc) or market_rank.GENERIC_ERROR
    return {
        "item_id": str(item_id or ""),
        "status": status,
        "rank": None,
        "cycle_cqc": None,
        "cate_id": str(cate_id or ""),
        "cate_name": str(cate_name or ""),
        "update_time": "",
        "pay_byr_cnt": "",
        "uv": "",
        "error": error,
        "checked_at": "",
    }


def _market_rank_row_payload(
    item_id: str,
    result: dict[str, Any],
    observed_at: str,
    *,
    daily: bool = False,
) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """Build (status, attrs, metrics) for a market rank warehouse row."""
    status = str(result.get("status") or "error").strip().lower() or "error"
    attrs: dict[str, Any] = {
        "item_id": str(item_id),
        "cate_id": str(result.get("cate_id") or ""),
        "cate_name": str(result.get("cate_name") or ""),
        "status": status,
    }
    if not daily:
        attrs["updateTime"] = str(result.get("update_time") or "")
    attrs.update({
        "observed_at": observed_at,
        "pay_byr_cnt": result.get("pay_byr_cnt", ""),
        "uv": result.get("uv", ""),
        "error": str(result.get("error") or ""),
    })
    metrics: dict[str, Any] = {}
    if status == "ranked" and result.get("rank") is not None:
        try:
            metrics["cateRankId"] = float(result["rank"])
        except (TypeError, ValueError):
            pass
        if daily:
            cycle = result.get("cycle_cqc")
            if cycle is not None:
                try:
                    metrics["cateRankCycleCqc"] = float(cycle)
                except (TypeError, ValueError):
                    pass
    return status, attrs, metrics


def _daily_market_rank_settled(conn: sqlite3.Connection, shop: str, day: str) -> bool:
    """Whether `sycm.daily_market_rank` already has a usable batch for this day."""
    row = conn.execute(
        "SELECT status FROM warehouse_batch "
        "WHERE shop = ? AND dataset = 'sycm.daily_market_rank' AND scope = 'rank' AND report_date = ?",
        (shop, day),
    ).fetchone()
    if not row:
        return False
    return str(row[0]) in ("matched_count", "returned", "empty")


def _resolve_item_cate(
    db_path: Path,
    active_shop: str,
    item_id: str,
    *,
    propagate_timeout: bool = False,
) -> tuple[str, str]:
    """Resolve (cate_id, cate_name) for an item.

    Order: local ``sycm.daily_items`` -> cached ``miao_settings``
    (``item_cate:{shop}:{iid}``) -> remote ``/cc/item/view/top.json``.
    When ``propagate_timeout`` is true a remote timeout is re-raised as
    ``MarketRankTimeoutError`` instead of being swallowed.
    """
    iid = str(item_id or "").strip()
    cate_id = ""
    if iid and db_path.is_file():
        try:
            with read_connection(db_path) as conn:
                conn.row_factory = sqlite3.Row
                row = conn.execute(
                    """
                    SELECT attrs FROM warehouse_row
                    WHERE shop = ? AND dataset = 'sycm.daily_items' AND entity_id = ?
                    ORDER BY report_date DESC LIMIT 1
                    """,
                    (active_shop, iid),
                ).fetchone()
                if row and row["attrs"]:
                    attrs = json.loads(row["attrs"])
                    cid = attrs.get("cateId") or attrs.get("cateLevel2Id")
                    if cid:
                        cate_id = str(cid).strip()
        except (sqlite3.OperationalError, ValueError, TypeError):
            pass

    if not cate_id and iid and db_path.is_file():
        try:
            with read_connection(db_path) as conn:
                row = conn.execute(
                    "SELECT value_json FROM miao_settings WHERE key = ?",
                    (f"item_cate:{active_shop}:{iid}",),
                ).fetchone()
                if row and row[0]:
                    saved = json.loads(row[0])
                    if isinstance(saved, dict) and saved.get("cate_id"):
                        return (
                            str(saved["cate_id"]).strip(),
                            str(saved.get("cate_name") or "").strip(),
                        )
        except (sqlite3.OperationalError, ValueError, TypeError):
            pass

    if not cate_id and iid and _CATE_API_FALLBACK.get():
        try:
            now_d = datetime.now(CN).date()
            end_d = (now_d - timedelta(days=1)).isoformat()
            start_d = (now_d - timedelta(days=30)).isoformat()
            payload = _call_json_cli(
                "sycm",
                [
                    "api", "/cc/item/view/top.json",
                    "--param", "dateType=recent30",
                    "--param", f"dateRange={start_d}|{end_d}",
                    "--param", "device=0",
                    "--param", "page=1",
                    "--param", "pageSize=10",
                    "--param", "order=desc",
                    "--param", "orderBy=payAmt",
                    "--param", f"keyword={iid}",
                    "--param", "indexCode=payAmt",
                ],
                db_path=db_path,
            )
            rows = (payload.get("data") or {}).get("data") if isinstance(payload, dict) else None
            if isinstance(rows, list):
                for r in rows:
                    if not isinstance(r, dict):
                        continue
                    rid = str((r.get("item") or {}).get("itemId") or "").strip()
                    if rid == iid:
                        cid = _sku_field(r, "cateId") or _sku_field(r, "cateLevel2Id")
                        if cid is not None and str(cid).strip():
                            cate_id = str(int(cid) if isinstance(cid, float) and cid.is_integer() else cid).strip()
                            break
        except (TaskCancelled, login_recovery.Paused):
            raise
        except Exception as exc:
            session = getattr(_collection, "session", None)
            if session is not None and session.invalid:
                raise
            if propagate_timeout and market_rank.is_timeout_error(exc):
                if isinstance(exc, market_rank.MarketRankTimeoutError):
                    raise
                raise market_rank.MarketRankTimeoutError(market_rank.TIMEOUT_ERROR) from exc

    return cate_id, ""


def _resolve_market_cate_name(db_path: Path, cate_id: str) -> str:
    cid = str(cate_id or "").strip()
    if not cid:
        return ""
    try:
        payload = _call_json_cli(
            "sycm",
            ["api", "/mc/common/free/getCateInfo.json", "--param", "marketVersion=free"],
            db_path=db_path,
        )
        rows = payload.get("data") if isinstance(payload, dict) else None
        if isinstance(rows, list):
            for entry in rows:
                if isinstance(entry, list) and len(entry) >= 3 and str(entry[1]).strip() == cid:
                    leaf = str(entry[2] or "").strip()
                    root_name = str(entry[7] or "").strip() if len(entry) >= 8 else ""
                    if root_name and leaf and root_name not in leaf:
                        return f"{root_name} > {leaf}"
                    return leaf or root_name
    except (TaskCancelled, login_recovery.Paused):
        raise
    except Exception:
        session = getattr(_collection, "session", None)
        if session is not None and session.invalid:
            raise
        pass
    try:
        payload = _call_json_cli("sycm", ["api", "/qos/common/cate.json"], db_path=db_path)
        rows = payload.get("data") if isinstance(payload, dict) else None
        if isinstance(rows, list):
            parents = {str(e[1]): str(e[2]) for e in rows if isinstance(e, list) and len(e) >= 4 and int(e[3]) == 1}
            for entry in rows:
                if isinstance(entry, list) and len(entry) >= 3 and str(entry[1]).strip() == cid:
                    leaf = str(entry[2] or "").strip()
                    pname = parents.get(str(entry[0]), "")
                    return f"{pname} > {leaf}" if pname else leaf
    except (TaskCancelled, login_recovery.Paused):
        raise
    except Exception:
        session = getattr(_collection, "session", None)
        if session is not None and session.invalid:
            raise
        pass
    return f"类目 {cid}"


def _parse_market_search_rank_rows(payload: Any) -> list[tuple[str, dict[str, Any]]]:
    raw_rows, _ = _page_data("sycm", payload)
    out = []
    for it in raw_rows:
        if not isinstance(it, dict):
            continue
        kw = str(_sku_field(it, "searchWord") or "").strip()
        if not kw:
            continue
        rn = _num(_sku_field(it, "rn"))
        out.append((kw, {
            "rank": int(round(rn)) if rn is not None else None,
            "keyword": kw,
            "popularity": str(_sku_field(it, "seIpvUvHits") or "").strip(),
            "click_rate": _num(_sku_field(it, "clickThroughRate")),
            "pay_rate": str(_sku_field(it, "payRate") or "").strip(),
        }))
    return out


@_collection_operation
def fetch_market_search_rank_for_item(
    db_path: Path = DEFAULT_DB,
    shop: str | None = None,
    item_id: str = "",
    *,
    cate_id: str | None = None,
    force: bool = False,
    delay: float = 0.25,
) -> dict[str, Any]:
    """Fetch SYCM free market search rank (day / recent7 / recent30, 6 pages x 50 rows).

    Skips automatically if today's settled snapshot for this category already exists in DB,
    unless force=True.
    """
    active_shop = _collection_shop(db_path, shop)
    now_dt = datetime.now(CN)
    today_iso = now_dt.date().isoformat()
    yesterday_dt = now_dt.date() - timedelta(days=1)
    yesterday_iso = yesterday_dt.isoformat()

    cid = str(cate_id or "").strip()
    cname = ""
    if not cid:
        cid, cname = _resolve_item_cate(db_path, active_shop, item_id)
    if not cid:
        return {"ok": False, "skipped": True, "reason": "no_cate_id", "error": "暂未识别该商品所属叶子类目"}

    if not force and db_path.is_file():
        try:
            with read_connection(db_path) as conn:
                conn.row_factory = sqlite3.Row
                existing = conn.execute(
                    """
                    SELECT report_date, observed_at, note
                    FROM warehouse_batch
                    WHERE shop = ? AND dataset = 'sycm.market_search_rank'
                      AND scope = ? AND row_count > 0
                      AND (report_date = ? OR substr(observed_at, 1, 10) = ?)
                    ORDER BY observed_at DESC LIMIT 1
                    """,
                    (active_shop, cid, yesterday_iso, today_iso),
                ).fetchone()
                if existing is not None:
                    return {
                        "ok": True,
                        "skipped": True,
                        "reason": "already_fetched_today",
                        "cate_id": cid,
                        "data_date": str(existing["report_date"]),
                        "observed_at": str(existing["observed_at"]),
                        "note": str(existing["note"] or ""),
                    }
        except sqlite3.OperationalError:
            pass

    if not cname:
        cname = _resolve_market_cate_name(db_path, cid)

    s7 = (yesterday_dt - timedelta(days=6)).isoformat()
    s30 = (yesterday_dt - timedelta(days=29)).isoformat()
    window_specs = [
        ("day", "日", yesterday_iso, yesterday_iso),
        ("recent7", "近 7 天", s7, yesterday_iso),
        ("recent30", "近 30 天", s30, yesterday_iso),
    ]

    windows_out: dict[str, dict[str, Any]] = {}
    counts: dict[str, int] = {}
    failed_windows = []
    for date_type, label, s_str, e_str in window_specs:
        def fetch_page(page_num):
            if delay > 0 and (page_num > 1 or windows_out):
                time.sleep(delay)
            return _call_json_cli(
                "sycm",
                [
                    "api", "/mc/mq/mkt/keyword/rank/pro.json",
                    "--param", f"dateRange={s_str}|{e_str}",
                    "--param", f"dateType={date_type}",
                    "--param", "pageSize=50",
                    "--param", f"page={page_num}",
                    "--param", "order=desc",
                    "--param", "orderBy=seIpvUvHits",
                    "--param", "kwType=search",
                    "--param", "rankType=hot",
                    "--param", f"cateId={cid}",
                    "--param", "keyWord=",
                    "--param", "device=0",
                    "--param", "marketVersion=free",
                ],
                db_path=db_path,
            )
        entries, rec_total, coverage, _ = _collect_pages(
            fetch_page, _parse_market_search_rank_rows, platform="sycm", page_size=50, max_pages=6, short_page_ends=True,
        )
        if _collection.session.invalid:
            _collection.session.verify()
        if coverage not in ("matched_count", "returned", "empty"):
            failed_windows.append(date_type)
        rows = [row for _, row in entries]
        windows_out[date_type] = {
            "label": label,
            "start_date": s_str,
            "end_date": e_str,
            "record_count": rec_total if rec_total is not None else len(rows),
            "rows": rows,
        }
        counts[date_type] = len(rows)

    stamp = now_dt.isoformat(timespec="seconds")
    bundle = {
        "cate_id": cid,
        "cate_name": cname,
        "data_date": yesterday_iso,
        "fetched_date": today_iso,
        "windows": windows_out,
    }
    note = (
        f"市场搜索排行 {cname} ({yesterday_iso}) | "
        f"日 {counts['day']} / 近7天 {counts['recent7']} / 近30天 {counts['recent30']}"
    )

    all_failed = len(failed_windows) == len(window_specs) and not any(counts.values())
    rows = [] if all_failed else [
        (cid, f"搜索排行 {cname}", bundle, {key + "_count": count for key, count in counts.items()})
    ]
    with write_connection(db_path) as conn:
        ensure_miao_schema(conn)
        with conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO dataset_catalog
                VALUES('sycm.market_search_rank', '生意参谋 / 市场搜索排行', '店铺 × 日期 × 类目', '市场普惠版搜索词人气榜（日 / 近7天 / 近30天，每周期最多 6 页 × 50 条）')
                """
            )
        _save_wh_batch(
            conn,
            active_shop,
            "sycm.market_search_rank",
            yesterday_iso,
            cid,
            stamp,
            rows, status="error" if all_failed else ("partial" if failed_windows else "returned"),
            expected_count=len(window_specs), failed_items=failed_windows,
            note=f"{note}；预期数单位：周期；行数单位：类目汇总",
        )
        if item_id and not all_failed:
            with conn:
                conn.execute(
                    """
                    INSERT INTO miao_settings(key, value_json, updated_at) VALUES(?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at
                    """,
                    (f"item_cate:{active_shop}:{str(item_id).strip()}", json.dumps({"cate_id": cid, "cate_name": cname}, ensure_ascii=False), stamp),
                )

    return {
        "ok": not all_failed,
        **({"error": "市场搜索排行未返回可验证的数据"} if all_failed else {}),
        "failed_windows": failed_windows,
        "skipped": False,
        "cate_id": cid,
        "cate_name": cname,
        "data_date": yesterday_iso,
        "observed_at": stamp,
        "counts": counts,
        "note": note,
    }


@_collection_operation
def fetch_item_title_analysis(
    db_path: Path = DEFAULT_DB,
    item_id: str = "",
    *,
    start_date: str | None = None,
    end_date: str | None = None,
    shop: str | None = None,
    delay: float = 0.5,
) -> dict[str, Any]:
    """Fetch title word diagnosis, official recommendations, and se/core/prop keyword lists."""
    iid = str(item_id or "").strip()
    if not iid:
        raise ValueError("缺少商品 ID")
    active_shop = _collection_shop(db_path, shop)
    now_dt = datetime.now(CN)
    yesterday_iso = (now_dt.date() - timedelta(days=1)).isoformat()
    s_str = str(start_date or yesterday_iso).strip()
    e_str = str(end_date or s_str).strip()
    try:
        s_dt = date.fromisoformat(s_str)
        e_dt = date.fromisoformat(e_str)
    except ValueError:
        raise ValueError(f"日期格式无效：{s_str} ~ {e_str}") from None
    if e_dt < s_dt:
        raise ValueError("结束日期不能早于开始日期")
    span = (e_dt - s_dt).days + 1
    if span == 1:
        date_type = "day"
    elif span == 7:
        date_type = "recent7"
    elif span == 30:
        date_type = "recent30"
    else:
        raise ValueError(f"标题分析接口仅支持单日、近 7 天或近 30 天（当前选择 {span} 天）")

    # 1. Title word breakdown + official recommendations
    argv = ["item-title", "--item-id", iid, "--date", s_str, "--raw"]
    if span > 1:
        argv.extend(["--end-date", e_str])
    title_raw = _call_json_cli("sycm", argv, db_path=db_path)
    words_raw = title_raw.get("words") if isinstance(title_raw, dict) else []
    recommend_raw = title_raw.get("recommend") if isinstance(title_raw, dict) else {}

    words: list[dict[str, Any]] = []
    for w in words_raw or []:
        if not isinstance(w, dict):
            continue
        sw = str(w.get("searchWord") or "").strip()
        if not sw:
            continue
        words.append({
            "word": sw,
            "uv": _num(_sku_field(w, "guideSeUv")),
            "pay_rate": _num(_sku_field(w, "payRate")),
        })

    # The table API only returns a page. Use the official file for search terms and their metrics.
    export = _call_json_cli(
        "sycm", ["item-title-export", "--item-id", iid, "--date", s_str, "--end-date", e_str], db_path=db_path,
    )
    if not isinstance(export, dict) or not isinstance(export.get("rows"), list):
        raise CollectionError("sycm", "response", "item-title-export", "搜索词导出未返回明细")
    search_rows = export["rows"]
    title_text = "".join("".join(word["word"].lower().split()) for word in words)
    for row in search_rows:
        keyword = "".join(row["keyword"].lower().split())
        row["is_title"] = bool(keyword and keyword in title_text)

    # The other tabs use the table API.
    kw_lists: dict[str, list[dict[str, Any]]] = {}
    incomplete = []
    for kw_type in ("core_keyword", "prop_keyword"):
        if delay > 0:
            time.sleep(delay)
        try:
            payload = _call_json_cli(
                "sycm",
                [
                    "api", "/cc/item/title/v2/word/list.json",
                    "--param", f"itemId={iid}",
                    "--param", f"dateType={date_type}",
                    "--param", f"dateRange={s_str}|{e_str}",
                    "--param", "device=0",
                    "--param", f"kwType={kw_type}",
                    "--param", "page=1",
                    "--param", "pageSize=50",
                    "--param", "order=desc",
                    "--param", "orderBy=uv",
                    "--param", "indexCode=uv,payOrderByrCnt,payConveRate",
                ],
                db_path=db_path,
            )
            source, expected = _page_data("sycm", payload)
            kw_lists[kw_type] = _parse_title_word_list(payload)
            if len(kw_lists[kw_type]) != len(source) or (expected is None and len(source) >= 50) or (
                expected is not None and expected != len(source)
            ):
                incomplete.append(kw_type)
        except (TaskCancelled, login_recovery.Paused):
            raise
        except Exception:
            if _collection.session.invalid:
                raise
            incomplete.append(kw_type)
            kw_lists[kw_type] = []

    stamp = now_dt.isoformat(timespec="seconds")
    scope = f"{s_str}_{e_str}:{iid}"
    bundle = {
        "item_id": iid,
        "start_date": s_str,
        "end_date": e_str,
        "date_type": date_type,
        "words": words,
        "recommend": recommend_raw or {},
        "se_keyword": search_rows,
        "se_keyword_source": "sycm_export",
        "core_keyword": kw_lists.get("core_keyword", []),
        "prop_keyword": kw_lists.get("prop_keyword", []),
    }
    note = f"标题分析 ({s_str} ~ {e_str}) | 官方导出搜索词 {len(search_rows)} / 品类词 {len(bundle['core_keyword'])} / 修饰词 {len(bundle['prop_keyword'])}"

    if incomplete:
        note += "；未完整返回：" + "、".join(incomplete)

    with write_connection(db_path) as conn:
        ensure_miao_schema(conn)
        with conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO dataset_catalog
                VALUES('sycm.title_analysis', '生意参谋 / 商品360 标题与选词', '店铺 × 窗口 × 商品', '含标题分词、搜索词、品类词、修饰词及官方推荐词')
                """
            )
        _save_wh_batch(
            conn,
            active_shop,
            "sycm.title_analysis",
            e_str,
            scope,
            stamp,
            [(iid, f"标题分析 {iid}", bundle, {"se_count": len(search_rows), "word_count": len(words)})],
            status="partial" if incomplete else "returned", expected_count=1,
            failed_items=[iid] if incomplete else [], note=f"{note}；预期数和行数单位：商品",
        )

    market_rank_res: dict[str, Any]
    try:
        market_rank_res = fetch_market_search_rank_for_item(
            db_path, active_shop, iid, delay=min(delay, 0.25) if delay > 0 else 0.0
        )
    except (TaskCancelled, login_recovery.Paused):
        raise
    except Exception as exc:
        if _collection.session.invalid:
            raise
        market_rank_res = {"ok": False, "skipped": False, "error": str(exc)}

    return {
        "ok": True,
        "shop": active_shop,
        "item_id": iid,
        "scope": scope,
        "observed_at": stamp,
        "note": note,
        "market_search_rank": market_rank_res,
    }


def hourly_jobs_due(db_path: Path, hour_start: str) -> list[str]:
    """Return due jobs or propagate a query failure to the scheduler."""
    return recheck_hourly_jobs(db_path, hour_start)


def recheck_hourly_jobs(db_path: Path, hour_start: str) -> list[str]:
    with read_connection(db_path) as conn:
        return [
            job_id for (job_id,) in conn.execute(
                """SELECT job_id FROM sync_jobs j WHERE enabled=1 AND schedule_hourly=1
                   AND NOT EXISTS (SELECT 1 FROM sync_runs r WHERE r.job_id=j.job_id AND r.started_at>=? AND r.summary<>?)
                   ORDER BY CASE WHEN job_id='watched_hourly' THEN 0 ELSE 1 END, job_id""",
                (hour_start, INTERRUPTED_RUN),
            )
        ]


def run_scheduled_jobs(db_path: Path = DEFAULT_DB) -> int:
    """Run the external hourly schedule and its 09:05 / 12:05 daily slots."""
    now = datetime.now(CN)
    daily_at = now.replace(minute=5, second=0, microsecond=0) if now.hour in (9, 12) else None
    rc = 0
    if daily_at is None or now < daily_at:
        try:
            with collection_lock(db_path):
                with write_connection(db_path, background=True) as conn:
                    ensure_miao_schema(conn)
                hour_start = now.replace(minute=0, second=0, microsecond=0).isoformat(timespec="seconds")
                jobs = hourly_jobs_due(db_path, hour_start)
                if not jobs:
                    print("没有待启动的整点调度任务。", flush=True)
                for job_id in jobs:
                    res = run_sync_job(db_path, job_id, trigger="schedule")
                    if res["status"] == "error":
                        rc = 2
        except CollectionBusy as exc:
            print(f"整点调度暂未启动：{exc}", flush=True)
            rc = 75

    if daily_at is not None:
        # Existing external schedules may only wake at :00. Keep their runner through the :05 slot.
        wait_seconds = (daily_at - datetime.now(CN)).total_seconds()
        if wait_seconds > 0:
            time.sleep(wait_seconds)
        try:
            result = backfill_daily_settled(db_path, lookback_days=7, trigger=f"schedule_{daily_at.hour:02d}")
            if result["status"] == "error":
                rc = 2
        except CollectionBusy as exc:
            print(f"日结调度暂未启动：{exc}", flush=True)
            rc = 75
    return rc
