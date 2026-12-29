<template>
  <div class="workspace-view">
    <!-- 顶部清爽宣纸白单书概览条（固定不滚动） -->
    <header class="ws-top">
      <div class="ws-top-left">
        <button type="button" class="ms-btn ws-back-btn" @click="leaveWorkspace">
          <ArrowLeft :size="15" aria-hidden="true" />
          <span>返回书阁</span>
        </button>

        <div class="ws-mini-cover book-cloth" aria-hidden="true">
          <span class="book-cloth-title font-serif-tang">{{ bookTitle }}</span>
          <img v-if="bookCoverSrc" :key="bookCoverSrc" :src="bookCoverSrc" alt="" @error="(e) => (e.currentTarget.hidden = true)" />
        </div>

        <div class="ws-book-copy">
          <div class="ws-book-title-row">
            <h2 class="font-serif-tang">《{{ bookTitle }}》</h2>
            <span class="ws-type-pill">{{ novelTypeLabel(book?.novel_type || book?.scale_type) }}</span>
          </div>
          <div class="ws-book-meta tabular-nums">
            <span class="ws-author">{{ book?.author || "—" }}</span>
            <span>· {{ chapters.length }} 章</span>
            <span>· {{ formatWordCount(book?.word_count || totalWords) }}</span>
          </div>
        </div>
      </div>

      <div class="ws-top-actions">
        <button type="button" class="ms-btn" :disabled="!chapters.length" @click="resumeReading">
          <BookOpen :size="14" aria-hidden="true" />
          <span>{{ lastReadRelPath ? "继续阅读" : "开始阅读" }}</span>
        </button>
        <button type="button" class="ms-btn" :aria-pressed="Boolean(book?.in_bookshelf)" @click="emit('toggle-shelf', book)">
          <Star :size="14" aria-hidden="true" :fill="book?.in_bookshelf ? 'currentColor' : 'none'" />
          <span class="hide-sm">{{ book?.in_bookshelf ? "已在书架" : "加入书架" }}</span>
        </button>
        <button type="button" class="ms-btn" @click="emit('edit-book', book)">
          <Pencil :size="14" aria-hidden="true" />
          <span class="hide-sm">资料</span>
        </button>
      </div>
    </header>

    <!-- 5 大高内聚工作区面板切换条 -->
    <nav class="ws-subtabs" role="tablist" aria-label="单书工作区面板">
      <button
        v-for="tab in panels"
        :key="tab.id"
        type="button"
        role="tab"
        class="ws-subtab"
        :aria-selected="activePanel === tab.id"
        :class="{ active: activePanel === tab.id }"
        @click="activePanel = tab.id"
      >
        <component :is="tab.icon" :size="15" aria-hidden="true" />
        <span class="ws-tab-full">{{ tab.label }}</span>
        <span class="ws-tab-short">{{ tab.shortLabel }}</span>
      </button>
    </nav>

    <!-- 单一子视图内容舞台（内部各自独立滚动，严禁双滚动条） -->
    <div class="ws-stage">
      <ChapterCatalogPanel
        v-if="activePanel === 'chapters'"
        :book-id="bookId"
        :book-title="bookTitle"
        :volumes="volumes"
        :chapters="chapters"
        :chapter-progress="chapterProgress"
        :last-read-rel-path="lastReadRelPath"
        :loading="loadingChapters"
        :error="chaptersError"
        @open-reader="openChapterInReader"
        @open-editor="openChapterInEditor"
        @refresh="loadChapters"
        @delete-chapter="deleteChapter"
        @toast="(m) => emit('toast', m)"
      />

      <ChapterEditorView
        v-else-if="activePanel === 'editor'"
        :book-id="bookId"
        :chapters="chapters"
        :initial-chapter="editorTargetChapter"
        @saved="onEditorSaved"
        @open-reader="openChapterInReader"
        @toast="(m) => emit('toast', m)"
      />

      <AiCreationPanel
        v-else-if="activePanel === 'ai'"
        :book-id="bookId"
        :book-title="bookTitle"
        :novel-type="book?.novel_type || book?.scale_type || ''"
        :chapters="chapters"
        :engines="engines"
        :tasks="tasks"
        :sse-connected="sseConnected"
        :is-cloud="isCloud"
        @refresh-engines="(opts) => emit('refresh-engines', opts)"
        @refresh-tasks="emit('refresh-tasks')"
        @refresh-chapters="loadChapters"
        @open-guide="(tab) => emit('open-guide', tab)"
        @open-settings="(sec) => emit('open-settings', sec)"
        @toast="(m) => emit('toast', m)"
      />

      <WorldSettingsPanel
        v-else-if="activePanel === 'settings'"
        :book-id="bookId"
        :book-title="bookTitle"
        :default-engine="defaultEngine"
        :tasks="tasks"
        @task-dispatched="onTaskDispatched"
        @toast="(m) => emit('toast', m)"
      />

      <PublishAuditPanel
        v-else-if="activePanel === 'publish'"
        :book-id="bookId"
        :book-title="bookTitle"
        :chapters="chapters"
        :default-engine="defaultEngine"
        @chapter-updated="onPublishChapterUpdated"
        @task-dispatched="onTaskDispatched"
        @open-guide="(tab) => emit('open-guide', tab)"
        @toast="(m) => emit('toast', m)"
      />
    </div>

    <!-- 全屏纯净沉浸阅读器 -->
    <TomatoNovelReader
      v-if="readingChapter"
      ref="readerRef"
      :key="`${bookId}:${readerSession}`"
      :book-id="bookId"
      :book-title="bookTitle"
      :chapters="chapters"
      :current-chapter="readingChapter"
      :initial-content="readerInitialContent"
      :initial-audit="readerInitialAudit"
      :chapter-progress="chapterProgress"
      :fetch-chapter-content="fetchChapterForReader"
      :fetch-chapter-extras="fetchExtrasForReader"
      :save-chapter-content="saveChapterFromReader"
      :saving-chapter="savingReaderChapter"
      @close="closeReader"
      @chapter-change="(ch) => (readingChapter = ch)"
      @reading-progress="enqueueReadingProgress"
      @run-audit="runReaderAudit"
      @run-autofix="runReaderAutoFix"
      @open-editor="openFromReaderToEditor"
      @delete-chapter="deleteChapter"
      @toast="(m) => emit('toast', m)"
    />
  </div>
