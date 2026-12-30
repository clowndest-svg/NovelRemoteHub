// 全局书库、三引擎、SSE 任务流与健康状态组合式状态源（保持 App.vue 极简）
import { computed, reactive, ref } from "vue";
import { apiFetch, formatApiError, novelApiFetch, openTasksStream } from "./api.js";
import { getBookId } from "./novelLibrary.js";

export function useNovelHubStore({ onChapterWritten, showToast }) {
  const booting = ref(true);
  const bootError = ref("");
  const health = reactive({ ok: null, is_cloud: false, local_db_healthy: true, legacy_bridge_warning: null });
  const books = ref([]);
  const loadingBooks = ref(false);
  const booksError = ref("");
  const engines = ref([]);
  const tasks = ref([]);
  const sseConnected = ref(false);
  const bridge = reactive({
    online: false,
    paired: false,
    desktop_name: "",
    last_seen_at: 0,
    status: "idle",
    enabled: false,
    connected: false,
    cloud_url: "",
    last_error: "",
    active_remote_tasks: 0
  });

  let sseHandle = null;

  const activeTasksCount = computed(
    () => tasks.value.filter((t) => t.status === "queued" || t.status === "running").length
  );

  const connectionLabel = computed(() => {
    if (health.ok === null) return "连接中…";
    if (!health.ok) return "服务离线";
    if (health.local_db_healthy === false) return "数据库异常";
    return health.is_cloud ? "云端直连" : "本机离线就绪";
  });

  async function fetchHealth() {
    try {
      const res = await apiFetch("/api/health");
      if (!res.ok) throw new Error("health error");
      Object.assign(health, await res.json());
      return true;
    } catch {
      Object.assign(health, { ok: false, local_db_healthy: false });
      return false;
    }
  }

  async function fetchBooks(onMissingActiveBook) {
    loadingBooks.value = true;
    booksError.value = "";
    try {
      const res = await novelApiFetch("/books");
      const data = await res.json().catch(() => ({}));
      if (!res.ok || data?.ok === false) throw new Error(formatApiError(res, data, "读取书库失败"));
      books.value = Array.isArray(data.books) ? data.books : [];
      onMissingActiveBook?.(books.value);
    } catch (err) {
      booksError.value = err?.message || "读取书库失败";
    } finally {
      loadingBooks.value = false;
    }
  }

  function applyBridgeState(payload) {
    if (!payload || typeof payload !== "object") return;
    if (typeof payload.online === "boolean") bridge.online = payload.online;
    if (typeof payload.paired === "boolean") bridge.paired = payload.paired;
    if (typeof payload.desktop_name === "string") bridge.desktop_name = payload.desktop_name;
    if (payload.last_seen_at !== undefined && Number.isFinite(Number(payload.last_seen_at))) {
      bridge.last_seen_at = Number(payload.last_seen_at);
    }
    if (typeof payload.status === "string" && payload.status) bridge.status = payload.status;
    if (typeof payload.enabled === "boolean") bridge.enabled = payload.enabled;
    if (typeof payload.connected === "boolean") bridge.connected = payload.connected;
    if (typeof payload.cloud_url === "string") bridge.cloud_url = payload.cloud_url;
    if (typeof payload.last_error === "string") bridge.last_error = payload.last_error;
    if (payload.active_remote_tasks !== undefined && Number.isFinite(Number(payload.active_remote_tasks))) {
      bridge.active_remote_tasks = Number(payload.active_remote_tasks);
    }
  }

  async function fetchEngines({ refresh = false } = {}) {
    try {
      const res = refresh
        ? await novelApiFetch("/engines/refresh", { method: "POST" })
        : await novelApiFetch("/engines");
      if (res.ok) {
        const data = await res.json().catch(() => ({}));
        engines.value = Array.isArray(data.engines) ? data.engines : [];
        if (data.bridge && typeof data.bridge === "object") {
          applyBridgeState(data.bridge);
        }
        return engines.value;
      }
    } catch {}
    return engines.value;
  }

  async function refreshBridgeStatus() {
    try {
      const res = await novelApiFetch("/bridge/status");
      if (!res.ok) return bridge;
      const data = await res.json().catch(() => ({}));
      if (
        data &&
        data.ok !== false &&
        (data.bridge ||
          data.online !== undefined ||
          data.connected !== undefined ||
          data.paired !== undefined ||
          data.status !== undefined)
      ) {
        applyBridgeState(data.bridge || data);
      }
    } catch {}
    return bridge;
  }

  async function fetchTasks() {
    try {
      const res = await novelApiFetch("/tasks");
      if (res.ok) tasks.value = (await res.json()).tasks || [];
    } catch {}
  }

  function upsertTask(incoming) {
    if (!incoming?.task_id) return;
    const idx = tasks.value.findIndex((t) => t.task_id === incoming.task_id);
    if (idx >= 0) tasks.value.splice(idx, 1, { ...tasks.value[idx], ...incoming });
    else tasks.value.unshift(incoming);
  }

  function connectTasksStream() {
    sseHandle?.close();
    sseHandle = openTasksStream({
      onOpen: () => {
        sseConnected.value = true;
      },
      onError: () => {
        sseConnected.value = false;
      },
      onEvent({ type, data }) {
        if (!data) return;
        if (type === "snapshot" && Array.isArray(data.tasks)) tasks.value = data.tasks;
        else if (type === "task_update") upsertTask(data.task || data);
        else if (type === "task_log" && data.task_id) {
          const t = tasks.value.find((x) => x.task_id === data.task_id);
          if (t) {
            const line =
              typeof data.line === "string"
                ? data.line
                : typeof data.message === "string"
                  ? data.message
                  : typeof data.log === "string"
                    ? data.log
                    : typeof data === "string"
                      ? data
                      : "";
            if (line) {
              t.logs = [...(t.logs || []).slice(-60), line];
            }
            if (typeof data.stage === "string" && data.stage.trim()) {
              t.stage = data.stage;
            }
            if (data.progress !== undefined && data.progress !== null && Number.isFinite(Number(data.progress))) {
              t.progress = Number(data.progress);
            }
          }
        } else if (type === "chapter_written") {
          void fetchBooks();
          onChapterWritten?.();
        } else if (type === "bridge_status") {
          applyBridgeState(data.bridge || data);
          void fetchEngines({ refresh: false });
        }
      }
    });
  }

  async function toggleShelf(book) {
    const res = await novelApiFetch("/bookshelf", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ book_id: getBookId(book), action: "toggle" })
    });
    if (res.ok) {
      await fetchBooks();
      showToast(book.in_bookshelf ? "已移出书架" : "已加入书架");
    }
  }

  async function togglePin(book) {
    const res = await novelApiFetch("/bookshelf", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ book_id: getBookId(book), action: "update", is_pinned: !book.is_pinned })
    });
    if (res.ok) {
      await fetchBooks();
      showToast(book.is_pinned ? "已取消置顶" : "已置顶作品");
    }
  }

  function applyLocalProgress(pos) {
    const book = books.value.find((b) => getBookId(b) === pos.book_id);
    if (!book) return;
    book.last_read_rel_path = pos.rel_path || pos.chapter_file;
    book.last_read_percent = pos.read_percent;
    book.last_read_at = Date.now() / 1000;
  }

  async function cancelTask(taskId) {
    await novelApiFetch(`/tasks/${encodeURIComponent(taskId)}/cancel`, { method: "POST" });
    await fetchTasks();
  }

  async function boot() {
    booting.value = true;
    bootError.value = "";
    try {
      if (!(await fetchHealth())) {
        bootError.value = "无法连接墨枢书阁服务";
        return;
      }
      await Promise.all([fetchBooks(), fetchEngines(), fetchTasks(), refreshBridgeStatus()]);
      connectTasksStream();
    } finally {
      booting.value = false;
    }
  }

  function dispose() {
    sseHandle?.close();
    sseHandle = null;
  }

  return {
    booting,
    bootError,
    health,
    books,
    loadingBooks,
    booksError,
    engines,
    tasks,
    sseConnected,
    bridge,
    activeTasksCount,
    connectionLabel,
    fetchBooks,
    fetchEngines,
    refreshBridgeStatus,
    fetchTasks,
    toggleShelf,
    togglePin,
    applyLocalProgress,
    cancelTask,
    boot,
    dispose
  };
}
