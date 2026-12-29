<template>
  <div ref="viewRef" class="library-view">
    <!-- 顶部「上次读到 · 一键续读」轻质纸面横幅：一步直进阅读器 -->
    <section v-if="latestResume" class="resume-banner" aria-labelledby="resume-heading">
      <div class="resume-cover book-cloth" aria-hidden="true">
        <span class="book-cloth-title font-serif-tang">{{ latestResume.book.title }}</span>
        <img
          v-if="bookCoverSrc(latestResume.book)"
          :key="bookCoverSrc(latestResume.book)"
          :src="bookCoverSrc(latestResume.book)"
          alt=""
          @error="hideBrokenImg"
        />
      </div>
      <div class="resume-main">
        <div class="resume-eyebrow">
          <Bookmark :size="13" aria-hidden="true" />
          <span>上次读到 · 一键续读</span>
        </div>
        <h2 id="resume-heading" class="resume-title font-serif-tang">《{{ latestResume.book.title || getBookId(latestResume.book) }}》</h2>
        <p class="resume-pos">{{ latestResume.reading.position }}</p>
        <div class="resume-progress" aria-hidden="true">
          <div class="resume-progress-bar" :style="{ width: `${Math.max(4, Math.min(100, latestResume.reading.percent || 0))}%` }"></div>
        </div>
      </div>
      <div class="resume-actions">
        <button type="button" class="ms-btn ms-btn-primary" @click="openResumeDirect(latestResume)">
          <Play :size="15" aria-hidden="true" fill="currentColor" />
          <span>继续阅读</span>
        </button>
        <button type="button" class="ms-btn" @click="emit('open-workspace', getBookId(latestResume.book))">
          <BookOpen :size="15" aria-hidden="true" />
          <span>进入工作台</span>
        </button>
      </div>
    </section>

    <!-- 书库头部与筛选工具栏 -->
    <header class="lib-header">
      <div class="lib-title-group">
        <h1 class="font-serif-tang">书阁总目</h1>
        <span class="lib-count tabular-nums">共 {{ books.length }} 部</span>
      </div>
      <div class="lib-header-actions">
        <button
          type="button"
          class="ms-btn"
          :class="{ 'ms-btn-primary': !latestResume && books.length > 0 }"
          @click="emit('create-book')"
        >
          <Plus :size="15" aria-hidden="true" />
          <span>新建小说</span>
        </button>
      </div>
    </header>

    <!-- 筛选分段胶囊 + NFKC 搜索框 + 排序下拉 -->
    <div class="lib-controls">
      <div class="filter-tabs" role="tablist" aria-label="书库筛选">
        <button
          v-for="tab in filterTabs"
          :key="tab.id"
          type="button"
          role="tab"
          class="filter-tab"
          :aria-selected="filter === tab.id"
          :class="{ active: filter === tab.id }"
          @click="setFilter(tab.id)"
        >
          <Star v-if="tab.id === 'shelf'" :size="13" aria-hidden="true" />
          <span>{{ tab.label }}</span>
          <small class="tabular-nums">{{ tabCounts[tab.id] }}</small>
        </button>
      </div>

      <div class="search-sort-row">
        <form class="search-box" role="search" @submit.prevent="onSearchSubmit">
          <Search :size="16" class="search-ico" aria-hidden="true" />
          <input
            v-model="query"
            type="search"
            aria-label="检索书名、作者或题材"
            placeholder="检索书名、作者、题材或简介…"
          />
          <button v-if="query" type="button" class="search-clear" aria-label="清空检索" @click="clearSearch">
            <X :size="14" aria-hidden="true" />
          </button>
        </form>

        <div class="sort-wrap">
          <ThemeChoice v-model="sort" label="排序方式" :options="sortOptions" @change="persistPrefs" />
        </div>
      </div>
    </div>

    <!-- 五态完备：6 格骨架屏 / Error 重试 / 空书库引导 / 无匹配 / 正常分页网格 -->
    <div v-if="loading && !books.length" class="skeleton-grid" role="status" aria-label="正在加载书库">
      <div v-for="i in 6" :key="i" class="skeleton-card">
        <div class="sk-cover"></div>
        <div class="sk-line wide"></div>
        <div class="sk-line short"></div>
      </div>
    </div>

    <section v-else-if="error && !books.length" class="state-box error" role="alert">
      <AlertCircle :size="28" aria-hidden="true" />
      <h2 class="font-serif-tang">书库目录暂时不可用</h2>
      <p>{{ error }}</p>
      <button type="button" class="ms-btn" @click="emit('refresh')">重新加载</button>
    </section>

    <section v-else-if="!books.length" class="state-box" aria-labelledby="empty-lib-title">
      <BookOpen :size="30" aria-hidden="true" />
      <h2 id="empty-lib-title" class="font-serif-tang">书阁尚未收录作品</h2>
      <p>创建你的第一部小说，建立设定集并开启本地三引擎 AI 创作与沉浸阅读。</p>
      <button type="button" class="ms-btn ms-btn-primary" @click="emit('create-book')">
        <Plus :size="15" aria-hidden="true" />
        <span>新建第一部小说</span>
      </button>
    </section>

    <section v-else-if="!filteredBooks.length" class="state-box">
      <Search :size="28" aria-hidden="true" />
      <h2 class="font-serif-tang">没有匹配的作品</h2>
      <p>更换搜索关键词或切换上方筛选分类查看全部书目。</p>
      <button type="button" class="ms-btn" @click="resetFilters">查看全部书目</button>
    </section>

    <template v-else>
      <p ref="resultStatusRef" class="result-meta tabular-nums" role="status" tabindex="-1">
        {{ query.trim() || filter !== "all" ? `共匹配 ${filteredBooks.length} 部` : `全部 ${filteredBooks.length} 部` }}，显示第 {{ pageStart + 1 }}–{{ pageStart + pageBooks.length }} 部
      </p>

      <ul class="book-grid" aria-label="小说书目列表">
        <li v-for="book in pageBooks" :key="getBookId(book)" class="book-item">
          <article class="book-card" :data-book-id="getBookId(book)">
            <button
              type="button"
              class="cover-trigger"
              :aria-label="`打开《${book.title || getBookId(book)}》工作台`"
              @click="emit('open-workspace', getBookId(book))"
            >
              <span class="book-cover book-cloth">
                <span class="book-cloth-title font-serif-tang" aria-hidden="true">{{ book.title || getBookId(book) }}</span>
                <img
                  v-if="bookCoverSrc(book)"
                  :key="bookCoverSrc(book)"
                  :src="bookCoverSrc(book)"
                  alt=""
                  loading="lazy"
                  decoding="async"
                  @error="hideBrokenImg"
                />
                <span v-if="book.is_pinned" class="badge-pin" title="已置顶">
                  <Pin :size="12" aria-hidden="true" />
                </span>
                <span v-if="book.active_task" class="badge-ai" :title="book.active_task.stage || 'AI 创作进行中'">
                  <Sparkles :size="11" aria-hidden="true" />
                  <span>{{ formatTaskStage(book.active_task) }}</span>
                </span>
                <span class="badge-type">{{ novelTypeLabel(book.novel_type || book.scale_type) }}</span>
              </span>
            </button>

            <div class="card-info">
              <button
                type="button"
                class="card-title-btn"
                @click="emit('open-workspace', getBookId(book))"
              >
                <strong class="card-title font-serif-tang">{{ book.title || getBookId(book) }}</strong>
              </button>

              <div class="card-stats tabular-nums">
                <span class="author-text">{{ book.author || "—" }}</span>
                <span>· {{ book.chapter_count || 0 }} 章</span>
                <span>· {{ formatWordCount(book.word_count) }}</span>
              </div>

              <div class="card-latest" :title="book.latest_chapter_title || '尚未发布正文章节'">
                {{ book.latest_chapter_title ? `最新：${book.latest_chapter_title}` : "尚未发布正文章节" }}
              </div>

              <div class="card-progress">
                <template v-if="readingInfo(book)?.resume">
                  <span class="progress-text">{{ readingInfo(book).position }}</span>
                </template>
                <span v-else class="progress-muted">{{ isBookCompleted(book) ? "已完结" : "连载中" }} · {{ formatRelativeTime(book.updated_at) }}</span>
              </div>

              <div class="card-actions">
                <button
                  type="button"
                  class="card-read-btn"
                  :disabled="!book.chapter_count"
                  @click="openBookDirectRead(book)"
                >
                  <Play :size="13" aria-hidden="true" />
                  <span>{{ readingInfo(book)?.resume ? "续读" : "阅读" }}</span>
                </button>
                <div class="card-icon-group">
                  <button
                    type="button"
                    class="icon-mini-btn"
                    :class="{ active: book.is_pinned }"
                    :aria-pressed="Boolean(book.is_pinned)"
                    :aria-label="book.is_pinned ? '取消置顶' : '置顶此书'"
                    :title="book.is_pinned ? '取消置顶' : '置顶'"
                    @click="emit('toggle-pin', book)"
                  >
                    <Pin :size="14" aria-hidden="true" />
                  </button>
                  <button
                    type="button"
                    class="icon-mini-btn"
                    :class="{ active: book.in_bookshelf }"
                    :aria-pressed="Boolean(book.in_bookshelf)"
                    :aria-label="book.in_bookshelf ? '移出书架' : '加入书架'"
                    :title="book.in_bookshelf ? '已在书架' : '加入书架'"
                    @click="emit('toggle-shelf', book)"
                  >
                    <Star :size="14" aria-hidden="true" :fill="book.in_bookshelf ? 'currentColor' : 'none'" />
                  </button>
                  <button
                    type="button"
                    class="icon-mini-btn"
                    aria-label="编辑作品资料"
                    title="编辑作品资料"
                    @click="emit('edit-book', book)"
                  >
                    <Pencil :size="14" aria-hidden="true" />
                  </button>
                </div>
              </div>
            </div>
          </article>
        </li>
      </ul>

      <nav v-if="pageCount > 1" class="pager" aria-label="书库分页">
        <button type="button" class="ms-btn" :disabled="page <= 1" @click="turnPage(-1)">
          <ChevronLeft :size="15" aria-hidden="true" />
          <span>上一页</span>
        </button>
        <span class="pager-num tabular-nums">第 {{ page }} / {{ pageCount }} 页</span>
        <button type="button" class="ms-btn" :disabled="page >= pageCount" @click="turnPage(1)">
          <span>下一页</span>
          <ChevronRight :size="15" aria-hidden="true" />
        </button>
      </nav>
    </template>
  </div>