</template>

<script setup>
import {
  ArrowLeft,
  BookOpen,
  CheckCircle2,
  ListOrdered,
  PenSquare,
  Pencil,
  ScrollText,
  Sparkles,
  Star
} from "lucide-vue-next";
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { coverUrl, formatApiError, novelApiFetch, safeStorage } from "../utils/api.js";
import { requestChapter, requestChapterJson } from "../utils/chapterContent.js";
import { requestDialog } from "../utils/dialogRequest.js";
import { createLatestRequest, createNovelProgressQueue } from "../utils/latestRequest.js";
import { formatWordCount, getBookId, getChapterKey, novelTypeLabel } from "../utils/novelLibrary.js";
import { ACTIVE_BOOK_KEY } from "../utils/storageMigration.js";
import AiCreationPanel from "./AiCreationPanel.vue";
import ChapterCatalogPanel from "./ChapterCatalogPanel.vue";
import ChapterEditorView from "./ChapterEditorView.vue";
import PublishAuditPanel from "./PublishAuditPanel.vue";
import TomatoNovelReader from "./TomatoNovelReader.vue";
import WorldSettingsPanel from "./WorldSettingsPanel.vue";

const props = defineProps({
  book: { type: Object, required: true },
  engines: { type: Array, default: () => [] },
  tasks: { type: Array, default: () => [] },
  sseConnected: { type: Boolean, default: false },
  isCloud: { type: Boolean, default: false },
  directReadRelPath: { type: String, default: "" },
  directReadSeq: { type: Number, default: 0 }
});

const emit = defineEmits([
  "back-library",
  "edit-book",
  "toggle-shelf",
  "refresh-books",
  "refresh-engines",
  "refresh-tasks",
  "progress-saved",
  "open-guide",
  "open-settings",
  "toast"
]);

const panels = [
  { id: "chapters", label: "分卷目录", shortLabel: "目录", icon: ListOrdered },
  { id: "editor", label: "双栏写作", shortLabel: "写作", icon: PenSquare },
  { id: "ai", label: "AI 创作", shortLabel: "创作", icon: Sparkles },
  { id: "settings", label: "设定大典", shortLabel: "设定", icon: ScrollText },
  { id: "publish", label: "智审发布", shortLabel: "发布", icon: CheckCircle2 }
];

const activePanel = ref("chapters");
const volumes = ref([]);
const chapters = ref([]);
const chapterProgress = ref(Object.create(null));
const lastReadRelPath = ref("");
const loadingChapters = ref(false);
const chaptersError = ref("");

