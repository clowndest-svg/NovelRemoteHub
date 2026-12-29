<template>
  <RequestDialog />
  <div class="app-shell">
    <header class="app-header">
      <button type="button" class="brand-btn" aria-label="返回墨枢书阁首页" @click="goLibrary">
        <span class="brand-seal font-serif-tang" aria-hidden="true">墨</span>
        <span class="brand-copy">
          <strong class="font-serif-tang">墨枢书阁</strong>
          <small class="hide-xs">纯小说阅读与 AI 创作工作台</small>
        </span>
      </button>

      <div class="header-right">
        <button
          v-if="showUpdatePill"
          type="button"
          class="ms-btn hdr-btn hdr-update-pill"
          :title="updatePillTitle"
          :aria-label="updatePillTitle"
          @click="updateDialogOpen = true"
        >
          <Download :size="15" aria-hidden="true" />
          <span class="hide-xs">{{ updatePillLabel }}</span>
          <span class="upd-dot" aria-hidden="true"></span>
        </button>
        <span
          class="status-chip"
          :class="{ online: store.health.ok && store.health.local_db_healthy !== false }"
          :title="store.connectionLabel.value"
          :aria-label="store.connectionLabel.value"
        >
          <span class="status-dot" aria-hidden="true"></span>
          <span class="hide-xs">{{ store.connectionLabel.value }}</span>
        </span>
        <button
          type="button"
          class="ms-btn hdr-btn"
          aria-label="创作 SOP 指南"
          title="新书构思与创作全流程 SOP 指南"
          @click="openWorkflowGuide('million')"
        >
          <Compass :size="15" aria-hidden="true" />
          <span class="hide-sm">指南</span>
        </button>
        <button type="button" class="ms-btn hdr-btn" aria-label="AI 创作任务队列" @click="openTasksModal">
          <Activity :size="15" aria-hidden="true" />
          <span class="hide-xs">任务</span>
          <span v-if="store.activeTasksCount.value > 0" class="task-badge tabular-nums">{{ store.activeTasksCount.value }}</span>
        </button>
        <button type="button" class="ms-btn hdr-btn" aria-label="回收站" title="回收站" @click="openGlobalDialog('trash')">
          <Trash2 :size="15" aria-hidden="true" />
          <span class="hide-sm">回收站</span>
        </button>
        <button type="button" class="ms-btn hdr-btn" aria-label="全局设置" title="全局设置" @click="openGlobalDialog('settings')">
          <Settings :size="15" aria-hidden="true" />
          <span class="hide-sm">设置</span>
        </button>
      </div>
    </header>

    <div v-if="showLegacyWarning" class="legacy-alert" role="alert">
      <AlertTriangle :size="15" aria-hidden="true" />
      <span>{{ store.health.legacy_bridge_warning?.message || "检测到旧版写作守护进程仍在运行，建议停止旧脚本以免并发冲突。" }}</span>
      <button type="button" class="legacy-dismiss" aria-label="忽略提示" @click="dismissedLegacyAlert = true">
        <X :size="14" aria-hidden="true" />
      </button>
    </div>

    <div v-if="toastMsg" ref="toastRef" popover="manual" role="status" class="global-toast">{{ toastMsg }}</div>

    <main class="app-main">
      <section v-if="store.booting.value" class="boot-state" aria-live="polite">
        <BookOpen :size="30" aria-hidden="true" />
        <h2 class="font-serif-tang">正在开启墨枢书阁…</h2>
      </section>

      <section v-else-if="store.bootError.value" class="boot-state error" role="alert">
        <AlertTriangle :size="30" aria-hidden="true" />
        <h2 class="font-serif-tang">{{ store.bootError.value }}</h2>
        <p>未能连接后台服务，你的阅读进度与本地草稿完好无损。</p>
        <button type="button" class="ms-btn ms-btn-primary" @click="store.boot">重新连接</button>
      </section>

      <NovelWorkspaceView
        v-else-if="activeBook"
        ref="workspaceRef"
        :book="activeBook"
        :engines="store.engines.value"
        :tasks="store.tasks.value"
        :sse-connected="store.sseConnected.value"
        :is-cloud="Boolean(store.health.is_cloud)"
        :direct-read-rel-path="directRead.relPath"
        :direct-read-seq="directRead.seq"
        @back-library="goLibrary"
        @edit-book="openEditBook"
        @toggle-shelf="store.toggleShelf"
        @refresh-books="refreshBooksSync"
        @refresh-engines="(opts) => store.fetchEngines(opts)"
        @refresh-tasks="store.fetchTasks"
        @progress-saved="store.applyLocalProgress"
        @open-guide="openWorkflowGuide"
        @open-settings="(sec) => openGlobalDialog('settings', sec)"
        @toast="showToast"
      />

      <NovelLibraryView
        v-else
        :books="store.books.value"
        :loading="store.loadingBooks.value"
        :error="store.booksError.value"
        @open-workspace="openWorkspace"
        @open-reader="openDirectReader"
        @create-book="openCreateBook"
        @edit-book="openEditBook"
        @toggle-shelf="store.toggleShelf"
        @toggle-pin="store.togglePin"
        @refresh="refreshBooksSync"
      />
    </main>

    <BookMetaDialog
      :open="metaDialog.open"
      :mode="metaDialog.mode"
      :book="metaDialog.book"
      :engines="store.engines.value"
      :is-cloud="Boolean(store.health.is_cloud)"
      :initial-type="metaDialog.initialType"
      @close="metaDialog.open = false"
      @saved="onBookMetaSaved"
      @deleted="onBookDeleted"
      @toast="showToast"
    />
    <GlobalSettingsDialog
      :open="globalDialog.open"
      :initial-tab="globalDialog.tab"
      :focus-section="globalDialog.focusSection"
      :is-cloud="Boolean(store.health.is_cloud)"
      :update-state="updateState"
      :checking-update="updateBusy"
      @close="globalDialog.open = false"
      @saved="() => store.fetchEngines({ refresh: true })"
      @restored="onTrashRestored"
      @check-update="handleManualUpdateCheck"
      @open-update="openUpdateDialog"
      @toggle-auto-update="handleToggleAutoUpdate"
      @toast="showToast"
    />
    <UpdateDialog
      :open="updateDialogOpen"
      :state="updateState"
      :busy="updateBusy"
      @close="updateDialogOpen = false"
      @check="handleManualUpdateCheck"
      @download="handleStartUpdateDownload"
      @cancel="handleCancelUpdateDownload"
      @apply="handleApplyUpdate"
      @toggle-auto="handleToggleAutoUpdate"
    />
    <TaskQueueDialog
      :open="tasksDialogOpen"
      :tasks="store.tasks.value"
      @close="tasksDialogOpen = false"
      @open-book="openWorkspace"
      @cancel="store.cancelTask"
    />
    <WorkflowGuideDialog
      :open="guideDialog.open"
      :initial-tab="guideDialog.tab"
      @close="guideDialog.open = false"
      @open-create="openCreateBook"
    />
  </div>
