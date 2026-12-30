<template>
  <div class="task-hub-view">
    <header class="native-bar">
      <div class="native-bar-left">
        <h1 class="native-bar-title">AI 任务</h1>
        <span class="sse-pill" :class="{ online: sseConnected }">
          <span class="sse-dot" aria-hidden="true"></span>
          <span>{{ sseConnected ? "实时推送" : "自动同步" }}</span>
        </span>
      </div>
      <div class="native-bar-right">
        <button type="button" class="icon-bar-btn" aria-label="刷新任务列表" title="刷新任务列表" @click="emit('refresh')">
          <RefreshCw :size="18" aria-hidden="true" />
        </button>
      </div>
    </header>

    <div class="task-filter-strip" role="tablist" aria-label="任务状态筛选">
      <button
        v-for="tab in statusTabs"
        :key="tab.id"
        type="button"
        role="tab"
        class="tf-tab"
        :class="{ active: statusFilter === tab.id }"
        :aria-selected="statusFilter === tab.id"
        @click="statusFilter = tab.id"
      >
        <span>{{ tab.label }}</span>
        <small class="tabular-nums">{{ countByTab(tab.id) }}</small>
      </button>
    </div>

    <div class="task-scroll">
      <div v-if="!filteredTasks.length" class="task-empty">
        <Activity :size="30" aria-hidden="true" />
        <h2>{{ tasks.length ? "当前分类下暂无任务" : "暂无 AI 创作任务" }}</h2>
        <p>在创作中心或作品工作台派发续写、补纲、精修或智审任务后，这里会实时展示进度与日志。</p>
        <button type="button" class="ms-btn ms-btn-primary" @click="emit('go-studio')">前往创作中心</button>
      </div>

      <ul v-else class="task-cards">
        <li v-for="task in filteredTasks" :key="task.task_id" class="task-card">
          <div class="tc-head">
            <div class="tc-title-wrap">
              <strong class="tc-book">{{ bookTitleFor(task.book_id) }}</strong>
              <span class="tc-wf">{{ workflowName(task.workflow) }}</span>
              <span v-if="isRemoteDesktopTask(task)" class="tc-mode-tag">电脑端执行</span>
            </div>
            <span class="tc-status" :class="task.status">{{ statusName(task.status) }}</span>
          </div>

          <div class="tc-meta tabular-nums">
            <span>{{ task.engine || "deepseek" }}</span>
            <span v-if="task.model">· {{ task.model }}</span>
            <span>· {{ task.stage || "准备中" }}</span>
            <span v-if="task.progress > 0">· {{ Math.round(task.progress) }}%</span>
          </div>

          <div v-if="task.status === 'running' || task.status === 'queued'" class="tc-bar">
            <div class="tc-bar-fill" :style="{ width: `${Math.max(6, Math.min(100, task.progress || 0))}%` }"></div>
          </div>

          <div v-if="task.error || task.result?.conflict" class="tc-error" role="alert">
            <p>{{ task.error || "检测到双端并发修改冲突，已保留双端原稿（未静默覆盖）。" }}</p>
            <ul v-if="conflictFilesFor(task).length" class="tc-conflict-list">
              <li v-for="(cf, idx) in conflictFilesFor(task)" :key="idx">{{ cf }}</li>
            </ul>
          </div>

          <pre v-if="(task.logs || []).length" class="tc-logs">{{ (task.logs || []).slice(-6).join("\n") }}</pre>

          <div class="tc-foot">
            <button type="button" class="tc-btn" @click="emit('open-book', task.book_id)">进入作品</button>
            <button
              v-if="task.status === 'running' || task.status === 'queued'"
              type="button"
              class="tc-btn danger"
              @click="emit('cancel', task.task_id)"
            >
              取消任务
            </button>
          </div>
        </li>
      </ul>
    </div>
  </div>
</template>

<script setup>
import { Activity, RefreshCw } from "lucide-vue-next";
import { computed, ref } from "vue";
import { getBookId } from "../utils/novelLibrary.js";

const props = defineProps({
  tasks: { type: Array, default: () => [] },
  books: { type: Array, default: () => [] },
  sseConnected: { type: Boolean, default: false }
});

const emit = defineEmits(["refresh", "open-book", "cancel", "go-studio"]);

const bookTitleMap = computed(() => {
  const m = new Map();
  for (const b of props.books || []) {
    const id = getBookId(b);
    if (id) m.set(id, b?.title || id);
  }
  return m;
});

function bookTitleFor(bookId) {
  return bookTitleMap.value.get(bookId) || bookId || "未命名作品";
}

const statusFilter = ref("all");
const statusTabs = [
  { id: "all", label: "全部" },
  { id: "active", label: "进行中" },
  { id: "completed", label: "已完成" },
  { id: "failed", label: "异常/取消" }
];

function matchTab(task, tabId) {
  const st = String(task?.status || "").toLowerCase();
  if (tabId === "all") return true;
  if (tabId === "active") return st === "running" || st === "queued";
  if (tabId === "completed") return st === "completed";
  return st === "failed" || st === "cancelled";
}

function countByTab(tabId) {
  return (props.tasks || []).filter((t) => matchTab(t, tabId)).length;
}

const filteredTasks = computed(() => (props.tasks || []).filter((t) => matchTab(t, statusFilter.value)));

function workflowName(wf) {
  return (
    {
      serial: "连载续写",
      polish: "章节精修",
      repair_chapter: "驳回重构",
      outline: "推演补纲",
      freeform: "自由指令",
      create_new_novel: "新书初始化",
      extras: "插图/互动"
    }[wf] ||
    wf ||
    "创作任务"
  );
}