const editorTargetChapter = ref(null);
const readerRef = ref(null);
const readerSession = ref(0);
const readingChapter = ref(null);
const readerInitialContent = ref("");
const readerInitialAudit = ref(null);
const savingReaderChapter = ref(false);

const chaptersReq = createLatestRequest({ onLoadingChange: (v) => (loadingChapters.value = v) });
let openChapterSeq = 0;
let lastConsumedReadSeq = 0;
let unmounted = false;

const bookId = computed(() => getBookId(props.book));
const bookTitle = computed(() => props.book?.title || bookId.value || "未命名小说");
const bookCoverSrc = computed(() =>
  props.book?.cover_url || coverUrl(bookId.value, props.book?.cover_version || 0, "thumb")
);
const totalWords = computed(() =>
  chapters.value.reduce((acc, c) => acc + (Number(c.word_count || c.char_count) || 0), 0)
);
const defaultEngine = computed(() => {
  const avail = props.engines.find((e) => e.available !== false);
  if (avail) return avail.id;
  if (props.isCloud) {
    const ds = props.engines.find((e) => e.id === "deepseek");
    if (ds) return ds.id;
  }
  return props.engines[0]?.id || "deepseek";
});

const progressQueue = createNovelProgressQueue({
  request: novelApiFetch,
  endpoint: "/progress",
  debounceMs: 350,
  onSaved(pos) {
    if (!unmounted) emit("progress-saved", pos);
  },
  onStatus(status) {
    if (!unmounted && status === "unsynced") {
      emit("toast", "阅读进度同步失败，请稍后重试");
    }
  }
});

function normalizeChapterItem(raw, fallbackVol = "第一卷") {
  if (typeof raw === "string") {
    return {
      rel_path: raw,
      filename: raw.split("/").pop() || raw,
      title: raw.replace(/\.md$/i, "").replace(/_/g, " "),
      volume: fallbackVol
    };
  }
  const rel = getChapterKey(raw);
  const fname = raw.filename || rel.split("/").pop() || rel;
  return {
    ...raw,
    rel_path: rel,
    filename: fname,
    volume: raw.volume || fallbackVol
  };
}

async function loadChapters() {
  const bid = bookId.value;
  chaptersError.value = "";
  if (!bid) {
    volumes.value = [];
    chapters.value = [];
    return;
  }
  return chaptersReq.run(async (ctx) => {
    try {
      const data = await requestChapterJson(
        (path, init) => novelApiFetch(path, { ...init, signal: ctx.signal }),
        `/chapters?book=${encodeURIComponent(bid)}`
      );
      if (!ctx.isCurrent() || bookId.value !== bid) return;
      if (!Array.isArray(data?.chapters) || data.ok === false) {
        throw new Error("章节目录数据异常");
      }
      chapterProgress.value = Object.assign(Object.create(null), data.chapter_progress_map || {});
      lastReadRelPath.value = data.last_read_rel_path || data.last_read_chapter || "";

      const seen = new Set();
      const dedup = (arr, volName) =>
        (arr || [])
          .map((item) => normalizeChapterItem(item, volName))
          .filter((item) => {
            const key = getChapterKey(item);
            if (!key || seen.has(key)) return false;
            seen.add(key);
            return true;
          });

      if (Array.isArray(data.volumes) && data.volumes.length > 0) {
        volumes.value = data.volumes.map((v) => {
          const list = (v.chapters || []).map((c) => normalizeChapterItem(c, v.volume));
          return { ...v, chapters: list };
        });
        chapters.value = dedup(data.chapters);
      } else {
        const list = dedup(data.chapters);
        chapters.value = list;
        volumes.value = list.length ? [{ volume: "正文章节", chapters: list }] : [];
      }
    } catch (err) {
      if (!ctx.isCurrent()) return;
      chaptersError.value = err?.message || "章节目录加载失败";
    }
  });
}

function fetchChapterForReader(ch) {
  return requestChapter(novelApiFetch, bookId.value, getChapterKey(ch));
}

