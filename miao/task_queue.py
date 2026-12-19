"""Process-local task scheduling and monitoring for one database."""
from __future__ import annotations

from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import date, datetime
import json
import logging
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Callable
from uuid import uuid4

from .collection_lock import (
    CollectionBusy, recover_interrupted_runs, try_acquire_collection_lock, use_collection_lease,
)
from .db import read_connection
from . import login_recovery
from .task_control import TaskCancelled, cancel_log, clean, display_text

LOG = logging.getLogger(__name__)

_NAMES = dict(sync="实时采集", daily="往日日结补全", review_fetch="评价采集",
              review_ai="评价补识别", sku="SKU 数据拉取", title="标题数据拉取",
              rank="搜索排行拉取", title_ai="标题 AI 分析")
_LEASED = {"sync", "daily", "review_fetch"}
_FAILURE = {"failed", "partial"}


def _is_buyer_task(spec: "TaskSpec") -> bool:
    return spec.kind == "sync" and spec.job_id == "competitor_fetch"


def _uses_shop_login(spec: "TaskSpec") -> bool:
    """Tasks gated by the shop shared-login pause state."""
    return spec.kind in _LEASED and not _is_buyer_task(spec)
_HISTORY_ALERT_MS = 24 * 60 * 60 * 1000
_MESSAGES = {
    "invalid_request": "请求参数无效", "too_large": "请求体超过大小限制",
    "unsupported_media_type": "请求体须为 JSON", "task_not_found": "任务不存在或已过期",
    "stale_epoch": "服务已重启，请刷新任务列表", "stale_queue": "等待队列已变化，请刷新",
    "not_queued": "任务已离开等待队列", "not_running": "任务未在运行",
    "too_late": "任务已进入提交收尾阶段", "not_cancellable": "此任务不支持取消或跳过",
    "not_retryable": "请从原入口重新发起任务", "already_retried": "任务已提交重试",
    "not_dismissible": "只能忽略近期列表中的失败或部分失败任务",
    "conflict": "任务已有其他停止操作", "request_conflict": "请求编号已用于其他操作",
    "queue_full": "等待队列已满", "restarting": "服务正在重启，请稍后再试",
    "collection_busy": "该数据库已有采集或会话操作正在运行，请稍候。",
    "queue_busy": "已有任务在运行或等待，请稍候",
    "queue_paused": "队列已暂停", "reclassify_busy": "AI 补识别正在进行中，请稍候",
    "binding_changed": "店铺绑定或评价配置已改变，请从原入口重发",
    "source_unverified": "无法确认原账号、店铺和网络出口绑定，已停止采集",
    "ai_not_configured": "尚未配置评价情感判定模型",
}
class QueueError(Exception):
    def __init__(self, code, status=409):
        self.code = code
        self.status = status
        self.version = None
        super().__init__(_MESSAGES[code])


@dataclass(frozen=True)
class CollectionBinding:
    """Server-side authorization snapshot. IDs are local references only."""

    account_source_id: str
    role: str
    shop: str | None
    egress_profile_id: str
    version: int

    def __post_init__(self):
        for ref in (self.account_source_id, self.egress_profile_id):
            if not isinstance(ref, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,96}", ref):
                raise ValueError("binding reference")
        if type(self.version) is not int or self.version < 1:
            raise ValueError("binding version")
        if self.role == "shop":
            if not isinstance(self.shop, str) or not self.shop.strip():
                raise ValueError("binding shop")
        elif self.role != "buyer" or self.shop is not None:
            raise ValueError("binding role")


@dataclass(frozen=True)
class TaskSpec:
    kind: str
    source: str = "ui"
    job_id: str | None = None
    shop: str | None = None
    args: tuple = ()
    slot: str | None = None
    parent_id: str | None = None
    dedupe_key: str | None = None
    binding: CollectionBinding | None = field(default=None, repr=False)

    def __post_init__(self):
        if self.kind not in _NAMES:
            raise ValueError("Unsupported task kind")
        if self.binding is not None:
            buyer = self.kind == "sync" and self.job_id == "competitor_fetch"
            if (self.kind not in _LEASED or not isinstance(self.binding, CollectionBinding)
                    or self.binding.shop != self.shop
                    or self.binding.role != ("buyer" if buyer else "shop")):
                raise ValueError("incompatible collection binding")
        if self.dedupe_key is not None and (
            not isinstance(self.dedupe_key, str)
            or not 0 < len(self.dedupe_key) <= 200
            or self.dedupe_key.strip() != self.dedupe_key
            or not self.dedupe_key.isprintable()
        ):
            raise ValueError("dedupe_key")
        allowed = {
            "sync": {"trigger": str, "hour_start": str},
            "daily": {"trigger": str, "dates": (list, tuple), "lookback_days": int},
            "review_ai": {"item_id": str, "limit": int, "delivered_batch": str},
        }.get(self.kind, {})
        frozen = []
        for key, value in dict(self.args).items():
            if key not in allowed or value is None:
                continue
            types = allowed[key]
            if type(value) not in (types if isinstance(types, tuple) else (types,)):
                raise ValueError(key)
            if key == "dates":
                if not all(isinstance(date, str) for date in value):
                    raise ValueError(key)
                value = tuple(value)
            frozen.append((key, value))
        object.__setattr__(self, "args", tuple(frozen))