function statusName(st) {
  return { queued: "排队中", running: "执行中", completed: "已完成", failed: "失败", cancelled: "已取消" }[st] || st;
}

function isRemoteDesktopTask(task) {
  return task?.execution_mode === "remote_desktop" || task?.params?.execution_mode === "remote_desktop";
}

function conflictFilesFor(task) {
  const list = task?.result?.conflicts;
  if (!Array.isArray(list)) return [];
  const kindMap = {
    chapters: "章节",
    settings: "设定",
    memory: "记忆",
    extras: "插图/互动",
    meta: "作品资料",
    cover: "封面"
  };
  return list.map((item) => {
    if (typeof item === "string") return item;
    const label = kindMap[item?.kind] || item?.kind || "文件";
    return item?.file ? `${label}：${item.file}` : label;
  });
}
</script>

<style scoped>
.task-hub-view {
  height: 100%;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: var(--bg-deep);
}
.native-bar {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  min-height: 52px;
  padding: max(8px, env(safe-area-inset-top, 0px)) clamp(14px, 3vw, 28px) 8px;
  background: var(--bg-panel);
}
.native-bar-left {
  display: flex;
  align-items: center;
  gap: 10px;
}
.native-bar-title {
  font-size: 20px;
  font-weight: 800;
  color: var(--text-main);
}
.sse-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 9px;
  border-radius: 999px;
  background: var(--bg-elevated);
  color: var(--text-muted);
  font-size: 11.5px;
  font-weight: 600;
}
.sse-pill.online {
  background: var(--status-ok-bg);
  color: var(--status-ok);
}
.sse-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
}
.icon-bar-btn {
  width: 38px;
  height: 38px;
  border: 0;
  border-radius: 999px;
  background: transparent;
  color: var(--text-main);
  display: grid;
  place-items: center;
  cursor: pointer;
}
.icon-bar-btn:hover {
  background: var(--bg-elevated);
}

.task-filter-strip {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  gap: 4px;
  padding: 0 clamp(12px, 3vw, 28px) 8px;
  background: var(--bg-panel);
  border-bottom: 1px solid var(--ink-border);
  overflow-x: auto;
}
.tf-tab {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-height: 36px;
  padding: 6px 12px;
  border: 0;
  border-radius: 999px;
  background: transparent;
  color: var(--text-secondary);
  font: inherit;
  font-size: 13px;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
}
.tf-tab small {
  font-size: 11.5px;
  color: var(--text-muted);
}
.tf-tab.active {
  background: var(--accent-soft);
  color: var(--accent);
  font-weight: 700;
}
.tf-tab.active small {
  color: var(--accent);
}

.task-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 14px clamp(12px, 3vw, 28px) 28px;
  width: 100%;
}
.task-scroll > * {
  width: 100%;
  max-width: 960px;
  margin-inline: auto;
}

.task-empty {
  padding: 44px 20px;
  border-radius: 16px;
  background: var(--bg-card);
  display: flex;
  flex-direction: column;
  align-items: center;
  text-align: center;
  gap: 10px;
  color: var(--text-muted);
}
.task-empty h2 {
  font-size: 16px;
  color: var(--text-main);
}
.task-empty p {
  font-size: 13px;
  max-width: 340px;
  line-height: 1.55;
}

.task-cards {
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.task-card {
  padding: 14px 16px;
  border-radius: 16px;
  background: var(--bg-card);
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.tc-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.tc-title-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.tc-book {
  font-size: 15px;
  font-weight: 700;
  color: var(--text-main);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.tc-wf {
  flex-shrink: 0;
  font-size: 11.5px;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--bg-elevated);
  color: var(--text-secondary);
}
.tc-mode-tag {
  flex-shrink: 0;
  font-size: 11px;
  font-weight: 600;
  padding: 2px 7px;
  border-radius: 999px;
  background: var(--status-info-bg);
  color: var(--status-info);
}
.tc-status {
  flex-shrink: 0;
  font-size: 11.5px;
  font-weight: 600;
  padding: 3px 9px;
  border-radius: 999px;
  background: var(--bg-elevated);
  color: var(--text-muted);
}
.tc-status.running,
.tc-status.queued {
  background: var(--accent-soft);
  color: var(--accent);
}
.tc-status.completed {
  background: var(--status-ok-bg);
  color: var(--status-ok);
}
.tc-status.failed {
  background: var(--status-danger-bg);
  color: var(--status-danger);
}
.tc-meta {
  font-size: 12px;
  color: var(--text-muted);
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}
.tc-bar {
  height: 5px;
  border-radius: 999px;
  background: var(--bg-elevated);
  overflow: hidden;
}
.tc-bar-fill {
  height: 100%;
  border-radius: 999px;
  background: var(--accent-grad);
  transition: width 220ms ease;
}
.tc-error {
  font-size: 12.5px;
  color: var(--status-danger);
  line-height: 1.5;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.tc-conflict-list {
  margin: 0;
  padding-left: 18px;
  font-size: 12px;
}
.tc-logs {
  margin: 0;
  padding: 10px 12px;
  border-radius: 10px;
  background: #1C1E26;
  color: #E5E7EB;
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 11.5px;
  line-height: 1.5;
  max-height: 132px;
  overflow-y: auto;
  white-space: pre-wrap;
  word-break: break-word;
}
.tc-foot {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  padding-top: 4px;
}
.tc-btn {
  min-height: 34px;
  padding: 5px 14px;
  border: 0;
  border-radius: 999px;
  background: var(--bg-elevated);
  color: var(--text-main);
  font: inherit;
  font-size: 12.5px;
  font-weight: 600;
  cursor: pointer;
}
.tc-btn.danger {
  background: var(--status-danger-bg);
  color: var(--status-danger);
}
</style>