</template>

<script setup>
import { Activity, AlertTriangle, BookOpen, Compass, Download, Settings, Trash2, X } from "lucide-vue-next";
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref } from "vue";
import BookMetaDialog from "./components/BookMetaDialog.vue";
import GlobalSettingsDialog from "./components/GlobalSettingsDialog.vue";
import NovelLibraryView from "./components/NovelLibraryView.vue";
import NovelWorkspaceView from "./components/NovelWorkspaceView.vue";
import RequestDialog from "./components/RequestDialog.vue";
import TaskQueueDialog from "./components/TaskQueueDialog.vue";
import UpdateDialog from "./components/UpdateDialog.vue";
import WorkflowGuideDialog from "./components/WorkflowGuideDialog.vue";
import {
  applyAppUpdate,
  cancelAppUpdateDownload,
  checkAppUpdate,
  fetchUpdateStatus,
  safeSessionStorage,
  saveUpdateConfig,
  startAppUpdateDownload
} from "./utils/api.js";
import { getBookId } from "./utils/novelLibrary.js";
import { useNovelHubStore } from "./utils/useNovelHubStore.js";

const toastMsg = ref("");
const toastRef = ref(null);
const dismissedLegacyAlert = ref(false);
const activeBookId = ref("");
const directRead = reactive({ relPath: "", seq: 0 });
const workspaceRef = ref(null);
const tasksDialogOpen = ref(false);
const updateDialogOpen = ref(false);
const updateBusy = ref(false);
const metaDialog = reactive({ open: false, mode: "create", book: null, initialType: "million_long" });
const globalDialog = reactive({ open: false, tab: "settings", focusSection: "" });
const guideDialog = reactive({ open: false, tab: "million" });
const updateState = reactive({
  status: "idle",
  current_version: "3.1.2",
  current_version_code: 30102,
  auto_check: true,
  progress: 0,
  downloaded_bytes: 0,
  total_bytes: 0,
  message: "",
  update: null,
  server_package: null,
  can_self_replace: false,
  is_cloud: false
});
let pollTimer = null;
let updatePollTimer = null;
let updateStartupTimer = null;
let toastTimer = null;