@dataclass(eq=False)
class Task:
    spec: TaskSpec
    executor: object = None
    prepare: object = None
    after: object = None
    validate: object = None
    id: str = field(default_factory=lambda: uuid4().hex)
    state: str = "queued"
    run_id: str | None = None
    name: str = ""
    stage: str = ""
    done: int = 0
    total: int = 0
    logs: tuple = ()
    created_at: int | None = field(default_factory=lambda: int(time.time() * 1000))
    started_at: int | None = None
    ended_at: int | None = None
    started_mono: float | None = None
    elapsed_ms: int | None = None
    cancel_event: threading.Event = field(default_factory=threading.Event)
    completion: threading.Event = field(default_factory=threading.Event)
    intent: str | None = None
    commit_sealed: bool = False
    result: object = None
    error: BaseException | None = None
    summary: str = ""
    reason: str | None = None
    seq: int = 0
    on_start: object = None
    on_finish: object = None
    retry_id: str | None = None
    resolved: bool = False

    def __post_init__(self):
        self.name = _task_name(self.spec, self.name)

    def check(self):
        if self.cancel_event.is_set():
            raise TaskCancelled(self.intent)

    def wait_cancel(self, seconds):
        self.cancel_event.wait(seconds)

    def fail(self, reason):
        self.reason = _failure_text(reason)


def _task_name(spec, name=None):
    name = (name or "").strip()
    if spec.job_id == "watched_hourly" and name in {"", "watched_hourly", "关注商品整点核心监控"}:
        name = "关注商品-小时报"
    if spec.job_id == "daily_backfill" and name in {"", "daily_backfill"}:
        name = _NAMES["daily"]
    return clean(name or spec.job_id or _NAMES[spec.kind], 96)


def _job_names(conn):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sync_jobs'").fetchone():
        return {}
    return dict(conn.execute("SELECT job_id, name FROM sync_jobs"))


def _history_task(row, names, cutoff):
    rid, jid, started, ended, status, summary = row
    kind = {"daily_backfill": "daily", "reviews": "review_fetch"}.get(jid, "sync")
    task = Task(TaskSpec(kind, "history", jid), run_id=clean(rid, 96), created_at=None, name=names.get(jid))
    task.state = {"ok": "done", "partial": "partial", "error": "failed"}[status]
    for terminal in ("cancelled", "skipped"):
        if (summary or "").startswith(f"[task:{terminal}]"):
            task.state = terminal
    task.started_at, task.ended_at = _millis(started), _millis(ended)
    if task.started_at is not None and task.ended_at is not None:
        task.elapsed_ms = max(0, task.ended_at - task.started_at)
    task.summary = _terminal_text(task.state)
    if task.state == "done" or task.state in _FAILURE:
        fallback = "任务执行失败" if task.state in _FAILURE else task.summary
        task.summary = _business_summary(summary, fallback)
    if task.state in _FAILURE:
        task.resolved = task.ended_at is None or task.ended_at < cutoff
    return task


def _millis(value):
    try:
        return int(datetime.fromisoformat(value).timestamp() * 1000)
    except (TypeError, ValueError, OSError, OverflowError):
        return None


