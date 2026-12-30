<template>
  <div class="workspace-view">
    <!-- 番茄原生单层无框顶栏（彻底消除网页多层套娃头栏，把 85% 屏高还给内容） -->
    <header class="ws-top">
      <div class="ws-top-left">
        <button type="button" class="ws-back-btn" aria-label="返回书阁" @click="leaveWorkspace">
          <ChevronLeft :size="22" aria-hidden="true" />
          <span class="ws-back-label">返回书阁</span>
        </button>

        <div class="ws-mini-cover book-cloth" aria-hidden="true">
          <span class="book-cloth-title">{{ bookTitle }}</span>
          <img v-if="bookCoverSrc" :key="bookCoverSrc" :src="bookCoverSrc" alt="" @error="(e) => (e.currentTarget.hidden = true)" />
        </div>

        <div class="ws-book-copy">
          <div class="ws-book-title-row">
            <h2>{{ bookTitle }}</h2>
            <span class="ws-type-pill">{{ novelTypeLabel(book?.novel_type || book?.scale_type) }}</span>
          </div>
          <div class="ws-book-meta tabular-nums">
            <span class="ws-author">{{ book?.author || "—" }} · </span>
            <span>{{ chapters.length }} 章</span>
            <span>· {{ formatWordCount(book?.word_count || totalWords) }}</span>
          </div>
        </div>
      </div>

      <div class="ws-top-actions">
        <button type="button" class="ws-read-pill" :disabled="!chapters.length" @click="resumeReading()">
          <BookOpen :size="14" aria-hidden="true" />
          <span>{{ lastReadRelPath ? "继续阅读" : "开始阅读" }}</span>
        </button>
        <button
          type="button"
          class="ws-icon-act"
          :class="{ active: book?.in_bookshelf }"
          :aria-pressed="Boolean(book?.in_bookshelf)"
          :aria-label="book?.in_bookshelf ? '移出书架' : '加入书架'"
          :title="book?.in_bookshelf ? '已在书架' : '加入书架'"
          @click="emit('toggle-shelf', book)"
        >
          <Star :size="18" aria-hidden="true" :fill="book?.in_bookshelf ? 'currentColor' : 'none'" />
        </button>
        <button
          type="button"
          class="ws-icon-act"
          aria-label="编辑作品资料"
          title="编辑作品资料"
          @click="emit('edit-book', book)"
        >
          <Pencil :size="17" aria-hidden="true" />
        </button>
      </div>
    </header>

    <!-- 番茄原生下划线 5-Tab 栏（无圆角框线，聚焦番茄橙短横指示器） -->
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
        <component :is="tab.icon" :size="15" class="ws-tab-ico" aria-hidden="true" />
        <span class="ws-tab-full">{{ tab.label }}</span>
        <span class="ws-tab-short">{{ tab.shortLabel }}</span>
      </button>
    </nav>

    <!-- 单一子视图内容舞台 -->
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
        :engines="engines"
        :default-engine="defaultEngine"
        @chapter-updated="onPublishChapterUpdated"
        @task-dispatched="onTaskDispatched"
        @open-guide="(tab) => emit('open-guide', tab)"
        @toast="(m) => emit('toast', m)"
      />
    </div>

    <!-- 全屏番茄沉浸阅读器 -->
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
  BookOpen,
  CheckCircle2,
  ChevronLeft,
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
import { ACTIVE_BOOK_KEY, AGENT_PREFS_KEY } from "../utils/storageMigration.js";
import AiCreationPanel from "./AiCreationPanel.vue";
import ChapterCatalogPanel from "./ChapterCatalogPanel.vue";
import ChapterEditorView from "./ChapterEditorView.vue";
import PublishAuditPanel from "./PublishAuditPanel.vue";
import TomatoNovelReader from "./TomatoNovelReader.vue";
import WorldSettingsPanel from "./WorldSettingsPanel.vue";