</template>

<script setup>
import {
  AlertCircle,
  BookOpen,
  Bookmark,
  ChevronLeft,
  ChevronRight,
  Pencil,
  Pin,
  Play,
  Plus,
  Search,
  Sparkles,
  Star,
  X
} from "lucide-vue-next";
import { computed, nextTick, ref, watch } from "vue";
import { coverUrl } from "../utils/api.js";
import {
  filterAndSortBooks,
  findLatestResumeBook,
  formatRelativeTime,
  formatWordCount,
  getBookId,
  isBookCompleted,
  novelTypeLabel,
  resolveBookReading
} from "../utils/novelLibrary.js";
import { loadLibraryPrefs, saveLibraryPrefs } from "../utils/storageMigration.js";
import ThemeChoice from "./ThemeChoice.vue";

const PAGE_SIZE = 24;

const props = defineProps({
  books: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
  error: { type: String, default: "" }
});

const emit = defineEmits([
  "open-workspace",
  "open-reader",
  "create-book",
  "edit-book",
  "toggle-shelf",
  "toggle-pin",
  "refresh"
]);

const savedPrefs = loadLibraryPrefs();
const viewRef = ref(null);
const resultStatusRef = ref(null);
const filter = ref(savedPrefs.filter || "all");
const sort = ref(savedPrefs.sort || "recent_read");
const query = ref("");
const page = ref(1);