class TaskQueue:
    def __init__(self, db_path, *,
                 binding_lookup: Callable[[Path, str], CollectionBinding | None] | None = None):
        self.db_path = Path(db_path).expanduser().resolve()
        self._binding_lookup = binding_lookup
        self.lock = threading.RLock()
        self.epoch = uuid4().hex
        self.rev = self.queue_rev = self.terminal_seq = 0
        self.paused = self.closing = False
        self.waiting = []
        self.active = {}
        self.observed = {}
        self.recent = []
        self.last_terminal = None
        self.blocked = None
        self._delay = 1
        self._wake = None
        self._lease_candidate = None
        self._deferred_scan = None
        self._slots = {}
        self._requests = OrderedDict()
        self._orphan_ids = set()
        self._load_history()

    def _load_history(self):
        try:
            with read_connection(self.db_path) as conn:
                conn.execute("BEGIN")
                rows = conn.execute("""
                    SELECT run_id,job_id,started_at,finished_at,status,summary
                    FROM sync_runs WHERE status IN ('ok','partial','error')
                    ORDER BY finished_at DESC,run_id DESC LIMIT 50
                """).fetchall()
                names = _job_names(conn)
                self._orphan_ids = {rid for (rid,) in conn.execute(
                    "SELECT run_id FROM sync_runs WHERE status='running' ORDER BY started_at DESC LIMIT 50"
                )}
        except (OSError, sqlite3.Error):
            return
        cutoff = int(time.time() * 1000) - _HISTORY_ALERT_MS
        self.recent = [_history_task(row, names, cutoff) for row in rows]

    def _recover_runs(self):
        recover_interrupted_runs(self.db_path)
        with self.lock:
            ids = self._orphan_ids
        if not ids:
            return
        with read_connection(self.db_path) as conn:
            rows = conn.execute(
                "SELECT run_id,job_id,started_at,finished_at,status,summary "
                "FROM sync_runs WHERE status IN ('ok','partial','error') AND run_id IN ("
                + ",".join("?" for _ in ids) + ")",
                tuple(ids),
            ).fetchall()
            names = _job_names(conn)
        cutoff = int(time.time() * 1000) - _HISTORY_ALERT_MS
        restored = [_history_task(row, names, cutoff) for row in rows]
        with self.lock:
            self._orphan_ids = set()
            known = {task.run_id for task in self.recent}
            if restored:
                self.recent.extend(task for task in restored if task.run_id not in known)
                self.recent.sort(key=lambda task: (task.ended_at or 0, task.seq, task.run_id or ""), reverse=True)
                del self.recent[50:]
                self._change()

    def _change(self, waiting=False):
        self.rev += 1
        if waiting:
            self.queue_rev += 1

    def _start(self, task):
        task.state = "starting"
        task.started_at = int(time.time() * 1000)
        task.started_mono = time.monotonic()
        self.active[task.id] = task

    def _admit(self, tasks, immediate, parallel):
        if self.closing:
            raise QueueError("restarting", 503)
        if len(tasks) == 1 and tasks[0].spec.dedupe_key:
            key = tasks[0].spec.dedupe_key
            for existing in (*self.active.values(), *self.waiting):
                if existing.spec.dedupe_key == key:
                    if existing.spec.binding != tasks[0].spec.binding:
                        raise QueueError("source_unverified")
                    return [], existing
        if len(tasks) == 1 and tasks[0].spec.kind == "review_fetch" and not immediate:
            spec = tasks[0].spec
            for existing in (*self.active.values(), *self.waiting):
                if existing.spec.kind == "review_fetch" and existing.spec.shop == spec.shop:
                    if existing.spec.binding != spec.binding:
                        raise QueueError("source_unverified")
                    # A slow bridge or paused queue must not collect a backlog of refreshes.
                    return [], existing
        if immediate:
            if self._login_blocks_task(tasks[0].spec):
                raise QueueError("queue_paused")
            if self.paused:
                raise QueueError("queue_paused")
            if parallel and any(t.spec.kind == "review_ai" and t.spec.shop == tasks[0].spec.shop
                                for t in self.active.values()):
                raise QueueError("reclassify_busy")
            if self.waiting or (self.active and (
                not parallel or any(t.spec.kind != "review_ai" or t.spec.shop is None
                                    for t in self.active.values())
            )):
                raise QueueError("queue_busy")
        now = time.monotonic()
        self._slots = {key: item for key, item in self._slots.items() if now - item[0] < 3600}
        added = []
        batch_slots = set()
        for task in tasks:
            spec = task.spec
            key = (spec.kind, spec.slot, spec.job_id, spec.shop) if spec.slot else None
            if key and (key in self._slots or key in batch_slots):
                continue
            if spec.kind == "review_ai" and spec.source == "auto" and spec.shop is None:
                previous = next((t for t in self.waiting if t.spec.kind == spec.kind
                                 and t.spec.source == "auto" and t.spec.shop is None), None)
                if previous:
                    return [], previous
            added.append((key, task))
            if key:
                batch_slots.add(key)
        # A review releases its lease and sends media before submitting AI.
        # Reserve that child position while the parent owns the active slot.
        parent = next((t for t in self.active.values()
                       if t.spec.kind == "review_fetch" and t.after is not None), None)
        is_child = parent is not None and any(
            task.spec.source == "auto" and task.spec.parent_id == parent.id for _, task in added
        )
        has_child = parent is not None and any(task.spec.parent_id == parent.id for task in self.waiting)
        reserve_review = parent is not None and parent.id != self._lease_candidate and not (is_child or has_child)
        reserved = int(self._lease_candidate is not None) + int(reserve_review)
        if len(self.waiting) + reserved + len(added) - int(immediate and bool(added)) > 100:
            raise QueueError("queue_full", 429)
        for key, task in added:
            if key:
                self._slots[key] = (now, task.id)
        if added:
            admitted = [task for _, task in added]
            if immediate:
                self._start(admitted[0])
                self.waiting.extend(admitted[1:])
            else:
                self.waiting.extend(admitted)
            self._change(not immediate or len(admitted) > 1)
            return admitted, admitted[0]
        return [], None

    def submit(self, spec, executor, *, immediate=False, parallel=False, prepare=None,
               after=None, validate=None, defer_full_scan=False):
        task = Task(spec, executor, prepare, after, validate)
        if not defer_full_scan:
            return self.submit_batch([task], immediate=immediate, parallel=parallel)
        # Configuration saves coalesce a scan intent while all waiting slots
        # are occupied. It becomes a task when space opens.
        with self.lock:
            try:
                _, accepted = self._admit([task], False, False)
            except QueueError as exc:
                if exc.code != "queue_full":
                    raise
                self._deferred_scan = task
                return None
            self._deferred_scan = None
        self.pump()
        return accepted

    def _admit_deferred_scan(self):
        if self._deferred_scan is None:
            return
        try:
            self._admit([self._deferred_scan], False, False)
        except QueueError as exc:
            if exc.code == "queue_full":
                return
            raise
        self._deferred_scan = None

    def submit_batch(self, tasks, *, immediate=False, parallel=False):
        if not tasks:
            return None
        named_jobs = [task for task in tasks if task.spec.job_id and task.spec.kind in {"sync", "daily"}]
        if named_jobs:
            try:
                with read_connection(self.db_path) as conn:
                    names = _job_names(conn)
            except (OSError, sqlite3.Error):
                names = {}
            for task in named_jobs:
                task.name = _task_name(task.spec, names.get(task.spec.job_id) or task.name)
        with self.lock:
            admitted, first = self._admit(tasks, immediate, parallel)
        if not admitted:
            return first
        if immediate:
            try:
                self._dispatch(first, immediate=True, inline=parallel)
            except BaseException as exc:
                with self.lock:
                    if isinstance(exc, QueueError) and exc.code == "collection_busy":
                        self.active.pop(first.id, None)
                        first.state = "removed"
                        first.completion.set()
                        self._change()
                    for task in admitted[1:]:
                        if task in self.waiting:
                            self._remove(task)
                            self._change(waiting=True)
                self.finish(first, error=exc, pump=False)
                self.pump()
                raise
        else:
            self.pump()
        return first

    def _login_blocks_task(self, spec: TaskSpec, login_state: dict | None = None) -> bool:
        """Whether the current shop shared-login pause blocks ``spec``.

        Buyer competitor tasks and non-leased tasks are never gated by the shop
        shared-login pause.  A bound task for a different explicit shop is
        allowed to leave the login wait and enter lease-held authorization
        verification in ``_dispatch`` (so disabled or superseded bindings fail
        promptly with ``source_unverified`` instead of waiting on another shop's
        login), without reading the database under ``self.lock``.  Legacy pauses
        without ``shop``, tasks targeting ``paused_shop``, and unbound tasks
        remain conservatively blocked.
        """
        if not _uses_shop_login(spec):
            return False
        state = login_recovery.status(self.db_path) if login_state is None else login_state
        if not state.get("paused"):
            return False
        paused_shop = (state.get("shop") or "").strip()
        spec_shop = spec.shop.strip() if isinstance(spec.shop, str) else ""
        if not paused_shop or not spec_shop or spec_shop == paused_shop:
            return True
        binding = spec.binding
        if binding is None or binding.role != "shop" or binding.shop != spec.shop:
            return True
        return False

    def pump(self):
        # InlineThread and failed starts may finish while the caller is dispatching.
        # The starting reservation is the only dispatch gate.
        with self.lock:
            if self.closing:
                return
            self._admit_deferred_scan()
            login_state = login_recovery.status(self.db_path)
            hold = bool(login_state.get("paused"))
            if not hold and self.blocked == "login":
                self.blocked = None
                self._change()
            if self.paused or self.active or not self.waiting:
                return
            index = 0
            if hold:
                index = next(
                    (i for i, t in enumerate(self.waiting)
                     if not self._login_blocks_task(t.spec, login_state)),
                    None,
                )
                if index is None:
                    if self.blocked != "login":
                        self.blocked = "login"
                        self._change()
                    return
            if self._wake is not None and self.waiting[index].spec.kind in _LEASED:
                return
            task = self.waiting.pop(index)
            self._start(task)
            if task.spec.kind in _LEASED:
                self._lease_candidate = task.id
            self._change(waiting=True)
        self._dispatch(task)

    def _schedule_wake(self, token, delay):
        def wake():
            with self.lock:
                if self._wake is not token:
                    return
                self._wake = None
            self.pump()

        timer = threading.Timer(delay, wake)
        timer.daemon = True
        timer.start()

    def _verify_binding(self, expected):
        # Read the current authorization under the collection lease, before
        # prepare() can create a run. Never fall back to the default session.
        if self._binding_lookup is None:
            raise QueueError("source_unverified")
        try:
            current = self._binding_lookup(self.db_path, expected.account_source_id)
        except Exception:
            raise QueueError("source_unverified") from None
        if not isinstance(current, CollectionBinding) or current != expected:
            raise QueueError("source_unverified")

    def _dispatch(self, task, *, immediate=False, inline=False):
        lease = None
        mirror_started = False
        try:
            task.check()
            if task.spec.kind in _LEASED:
                lease = try_acquire_collection_lock(self.db_path)
                if lease is None:
                    with self.lock:
                        task.check()
                        if immediate:
                            raise QueueError("collection_busy")
                        self.active.pop(task.id)
                        self._lease_candidate = None
                        task.state = "queued"
                        task.started_at = task.started_mono = None
                        self.waiting.insert(0, task)
                        self.blocked = "collection_busy"
                        token = self._wake = object()
                        delay = self._delay
                        self._delay = {1: 2, 2: 5, 5: 5}[delay]
                        self._change(waiting=True)
                    try:
                        self._schedule_wake(token, delay)
                    except BaseException:
                        with self.lock:
                            if self._wake is token:
                                self._wake = None
                                self.blocked = None
                                self._delay = 1
                                if task in self.waiting:
                                    self.waiting.remove(task)
                                    self._start(task)
                                    self._change(waiting=True)
                        raise
                    return
            with self.lock:
                if self._lease_candidate == task.id:
                    self._lease_candidate = None
                if self.blocked:
                    self.blocked = None
                    self._change()
                self._delay = 1
                self._admit_deferred_scan()
            prepared = None
            if task.spec.binding is not None:
                self._verify_binding(task.spec.binding)
            if immediate and lease:
                with use_collection_lease(lease):
                    self._recover_runs()
                    task.check()
                    if task.prepare:
                        prepared = task.prepare(task)
            if task.on_start:
                mirror_started = True
                task.on_start(task)
            if inline:
                self._worker(task, None, None)
            else:
                threading.Thread(target=lambda: self._worker(task, lease, prepared, immediate),
                                 daemon=True).start()
        except BaseException as exc:
            if (immediate and isinstance(exc, QueueError) and exc.code == "collection_busy"
                    and lease is None):
                raise
            if lease and not lease.closed:
                try:
                    try:
                        if task.run_id:
                            with use_collection_lease(lease):
                                recover_interrupted_runs(self.db_path, run_id=task.run_id)
                    finally:
                        lease.close()
                except Exception:
                    LOG.exception("无法清理未启动任务的采集租约或运行记录")
            with self.lock:
                active = task.id in self.active
            if active:
                try:
                    if mirror_started and task.on_finish:
                        task.on_finish(task, None, exc)
                finally:
                    if not immediate or isinstance(exc, TaskCancelled):
                        self.finish(task, error=exc)
            if not isinstance(exc, Exception) or (immediate and not isinstance(exc, TaskCancelled)):
                raise

    def _worker(self, task, lease, prepared, recovered=False):
        result = error = None
        try:
            with self.lock:
                if task.state == "starting":
                    task.state = "running"
                    self._change()
            if lease:
                try:
                    with use_collection_lease(lease):
                        if not recovered:
                            self._recover_runs()
                        # An old review request may already have persisted a run.
                        # Its executor owns cancellation cleanup for that row.
                        if prepared is None:
                            task.check()
                            if task.prepare and not recovered:
                                prepared = task.prepare(task)
                        result = task.executor(task, prepared) if task.prepare else task.executor(task)
                finally:
                    lease.close()
            else:
                task.check()
                result = task.executor(task)
            self.seal(task)
            if task.after:
                task.after(task, result)
        except BaseException as exc:
            error = exc
            if not isinstance(exc, Exception):
                raise
        finally:
            try:
                if task.on_finish:
                    task.on_finish(task, result, error)
            finally:
                self.finish(task, result, error)

    def report(self, task, event=None, *, run_id=None):
        event = event or {}
        values = {}
        job_name = event.get("job_name")
        if job_name and job_name != task.spec.job_id and task.spec.job_id != "daily_backfill":
            values["name"] = _task_name(task.spec, job_name)
        if "current_step" in event:
            values["stage"] = clean(event["current_step"], 144)
        for key, source in (("done", "step_done"), ("total", "step_total")):
            if source in event:
                values[key] = min(2**53 - 1, max(0, int(event[source])))
        if "logs" in event:
            values["logs"] = tuple(cancel_log(line) for line in event["logs"][-30:])
        if run_id:
            values["run_id"] = clean(run_id, 96)
        with self.lock:
            if task.id in self.active and any(getattr(task, k) != v for k, v in values.items()):
                for key, value in values.items():
                    setattr(task, key, value)
                self._change()

    def seal(self, task):
        with self.lock:
            task.check()
            if not task.commit_sealed:
                task.commit_sealed = True
                self._change()

    def finish(self, task, result=None, error=None, *, pump=True):
        data = result if isinstance(result, dict) else {}
        if (_uses_shop_login(task.spec) and (
                isinstance(error, login_recovery.Paused) or
                (task.spec.kind == "review_fetch" and data.get("reason") in ("login", "risk")))):
            login_state = login_recovery.status(self.db_path)
            if self._login_blocks_task(task.spec, login_state):
                with self.lock:
                    if task.id not in self.active:
                        return
                    requeued = not task.intent and len(self.waiting) < 100
                    if requeued:
                        self.active.pop(task.id)
                        task.state = "queued"
                        task.started_at = task.started_mono = task.run_id = None
                        task.stage = "等待账号验证"
                        task.commit_sealed = False
                        if task.spec.kind == "review_fetch" and task.spec.slot:
                            task.spec = replace(task.spec, slot=None)
                        self.waiting.insert(0, task)
                        self.blocked = "login"
                        self._change(waiting=True)
                if requeued:
                    if pump:
                        self.pump()
                    return
        if isinstance(error, TaskCancelled):
            state = "skipped" if error.intent == "skip" else "cancelled"
        elif error is not None or data.get("status") == "error" or data.get("ok") is False:
            state = "failed"
        elif data.get("status") == "skipped":
            state = "skipped"
        elif data.get("status") == "partial" or data.get("still_pending", 0):
            state = "partial"
        else:
            state = "done"
        reason = {
            "source_unverified": _MESSAGES["source_unverified"],
            "binding_changed": "排队期间店铺绑定已改变", "config_changed": "排队期间评价配置已改变",
            "binding_required": "店铺尚未绑定", "login": "千牛登录失效", "risk": "千牛返回风控",
            "fetch_failed": "评价采集失败", "hour_expired": "已跨小时，无法补采实时数据",
            "not_due": "已完成或不再符合调度条件",
        }.get(data.get("reason") or getattr(error, "code", None))
        with self.lock:
            if self.active.pop(task.id, None) is None:
                return
            if self._lease_candidate == task.id:
                self._lease_candidate = None
            if not self.waiting:
                self.blocked = None
                self._delay = 1
            task.state, task.result, task.error = state, result, error
            task.summary = _terminal_text(state)
            if task.spec.kind in {"sync", "daily"} and (state == "done" or state in _FAILURE):
                task.summary = _business_summary(data.get("summary"), task.summary)
            if state in _FAILURE and not reason:
                detail = error if error is not None else data.get("error") or data.get("message")
                if detail:
                    reason = _failure_text(detail, task.summary)
            task.reason = reason or (task.summary if state != "done" else None)
            self._record_terminal(task)
        if pump:
            self.pump()

    def _record_terminal(self, task):
        task.ended_at = int(time.time() * 1000)
        task.elapsed_ms = max(0, int((time.monotonic() - task.started_mono) * 1000))
        self.terminal_seq += 1
        task.seq = self.terminal_seq
        self.recent = [task] + [old for old in self.recent if not task.run_id or old.run_id != task.run_id][:49]
        self.last_terminal = task
        self._settle_retry(task)
        self._change()
        task.completion.set()

    def _settle_retry(self, task):
        if task.spec.parent_id:
            parent = next((old for old in self.recent if old.id == task.spec.parent_id), None)
            if parent and parent.retry_id == task.id:
                if task.state in _FAILURE or task.state == "done":
                    parent.resolved = True
                else:
                    parent.retry_id = None

    def _remove(self, task):
        self.waiting.remove(task)
        task.state = "removed"
        self._settle_retry(task)
        task.completion.set()
        if not self.waiting:
            self.blocked = None
            self._delay = 1

    @contextmanager
    def observe(self, kind, shop=None, name=None):
        task = Task(TaskSpec(kind, "http", shop=shop), name=name or "")
        with self.lock:
            if self.closing:
                raise QueueError("restarting", 503)
            task.state = "observed"
            task.started_at = task.created_at
            task.started_mono = time.monotonic()
            self.observed[task.id] = task
            self._change()
        try:
            yield task
        except BaseException as exc:
            task.fail(exc)
            raise
        finally:
            with self.lock:
                self.observed.pop(task.id)
                if task.reason is not None:
                    task.state = "failed"
                    task.summary = task.reason
                    self._record_terminal(task)
                else:
                    self._change()

    def accepted_response(self, task):
        with self.lock:
            queued = task.state == "queued"
            return {"accepted": True, "task_id": task.id, "queued": queued, "running": not queued,
                    "job_id": task.spec.job_id, "shop": task.spec.shop, "run_id": task.run_id,
                    "message": "任务已入队" if queued else "任务已开始"}

    def busy_snapshot(self):
        with self.lock:
            return {"running": len(self.active), "queued": len(self.waiting),
                    "observed": len(self.observed), "paused": self.paused,
                    "blocked": self.blocked, "closing": self.closing}

    def begin_restart(self):
        with self.lock:
            if self.closing or self.active or self.waiting or self.observed or self._deferred_scan:
                return False
            self.closing = True
            return True

    def abort_restart(self):
        with self.lock:
            self.closing = False
        self.pump()

    def _version(self):
        return {"epoch": self.epoch, "rev": self.rev, "queue_rev": self.queue_rev}

    def _header(self):
        return {**self._version(), "paused": self.paused, "blocked": self.blocked,
                "terminal_seq": self.terminal_seq}

    def summary(self):
        with self.lock:
            current = next(iter(self.active.values()), None) or next(iter(self.observed.values()), None)
            last = self.last_terminal
            data = {
                **self._header(), "queued_count": len(self.waiting), "running_count": len(self.active),
                "observed_count": len(self.observed),
                "failed_count": sum(t.state in _FAILURE and not t.resolved for t in self.recent),
                "current": None if current is None else {
                    "id": current.id, "kind": current.spec.kind, "name": current.name,
                    "stage": current.stage, "done": current.done, "total": current.total,
                    "state": current.state, "started_at": current.started_at, "intent": current.intent,
                },
                "last_terminal": None if last is None else {
                    "id": last.id, "kind": last.spec.kind, "state": last.state,
                    "name": last.name, "ended_at": last.ended_at,
                    **({"error": display_text(last.reason or last.summary, 120)}
                       if last.state in _FAILURE and not last.resolved else {}),
                },
            }
        if len(encode_summary(data)) > 1536:
            for key in ("current", "last_terminal"):
                if data[key]:
                    data[key]["name"] = clean(data[key]["name"], 48)
                    if "stage" in data[key]:
                        data[key]["stage"] = clean(data[key]["stage"], 72)
        terminal = data["last_terminal"]
        if terminal and not (data["current"] or data["queued_count"]) and len(encode_summary(data)) >= 512:
            terminal["name"] = display_text(terminal["name"], 48)
            if "error" in terminal and len(encode_summary(data)) >= 512:
                error = terminal["error"]
                terminal["error"] = ""
                # JSON can use two bytes for a double quote or backslash.
                terminal["error"] = display_text(error, max(0, 511 - len(encode_summary(data))) // 2)
        return data

    def detail(self):
        with self.lock:
            running = sorted([*self.active.values(), *self.observed.values()], key=lambda t: t.started_mono)
            return {
                **self._header(),
                "running": [_base(t) | {"stage": t.stage, "done": t.done, "total": t.total,
                                       "started_at": t.started_at,
                                       "elapsed_ms": max(0, int((time.monotonic() - t.started_mono) * 1000)),
                                       "cancellable": t.state != "observed" and not t.commit_sealed,
                                       "intent": t.intent, "logs": list(t.logs)} for t in running],
                "queued": [_base(t) | {"position": i, "description": _description(t.spec)}
                           for i, t in enumerate(self.waiting, 1)],
                "recent": [_base(t) | {"started_at": t.started_at, "ended_at": t.ended_at,
                                      "elapsed_ms": t.elapsed_ms, "summary": t.summary, "reason": t.reason,
                                      "retryable": _retryable(t), "retry_id": t.retry_id, "resolved": t.resolved}
                           for t in self.recent],
            }

    def error_payload(self, exc):
        with self.lock:
            epoch, rev = exc.version or (self.epoch, self.rev)
            return {"ok": False, "code": exc.code, "error": str(exc), "epoch": epoch, "rev": rev}

    def _target(self, task_id):
        task = self.active.get(task_id) or self.observed.get(task_id)
        task = task or next((t for t in (*self.waiting, *self.recent) if t.id == task_id), None)
        if task is None:
            raise QueueError("task_not_found", 404)
        return task

    def _check_request(self, action, body, key):
        now = time.monotonic()
        while self._requests and now - next(iter(self._requests.values()))[0] >= 600:
            self._requests.popitem(last=False)
        previous = self._requests.get(body["request_id"])
        if previous:
            if previous[1] != key:
                raise QueueError("request_conflict")
            outcome = previous[2]
            if isinstance(outcome, tuple):
                code, status, version = outcome
                error = QueueError(code, status)
                error.version = version
                raise error
            return dict(outcome)
        if body["epoch"] != self.epoch:
            raise QueueError("stale_epoch")
        if action in {"promote", "remove", "clear-queue"} and body["queue_rev"] != self.queue_rev:
            raise QueueError("stale_queue")
        return None

    def _retry_target(self, task_id):
        if self.closing:
            raise QueueError("restarting", 503)
        task = self._target(task_id)
        if task.retry_id:
            raise QueueError("already_retried")
        if not _retryable(task):
            raise QueueError("not_retryable")
        return task

    def control(self, action, body):
        validate_control(action, body)
        key = (action, tuple(sorted(body.items())))
        validation_error = None
        if action == "retry":
            with self.lock, self._cache_errors(body, key):
                cached = self._check_request(action, body, key)
                if cached is not None:
                    return cached
                parent = self._retry_target(body["id"])
            spec = replace(parent.spec, source="retry", parent_id=parent.id, slot=None,
                           args=tuple((k, v) for k, v in parent.spec.args if k != "hour_start"))
            if parent.validate:
                try:
                    parent.validate(spec)
                except QueueError as exc:
                    validation_error = exc
            retry = Task(spec, parent.executor, parent.prepare, parent.after, parent.validate,
                         name=parent.name, on_start=parent.on_start, on_finish=parent.on_finish)
        with self.lock, self._cache_errors(body, key):
            cached = self._check_request(action, body, key)
            if cached is not None:
                return cached
            task_id = body.get("id")
            if action == "retry":
                parent = self._retry_target(task_id)
                if validation_error is not None:
                    raise validation_error
                admitted, _existing = self._admit([retry], False, False)
                if not admitted and retry.spec.dedupe_key:
                    # A retry must not bypass the active key for the same
                    # competitor item and create a second concurrent fetch.
                    raise QueueError("not_retryable")
                parent.retry_id = task_id = retry.id
                affected = 1
            else:
                affected = self._apply(action, body)
            response = {"ok": True, **self._version(), "changed": bool(affected),
                        "task_id": task_id, "affected": affected}
            self._cache_request(body, key, response)
        if action in {"resume", "retry", "promote", "remove", "clear-queue"}:
            self.pump()
        return dict(response)

    @contextmanager
    def _cache_errors(self, body, key):
        try:
            yield
        except QueueError as exc:
            if exc.code != "request_conflict" and exc.version is None:
                exc.version = (self.epoch, self.rev)
                self._cache_request(body, key, (exc.code, exc.status, exc.version))
            raise

    def _cache_request(self, body, key, response):
        self._requests[body["request_id"]] = (time.monotonic(), key, response)
        if len(self._requests) > 256:
            self._requests.popitem(last=False)

    def _apply(self, action, body):
        if action in {"pause", "resume"}:
            paused = action == "pause"
            if paused == self.paused:
                return 0
            self.paused = paused
            self._change()
            return 1
        if action in {"cancel", "skip"}:
            task = self._target(body["id"])
            if task.state == "observed":
                raise QueueError("not_cancellable")
            if task.id not in self.active:
                raise QueueError("not_running")
            if task.commit_sealed:
                raise QueueError("too_late")
            if task.intent == action:
                return 0
            if task.intent:
                raise QueueError("conflict")
            task.intent = action
            task.state = "cancelling"
            task.cancel_event.set()
            self._change()
            return 1
        if action in {"promote", "remove"}:
            task = self._target(body["id"])
            if task not in self.waiting:
                raise QueueError("not_queued")
            if action == "promote":
                if self.waiting[0] is task:
                    return 0
                self.waiting.remove(task)
                self.waiting.insert(0, task)
            else:
                self._remove(task)
            self._change(waiting=True)
            return 1
        if action == "clear-queue":
            self._deferred_scan = None
            affected = len(self.waiting)
            for task in self.waiting[:]:
                self._remove(task)
            if affected:
                self._change(waiting=True)
            return affected
        if action == "dismiss":
            task = next((t for t in self.recent if t.id == body["id"]), None)
            if task is None or task.state not in _FAILURE:
                raise QueueError("not_dismissible")
            return self._dismiss_failures([task])
        if body["through_seq"] > self.terminal_seq:
            raise QueueError("invalid_request", 400)
        if action == "dismiss-failures":
            return self._dismiss_failures(t for t in self.recent if t.seq <= body["through_seq"])
        before = len(self.recent)
        self.recent = [t for t in self.recent if t.seq > body["through_seq"]
                       or (t.state in _FAILURE and not t.resolved)]
        if self.last_terminal and self.last_terminal not in self.recent:
            self.last_terminal = None
        affected = before - len(self.recent)
        if affected:
            self._change()
        return affected

    def _dismiss_failures(self, tasks):
        affected = 0
        for task in tasks:
            if task.state in _FAILURE and not task.resolved:
                task.resolved = True
                affected += 1
        if affected:
            self._change()
        return affected


def validate_control(action, body):
    extra = {
        "pause": {}, "resume": {}, "cancel": {"id": str}, "skip": {"id": str},
        "promote": {"id": str, "queue_rev": int}, "remove": {"id": str, "queue_rev": int},
        "clear-queue": {"queue_rev": int}, "retry": {"id": str},
        "dismiss": {"id": str}, "dismiss-failures": {"through_seq": int},
        "clear-completed": {"through_seq": int},
    }.get(action)
    if extra is None:
        raise QueueError("task_not_found", 404)
    fields = {"epoch": str, "request_id": str, **extra}
    if not isinstance(body, dict) or set(body) != set(fields):
        raise QueueError("invalid_request", 400)
    for key, typ in fields.items():
        value = body[key]
        if type(value) is not typ or (typ is str and (not value.strip() or display_text(value, 256) != value)) or (
            typ is int and value < 0
        ):
            raise QueueError("invalid_request", 400)


def _retryable(task):
    return task.state in _FAILURE and task.executor is not None and not task.resolved and not task.retry_id


def _base(task):
    spec = task.spec
    return {"id": task.id, "kind": spec.kind, "name": task.name, "source": spec.source,
            "shop": clean(spec.shop, 160) if spec.shop else None,
            "job_id": clean(spec.job_id, 96) if spec.job_id else None, "run_id": task.run_id,
            "created_at": task.created_at, "parent_id": spec.parent_id, "state": task.state}


def _description(spec):
    args = dict(spec.args)
    dates = args.get("dates")
    if dates:
        try:
            days = sorted(date.fromisoformat(value) for value in dates)
        except ValueError:
            return ""
        return str(days[0]) if days[0] == days[-1] else f"{days[0]} 至 {days[-1]}"
    if "lookback_days" in args:
        return f"最近 {args['lookback_days']} 天"
    if args.get("item_id"):
        return clean(f"商品 {args['item_id']}", 384)
    return ""


_FAILURE_TAIL = re.compile(
    r"""Traceback|\bFile\s+["']|https?://|\b[\w-]*(?:cookie|authorization|bearer|token|password|secret|"""
    r"""api[ _-]?key|access[ _-]?key|private[ _-]?key|session[ _-]?(?:id|key)|csrf|xsrf|_m_h5_tk)[\w-]*|"""
    r"""密钥|密码|令牌|凭证|买家|--[a-z]""", re.I,
)


def _without_sensitive_tail(message):
    return _FAILURE_TAIL.split(message, maxsplit=1)[0].strip(" ·：:，,（([{=\"'")


def _business_summary(summary, fallback):
    message = display_text(summary, 8192).strip()
    if not message:
        return fallback
    return display_text(_without_sensitive_tail(message), 384) or "[已隐藏]"


def _failure_text(value, fallback="任务执行失败"):
    if isinstance(value, CollectionBusy):
        return "采集锁被占用，请稍候"
    try:
        first_line = re.split(r"[\r\n\u2028\u2029]", str(value or ""), maxsplit=1)[0]
    except Exception:
        return fallback
    # Normalize obfuscated field names before stripping diagnostic tails.
    message = _without_sensitive_tail(display_text(first_line, 8192))
    if "生意参谋" in message and re.search(r"\bcode\s*=\s*5810\b", message):
        return "生意参谋 · 登录失效 · code=5810"
    return display_text(message, 384) or fallback


def _terminal_text(state):
    return {"done": "任务完成", "partial": "部分内容处理失败", "failed": "任务执行失败",
            "cancelled": "任务已取消", "skipped": "任务已跳过"}[state]


def encode_summary(payload):
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


_registry = {}
_registry_lock = threading.Lock()


def _default_binding_lookup(db_path, account_source_id):
    from . import account_sources
    return account_sources.binding_lookup(db_path, account_source_id)


def get_queue(db_path):
    path = Path(db_path).expanduser().resolve()
    # Wait for the initial read outside the registry lock, including across aliases.
    with _registry_lock:
        entry = _registry.get(path)
        if entry is None:
            ready = threading.Event()
            entry = _registry[path] = (ready, [])
            owner = True
        else:
            ready, _ = entry
            owner = False
    if owner:
        try:
            entry[1].append(TaskQueue(path, binding_lookup=_default_binding_lookup))
        except BaseException as exc:
            entry[1].append(exc)
            with _registry_lock:
                _registry.pop(path)
            raise
        finally:
            ready.set()
    else:
        ready.wait()
    initialized = entry[1][0]
    if isinstance(initialized, BaseException):
        raise RuntimeError("Task queue initialization failed") from initialized
    return initialized
