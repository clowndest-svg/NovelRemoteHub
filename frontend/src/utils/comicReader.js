const positiveInteger = value => Number.isSafeInteger(Number(value)) && Number(value) > 0;

// A volume is published atomically; the selector is never the owner of previously loaded pages.
export function createComicVolumeLoader({ request, onState, isCurrentSession } = {}) {
  const MAX_ATTEMPTS = 2;
  const ATTEMPT_TIMEOUT_MS = 7500;
  const RETRYABLE_STATUSES = new Set([408, 502, 503, 504]);

  let requestSeq = 0;
  let activeController = null;
  let disposed = false;

  function toPositiveInt(value) {
    if (
      value === null ||
      value === undefined ||
      value === "" ||
      typeof value === "boolean"
    ) {
      return null;
    }
    if (typeof positiveInteger === "function") {
      const parsed = positiveInteger(value);
      if (typeof parsed === "number" && Number.isInteger(parsed) && parsed > 0) {
        return parsed;
      }
      if (parsed === true) {
        const numeric = Number(value);
        if (Number.isInteger(numeric) && numeric > 0) {
          return numeric;
        }
      }
      return null;
    }
    const numeric = Number(value);
    return Number.isInteger(numeric) && numeric > 0 ? numeric : null;
  }

  function normalizeSeriesId(value) {
    if (typeof value === "string") {
      return value.trim();
    }
    if (typeof value === "number" && Number.isFinite(value)) {
      return String(value);
    }
    return "";
  }

  function isSessionActive() {
    return typeof isCurrentSession === "function" ? Boolean(isCurrentSession()) : true;
  }

  function isStale(seq) {
    return disposed || seq !== requestSeq || !isSessionActive();
  }

  function emit(seq, state) {
    if (isStale(seq) || typeof onState !== "function") {
      return;
    }
    onState(state);
  }

  function abortActive() {
    if (activeController) {
      const controller = activeController;
      activeController = null;
      controller.abort();
    }
  }

  function getResponseStatus(response) {
    if (typeof response.status === "number" && Number.isFinite(response.status)) {
      return response.status;
    }
    return null;
  }

  function isResponseOk(response, status) {
    if (typeof response.ok === "boolean") {
      return response.ok;
    }
    if (status !== null) {
      return status >= 200 && status < 300;
    }
    return false;
  }

  function classifyHttpFailure(status) {
    if (status === 401) {
      return "auth";
    }
    if (status === 403) {
      return "forbidden";
    }
    if (status === 404) {
      return "missing";
    }
    return "http";
  }

  function validatePayload(data, expectedSeriesId, expectedVolumeNumber) {
    if (!data || typeof data !== "object" || Array.isArray(data)) {
      return null;
    }
    if (!Array.isArray(data.pages)) {
      return null;
    }

    if (data.series_id !== undefined && data.series_id !== null) {
      if (normalizeSeriesId(data.series_id) !== expectedSeriesId) {
        return null;
      }
    }
    if (data.volume_number !== undefined && data.volume_number !== null) {
      if (toPositiveInt(data.volume_number) !== expectedVolumeNumber) {
        return null;
      }
    }

    if (data.volume !== undefined && data.volume !== null) {
      if (typeof data.volume !== "object" || Array.isArray(data.volume)) {
        return null;
      }
      if (data.volume.series_id !== undefined && data.volume.series_id !== null) {
        if (normalizeSeriesId(data.volume.series_id) !== expectedSeriesId) {
          return null;
        }
      }
      if (
        data.volume.volume_number !== undefined &&
        data.volume.volume_number !== null
      ) {
        if (toPositiveInt(data.volume.volume_number) !== expectedVolumeNumber) {
          return null;
        }
      }
    }

    for (let i = 0; i < data.pages.length; i += 1) {
      const page = data.pages[i];
      if (!page || typeof page !== "object" || Array.isArray(page)) {
        return null;
      }
      if (toPositiveInt(page.page_number) === null ||
          (page.series_id != null && page.series_id !== expectedSeriesId) ||
          (page.volume_number != null && toPositiveInt(page.volume_number) !== expectedVolumeNumber)) {
        return null;
      }
    }

    return data.pages;
  }

  async function fetchAttempt(url, seq) {
    const controller = new AbortController();
    activeController = controller;

    let timedOut = false;
    let timeoutId = null;

    const clearTimer = () => {
      if (timeoutId !== null) {
        clearTimeout(timeoutId);
        timeoutId = null;
      }
    };

    let onAbort;
    const abortPromise = new Promise((_, reject) => {
      onAbort = () => {
        clearTimer();
        reject(new Error(timedOut ? "timeout" : "aborted"));
      };
      if (controller.signal.aborted) {
        onAbort();
      } else {
        controller.signal.addEventListener("abort", onAbort, { once: true });
      }
    });
    abortPromise.catch(() => {});

    timeoutId = setTimeout(() => {
      timeoutId = null;
      timedOut = true;
      controller.abort();
    }, ATTEMPT_TIMEOUT_MS);

    try {
      let requestPromise;
      try {
        requestPromise = Promise.resolve(
          request(url, {
            signal: controller.signal,
            cache: "no-store",
          })
        );
      } catch (syncError) {
        requestPromise = Promise.reject(syncError);
      }
      requestPromise.catch(() => {});

      const response = await Promise.race([requestPromise, abortPromise]);

      if (isStale(seq)) {
        return { outcome: "stale" };
      }

      if (!response || typeof response !== "object") {
        return { outcome: "error", failure: "invalid", retryable: false };
      }

      const status = getResponseStatus(response);
      if (!isResponseOk(response, status)) {
        if (status !== null && RETRYABLE_STATUSES.has(status)) {
          return { outcome: "error", failure: "http", retryable: true };
        }
        return {
          outcome: "error",
          failure: classifyHttpFailure(status),
          retryable: false,
        };
      }

      if (typeof response.json !== "function") {
        return { outcome: "error", failure: "invalid", retryable: false };
      }

      let jsonPromise;
      try {
        jsonPromise = Promise.resolve(response.json());
      } catch (syncError) {
        jsonPromise = Promise.reject(syncError);
      }
      jsonPromise.catch(() => {});

      let data;
      try {
        data = await Promise.race([jsonPromise, abortPromise]);
      } catch {
        if (isStale(seq)) {
          return { outcome: "stale" };
        }
        if (timedOut) {
          return { outcome: "error", failure: "timeout", retryable: true };
        }
        return { outcome: "error", failure: "invalid", retryable: false };
      }

      if (isStale(seq)) {
        return { outcome: "stale" };
      }

      return { outcome: "data", data };
    } catch {
      if (isStale(seq)) {
        return { outcome: "stale" };
      }
      if (timedOut) {
        return { outcome: "error", failure: "timeout", retryable: true };
      }
      return { outcome: "error", failure: "network", retryable: true };
    } finally {
      clearTimer();
      controller.signal.removeEventListener("abort", onAbort);
      if (activeController === controller) {
        activeController = null;
      }
    }
  }

  async function load(rawSeriesId, rawVolumeNumber, rawTargetPage = 1) {
    const seq = ++requestSeq;
    abortActive();

    if (isStale(seq)) {
      return;
    }

    const seriesId = normalizeSeriesId(rawSeriesId);
    const volumeNumber = toPositiveInt(rawVolumeNumber);
    const targetPage = toPositiveInt(rawTargetPage);

    const baseState = {
      series_id: seriesId,
      volume_number: volumeNumber,
      targetPage,
      pages: [],
      index: 0,
    };

    if (!seriesId || !volumeNumber) {
      emit(seq, { ...baseState, status: "unavailable" });
      return;
    }

    emit(seq, { ...baseState, status: "loading" });

    if (isStale(seq)) {
      return;
    }

    const url = `/api/series/${encodeURIComponent(seriesId)}/volumes/${volumeNumber}`;

    for (let attempt = 1; attempt <= MAX_ATTEMPTS; attempt += 1) {
      if (isStale(seq)) {
        return;
      }

      const result = await fetchAttempt(url, seq);

      if (result.outcome === "stale" || isStale(seq)) {
        return;
      }

      if (result.outcome === "data") {
        const pages = validatePayload(result.data, seriesId, volumeNumber);
        if (!pages) {
          emit(seq, { ...baseState, status: "error", failure: "invalid" });
          return;
        }
        if (pages.length === 0) {
          emit(seq, { ...baseState, status: "empty", pages: [], index: 0 });
          return;
        }
        const matchedIndex =
          targetPage !== null
            ? pages.findIndex((page) => toPositiveInt(page.page_number) === targetPage)
            : -1;
        emit(seq, {
          ...baseState,
          status: "ready",
          pages,
          index: matchedIndex >= 0 ? matchedIndex : 0,
        });
        return;
      }

      if (result.retryable && attempt < MAX_ATTEMPTS) {
        continue;
      }

      emit(seq, { ...baseState, status: "error", failure: result.failure });
      return;
    }
  }

  function dispose() {
    disposed = true;
    requestSeq += 1;
    abortActive();
  }

  return { load, dispose };
}