/** 按需拉取章节「作者有话说与互动章评」（供沉浸阅读器章末卡片展示，不增加正文请求计数） */
async function fetchExtrasForReader(ch) {
  const relPath = getChapterKey(ch);
  if (!bookId.value || !relPath) return null;
  try {
    const res = await novelApiFetch(
      `/chapter_extras?book=${encodeURIComponent(bookId.value)}&rel_path=${encodeURIComponent(relPath)}`
    );
    if (!res.ok) return null;
    const data = await res.json().catch(() => ({}));
    if (!data || data.ok === false) return null;
    const meta = data.meta && typeof data.meta === "object" ? data.meta : data;
    const authorNote = typeof meta.author_note === "string" ? meta.author_note : "";
    const chapterComments = Array.isArray(meta.chapter_comments)
      ? meta.chapter_comments.map((item) => String(item || "").trim()).filter(Boolean)
      : [];
    return {
      author_note: authorNote,
      chapter_comments: chapterComments,
      notes_stale: Boolean(data.notes_stale)
    };
  } catch {
    return null;
  }
}

async function openChapterInReader(ch) {
  if (!ch) return;
  const reqId = ++openChapterSeq;
  const bid = bookId.value;
  try {
    const data = await fetchChapterForReader(ch);
    if (reqId !== openChapterSeq || bookId.value !== bid) return;
    readerSession.value++;
    readingChapter.value = ch;
    readerInitialContent.value = data.content;
    readerInitialAudit.value = data.audit;
  } catch (err) {
    if (reqId === openChapterSeq) emit("toast", err?.message || "打开章节失败");
  }
}

async function resumeReading(explicitRelPath = "") {
  await flushReadingProgress();
  const targetKey = explicitRelPath || lastReadRelPath.value;
  const target =
    chapters.value.find((c) => getChapterKey(c) === targetKey || c.filename === targetKey) || chapters.value[0];
  if (target) await openChapterInReader(target);
}

function openChapterInEditor(ch) {
  editorTargetChapter.value = ch;
  activePanel.value = "editor";
}

function openFromReaderToEditor(ch) {
  void flushReadingProgress();
  readingChapter.value = null;
  openChapterInEditor(ch);
}

function enqueueReadingProgress(position) {
  const key = position?.rel_path || position?.chapter_file;
  if (!key) return;
  const normalized = {
    ...position,
    book_id: position.book_id || bookId.value,
    rel_path: key,
    chapter_file: position.chapter_file || key.split("/").pop()
  };
  if (normalized.book_id === bookId.value) {
    const prev = chapterProgress.value[key];
    const pct = Math.max(Number(prev?.read_percent) || 0, Number(normalized.read_percent) || 0);
    chapterProgress.value[key] = { ...normalized, read_percent: pct };
    lastReadRelPath.value = key;
  }
  emit("progress-saved", normalized);
  progressQueue.enqueue(normalized);
}

function flushReadingProgress() {
  readerRef.value?.flushReadingProgress?.();
  return progressQueue.flush({ keepalive: true });
}

function closeReader() {
  void flushReadingProgress();
  readingChapter.value = null;
}

async function saveChapterFromReader({ chapter, content } = {}) {
  const targetCh = chapter || readingChapter.value;
  if (!targetCh || savingReaderChapter.value) return { ok: false };
  savingReaderChapter.value = true;
  try {
    const relPath = getChapterKey(targetCh);
    const res = await novelApiFetch("/save_chapter", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        book: bookId.value,
        rel_path: relPath,
        file: targetCh.filename || relPath.split("/").pop(),
        volume: targetCh.volume || undefined,
        content,
        source: "manual"
      })
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data?.ok === false) {
      emit("toast", formatApiError(res, data, "章节保存失败"));
      return { ok: false };
    }
    emit("toast", "章节正文已保存");
    void loadChapters();
    emit("refresh-books");
    return { ok: true, audit: data.audit ?? null };
  } catch {
    emit("toast", "网络异常，章节未能保存");
    return { ok: false };
  } finally {
    savingReaderChapter.value = false;
  }
}

async function runReaderAudit(ch) {
  const relPath = getChapterKey(ch || readingChapter.value);
  if (!relPath) return;
  try {
    const res = await novelApiFetch(
      `/tomato_clean?book=${encodeURIComponent(bookId.value)}&rel_path=${encodeURIComponent(relPath)}`
    );
    if (!res.ok) return;
    const data = await res.json().catch(() => ({}));
    readerInitialAudit.value = data.audit || null;
  } catch {}
}

async function runReaderAutoFix({ chapter, content } = {}) {
  const targetCh = chapter || readingChapter.value;
  const relPath = getChapterKey(targetCh);
  if (!relPath) return;
  try {
    const res = await novelApiFetch("/tomato_autofix", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        book: bookId.value,
        rel_path: relPath,
        file: targetCh.filename || relPath.split("/").pop(),
        content,
        save: true
      })
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data?.ok === false) {
      emit("toast", formatApiError(res, data, "一键修复失败"));
      return;
    }
    const fixed = typeof data.content === "string" ? data.content : content;
    readerRef.value?.applyChapterContent?.(targetCh.filename || relPath, fixed, data.audit ?? null);
    emit("toast", `已修复 ${data.replaced_count ?? 0} 处并保存`);
  } catch {
    emit("toast", "网络异常，修复失败");
  }
}