const filterTabs = [
  { id: "all", label: "全部" },
  { id: "shelf", label: "书架" },
  { id: "ongoing", label: "连载中" },
  { id: "completed", label: "已完结" }
];

const sortOptions = [
  { value: "recent_read", label: "按最近阅读" },
  { value: "updated", label: "按最近更新" },
  { value: "words", label: "按总字数" },
  { value: "title", label: "按书名排序" }
];

const tabCounts = computed(() => {
  const list = props.books || [];
  let shelf = 0;
  let ongoing = 0;
  let completed = 0;
  for (const b of list) {
    if (b?.in_bookshelf) shelf++;
    if (isBookCompleted(b)) completed++;
    else ongoing++;
  }
  return { all: list.length, shelf, ongoing, completed };
});

const latestResume = computed(() => findLatestResumeBook(props.books));

const filteredBooks = computed(() =>
  filterAndSortBooks(props.books, { filter: filter.value, query: query.value, sort: sort.value })
);

const pageCount = computed(() => Math.max(1, Math.ceil(filteredBooks.value.length / PAGE_SIZE)));
const pageStart = computed(() => (page.value - 1) * PAGE_SIZE);
const pageBooks = computed(() => filteredBooks.value.slice(pageStart.value, pageStart.value + PAGE_SIZE));

