// Concurrency guard for switchable panels: cancels superseded requests and rejects stale writes.
export function createLatestRequest({ onLoadingChange } = {}) {
  let seq = 0;
  let activeController = null;
  let activeId = 0;

  function notifyLoading(flag) {
    if (typeof onLoadingChange === "function") onLoadingChange(flag);
  }

  function start() {
    const id = ++seq;
    if (activeController) {
      try { activeController.abort(); } catch {}
    }
    const controller = new AbortController();
    activeController = controller;
    activeId = id;
    notifyLoading(true);
    return {
      id,
      signal: controller.signal,
      isCurrent() {
        return id === seq && !controller.signal.aborted;
      },
      finish() {
        if (id === activeId) {
          activeController = null;
          activeId = 0;
          notifyLoading(false);
        }
      }
    };
  }

  function invalidate() {
    ++seq;
    if (activeController) {
      try { activeController.abort(); } catch {}
      activeController = null;
    }
    activeId = 0;
    notifyLoading(false);
  }

  async function run(task) {
    const ctx = start();
    try {
      return await task(ctx);
    } finally {
      ctx.finish();
    }
  }

  return {
    start,
    invalidate,
    run,
    get currentSeq() {
      return seq;
    },
    get isBusy() {
      return activeId !== 0;
    }
  };
}

// Coalesced, debounced novel reading progress reporter with explicit boolean flush result.
export function createNovelProgressQueue({
  request,
  onSaved,
  onStatus,
  onAuthRequired,
  debounceMs = 350
} = {}) {
  const pending = new Map();
  let timer = null;
  let running = null;
  let disposed = false;
  let lastKey = "";

  function clearDebounce() {
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
  }

  async function drain(keepalive = true) {
    try {
      while (!disposed && pending.size > 0) {
        const [key, position] = pending.entries().next().value;
        const res = await request("/api/novels/progress", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(position),
          keepalive
        });
        if (!res || !res.ok) {
          const status = res?.status ?? 0;
          if (status === 401) {
            onStatus?.("auth", status);
            onAuthRequired?.();
          } else {
            onStatus?.("unsynced", status);
          }
          return false;
        }
        if (pending.get(key) === position) {
          pending.delete(key);
        }
        onSaved?.(position);
      }
      if (!disposed) onStatus?.("synced", 200);
      return true;
    } catch {
      if (!disposed) onStatus?.("unsynced", 0);
      return false;
    } finally {
      running = null;
    }
  }

  function flush({ keepalive = true } = {}) {
    clearDebounce();
    if (disposed) return Promise.resolve(false);
    if (running) return running;
    if (pending.size === 0) return Promise.resolve(true);
    onStatus?.("saving", 0);
    running = drain(keepalive);
    return running;
  }

  function enqueue(position) {
    if (disposed || !position?.book_id || !position?.chapter_file) return;
    const dedupSig = JSON.stringify(position);
    if (dedupSig === lastKey && pending.size === 0) return;
    lastKey = dedupSig;
    const slotKey = `${position.book_id}::${position.chapter_file}`;
    pending.delete(slotKey);
    pending.set(slotKey, { ...position });
    clearDebounce();
    if (debounceMs <= 0) {
      void flush({ keepalive: true });
    } else {
      timer = setTimeout(() => {
        timer = null;
        void flush({ keepalive: true });
      }, debounceMs);
    }
  }

  function dispose() {
    clearDebounce();
    disposed = true;
    pending.clear();
  }

  return {
    enqueue,
    flush,
    dispose,
    get pendingCount() {
      return pending.size;
    }
  };
}