function promoteToastPopover() {
  const el = toastRef.value;
  if (!el || typeof el.showPopover !== "function") return;
  try {
    // 每次弹出均重新置顶 Top Layer，确保在已打开的原生 <dialog>.showModal() 与遮罩之上清晰可见
    if (typeof el.matches === "function" && el.matches(":popover-open")) {
      el.hidePopover?.();
    }
    el.showPopover();
  } catch {
    // 非浏览器或旧版 WebView 静默降级为普通 fixed 浮层
  }
}

function showToast(msg) {
  const text = String(msg || "").trim();
  toastMsg.value = text;
  clearTimeout(toastTimer);
  if (!text) return;
  void nextTick(promoteToastPopover);
  const duration = text.length > 24 ? 4600 : 3400;
  toastTimer = setTimeout(() => {
    if (toastMsg.value === text) toastMsg.value = "";
  }, duration);
}

const store = useNovelHubStore({
  showToast,
  onChapterWritten: () => workspaceRef.value?.loadChapters?.()
});

const activeBook = computed(() => store.books.value.find((b) => getBookId(b) === activeBookId.value) || null);
const showLegacyWarning = computed(() => Boolean(store.health.legacy_bridge_warning?.detected) && !dismissedLegacyAlert.value);

const showUpdatePill = computed(() => {
  if (updateState.is_cloud) return false;
  return (
    updateState.status === "available" ||
    updateState.status === "downloading" ||
    updateState.status === "ready"
  );
});
const updatePillLabel = computed(() => {
  if (updateState.status === "downloading") return `下载 ${updateState.progress || 0}%`;
  if (updateState.status === "ready") return "新版就绪";
  return `新版 v${updateState.update?.version || ""}`;
});
const updatePillTitle = computed(() => {
  if (updateState.status === "downloading") return `正在下载新版安装包（${updateState.progress || 0}%）`;
  if (updateState.status === "ready") return `v${updateState.update?.version || ""} 已校验就绪，点击重启更新`;
  return `发现新版本 v${updateState.update?.version || ""}，点击下载更新`;
});

function syncUpdateState(payload, { autoPrompt = false } = {}) {
  if (!payload || typeof payload !== "object") return;
  Object.assign(updateState, payload);
  if (updateState.status === "downloading") {
    ensureUpdateDownloadPolling();
  } else if (updatePollTimer) {
    clearInterval(updatePollTimer);
    updatePollTimer = null;
  }
  if (autoPrompt && !updateState.is_cloud && (updateState.status === "available" || updateState.status === "ready")) {
    const code = Number(updateState.update?.version_code || 0);
    const verKey = code > 0 ? String(code) : String(updateState.update?.version || "");
    const prompted = safeSessionStorage.get("moshu_prompted_update_ver") || "";
    const anyDialogOpen = typeof document !== "undefined" && document.querySelector("dialog[open]");
    if (verKey && prompted !== verKey && !anyDialogOpen) {
      safeSessionStorage.set("moshu_prompted_update_ver", verKey);
      updateDialogOpen.value = true;
    }
  }
}

function ensureUpdateDownloadPolling() {
  if (updatePollTimer) return;
  updatePollTimer = setInterval(async () => {
    try {
      const data = await fetchUpdateStatus();
      syncUpdateState(data, { autoPrompt: false });
      if (data.status === "ready") {
        showToast(`v${data.update?.version || ""} 安装包校验通过，可立即更新`);
      } else if (data.status === "error") {
        showToast(data.message || "更新下载失败，请重试");
      }
    } catch {
      // 忽略单次轮询抖动
    }
  }, 600);
}

async function refreshUpdateStatus({ autoPrompt = false } = {}) {
  try {
    const data = await fetchUpdateStatus();
    syncUpdateState(data, { autoPrompt });
  } catch {
    // 静默忽略未启动或离线场景
  }
}

function openUpdateDialog() {
  globalDialog.open = false;
  updateDialogOpen.value = true;
  void refreshUpdateStatus({ autoPrompt: false });
}

async function handleManualUpdateCheck() {
  if (updateBusy.value) return;
  updateBusy.value = true;
  try {
    const data = await checkAppUpdate();
    syncUpdateState(data, { autoPrompt: false });
    if (data.status === "available" || data.status === "ready") {
      globalDialog.open = false;
      updateDialogOpen.value = true;
    } else if (data.message) {
      showToast(data.message);
    }
  } catch (err) {
    showToast(err?.message || "检查更新失败，请稍后重试");
  } finally {
    updateBusy.value = false;
  }
}

