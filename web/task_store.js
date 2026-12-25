(() => {
  "use strict";
  if (window.MiaoTasks) return;

  const channel = (name) => ({ name, timer: null, request: null, dirty: false, failures: 0 });
  const summaryChannel = channel("summary");
  const detailChannel = channel("detail");
  const listeners = new Set();
  let snapshot = { summary: null, detail: null, expanded: false, offline: false, pending: false,
    minimumRev: -1, awaitingEpoch: false, barError: "", detailError: "" };
  let started = false;
  let minimumRev = -1;
  let awaitingEpoch = false;
  let retryIntent = null;

  function publish(changes = {}) {
    const next = {
      ...snapshot, ...changes,
      minimumRev, awaitingEpoch,
    };
    next.offline = Boolean(summaryChannel.failures || (next.expanded && detailChannel.failures));
    if (Object.keys(next).every((key) => next[key] === snapshot[key])) return;
    snapshot = next;
    listeners.forEach((fn) => fn(snapshot));
  }

  function clearTimer(target) {
    clearTimeout(target.timer);
    target.timer = null;
  }

  function stopRequest(target) {
    clearTimer(target);
    // Request identity is the generation token, including when fetch ignores abort.
    const request = target.request;
    target.request = null;
    target.dirty = false;
    request?.abort();
  }

  function confirmEpoch() {
    if (awaitingEpoch) return;
    awaitingEpoch = true;
    stopRequest(summaryChannel);
    publish({ detail: null });
    pull(summaryChannel);
  }

  function enabled(target) {
    return target === summaryChannel || (snapshot.expanded && !document.hidden);
  }

  function delay(target) {
    if (document.hidden) return 30000;
    if (target.failures) return Math.min(30000, 1000 * 2 ** Math.min(target.failures, 5));
    const s = snapshot.summary;
    if (target === detailChannel) {
      const d = snapshot.detail;
      return (d?.running.length || d?.queued.length || s?.running_count ||
        s?.observed_count || s?.queued_count) ? 2000 : 5000;
    }
    if (s?.running_count || s?.observed_count || (!s?.paused && s?.queued_count)) return 1000;
    return s?.paused ? 5000 : 8000;
  }

  async function readResponse(response) {
    const data = await response.json();
    if (!response.ok || data.ok === false) {
      const error = new Error(data.error || `请求失败（HTTP ${response.status}）`);
      error.status = response.status;
      error.code = data.code;
      error.data = data;
      throw error;
    }
    return data;
  }

  function acceptSummary(data) {
    const previous = snapshot.summary;
    if (previous?.epoch !== data.epoch) {
      minimumRev = -1;
      awaitingEpoch = false;
      retryIntent = null;
      if (previous) stopRequest(detailChannel);
      detailChannel.failures = 0;
      publish({ summary: data, detail: null });
      if (!detailChannel.request) pull(detailChannel);
      return;
    }
    if (data.rev < Math.max(previous.rev, minimumRev)) return;
    awaitingEpoch = false;
    publish(data.rev > previous.rev ? { summary: data } : {});
    if (data.terminal_seq > previous.terminal_seq) {
      window.dispatchEvent(new CustomEvent("miao:tasks-terminal", {
        detail: { epoch: data.epoch, seq: data.terminal_seq,
          delta: data.terminal_seq - previous.terminal_seq, last: data.last_terminal },
      }));
    }
  }

  function acceptDetail(data) {
    const s = snapshot.summary;
    if (data.epoch !== s?.epoch) {
      if (s) confirmEpoch();
      return 200;
    }
    if (awaitingEpoch) return 200;
    if (data.rev < Math.max(s.rev, minimumRev)) return 200;
    if (data.rev > s.rev) minimumRev = Math.max(minimumRev, data.rev);
    if (!snapshot.detail || data.rev > snapshot.detail.rev) publish({ detail: data });
    if (data.rev > s.rev) pull(summaryChannel);
  }

  async function pull(target) {
    clearTimer(target);
    if (!enabled(target)) return;
    if (target.request) {
      target.dirty = true;
      return;
    }
    const request = new AbortController();
    target.request = request;
    let retryDelay;
    let timerId = null;
    try {
      if (!document.hidden && typeof setTimeout === "function") {
        timerId = setTimeout(() => {
          timerId = null;
          if (document.hidden) return;
          if (target.request !== request) return;
          try { request.abort(); } catch (_) {}
        }, 10000);
      }
      const data = await readResponse(await fetch(`/api/tasks/${target.name}`, {
        signal: request.signal, cache: "no-store",
      }));
      if (target.request !== request) return;
      target.failures = 0;
      retryDelay = target === summaryChannel ? acceptSummary(data) : acceptDetail(data);
      publish();
    } catch {
      if (target.request !== request) return;
      target.failures++;
      publish();
    } finally {
      if (timerId !== null && typeof clearTimeout === "function") {
        try { clearTimeout(timerId); } catch (_) {}
      }
      if (target.request === request) {
        target.request = null;
        const wait = target.dirty ? 0 : retryDelay ?? delay(target);
        target.dirty = false;
        if (enabled(target)) target.timer = setTimeout(() => pull(target), wait);
      }
    }
  }

  function start() {
    if (started) return;
    started = true;
    window.addEventListener("online", refresh);
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) {
        refresh();
        return;
      }
      stopRequest(detailChannel);
      clearTimer(summaryChannel);
      summaryChannel.dirty = false;
      if (!summaryChannel.request) summaryChannel.timer = setTimeout(() => pull(summaryChannel), 30000);
    });
    pull(summaryChannel);
  }

  function refresh() {
    if (!started) {
      start();
      return;
    }
    pull(summaryChannel);
    pull(detailChannel);
  }

  function open() {
    if (snapshot.expanded) return;
    publish({ expanded: true, barError: "", detailError: snapshot.barError });
    start();
    pull(detailChannel);
  }

  function close() {
    if (!snapshot.expanded) return;
    stopRequest(detailChannel);
    detailChannel.failures = 0;
    publish({ expanded: false, detail: null, detailError: "" });
  }

  function reportError(message, title) {
    const text = [title, message].filter(Boolean).join("：");
    if (text) publish(snapshot.expanded ? { detailError: text } : { barError: text });
  }

  function clearError() {
    publish({ barError: "", detailError: "" });
  }

  function requestId() {
    if (crypto.randomUUID) return crypto.randomUUID();
    // randomUUID requires a secure context, including when the dashboard is on a LAN.
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 15) | 64;
    bytes[8] = (bytes[8] & 63) | 128;
    const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
  }

  async function control(action, payload = {}) {
    const s = snapshot.summary;
    if (snapshot.pending) return;
    if (!s || snapshot.offline || awaitingEpoch || s.rev < minimumRev) {
      throw new Error("任务状态正在更新，请稍后再试");
    }
    const key = JSON.stringify([s.epoch, action, payload]);
    if (retryIntent?.key !== key) retryIntent = { key, id: requestId() };
    const body = { ...payload, epoch: s.epoch, request_id: retryIntent.id };
    publish({ pending: true });
    try {
      const data = await readResponse(await fetch(`/api/tasks/${action}`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      }));
      retryIntent = null;
      if (data.epoch === snapshot.summary?.epoch) {
        minimumRev = Math.max(minimumRev, data.rev);
      }
      refresh();
      return data;
    } catch (error) {
      if (error.status) retryIntent = null;
      if (error.status === 409 || error.status === 404) {
        if (error.code === "stale_epoch" && snapshot.summary?.epoch === s.epoch) confirmEpoch();
        if (error.data?.epoch === snapshot.summary?.epoch) {
          minimumRev = Math.max(minimumRev, error.data.rev ?? -1);
        }
      }
      refresh();
      throw error;
    } finally {
      publish({ pending: false });
    }
  }

  window.MiaoTasks = {
    start, open, close, refresh, control, reportError, clearError,
    getSnapshot: () => snapshot,
    subscribe(fn) {
      listeners.add(fn);
      fn(snapshot);
      return () => listeners.delete(fn);
    },
  };
})();