async function deleteChapter(ch) {
  const relPath = getChapterKey(ch);
  if (!relPath) return;
  const ok = await requestDialog({
    title: "移入回收站",
    message: `确认将「${ch.title || ch.filename || relPath}」移入 .trash 回收站？`,
    action: "移入回收站",
    danger: true
  });
  if (!ok) return;
  try {
    const res = await novelApiFetch("/delete_chapter", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ book: bookId.value, rel_path: relPath, file: ch.filename || relPath.split("/").pop() })
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data?.ok === false) {
      emit("toast", formatApiError(res, data, "移入回收站失败"));
      return;
    }
    if (getChapterKey(readingChapter.value) === relPath) readingChapter.value = null;
    emit("toast", data.message || "章节已移入回收站");
    await loadChapters();
    emit("refresh-books");
  } catch {
    emit("toast", "网络异常，未能移入回收站");
  }
}

function onEditorSaved() {
  void loadChapters();
  emit("refresh-books");
}

function onPublishChapterUpdated({ relPath, content, audit } = {}) {
  if (typeof content === "string") {
    readerRef.value?.applyChapterContent?.(relPath, content, audit);
  }
  void loadChapters();
}

function onTaskDispatched(task) {
  emit("refresh-tasks");
  const wf = String(task?.workflow || "");
  if (activePanel.value === "settings" || wf === "settings_expand" || wf === "conflict_check") {
    return;
  }
  activePanel.value = "ai";
}

async function leaveWorkspace() {
  await flushReadingProgress();
  emit("back-library");
}

function handleBack() {
  if (readingChapter.value) {
    if (readerRef.value?.handleBack) return readerRef.value.handleBack();
    readingChapter.value = null;
    return true;
  }
  if (activePanel.value !== "chapters") {
    activePanel.value = "chapters";
    return true;
  }
  void leaveWorkspace();
  return true;
}

function isReading() {
  return Boolean(readingChapter.value);
}

async function consumeDirectReadIfNeeded() {
  const seq = Number(props.directReadSeq) || 0;
  if (seq <= 0 || seq === lastConsumedReadSeq || !chapters.value.length) return;
  lastConsumedReadSeq = seq;
  await resumeReading(props.directReadRelPath);
}

watch(
  bookId,
  async (bid) => {
    if (!bid) return;
    safeStorage.set(ACTIVE_BOOK_KEY, bid);
    readingChapter.value = null;
    editorTargetChapter.value = null;
    await loadChapters();
    await consumeDirectReadIfNeeded();
  },
  { immediate: true }
);

watch(
  () => props.directReadSeq,
  async (seq) => {
    if (seq === 0) {
      lastConsumedReadSeq = 0;
      return;
    }
    await consumeDirectReadIfNeeded();
  }
);

function onPageHide() {
  void flushReadingProgress();
}

onMounted(() => {
  if (typeof window !== "undefined") window.addEventListener("pagehide", onPageHide);
});

onBeforeUnmount(() => {
  unmounted = true;
  if (typeof window !== "undefined") window.removeEventListener("pagehide", onPageHide);
  void flushReadingProgress();
  chaptersReq.invalidate();
});

defineExpose({ handleBack, flushReadingProgress, isReading, loadChapters });
</script>

<style scoped>
.workspace-view {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-width: 0;
  overflow: hidden;
  padding: 12px clamp(12px, 2.5vw, 28px) 16px;
  gap: 12px;
  background: var(--bg-deep);
}

/* 清爽宣纸白概览条 */
.ws-top {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
  padding: 10px 14px;
  border-radius: var(--radius-md);
  background: var(--bg-card);
  border: 1px solid var(--ink-border);
}
.ws-top-left {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
  flex: 1;
}
.ws-back-btn {
  flex-shrink: 0;
}
.ws-mini-cover {
  width: 36px;
  aspect-ratio: 3 / 4;
  flex-shrink: 0;
}
.ws-mini-cover .book-cloth-title {
  font-size: 9px;
  padding: 2px 1px;
  border-inline-width: 1px;
}
.ws-book-copy {
  min-width: 0;
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.ws-book-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.ws-book-title-row h2 {
  font-size: 17.5px;
  color: var(--text-main);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.ws-type-pill {
  flex-shrink: 0;
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--gold-soft);
  color: var(--gold-bright);
  border: 1px solid var(--gold-dim);
}
.ws-book-meta {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--text-muted);
  min-width: 0;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.ws-author {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
}
.ws-top-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  flex-shrink: 0;
}

