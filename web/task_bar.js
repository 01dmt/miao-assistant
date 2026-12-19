(() => {
  "use strict";
  const store = window.MiaoTasks;
  const bar = document.getElementById("taskBar");
  const panel = document.getElementById("taskDetail");
  if (!store || !bar || !panel || bar.hasAttribute("data-mounted")) return;
  bar.setAttribute("data-mounted", "");

  const field = (root, name) => root.querySelector(`[data-${name}]`);
  const action = (root, name) => root.querySelector(`[data-action="${name}"]`);
  const toggle = document.getElementById("taskToggle");
  const heading = document.getElementById("taskHeading");
  const pauseButtons = [document.getElementById("taskPause"), document.getElementById("taskDetailPause")];
  const summaryNodes = Object.fromEntries(
    ["status", "name", "stage", "percent", "count", "extra", "failed", "offline"].map((name) => [name, field(toggle, name)]),
  );
  summaryNodes.progress = toggle.querySelector("progress");
  const live = field(bar, "live");
  const barError = field(toggle, "control-error");
  const note = field(panel, "note");
  const error = field(panel, "error");
  const running = section("taskRunning");
  const waiting = section("taskWaiting");
  const recent = section("taskRecent");
  const runningHelp = field(running.root, "help");
  const confirm = field(waiting.root, "confirm");
  const clearWaiting = action(waiting.root, "confirm-clear");
  const clearConfirmed = action(confirm, "clear-queue");
  const clearCompleted = action(recent.root, "clear-completed");
  const dismissFailures = action(recent.root, "dismiss-failures");
  const sources = { ui: "手动", schedule: "定时", retry: "重试", auto: "自动", http: "单品请求", history: "历史" };
  const outcomes = { done: "完成", failed: "失败", partial: "部分失败", cancelled: "已取消", skipped: "已跳过" };
  const isFailure = (task) => task.state === "failed" || task.state === "partial";
  const taskErrorText = (name, value) => {
    const text = typeof value === "string" ? value : "";
    if (name !== "竞品采集" || !text.trim()) return value;
    const describe = window.MiaoCompetitors?.describeErrorCode;
    return typeof describe === "function" ? describe(text, text) : text;
  };
  let lastSnapshot;
  let confirmation;
  let trigger;
  let clockTimer;

  function section(id) {
    const root = document.getElementById(id);
    return { root, empty: field(root, "empty"), list: field(root, "list"), rows: new Map() };
  }

  function set(node, key, value) {
    if (node[key] !== value) node[key] = value;
  }

  function attr(node, key, value) {
    if (node.getAttribute(key) !== value) node.setAttribute(key, value);
  }

  function text(node, value) {
    set(node, "textContent", value || "");
  }

  function optional(node, value) {
    text(node, value);
    set(node, "hidden", !value);
  }

  function node(parent, tag, className, label) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    if (label) text(el, label);
    parent.append(el);
    return el;
  }

  function button(parent, label, command, id) {
    const el = node(parent, "button", "", label);
    el.type = "button";
    el.dataset.action = command;
    el.dataset.id = id;
    return el;
  }

  function progress(nodes, task) {
    const { progress: meter, percent } = nodes;
    set(meter, "hidden", !task);
    const value = task?.total > 0 ? Math.min(100, Math.max(0, Math.floor(100 * task.done / task.total))) : null;
    if (value === null) {
      if (meter.hasAttribute("value")) meter.removeAttribute("value");
    } else if (!meter.hasAttribute("value") || meter.value !== value) {
      meter.value = value;
    }
    optional(percent, value === null ? "" : `${value}%`);
  }

  function stage(task) {
    if (!task) return "";
    const ending = task.intent === "skip" ? "正在跳过" : task.intent === "cancel" ? "正在取消" :
      task.state === "cancelling" ? "正在取消或跳过" : "";
    return [ending, task.stage].filter(Boolean).join(" · ") || "准备中";
  }

  function duration(ms) {
    if (!Number.isFinite(ms)) return "耗时未知";
    const seconds = Math.floor(ms / 1000);
    const hours = Math.floor(seconds / 3600);
    const pad = (value) => String(value).padStart(2, "0");
    return `${hours ? `${hours}:` : ""}${pad(Math.floor(seconds / 60) % 60)}:${pad(seconds % 60)}`;
  }

  function baseRow(task) {
    const root = document.createElement("article");
    root.className = "task-row";
    const title = node(root, "div", "task-row-title");
    const name = node(title, "strong");
    optional(node(title, "span", "task-shop"), task.shop);
    optional(node(title, "span", "task-source"), sources[task.source]);
    return { root, title, name };
  }

  function runRow(task) {
    const row = baseRow(task);
    row.readOnly = node(row.title, "span", "task-tag");
    const stats = node(row.root, "div", "task-stats");
    row.stage = node(stats, "span");
    row.progress = node(stats, "progress");
    row.progress.max = 100;
    row.progress.setAttribute("aria-label", "任务进度");
    row.percent = node(stats, "span");
    row.elapsed = node(stats, "span", "task-elapsed");
    const logs = node(row.root, "details");
    const last = node(logs, "summary");
    row.log = { root: logs, last, lines: node(logs, "pre") };
    const actions = node(row.root, "div", "task-actions");
    row.cancel = button(actions, "取消", "cancel", task.id);
    row.skip = button(actions, "跳过", "skip", task.id);
    row.hint = node(actions, "span", "task-hint");
    return row;
  }

  function waitRow(task) {
    const row = baseRow(task);
    row.description = node(row.root, "div", "task-hint");
    const actions = node(row.root, "div", "task-actions");
    row.promote = button(actions, "插队（置顶）", "promote", task.id);
    row.remove = button(actions, "移除", "remove", task.id);
    return row;
  }

  function recentRow(task) {
    const row = baseRow(task);
    row.outcome = node(row.title, "span", "task-tag");
    row.time = node(row.root, "div", "task-hint");
    row.summary = node(row.root, "div");
    row.reason = node(row.root, "div", "task-hint");
    const actions = node(row.root, "div", "task-actions");
    row.retry = button(actions, "重试", "retry", task.id);
    row.dismiss = button(actions, "忽略", "dismiss", task.id);
    row.hint = node(actions, "span", "task-hint");
    return row;
  }

  function reconcile(group, tasks, create, update) {
    const keep = new Set(tasks.map((task) => task.id));
    const active = document.activeElement;
    const restore = group.list.contains(active);
    const scroll = panel.scrollTop;
    for (const [id, row] of group.rows) {
      if (keep.has(id)) continue;
      row.root.remove();
      group.rows.delete(id);
    }
    let cursor = group.list.firstElementChild;
    for (const task of tasks) {
      let row = group.rows.get(task.id);
      if (!row) {
        row = create(task);
        group.rows.set(task.id, row);
      }
      update(row, task);
      if (row.root !== cursor) group.list.insertBefore(row.root, cursor);
      cursor = row.root.nextElementSibling;
    }
    if (restore && group.list.contains(active) && document.activeElement !== active) {
      active.focus({ preventScroll: true });
    }
    set(panel, "scrollTop", scroll);
    set(group.empty, "hidden", Boolean(tasks.length));
  }

  function updateClock() {
    clearTimeout(clockTimer);
    if (panel.hidden || document.hidden || !running.rows.size) return;
    const now = performance.now();
    for (const row of running.rows.values()) {
      text(row.elapsed, duration(row.startedElapsed + now - row.sampleTime));
    }
    clockTimer = setTimeout(updateClock, 1000);
  }

  function blocked(snapshot) {
    return !snapshot.summary || snapshot.offline || snapshot.pending || snapshot.awaitingEpoch ||
      snapshot.summary.rev < snapshot.minimumRev;
  }

  function paintSummary(snapshot) {
    const { summary: s, offline, expanded } = snapshot;
    const current = s?.current;
    const activity = (s?.running_count || 0) + (s?.observed_count || 0);
    const failed = s?.failed_count || 0;
    const active = Boolean(activity || s?.queued_count);
    const failedOnly = failed && !active && !s.paused;
    const last = s?.last_terminal;
    const lastError = failed && last?.error && ["failed", "partial"].includes(last.state)
      ? `${last.name}${outcomes[last.state]}：${taskErrorText(last.name, last.error)}` : "";
    const errorText = snapshot.barError || lastError;
    const errorLabel = errorText && !expanded ? `${errorText} · 点击展开查看` : errorText;
    const status = s?.paused
      ? s.running_count ? "当前收尾中 · 队列已暂停" : s.observed_count ? "单品仍在执行 · 队列已暂停" : "队列已暂停"
      : !s ? offline ? "" : "连接中..." : active ? "" : failedOnly ? "" : "待机";
    attr(bar, "data-state", s?.paused ? "paused" : active ? "active" : failed ? "failed" : "idle");
    attr(bar, "data-error-visible", String(Boolean(errorText)));
    attr(toggle, "aria-expanded", String(expanded));
    optional(barError, errorLabel);
    attr(barError, "title", errorText);
    optional(summaryNodes.status, status);
    optional(summaryNodes.name, current?.name || (active && !s.paused && !s.blocked ? "等待派发" : ""));
    const currentStage = stage(current);
    optional(summaryNodes.stage, s?.blocked === "login" ? "等待账号验证" : s?.blocked === "collection_busy" && !current?.intent ? "等待采集锁" :
      [currentStage, current?.state === "observed" ? "单品 · 只读" : ""].filter(Boolean).join(" · "));
    progress(summaryNodes, current);
    optional(summaryNodes.count, active || s?.paused ? `等待 ${s.queued_count}` : "");
    optional(summaryNodes.extra, activity > 1 ? `+${activity - 1}` : "");
    optional(summaryNodes.failed, errorText ? "" :
      failedOnly ? `最近 ${failed} 项失败或部分失败 · 展开处理` : failed ? `失败 ${failed}` : "");
    set(summaryNodes.offline, "hidden", !offline);
    for (const button of pauseButtons) {
      text(button, s?.paused ? "恢复" : "暂停");
      set(button.dataset, "action", s?.paused ? "resume" : "pause");
      set(button, "disabled", blocked(snapshot));
    }
  }

  function paintDetail(snapshot) {
    const { summary: s, detail: d } = snapshot;
    const locked = blocked(snapshot) || !d || d.rev < snapshot.minimumRev;
    const queueLocked = locked || d.queue_rev < s.queue_rev;
    if (confirmation && (confirmation.epoch !== s?.epoch || s?.queue_rev > confirmation.queueRev ||
        confirmation.queueRev !== d?.queue_rev)) confirmation = null;
    const confirmHadFocus = confirm.contains(document.activeElement);
    set(confirm, "hidden", !confirmation);
    set(clearWaiting, "hidden", Boolean(confirmation));
    set(clearWaiting, "disabled", queueLocked || !d?.queued.length);
    set(clearConfirmed, "disabled", queueLocked);
    if (confirmation) text(clearConfirmed, `确认移除 ${confirmation.count} 项`);
    else if (confirmHadFocus) (clearWaiting.disabled ? heading : clearWaiting).focus({ preventScroll: true });
    const hasUnresolvedFailure = d?.recent.some((task) => isFailure(task) && !task.resolved);
    set(dismissFailures, "hidden", !hasUnresolvedFailure);
    set(dismissFailures, "disabled", locked || !hasUnresolvedFailure);
    set(clearCompleted, "disabled", locked || !d?.recent.some((task) => task.resolved || !isFailure(task)));

    optional(note, snapshot.offline ? "连接中断，正在重试" : !d ? "正在读取任务详情..." :
      d.blocked === "login" ? "请到账号与连接完成验证" : d.blocked === "collection_busy" ? "等待采集锁" : "");
    optional(error, snapshot.detailError);
    for (const group of [running, waiting, recent]) set(group.root, "hidden", !d);
    set(runningHelp, "hidden", !d?.running.some((task) => task.state !== "observed"));

    const sampleTime = performance.now();
    reconcile(running, d?.running || [], runRow, (row, task) => {
      text(row.name, task.name);
      optional(row.readOnly, task.state === "observed" ? "只读" : "");
      text(row.stage, stage(task));
      progress(row, task);
      if (row.sample !== task) {
        row.sample = task;
        row.sampleTime = sampleTime;
        row.startedElapsed = task.elapsed_ms;
      }
      set(row.log.root, "hidden", !task.logs.length);
      text(row.log.last, task.logs.at(-1));
      text(row.log.lines, task.logs.join("\n"));
      const noLongerActive = s?.last_terminal?.id === task.id;
      const stopping = s?.current?.id === task.id && s.current.intent;
      const canStop = task.cancellable && !task.intent && task.state !== "observed" && !noLongerActive && !stopping;
      for (const button of [row.cancel, row.skip]) set(button, "disabled", locked || !canStop);
      optional(row.hint, task.state === "observed" ? "单品任务仅供查看" :
        !task.cancellable ? "任务已进入提交阶段" : "");
    });
    reconcile(waiting, d?.queued || [], waitRow, (row, task) => {
      text(row.name, `#${task.position} ${task.name}`);
      optional(row.description, task.description);
      set(row.promote, "disabled", queueLocked || task.position === 1);
      set(row.remove, "disabled", queueLocked);
    });
    reconcile(recent, d?.recent || [], recentRow, (row, task) => {
      const failure = isFailure(task);
      const unresolved = failure && !task.resolved;
      text(row.name, task.name);
      text(row.outcome, outcomes[task.state] || "已结束");
      attr(row.outcome, "data-outcome", task.state);
      const time = Number.isFinite(task.ended_at) ? new Date(task.ended_at).toLocaleString() : "时间未知";
      text(row.time, `${time} · ${duration(task.elapsed_ms)}`);
      optional(row.summary, task.summary);
      optional(row.reason, task.reason !== task.summary ? taskErrorText(task.name, task.reason) : "");
      set(row.retry, "hidden", !unresolved);
      set(row.retry, "disabled", locked || !unresolved || !task.retryable || Boolean(task.retry_id));
      set(row.dismiss, "hidden", !unresolved);
      set(row.dismiss, "disabled", locked || !unresolved);
      optional(row.hint, !failure ? "" : task.resolved ? "已解决" : task.retry_id ? "已提交重试" :
        !task.retryable ? "无法重试，请从原入口重新提交" : "");
    });
    updateClock();
  }

  function render(snapshot) {
    const { expanded, summary } = snapshot;
    const previous = lastSnapshot;
    lastSnapshot = snapshot;
    if (summary && previous?.summary?.epoch === summary.epoch) {
      const messages = [];
      if (previous.summary.paused !== summary.paused) messages.push(summary.paused ? "队列已暂停" : "队列已恢复");
      if (summary.failed_count > previous.summary.failed_count) messages.push(`${summary.failed_count} 项失败或部分失败`);
      if (summary.terminal_seq > previous.summary.terminal_seq) messages.push(`有 ${summary.terminal_seq - previous.summary.terminal_seq} 个任务已结束`);
      if (messages.length) text(live, messages.join(" · "));
    }
    if (snapshot.barError && snapshot.barError !== previous?.barError) text(live, snapshot.barError);
    const opening = expanded && !previous?.expanded;
    if (opening) {
      trigger = document.activeElement;
    }
    set(panel, "hidden", !expanded);
    paintSummary(snapshot);
    if (expanded || previous?.expanded) paintDetail(snapshot);
    if (opening) {
      updatePanelHeight();
      heading.focus({ preventScroll: true });
    }
    if (!expanded) {
      confirmation = null;
      optional(error, "");
    }
  }

  function updatePanelHeight() {
    if (panel.hidden || !panel.getBoundingClientRect) return;
    const offset = Math.ceil(panel.getBoundingClientRect().top) + 8;
    panel.style.setProperty("--task-detail-offset", `${offset}px`);
  }

  function close(restoreFocus) {
    store.close();
    if (restoreFocus) {
      const target = trigger?.isConnected && trigger !== document.body ? trigger : toggle;
      target.focus({ preventScroll: true });
    }
  }

  async function handleAction(event) {
    const button = event.target.closest("button[data-action]");
    if (!button || button.disabled) return;
    const command = button.dataset.action;
    const { detail } = store.getSnapshot();
    if (command === "close") return close(true);
    if (command === "confirm-clear") {
      confirmation = { epoch: detail.epoch, queueRev: detail.queue_rev, count: detail.queued.length };
      paintDetail(store.getSnapshot());
      clearConfirmed.focus();
      return;
    }
    if (command === "dismiss-clear") {
      confirmation = null;
      paintDetail(store.getSnapshot());
      clearWaiting.focus();
      return;
    }
    const payload = {};
    if (button.dataset.id) payload.id = button.dataset.id;
    if (["promote", "remove", "clear-queue"].includes(command)) {
      payload.queue_rev = command === "clear-queue" ? confirmation?.queueRev : detail?.queue_rev;
      if (payload.queue_rev === undefined) return;
    }
    if (command === "clear-completed" || command === "dismiss-failures") payload.through_seq = detail.terminal_seq;
    if (command === "clear-queue") confirmation = null;
    store.clearError();
    try {
      await store.control(command, payload);
    } catch (failure) {
      store.reportError(failure.message);
    }
  }

  toggle.addEventListener("click", () => {
    if (store.getSnapshot().expanded) close(true);
    else {
      toggle.focus({ preventScroll: true });
      store.open();
    }
  });
  bar.addEventListener("click", handleAction);
  panel.addEventListener("click", handleAction);
  document.addEventListener("click", (event) => {
    if (store.getSnapshot().expanded && !bar.contains(event.target) && !panel.contains(event.target) &&
        !event.target.closest("[data-open-task-detail]")) close(false);
  });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || event.defaultPrevented || !store.getSnapshot().expanded) return;
    if (document.querySelector("dialog[open], .drawer-backdrop:not(.hidden), .guide-backdrop:not(.hidden), .update-backdrop:not(.hidden), .notify-modal-backdrop:not(.hidden)")) return;
    event.preventDefault();
    close(true);
  });
  document.addEventListener("visibilitychange", updateClock);
  if (window.ResizeObserver) {
    const resize = new window.ResizeObserver(updatePanelHeight);
    resize.observe(bar.closest(".topbar"));
    window.addEventListener("resize", updatePanelHeight);
    window.addEventListener("scroll", updatePanelHeight, { passive: true });
  }
  store.subscribe(render);
  store.start();
})();