async function handleStartUpdateDownload() {
  if (updateBusy.value) return;
  updateBusy.value = true;
  try {
    const data = await startAppUpdateDownload();
    syncUpdateState(data, { autoPrompt: false });
  } catch (err) {
    showToast(err?.message || "启动下载失败");
  } finally {
    updateBusy.value = false;
  }
}

async function handleCancelUpdateDownload() {
  try {
    const data = await cancelAppUpdateDownload();
    syncUpdateState(data, { autoPrompt: false });
    showToast("已取消更新下载");
  } catch (err) {
    showToast(err?.message || "取消下载失败");
  }
}

async function handleApplyUpdate() {
  if (updateBusy.value) return;
  updateBusy.value = true;
  try {
    const res = await applyAppUpdate();
    showToast(res.message || "正在重启并更新…");
    if (res.mode === "restart_replace") {
      updateState.status = "applying";
    }
  } catch (err) {
    showToast(err?.message || "启动更新失败");
  } finally {
    updateBusy.value = false;
  }
}

async function handleToggleAutoUpdate(enabled) {
  try {
    const data = await saveUpdateConfig(enabled);
    syncUpdateState(data, { autoPrompt: false });
    showToast(enabled ? "已开启启动自动检查更新" : "已关闭自动检查更新");
  } catch (err) {
    showToast(err?.message || "保存自动更新设置失败");
  }
}

function refreshBooksSync() {
  return store.fetchBooks((list) => {
    if (activeBookId.value && !list.some((b) => getBookId(b) === activeBookId.value)) activeBookId.value = "";
  });
}

function clearDirectRead() { directRead.relPath = ""; directRead.seq = 0; }
function openWorkspace(bid) { clearDirectRead(); activeBookId.value = bid; }
function goLibrary() { clearDirectRead(); activeBookId.value = ""; }
function openDirectReader({ bookId, relPath = "" }) { activeBookId.value = bookId; directRead.relPath = relPath; directRead.seq++; }
function openCreateBook(initialType = "million_long") {
  metaDialog.mode = "create";
  metaDialog.book = null;
  metaDialog.initialType = typeof initialType === "string" && initialType ? initialType : "million_long";
  metaDialog.open = true;
}
function openEditBook(book) { metaDialog.mode = "edit"; metaDialog.book = book; metaDialog.open = true; }
function openGlobalDialog(tab, focusSection = "") {
  globalDialog.tab = tab;
  globalDialog.focusSection = typeof focusSection === "string" ? focusSection : "";
  globalDialog.open = true;
}
function openTasksModal() { void store.fetchTasks(); tasksDialogOpen.value = true; }
function openWorkflowGuide(tab = "million") {
  guideDialog.tab = typeof tab === "string" && tab ? tab : "million";
  guideDialog.open = true;
}

async function onBookMetaSaved({ mode, bookId }) {
  metaDialog.open = false;
  await refreshBooksSync();
  if (mode === "create" && bookId) activeBookId.value = bookId;
}

async function onBookDeleted({ bookId }) {
  metaDialog.open = false;
  if (activeBookId.value === bookId) activeBookId.value = "";
  await refreshBooksSync();
}

async function onTrashRestored() {
  await refreshBooksSync();
  workspaceRef.value?.loadChapters?.();
}

/** 保留 Android APK 2.5.1 原生返回键多层出栈协议 */
function handleNativeBack() {
  const openDialog = [...document.querySelectorAll("dialog[open]")].at(-1);
  if (openDialog) { openDialog.dispatchEvent(new Event("cancel", { cancelable: true })); return true; }
  if (activeBookId.value && workspaceRef.value?.handleBack?.()) return true;
  if (activeBookId.value) { clearDirectRead(); activeBookId.value = ""; return true; }
  return false;
}

onMounted(() => {
  window.__handleNativeBack = handleNativeBack;
  window.showToast = showToast;
  void store.boot().then(() => {
    void refreshUpdateStatus({ autoPrompt: true });
    // 桌面后台 4 秒后完成首次联网巡检，6 秒时补读一次以自动弹出新版提示
    updateStartupTimer = setTimeout(() => {
      void refreshUpdateStatus({ autoPrompt: true });
    }, 6000);
  });
  pollTimer = setInterval(() => {
    if (!document.hidden && !store.sseConnected.value && !store.booting.value && !store.bootError.value) {
      void store.fetchTasks();
    }
  }, 6000);
});

onBeforeUnmount(() => {
  clearInterval(pollTimer);
  clearInterval(updatePollTimer);
  clearTimeout(updateStartupTimer);
  clearTimeout(toastTimer);
  store.dispose();
  if (typeof window !== "undefined" && window.__handleNativeBack === handleNativeBack) {
    delete window.__handleNativeBack;
  }
});
</script>