const props = defineProps({
  book: { type: Object, required: true },
  initialPanel: { type: String, default: "chapters" },
  engines: { type: Array, default: () => [] },
  tasks: { type: Array, default: () => [] },
  sseConnected: { type: Boolean, default: false },
  isCloud: { type: Boolean, default: false },
  bridge: { type: Object, default: null },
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

const validPanelIds = new Set(panels.map((p) => p.id));
const activePanel = ref(validPanelIds.has(props.initialPanel) ? props.initialPanel : "chapters");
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
  try {
    const prefs = JSON.parse(safeStorage.get(AGENT_PREFS_KEY) || "{}");
    const savedId = prefs?._engine;
    if (savedId) {
      const saved = props.engines.find((e) => e.id === savedId);
      if (saved && saved.available !== false) return saved.id;
    }
  } catch {}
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
  const cleanRelPath = typeof explicitRelPath === "string" ? explicitRelPath : "";
  const targetKey = cleanRelPath || lastReadRelPath.value;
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
    if (typeof data.content === "string") {
      readerRef.value?.applyChapterContent?.(relPath, data.content, data.audit || null);
    }
    emit("toast", `已修复 ${data.replaced_count ?? 0} 处并保存`);
    void loadChapters();
  } catch {
    emit("toast", "网络异常，未能执行一键修复");
  }
}

async function deleteChapter(ch) {
  if (!ch) return;
  const ok = await requestDialog({
    mode: "confirm",
    title: "移入回收站",
    message: `确定将《${ch.title || ch.filename}》移入回收站吗？随时可在「我的 → 回收站」中恢复。`,
    confirmText: "移入回收站",
    danger: true
  });
  if (!ok) return;
  try {
    const relPath = getChapterKey(ch);
    const res = await novelApiFetch(
      `/chapter?book=${encodeURIComponent(bookId.value)}&rel_path=${encodeURIComponent(relPath)}`,
      { method: "DELETE" }
    );
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data?.ok === false) {
      emit("toast", formatApiError(res, data, "删除章节失败"));
      return;
    }
    if (readingChapter.value && getChapterKey(readingChapter.value) === relPath) {
      readingChapter.value = null;
    }
    emit("toast", "章节已移入回收站");
    await loadChapters();
    emit("refresh-books");
  } catch {
    emit("toast", "网络异常，删除章节失败");
  }
}

function onEditorSaved() {
  void loadChapters();
  emit("refresh-books");
}

function onPublishChapterUpdated() {
  void loadChapters();
  emit("refresh-books");
}

function onTaskDispatched() {
  emit("refresh-tasks");
}

function leaveWorkspace() {
  void flushReadingProgress();
  emit("back-library");
}

function handleBack() {
  if (readingChapter.value) {
    if (readerRef.value?.handleBack?.()) return true;
    closeReader();
    return true;
  }
  return false;
}

async function triggerDirectReadIfNeeded() {
  if (!props.directReadSeq || props.directReadSeq === lastConsumedReadSeq) return;
  lastConsumedReadSeq = props.directReadSeq;
  if (!chapters.value.length) await loadChapters();
  if (chapters.value.length) {
    await resumeReading(props.directReadRelPath || "");
  }
}

watch(
  () => props.initialPanel,
  (next) => {
    if (validPanelIds.has(next)) activePanel.value = next;
  }
);

watch(
  bookId,
  async (bid, oldBid) => {
    if (oldBid && oldBid !== bid) {
      void flushReadingProgress();
    }
    openChapterSeq++;
    readingChapter.value = null;
    editorTargetChapter.value = null;
    activePanel.value = validPanelIds.has(props.initialPanel) ? props.initialPanel : "chapters";
    if (bid) safeStorage.set(ACTIVE_BOOK_KEY, bid);
    await loadChapters();
    await triggerDirectReadIfNeeded();
  },
  { immediate: true }
);