watch(query, () => {
  page.value = 1;
});

watch(
  pageCount,
  (count) => {
    if (page.value > count) page.value = count;
  },
  { immediate: true }
);

function persistPrefs() {
  const cur = loadLibraryPrefs();
  saveLibraryPrefs({ ...cur, filter: filter.value, sort: sort.value });
}

function setFilter(next) {
  filter.value = next;
  page.value = 1;
  persistPrefs();
}

function onSearchSubmit() {
  page.value = 1;
}

function clearSearch() {
  query.value = "";
  page.value = 1;
}

function resetFilters() {
  filter.value = "all";
  query.value = "";
  page.value = 1;
  persistPrefs();
}

async function turnPage(delta) {
  page.value = Math.max(1, Math.min(pageCount.value, page.value + delta));
  await nextTick();
  if (viewRef.value) viewRef.value.scrollTop = 0;
  resultStatusRef.value?.focus({ preventScroll: true });
}

function bookCoverSrc(book) {
  if (!book) return "";
  if (book.cover_url) return book.cover_url;
  return coverUrl(getBookId(book), book.cover_version || 0, "thumb");
}

/** 封面裂图时仅置 hidden，不改 src 防止死循环 */
function hideBrokenImg(ev) {
  if (ev?.currentTarget) ev.currentTarget.hidden = true;
}

function readingInfo(book) {
  return resolveBookReading(book);
}

function formatTaskStage(task) {
  if (!task) return "";
  if (typeof task.progress === "number" && task.progress > 0 && task.progress <= 100) {
    return `AI ${Math.round(task.progress)}%`;
  }
  return task.stage ? String(task.stage).slice(0, 8) : "创作中";
}

function openResumeDirect(entry) {
  if (!entry?.book) return;
  emit("open-reader", {
    bookId: getBookId(entry.book),
    relPath: entry.reading?.relPath || ""
  });
}

function openBookDirectRead(book) {
  const info = resolveBookReading(book);
  emit("open-reader", {
    bookId: getBookId(book),
    relPath: info?.relPath || ""
  });
}
</script>

<style scoped>
.library-view {
  height: 100%;
  min-width: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 20px clamp(14px, 3vw, 36px) 36px;
  display: flex;
  flex-direction: column;
  gap: 16px;
  background: var(--bg-deep);
}

/* 顶部上次读到 · 轻质纸面横幅 */
.resume-banner {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 14px 18px;
  border-radius: var(--radius-lg);
  border: 1px solid var(--ink-border);
  background: var(--bg-card);
  box-shadow: 0 2px 10px rgba(31, 27, 22, 0.04);
}
.resume-cover {
  width: 56px;
  aspect-ratio: 3 / 4;
  flex-shrink: 0;
}
.resume-cover .book-cloth-title {
  font-size: 11px;
  padding: 4px 2px;
}
.resume-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.resume-eyebrow {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  font-weight: 600;
  color: var(--accent);
}
.resume-title {
  font-size: 18px;
  color: var(--text-main);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.resume-pos {
  font-size: 13px;
  color: var(--text-secondary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.resume-progress {
  margin-top: 4px;
  height: 5px;
  max-width: 320px;
  border-radius: 999px;
  background: var(--bg-elevated);
  overflow: hidden;
}
.resume-progress-bar {
  height: 100%;
  background: var(--accent);
  border-radius: 999px;
}
.resume-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.lib-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--ink-border);
}
.lib-title-group {
  display: flex;
  align-items: baseline;
  gap: 10px;
  min-width: 0;
}
.lib-title-group h1 {
  font-size: clamp(22px, 2.4vw, 26px);
  color: var(--text-main);
  letter-spacing: 0.04em;
}
.lib-count {
  font-size: 13px;
  color: var(--text-muted);
}

.lib-controls {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
}
.filter-tabs {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 8px;
}
.filter-tab {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-height: 36px;
  padding: 5px 14px;
  border-radius: 999px;
  border: 1px solid var(--ink-border);
  background: var(--bg-card);
  color: var(--text-secondary);
  font: inherit;
  font-size: 13px;
  cursor: pointer;
  transition: border-color 150ms ease, background-color 150ms ease, color 150ms ease;
}
.filter-tab:hover {
  border-color: var(--border-strong);
  color: var(--text-main);
}
.filter-tab small {
  color: var(--text-muted);
  font-size: 11.5px;
}
.filter-tab.active {
  background: var(--accent-soft);
  border-color: rgba(214, 75, 50, 0.35);
  color: var(--accent);
  font-weight: 600;
}
.filter-tab.active small {
  color: var(--accent);
}

.search-sort-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex: 1;
  justify-content: flex-end;
  min-width: 240px;
}
.search-box {
  display: flex;
  align-items: center;
  gap: 8px;
  flex: 1;
  max-width: 340px;
  min-width: 0;
  min-height: 38px;
  padding: 0 12px;
  border-radius: var(--radius-md);
  border: 1px solid var(--border-strong);
  background: var(--bg-card);
  transition: border-color 150ms ease;
}
.search-box:focus-within {
  border-color: var(--accent);
}
.search-ico {
  flex-shrink: 0;
  color: var(--text-muted);
}
.search-box input {
  flex: 1;
  min-width: 0;
  height: 36px;
  border: 0;
  background: transparent;
  color: var(--text-main);
  font: inherit;
  font-size: 14px;
  outline: none;
}
.search-box input::placeholder {
  color: var(--text-dim);
}
.search-clear {
  border: 0;
  background: transparent;
  color: var(--text-muted);
  cursor: pointer;
  display: grid;
  place-items: center;
  width: 28px;
  height: 28px;
  border-radius: 6px;
}
.search-clear:hover {
  background: var(--bg-elevated);
  color: var(--text-main);
}
.sort-wrap {
  width: 148px;
  flex-shrink: 0;
}
.sort-wrap :deep(.tm-choice-trigger) {
  min-height: 38px;
  padding: 6px 10px;
  font-size: 13px;
}

