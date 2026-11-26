const positiveInteger = value => Number.isSafeInteger(Number(value)) && Number(value) > 0;

// A volume is published atomically; the selector is never the owner of previously loaded pages.
export function createComicVolumeLoader({ request, onState, isCurrentSession }) {
  let active = true;
  let latest;

  async function load(seriesId, volumeNumber, targetPage = 1) {
    latest?.abort();
    if (!active || !isCurrentSession()) return;
    const controller = new AbortController();
    latest = controller;
    const current = () => active && latest === controller && isCurrentSession();
    const base = { series_id: seriesId, volume_number: Number(volumeNumber), targetPage, pages: [], index: 0 };
    if (!seriesId || !positiveInteger(volumeNumber)) {
      onState({ ...base, status: 'unavailable' });
      return;
    }
    onState({ ...base, status: 'loading' });
    const timeout = setTimeout(() => controller.abort(), 15000);
    try {
      const res = await request(`/api/series/${encodeURIComponent(seriesId)}/volumes/${base.volume_number}`, { signal: controller.signal });
      if (!current()) return;
      if (!res.ok) throw new Error('Volume unavailable');
      const data = await res.json();
      if (!current()) return;
      const belongs = row => row && (row.series_id == null || row.series_id === seriesId) &&
        (row.volume_number == null || Number(row.volume_number) === base.volume_number);
      if (!Array.isArray(data?.pages) || (data.volume != null && !belongs(data.volume)) ||
          !data.pages.every(p => belongs(p) && positiveInteger(p.page_number))) throw new Error('Invalid volume');
      const index = Math.max(0, data.pages.findIndex(p => Number(p.page_number) === Number(targetPage)));
      onState({ ...base, status: data.pages.length ? 'ready' : 'empty', pages: data.pages, index });
    } catch {
      if (current()) onState({ ...base, status: 'error' });
    } finally {
      clearTimeout(timeout);
    }
  }

  return { load, dispose() { active = false; latest?.abort(); } };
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