/* 5 大工作区 Tabs（番茄高可读激活态） */
.ws-subtabs {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  gap: 6px;
  overflow-x: auto;
  scrollbar-width: none;
  padding: 4px;
  border-radius: var(--radius-md);
  background: var(--bg-panel);
  border: 1px solid var(--ink-border);
}
.ws-subtabs::-webkit-scrollbar {
  display: none;
}
.ws-subtab {
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 36px;
  padding: 6px 14px;
  border-radius: 7px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--text-secondary);
  font: inherit;
  font-size: 13px;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
  transition: background-color 150ms ease, border-color 150ms ease, color 150ms ease;
}
.ws-subtab:hover {
  background: var(--bg-elevated);
  color: var(--text-main);
}
.ws-subtab.active {
  background: var(--bg-card);
  border-color: rgba(214, 75, 50, 0.32);
  color: var(--accent);
  font-weight: 600;
  box-shadow: 0 1px 4px rgba(31, 27, 22, 0.05);
}
.ws-tab-short {
  display: none;
}

.ws-stage {
  flex: 1;
  min-height: 0;
  min-width: 0;
  overflow: hidden;
}

@media (max-width: 768px) {
  /* 移动端采用单一整页滚动容器 + 吸顶 5 标签栏，避免顶栏/概览条/子面板多层固定挤压内容区 */
  .workspace-view {
    padding: 8px 10px max(20px, env(safe-area-inset-bottom));
    gap: 8px;
    overflow-y: auto;
    overflow-x: hidden;
    -webkit-overflow-scrolling: touch;
  }
  .ws-subtabs {
    position: sticky;
    top: 0;
    z-index: var(--z-sticky);
    box-shadow: 0 2px 8px rgba(31, 27, 22, 0.06);
  }
  .ws-stage {
    flex: none;
    overflow: visible;
  }
  .ws-top {
    display: grid;
    grid-template-columns: auto 1fr;
    align-items: center;
    gap: 6px 10px;
    padding: 8px 10px;
  }
  .ws-top-left {
    display: contents;
  }
  .ws-back-btn {
    grid-row: 1;
    grid-column: 1;
    min-height: 38px;
    padding: 6px 10px;
    font-size: 13px;
  }
  .ws-top-actions {
    grid-row: 1;
    grid-column: 2;
    width: 100%;
    justify-content: flex-end;
    gap: 6px;
  }
  .ws-top-actions .ms-btn {
    min-height: 38px;
    padding: 6px 10px;
    font-size: 12.5px;
  }
  .ws-mini-cover {
    grid-row: 2;
    grid-column: 1;
    width: 34px;
    justify-self: start;
  }
  .ws-book-copy {
    grid-row: 2;
    grid-column: 2;
    width: 100%;
    margin-left: -46px;
    padding-left: 46px;
  }
  .ws-book-title-row h2 {
    font-size: 16px;
  }
  .ws-author {
    flex: 0 1 auto;
  }
  .hide-sm {
    display: none;
  }
  .ws-subtab {
    min-height: 44px;
    padding: 6px 12px;
  }
}

@media (max-width: 560px) {
  .ws-top {
    grid-template-columns: 36px 1fr;
  }
  .ws-back-btn {
    grid-column: 1 / span 2;
    justify-self: start;
  }
  .ws-top-actions {
    grid-row: 1;
    grid-column: 2;
    justify-self: end;
    width: auto;
  }
  .ws-mini-cover {
    grid-row: 2;
    grid-column: 1;
  }
  .ws-book-copy {
    grid-row: 2;
    grid-column: 2;
    margin-left: 0;
    padding-left: 0;
  }
  .ws-subtabs {
    display: grid;
    grid-template-columns: repeat(5, minmax(0, 1fr));
    gap: 2px;
    overflow: visible;
    padding: 3px;
  }
  .ws-subtab {
    flex-direction: column;
    justify-content: center;
    gap: 2px;
    min-height: 46px;
    padding: 5px 2px;
    font-size: 11px;
  }
  .ws-tab-full {
    display: none;
  }
  .ws-tab-short {
    display: inline;
  }
}
</style>