.result-meta {
  font-size: 12.5px;
  color: var(--text-muted);
}

/* 24 本/页纯洁单层纸面书卡网格（严禁卡片套卡片） */
.book-grid {
  list-style: none;
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(176px, 1fr));
  gap: 20px 16px;
}
.book-item {
  min-width: 0;
}
.book-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
  padding: 12px;
  border-radius: var(--radius-md);
  border: 1px solid var(--ink-border);
  background: var(--bg-card);
  transition: border-color 150ms ease, box-shadow 150ms ease;
}
.book-card:hover {
  border-color: var(--border-strong);
  box-shadow: 0 4px 14px rgba(31, 27, 22, 0.06);
}
.cover-trigger {
  display: block;
  width: 100%;
  border: 0;
  padding: 0;
  background: none;
  cursor: pointer;
}
.book-cover {
  width: 100%;
  aspect-ratio: 3 / 4;
  transition: border-color 160ms ease;
}
.cover-trigger:hover .book-cover {
  border-color: var(--gold);
}
.badge-pin {
  position: absolute;
  top: 8px;
  left: 8px;
  z-index: 2;
  display: grid;
  place-items: center;
  width: 24px;
  height: 24px;
  border-radius: 6px;
  background: rgba(255, 255, 255, 0.94);
  border: 1px solid var(--gold);
  color: var(--gold-bright);
  box-shadow: 0 2px 6px rgba(31, 27, 22, 0.12);
}
.badge-ai {
  position: absolute;
  top: 8px;
  right: 8px;
  z-index: 2;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 8px;
  border-radius: 999px;
  background: var(--status-ok-bg);
  border: 1px solid rgba(30, 126, 76, 0.35);
  color: var(--status-ok);
  font-size: 11px;
  font-weight: 600;
}
.badge-type {
  position: absolute;
  right: 6px;
  bottom: 6px;
  z-index: 2;
  padding: 2px 7px;
  border-radius: 5px;
  background: rgba(251, 249, 245, 0.92);
  border: 1px solid rgba(208, 201, 186, 0.7);
  color: var(--text-main);
  font-size: 11px;
  font-weight: 500;
}