watch(
  () => props.directReadSeq,
  () => {
    void triggerDirectReadIfNeeded();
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

defineExpose({
  handleBack,
  loadChapters,
  activePanel
});
</script>

<style scoped>
.workspace-view {
  height: 100%;
  min-width: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: var(--bg-deep);
}

/* 单层纯白原生 App 顶部导航栏 */
.ws-top {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  min-height: 52px;
  padding: max(6px, env(safe-area-inset-top, 0px)) clamp(10px, 2.5vw, 24px) 6px;
  background: var(--bg-panel);
}
.ws-top-left {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  flex: 1;
}
.ws-back-btn {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  min-height: 36px;
  padding: 4px 8px 4px 2px;
  border: 0;
  border-radius: 999px;
  background: transparent;
  color: var(--text-main);
  font: inherit;
  font-size: 13.5px;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
  flex-shrink: 0;
}
.ws-back-btn:hover {
  background: var(--bg-elevated);
}
.ws-mini-cover {
  width: 30px;
  aspect-ratio: 3 / 4;
  flex-shrink: 0;
}
.ws-mini-cover .book-cloth-title {
  font-size: 7px;
  padding: 2px 1px;
}
.ws-book-copy {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 1px;
}
.ws-book-title-row {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.ws-book-copy h2 {
  font-size: 16px;
  font-weight: 700;
  color: var(--text-main);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.ws-type-pill {
  flex-shrink: 0;
  font-size: 10.5px;
  font-weight: 600;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--accent-soft);
  color: var(--accent);
}
.ws-book-meta {
  font-size: 11.5px;
  color: var(--text-muted);
  display: flex;
  align-items: center;
  gap: 4px;
  white-space: nowrap;
  overflow: hidden;
}
.ws-author {
  max-width: 110px;
  overflow: hidden;
  text-overflow: ellipsis;
}

.ws-top-actions {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}
.ws-read-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-height: 34px;
  padding: 5px 13px;
  border: 0;
  border-radius: 999px;
  background: var(--accent-grad);
  color: #FFFFFF;
  font: inherit;
  font-size: 12.5px;
  font-weight: 600;
  white-space: nowrap;
  cursor: pointer;
  box-shadow: 0 3px 10px rgba(255, 95, 0, 0.22);
}
.ws-read-pill:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}
.ws-icon-act {
  width: 36px;
  height: 36px;
  border: 0;
  border-radius: 999px;
  background: transparent;
  color: var(--text-secondary);
  display: grid;
  place-items: center;
  cursor: pointer;
}
.ws-icon-act:hover {
  background: var(--bg-elevated);
  color: var(--text-main);
}
.ws-icon-act.active {
  color: var(--accent);
}

/* 番茄原生下划线 5-Tab 栏 */
.ws-subtabs {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  gap: 24px;
  padding: 0 clamp(14px, 2.5vw, 24px);
  background: var(--bg-panel);
  border-bottom: 1px solid var(--ink-border);
  overflow-x: auto;
  scrollbar-width: none;
}
.ws-subtabs::-webkit-scrollbar {
  display: none;
}
.ws-subtab {
  position: relative;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  min-height: 42px;
  padding: 6px 2px 10px;
  border: 0;
  background: transparent;
  color: var(--text-secondary);
  font: inherit;
  font-size: 14px;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
  transition: color 140ms ease;
}
.ws-subtab:hover {
  color: var(--text-main);
}
.ws-subtab.active {
  color: var(--text-main);
  font-weight: 700;
}
.ws-subtab.active::after {
  content: "";
  position: absolute;
  left: 50%;
  bottom: 0;
  transform: translateX(-50%);
  width: 22px;
  height: 3px;
  border-radius: 999px;
  background: var(--accent);
}
.ws-tab-short {
  display: none;
}

.ws-stage {
  flex: 1;
  min-height: 0;
  min-width: 0;
  overflow: hidden;
  padding: 12px clamp(12px, 2.5vw, 24px) 16px;
}

@media (max-width: 768px) {
  .ws-top {
    gap: 6px;
    padding-inline: 8px 10px;
  }
  .ws-back-label {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip: rect(0, 0, 0, 0);
  }
  .ws-back-btn {
    width: 36px;
    padding: 0;
    justify-content: center;
  }
  .ws-mini-cover,
  .ws-type-pill,
  .ws-author {
    display: none;
  }
  .ws-book-copy h2 {
    font-size: 15.5px;
  }
  .ws-book-meta {
    font-size: 11px;
  }
  .ws-read-pill {
    min-height: 32px;
    padding: 4px 11px;
    font-size: 12px;
  }
  .ws-subtabs {
    display: grid;
    grid-template-columns: repeat(5, minmax(0, 1fr));
    gap: 0;
    padding: 0 4px;
    overflow-x: hidden;
  }
  .ws-subtab {
    padding: 6px 2px 9px;
    font-size: 13.5px;
  }
  .ws-tab-ico,
  .ws-tab-full {
    display: none;
  }
  .ws-tab-short {
    display: inline;
  }
  .ws-stage {
    overflow-y: auto;
    overscroll-behavior: contain;
    padding: 10px 12px max(18px, env(safe-area-inset-bottom, 0px));
  }
}
</style>