export function comicPosition(volume, index, readMode) {
  if (volume.status !== 'ready' || !volume.pages[index]) return null;
  return { series_id: volume.series_id, volume_number: volume.volume_number,
    page_number: Number(volume.pages[index].page_number), read_mode: readMode };
}

// Retain the last position per volume. Re-visiting a volume moves it to the end:
// the API updates both the per-volume bookmark and the series-wide last-read pointer.
export function createComicProgressQueue({ request, onStatus, onSaved, isCurrentSession }) {
  const pending = new Map();
  let active = true, failed = false, running = null, controller = null, last = null;
  const current = () => active && isCurrentSession();

  async function drain() {
    // Coalesce synchronous moves and install the shared flush promise before dispatching.
    await Promise.resolve();
    try {
      while (current() && pending.size) {
        const [key, position] = pending.entries().next().value;
        controller = new AbortController();
        const timeout = setTimeout(() => controller.abort(), 8000);
        try {
          const res = await request('/api/progress', { method: 'POST', signal: controller.signal,
            headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(position) });
          if (!current()) return false;
          if (!res.ok || (await res.json())?.ok !== true) throw new Error('Unconfirmed progress');
        } finally {
          clearTimeout(timeout);
          controller = null;
        }
        if (!current()) return false;
        if (pending.get(key) === position) pending.delete(key);
        const { series_id, volume_number, page_number } = position;
        onSaved({ series_id, volume_number, page_number });
      }
      if (!current()) return false;
      onStatus('synced');
      return true;
    } catch {
      if (current()) { failed = true; onStatus('unsynced'); }
      return false;
    } finally {
      running = null;
    }
  }

  function flush() {
    if (!current()) return Promise.resolve(false);
    if (running) return running;
    if (!pending.size) return Promise.resolve(true);
    failed = false;
    running = drain();
    onStatus('saving');
    return running;
  }

  function enqueue(position) {
    if (!position || !current()) return;
    if (last && last.series_id === position.series_id && last.volume_number === position.volume_number &&
        last.page_number === position.page_number && last.read_mode === position.read_mode) return;
    last = { ...position };
    const key = JSON.stringify([last.series_id, last.volume_number]);
    pending.delete(key);
    pending.set(key, last);
    if (!failed) void flush();
  }

  return { enqueue, flush, dispose() { active = false; controller?.abort(); pending.clear(); } };
}

// Find the frame at the viewport's reading line without measuring every frame on each scroll.
export function visibleComicIndex(container) {
  const items = container.children;
  if (!items.length) return -1;
  if (container.scrollTop <= 1) return 0;
  if (container.scrollTop + container.clientHeight >= container.scrollHeight - 1) return items.length - 1;
  const line = container.getBoundingClientRect().top + container.clientHeight / 2;
  let low = 0, high = items.length - 1;
  while (low < high) {
    const mid = Math.floor((low + high) / 2);
    if (items[mid].getBoundingClientRect().bottom <= line) low = mid + 1;
    else high = mid;
  }
  return low;
}

export function canUseComicShortcut(event) {
  if (event.defaultPrevented || event.isComposing || event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return false;
  return !event.target?.isContentEditable && !event.target?.closest?.(
    'button, input, textarea, select, a[href], audio[controls], video[controls], [contenteditable]:not([contenteditable="false"]), [role="button"], [role="slider"], [role="textbox"], [role="dialog"], dialog'
  );
}