.card-info {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}
.card-title-btn {
  border: 0;
  padding: 0;
  background: none;
  text-align: left;
  cursor: pointer;
  min-width: 0;
}
.card-title {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  font-size: 15.5px;
  line-height: 1.4;
  color: var(--text-main);
}
.card-title-btn:hover .card-title {
  color: var(--accent);
}
.card-stats {
  display: block;
  font-size: 12px;
  color: var(--text-muted);
  min-width: 0;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.card-stats span + span {
  margin-left: 4px;
}
.author-text {
  display: inline;
}
.card-latest {
  font-size: 12px;
  color: var(--text-secondary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.card-progress {
  font-size: 11.5px;
  min-height: 17px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.progress-text {
  color: var(--accent);
  font-weight: 500;
}
.progress-muted {
  color: var(--text-dim);
}
.card-actions {
  margin-top: 6px;
  padding-top: 8px;
  border-top: 1px solid var(--ink-border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}
.card-read-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  min-height: 36px;
  padding: 5px 10px;
  border-radius: 7px;
  border: 1px solid rgba(214, 75, 50, 0.32);
  background: var(--accent-soft);
  color: var(--accent);
  font: inherit;
  font-size: 12.5px;
  font-weight: 600;
  cursor: pointer;
  white-space: nowrap;
  transition: background-color 150ms ease, border-color 150ms ease;
}
.card-read-btn:hover:not(:disabled) {
  border-color: var(--accent);
  background: rgba(214, 75, 50, 0.14);
}
.card-read-btn:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}
.card-icon-group {
  display: inline-flex;
  align-items: center;
  gap: 2px;
}
.icon-mini-btn {
  display: grid;
  place-items: center;
  width: 36px;
  height: 36px;
  border-radius: 7px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--text-muted);
  cursor: pointer;
  transition: border-color 150ms ease, background-color 150ms ease, color 150ms ease;
}
.icon-mini-btn:hover {
  border-color: var(--ink-border);
  background: var(--bg-elevated);
  color: var(--text-main);
}
.icon-mini-btn.active {
  color: var(--gold-bright);
  border-color: rgba(184, 134, 45, 0.35);
  background: var(--gold-soft);
}

.pager {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 14px;
  margin-top: 12px;
}
.pager-num {
  font-size: 13px;
  color: var(--text-secondary);
}

.state-box {
  padding: clamp(28px, 6vw, 56px) 20px;
  text-align: center;
  border-radius: var(--radius-lg);
  border: 1px dashed var(--border-strong);
  background: var(--bg-card);
  color: var(--gold-bright);
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
}
.state-box h2 {
  font-size: 18px;
  color: var(--text-main);
}
.state-box p {
  font-size: 13.5px;
  color: var(--text-secondary);
  max-width: 440px;
  line-height: 1.6;
}
.state-box.error {
  color: var(--status-danger);
  border-color: rgba(197, 48, 48, 0.35);
  background: var(--status-danger-bg);
}

.skeleton-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(176px, 1fr));
  gap: 20px 16px;
}
.skeleton-card {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px;
  border-radius: var(--radius-md);
  border: 1px solid var(--ink-border);
  background: var(--bg-card);
}
.sk-cover {
  width: 100%;
  aspect-ratio: 3 / 4;
  border-radius: 6px;
  background: var(--bg-elevated);
}
.sk-line {
  height: 14px;
  border-radius: 4px;
  background: var(--bg-elevated);
}
.sk-line.wide {
  width: 82%;
}
.sk-line.short {
  width: 52%;
}

@media (max-width: 768px) {
  .library-view {
    padding: 12px 12px 24px;
    gap: 12px;
  }
  .resume-banner {
    flex-wrap: wrap;
    padding: 12px;
    gap: 10px;
  }
  .resume-actions {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    width: 100%;
    gap: 8px;
  }
  .lib-controls {
    flex-direction: column;
    align-items: stretch;
    gap: 10px;
  }
  .filter-tabs {
    width: 100%;
  }
  .filter-tab {
    min-height: 44px;
  }
  .search-sort-row {
    flex: none;
    width: 100%;
    min-width: 0;
    flex-direction: column;
    align-items: stretch;
    gap: 8px;
  }
  .sort-wrap {
    width: 100%;
  }
  .sort-wrap :deep(.tm-choice-trigger) {
    min-height: 44px;
    font-size: 16px;
  }
  .search-box {
    max-width: none;
    min-height: 44px;
  }
  .search-box input {
    font-size: 16px;
    height: 42px;
  }
  .search-clear {
    width: 44px;
    height: 44px;
  }
  .book-grid,
  .skeleton-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 12px 10px;
  }
  .book-card {
    padding: 10px;
  }
  .card-actions {
    flex-wrap: wrap;
  }
  .card-read-btn {
    flex: 1 1 100%;
    min-height: 44px;
  }
  .card-icon-group {
    width: 100%;
    justify-content: space-between;
  }
  .icon-mini-btn {
    width: 44px;
    height: 44px;
  }
}
</style>
