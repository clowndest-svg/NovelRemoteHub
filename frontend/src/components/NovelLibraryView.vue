<template>
  <div class="fq-library-shell">
    <!-- 番茄小说原生纯白顶栏（标题 + 视图切换 + 新建 + 丸形搜索条） -->
    <header class="fq-header">
      <div class="fq-header-top">
        <div class="fq-title-wrap">
          <h1 class="fq-title">书架<span class="sr-only">书阁总目</span></h1>
          <span class="fq-total tabular-nums">{{ books.length }}本</span>
        </div>

        <div class="fq-header-ops">
          <button
            type="button"
            class="fq-icon-btn"
            :aria-label="viewMode === 'grid' ? '切换列表视图' : '切换书墙宫格视图'"
            :title="viewMode === 'grid' ? '切换列表视图' : '切换书墙宫格视图'"
            @click="toggleViewMode"
          >
            <List v-if="viewMode === 'grid'" :size="19" aria-hidden="true" />
            <LayoutGrid v-else :size="19" aria-hidden="true" />
          </button>
          <button
            type="button"
            class="fq-new-pill"
            aria-label="新建小说"
            @click="emit('create-book')"
          >
            <Plus :size="16" aria-hidden="true" />
            <span>新建小说</span>
          </button>
        </div>
      </div>

      <!-- 番茄小说标志性圆丸搜索栏 + 轻筛选下划线 -->
      <div class="fq-search-row">
        <form class="fq-search-pill" role="search" @submit.prevent="onSearchSubmit">
          <Search :size="15" class="fq-search-ico" aria-hidden="true" />
          <input
            v-model="query"
            type="search"
            aria-label="检索书名、作者或题材"
            placeholder="搜索书架作品、作者或题材"
          />
          <button v-if="query" type="button" class="fq-search-clear" aria-label="清空检索" @click="clearSearch">
            <X :size="13" aria-hidden="true" />
          </button>
        </form>
        <div class="fq-sort-box">
          <ThemeChoice v-model="sort" label="排序方式" :options="sortOptions" @change="persistPrefs" />
        </div>
      </div>

      <div class="fq-filter-bar" role="tablist" aria-label="书架筛选">
        <button
          v-for="tab in filterTabs"
          :key="tab.id"
          type="button"
          role="tab"
          class="fq-filter-tab"
          :aria-selected="filter === tab.id"
          :class="{ active: filter === tab.id }"
          @click="setFilter(tab.id)"
        >
          <span>{{ tab.label }}</span>
          <small class="tabular-nums">{{ tabCounts[tab.id] }}</small>
        </button>
      </div>
    </header>

    <!-- 单一书架滚动舞台 -->
    <div ref="viewRef" class="fq-scroll-stage">
      <!-- 番茄风「最近在读」轻盈暖橙胶囊条（唯一 Primary 按钮：继续阅读） -->
      <section v-if="latestResume" class="fq-resume-strip" aria-labelledby="resume-heading">
        <div class="fq-resume-left">
          <span class="fq-resume-cover book-cloth" :data-tone="coverTone(latestResume.book)" aria-hidden="true">
            <span class="book-cloth-title">{{ latestResume.book.title }}</span>
            <img
              v-if="bookCoverSrc(latestResume.book)"
              :key="bookCoverSrc(latestResume.book)"
              :src="bookCoverSrc(latestResume.book)"
              alt=""
              @error="hideBrokenImg"
            />
          </span>
          <span class="fq-resume-copy">
            <span class="fq-resume-tag">
              <Bookmark :size="11" aria-hidden="true" />
              <span>最近在读</span>
            </span>
            <strong id="resume-heading" class="fq-resume-title">《{{ latestResume.book.title || getBookId(latestResume.book) }}》</strong>
            <span class="fq-resume-pos">{{ latestResume.reading.position }}</span>
            <span class="fq-resume-track" aria-hidden="true">
              <span class="fq-resume-fill" :style="{ width: `${Math.max(4, Math.min(100, latestResume.reading.percent || 0))}%` }"></span>
            </span>
          </span>
        </div>
        <div class="fq-resume-ops">
          <button type="button" class="ms-btn ms-btn-primary fq-resume-cta" @click="openResumeDirect(latestResume)">
            <Play :size="13" aria-hidden="true" fill="currentColor" />
            <span>继续阅读</span>
          </button>
          <button type="button" class="fq-resume-sub" @click="emit('open-workspace', getBookId(latestResume.book))">
            <span>进入工作台</span>
          </button>
        </div>
      </section>

      <!-- 五态完备：骨架屏 / 错误重试 / 空书架 / 无搜索结果 / 番茄3列书墙与列表视图 -->
      <div v-if="loading && !books.length" class="fq-skeleton-grid" role="status" aria-label="正在加载书架">
        <div v-for="i in 6" :key="i" class="fq-sk-tile">
          <div class="fq-sk-cover"></div>
          <div class="fq-sk-line"></div>
          <div class="fq-sk-line short"></div>
        </div>
      </div>

      <section v-else-if="error && !books.length" class="fq-state-box error" role="alert">
        <AlertCircle :size="28" aria-hidden="true" />
        <h2>书架目录暂时不可用</h2>
        <p>{{ error }}</p>
        <button type="button" class="ms-btn" @click="emit('refresh')">重新加载</button>
      </section>

      <section v-else-if="!books.length" class="fq-state-box" aria-labelledby="empty-lib-title">
        <BookOpen :size="32" aria-hidden="true" />
        <h2 id="empty-lib-title">书架空空如也</h2>
        <p>新建你的第一部小说，建立设定集并开启沉浸阅读与 AI 创作。</p>
        <button type="button" class="ms-btn ms-btn-primary" @click="emit('create-book')">
          <Plus :size="15" aria-hidden="true" />
          <span>新建第一部小说</span>
        </button>
      </section>

      <section v-else-if="!filteredBooks.length" class="fq-state-box">
        <Search :size="28" aria-hidden="true" />
        <h2>没有找到匹配作品</h2>
        <p>换个关键词或切换上方分类看看。</p>
        <button type="button" class="ms-btn" @click="resetFilters">查看全部书目</button>
      </section>

      <template v-else>
        <p ref="resultStatusRef" class="fq-result-meta tabular-nums" role="status" tabindex="-1">
          {{ query.trim() || filter !== "all" ? `找到 ${filteredBooks.length} 部` : `共 ${filteredBooks.length} 部作品` }}
          <span v-if="pageCount > 1">· 第 {{ pageStart + 1 }}–{{ pageStart + pageBooks.length }} 部</span>
        </p>

        <!-- 视图 A：番茄小说经典 3 列拟真书墙宫格（默认） -->
        <ul v-if="viewMode === 'grid'" class="fq-grid" aria-label="书架作品宫格">
          <li v-for="book in pageBooks" :key="getBookId(book)" class="fq-grid-item">
            <article class="fq-tile" :data-book-id="getBookId(book)">
              <div class="fq-cover-wrap">
                <button
                  type="button"
                  class="fq-cover-btn"
                  :aria-label="`打开《${book.title || getBookId(book)}》`"
                  @click="emit('open-workspace', getBookId(book))"
                >
                  <span class="fq-cover book-cloth" :data-tone="coverTone(book)">
                    <span class="book-cloth-title" aria-hidden="true">{{ book.title || getBookId(book) }}</span>
                    <img
                      v-if="bookCoverSrc(book)"
                      :key="bookCoverSrc(book)"
                      :src="bookCoverSrc(book)"
                      alt=""
                      loading="lazy"
                      decoding="async"
                      @error="hideBrokenImg"
                    />
                    <span v-if="book.active_task" class="fq-tag-ai" :title="book.active_task.stage || 'AI 创作进行中'">
                      <Sparkles :size="10" aria-hidden="true" />
                      <span>{{ formatTaskStage(book.active_task) }}</span>
                    </span>
                    <span v-else-if="isBookCompleted(book)" class="fq-tag-status done">完结</span>
                  </span>
                </button>
                <button
                  type="button"
                  class="fq-tile-more"
                  :aria-label="`更多操作：${book.title || getBookId(book)}`"
                  @click.stop="openActionSheet(book)"
                >
                  <MoreHorizontal :size="14" aria-hidden="true" />
                </button>
              </div>

              <button
                type="button"
                class="fq-tile-title-btn"
                @click="emit('open-workspace', getBookId(book))"
              >
                <strong class="fq-tile-title"><span v-if="book.is_pinned" class="fq-pin-inline">置顶</span>{{ book.title || getBookId(book) }}</strong>
              </button>

              <div class="fq-tile-sub tabular-nums">
                <span v-if="readingInfo(book)?.resume" class="fq-tile-prog">{{ readingInfo(book).shortPos }}</span>
                <span v-else>{{ book.chapter_count || 0 }}章 · {{ formatWordCount(book.word_count) }}</span>
              </div>
            </article>
          </li>

          <!-- 番茄书架经典末尾虚线「+ 新建作品」格 -->
          <li v-if="page === pageCount" class="fq-grid-item">
            <button type="button" class="fq-add-slot" @click="emit('create-book')">
              <span class="fq-add-box">
                <Plus :size="24" aria-hidden="true" />
                <span>新建作品</span>
              </span>
            </button>
          </li>
        </ul>

        <!-- 视图 B：番茄书架经典清爽列表模式 -->
        <ul v-else class="fq-list" aria-label="书架作品列表">
          <li v-for="book in pageBooks" :key="getBookId(book)" class="fq-list-item">
            <article class="fq-list-card" :data-book-id="getBookId(book)">
              <button
                type="button"
                class="fq-list-cover-btn"
                :aria-label="`打开《${book.title || getBookId(book)}》`"
                @click="emit('open-workspace', getBookId(book))"
              >
                <span class="fq-list-cover book-cloth">
                  <span class="book-cloth-title" aria-hidden="true">{{ book.title || getBookId(book) }}</span>
                  <img
                    v-if="bookCoverSrc(book)"
                    :key="bookCoverSrc(book)"
                    :src="bookCoverSrc(book)"
                    alt=""
                    loading="lazy"
                    decoding="async"
                    @error="hideBrokenImg"
                  />
                  <span v-if="book.is_pinned" class="fq-tag-pin">置顶</span>
                </span>
              </button>

              <div class="fq-list-body">
                <div class="fq-list-top">
                  <button type="button" class="fq-list-title-btn" @click="emit('open-workspace', getBookId(book))">
                    <strong>{{ book.title || getBookId(book) }}</strong>
                  </button>
                  <span v-if="book.active_task" class="fq-inline-ai">{{ formatTaskStage(book.active_task) }}</span>
                  <button
                    type="button"
                    class="fq-list-more"
                    :aria-label="`更多操作：${book.title || getBookId(book)}`"
                    @click.stop="openActionSheet(book)"
                  >
                    <MoreHorizontal :size="16" aria-hidden="true" />
                  </button>
                </div>

                <div class="fq-list-meta tabular-nums">
                  <span>{{ book.author || "—" }}</span>
                  <span>· {{ book.chapter_count || 0 }} 章</span>
                  <span>· {{ formatWordCount(book.word_count) }}</span>
                  <span>· {{ novelTypeLabel(book.novel_type || book.scale_type) }}</span>
                </div>

                <div class="fq-list-latest">
                  {{ book.latest_chapter_title ? `更新至：${book.latest_chapter_title}` : "尚未发布正文章节" }}
                </div>

                <div class="fq-list-foot">
                  <span class="fq-list-prog">
                    {{ readingInfo(book)?.resume ? readingInfo(book).position : `${isBookCompleted(book) ? "已完结" : "连载中"} · ${formatRelativeTime(book.updated_at)}` }}
                  </span>
                  <button
                    type="button"
                    class="fq-list-read-btn"
                    :disabled="!book.chapter_count"
                    @click="openBookDirectRead(book)"
                  >
                    {{ readingInfo(book)?.resume ? "继续阅读" : "阅读" }}
                  </button>
                </div>
              </div>
            </article>
          </li>
        </ul>

        <nav v-if="pageCount > 1" class="fq-pager" aria-label="书架分页">
          <button type="button" class="ms-btn" :disabled="page <= 1" @click="turnPage(-1)">
            <ChevronLeft :size="15" aria-hidden="true" />
            <span>上一页</span>
          </button>
          <span class="fq-pager-num tabular-nums">第 {{ page }} / {{ pageCount }} 页</span>
          <button type="button" class="ms-btn" :disabled="page >= pageCount" @click="turnPage(1)">
            <span>下一页</span>
            <ChevronRight :size="15" aria-hidden="true" />
          </button>
        </nav>
      </template>
    </div>

    <!-- 番茄原生单书底部操作弹层（Bottom Action Sheet，支持轻触遮罩关闭） -->
    <dialog
      ref="sheetDialogRef"
      class="ms-dialog fq-sheet-dialog"
      aria-labelledby="sheet-book-title"
      @click.self="closeActionSheet"
      @cancel.prevent="closeActionSheet"
    >
      <div v-if="sheetBook" class="ms-dialog-shell">
        <header class="ms-dialog-head">
          <div class="sheet-book-head">
            <span class="sheet-mini-cover book-cloth" aria-hidden="true">
              <span class="book-cloth-title">{{ sheetBook.title || getBookId(sheetBook) }}</span>
              <img
                v-if="bookCoverSrc(sheetBook)"
                :key="bookCoverSrc(sheetBook)"
                :src="bookCoverSrc(sheetBook)"
                alt=""
                @error="hideBrokenImg"
              />
            </span>
            <div class="sheet-book-copy">
              <h2 id="sheet-book-title">{{ sheetBook.title || getBookId(sheetBook) }}</h2>
              <p class="tabular-nums">{{ sheetBook.author || "—" }} · {{ sheetBook.chapter_count || 0 }} 章 · {{ formatWordCount(sheetBook.word_count) }}</p>
            </div>
          </div>
          <button type="button" class="tm-dialog-close" aria-label="关闭操作菜单" @click="closeActionSheet">
            <X :size="16" aria-hidden="true" />
          </button>
        </header>

        <div class="ms-dialog-body sheet-actions-body">
          <button
            type="button"
            class="sheet-action-primary"
            :disabled="!sheetBook.chapter_count"
            @click="sheetOpenRead"
          >
            <Play :size="17" aria-hidden="true" fill="currentColor" />
            <span>{{ readingInfo(sheetBook)?.resume ? "继续阅读" : "开始阅读" }}</span>
          </button>

          <div class="sheet-action-group">
            <button type="button" class="sheet-action-item" @click="sheetOpenWorkspace">
              <BookOpen :size="17" aria-hidden="true" />
              <span class="sheet-item-copy">
                <strong>进入作品工作台</strong>
                <small>目录 · 写作 · AI</small>
              </span>
            </button>
            <button type="button" class="sheet-action-item" @click="sheetTogglePin">
              <Pin :size="17" aria-hidden="true" />
              <span>{{ sheetBook.is_pinned ? "取消书架置顶" : "置顶到书架最前" }}</span>
            </button>
            <button type="button" class="sheet-action-item" @click="sheetEditBook">
              <Pencil :size="17" aria-hidden="true" />
              <span>编辑作品资料与封面</span>
            </button>
            <button
              type="button"
              class="sheet-action-item"
              :class="{ danger: sheetBook.in_bookshelf }"
              @click="sheetToggleShelf"
            >
              <Star :size="17" aria-hidden="true" :fill="sheetBook.in_bookshelf ? 'currentColor' : 'none'" />
              <span>{{ sheetBook.in_bookshelf ? "移出书架收藏" : "加入书架收藏" }}</span>
            </button>
          </div>
        </div>
      </div>
    </dialog>
  </div>
</template>

<script setup>
import {
  AlertCircle,
  BookOpen,
  Bookmark,
  ChevronLeft,
  ChevronRight,
  LayoutGrid,
  List,
  MoreHorizontal,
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
const sheetDialogRef = ref(null);
const sheetBook = ref(null);
const filter = ref(savedPrefs.filter || "all");
const sort = ref(savedPrefs.sort || "recent_read");
const viewMode = ref(savedPrefs.viewMode === "list" ? "list" : "grid");
const query = ref("");
const page = ref(1);

const filterTabs = [
  { id: "all", label: "全部" },
  { id: "shelf", label: "书架" },
  { id: "ongoing", label: "连载中" },
  { id: "completed", label: "已完结" }
];

const sortOptions = [
  { value: "recent_read", label: "最近阅读" },
  { value: "updated", label: "最近更新" },
  { value: "words", label: "按总字数" },
  { value: "title", label: "按书名" }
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
  saveLibraryPrefs({ ...cur, filter: filter.value, sort: sort.value, viewMode: viewMode.value });
}

function toggleViewMode() {
  viewMode.value = viewMode.value === "grid" ? "list" : "grid";
  persistPrefs();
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

function coverTone(book) {
  const key = getBookId(book) || String(book?.title || "");
  let h = 0;
  for (let i = 0; i < key.length; i++) h = (h * 31 + key.charCodeAt(i)) >>> 0;
  return String(h % 6);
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
  const info = resolveBookReading(book);
  if (!info) return null;
  const pct = Number(info.percent) || 0;
  const shortPos = info.resume
    ? pct > 0
      ? `读至 ${Math.round(pct)}% · ${book.chapter_count || 0}章`
      : `在读 · ${book.chapter_count || 0}章`
    : "";
  return { ...info, shortPos };
}

function formatTaskStage(task) {
  if (!task) return "";
  if (typeof task.progress === "number" && task.progress > 0 && task.progress <= 100) {
    return `AI ${Math.round(task.progress)}%`;
  }
  return task.stage ? String(task.stage).slice(0, 6) : "创作中";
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

async function openActionSheet(book) {
  sheetBook.value = book;
  await nextTick();
  const dlg = sheetDialogRef.value;
  if (dlg && !dlg.open) dlg.showModal?.();
}

function closeActionSheet() {
  const dlg = sheetDialogRef.value;
  if (dlg?.open) dlg.close?.();
  sheetBook.value = null;
}

function sheetOpenRead() {
  const b = sheetBook.value;
  closeActionSheet();
  if (b) openBookDirectRead(b);
}
function sheetOpenWorkspace() {
  const b = sheetBook.value;
  closeActionSheet();
  if (b) emit("open-workspace", getBookId(b));
}
function sheetTogglePin() {
  const b = sheetBook.value;
  closeActionSheet();
  if (b) emit("toggle-pin", b);
}
function sheetToggleShelf() {
  const b = sheetBook.value;
  closeActionSheet();
  if (b) emit("toggle-shelf", b);
}
function sheetEditBook() {
  const b = sheetBook.value;
  closeActionSheet();
  if (b) emit("edit-book", b);
}
</script>

<style scoped>
.fq-library-shell {
  height: 100%;
  min-width: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: var(--bg-deep);
}

/* 纯白通透番茄小说 App 书架顶部区域 */
.fq-header {
  flex-shrink: 0;
  background: var(--bg-panel);
  padding: max(8px, env(safe-area-inset-top, 0px)) clamp(14px, 3vw, 32px) 0;
  border-bottom: 1px solid var(--ink-border);
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.fq-header-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  min-height: 40px;
}
.fq-title-wrap {
  display: flex;
  align-items: baseline;
  gap: 8px;
}
.fq-title {
  font-size: 22px;
  font-weight: 800;
  color: var(--text-main);
  letter-spacing: -0.01em;
}
.fq-total {
  font-size: 12.5px;
  color: var(--text-muted);
}
.fq-header-ops {
  display: flex;
  align-items: center;
  gap: 6px;
}
.fq-icon-btn {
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
.fq-icon-btn:hover {
  background: var(--bg-elevated);
}
.fq-new-pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  min-height: 34px;
  padding: 5px 12px;
  border: 0;
  border-radius: 999px;
  background: var(--accent-soft);
  color: var(--accent);
  font: inherit;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}
.fq-new-pill:hover {
  background: rgba(255, 95, 0, 0.14);
}

.fq-search-row {
  display: flex;
  align-items: center;
  gap: 8px;
}
.fq-search-pill {
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 8px;
  height: 38px;
  padding: 0 12px;
  border-radius: 999px;
  background: var(--bg-elevated);
}
.fq-search-pill:focus-within {
  background: #ECEEF2;
}
.fq-search-ico {
  flex-shrink: 0;
  color: var(--text-muted);
}
.fq-search-pill input {
  flex: 1;
  min-width: 0;
  height: 100%;
  border: 0;
  outline: none;
  background: transparent;
  color: var(--text-main);
  font: inherit;
  font-size: 14px;
}
.fq-search-pill input::placeholder {
  color: var(--text-muted);
}
.fq-search-clear {
  position: relative;
  flex-shrink: 0;
  width: 24px;
  height: 24px;
  border: 0;
  border-radius: 999px;
  background: rgba(0, 0, 0, 0.08);
  color: var(--text-secondary);
  display: grid;
  place-items: center;
  cursor: pointer;
}
.fq-search-clear::after {
  content: "";
  position: absolute;
  inset: -8px;
}
.fq-sort-box {
  width: 112px;
  flex-shrink: 0;
}
.fq-sort-box :deep(.tm-choice-trigger) {
  min-height: 38px;
  padding: 6px 10px;
  border-radius: 999px;
  font-size: 12.5px;
  background: var(--bg-elevated);
}

/* 番茄经典下划线轻筛选 Tab 条 */
.fq-filter-bar {
  display: flex;
  align-items: center;
  gap: 20px;
  overflow-x: auto;
  scrollbar-width: none;
}
.fq-filter-bar::-webkit-scrollbar {
  display: none;
}
.fq-filter-tab {
  position: relative;
  display: inline-flex;
  align-items: baseline;
  gap: 4px;
  padding: 6px 2px 10px;
  border: 0;
  background: transparent;
  color: var(--text-secondary);
  font: inherit;
  font-size: 14px;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
}
.fq-filter-tab small {
  font-size: 11.5px;
  color: var(--text-muted);
}
.fq-filter-tab.active {
  color: var(--text-main);
  font-weight: 700;
}
.fq-filter-tab.active small {
  color: var(--accent);
}
.fq-filter-tab.active::after {
  content: "";
  position: absolute;
  left: 50%;
  bottom: 0;
  transform: translateX(-50%);
  width: 18px;
  height: 3px;
  border-radius: 999px;
  background: var(--accent);
}

/* 单一内容滚动区 */
.fq-scroll-stage {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  scroll-padding-bottom: 24px;
  padding: 14px clamp(14px, 3vw, 32px) 28px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.fq-scroll-stage > * {
  width: 100%;
  max-width: 1160px;
  margin-inline: auto;
}

/* 番茄风「最近在读」暖橙胶囊条 */
.fq-resume-strip {
  max-width: 1160px;
  margin-inline: auto;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  padding: 12px 16px;
  border-radius: 16px;
  background: linear-gradient(135deg, #FFF5EE 0%, #FFFFFF 68%);
  box-shadow: 0 2px 12px rgba(255, 95, 0, 0.06);
}
.fq-resume-left {
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 12px;
  color: inherit;
  text-align: left;
}
.fq-resume-cover {
  width: 44px;
  aspect-ratio: 3 / 4;
  flex-shrink: 0;
}
.fq-resume-cover .book-cloth-title {
  font-size: 9px;
  padding: 3px 2px;
}
.fq-resume-copy {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.fq-resume-tag {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11px;
  font-weight: 700;
  color: var(--accent);
}
.fq-resume-title {
  font-size: 15px;
  font-weight: 700;
  color: var(--text-main);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.fq-resume-pos {
  font-size: 12px;
  color: var(--text-secondary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.fq-resume-track {
  margin-top: 3px;
  height: 4px;
  max-width: 240px;
  border-radius: 999px;
  background: #EAECEF;
  overflow: hidden;
}
.fq-resume-fill {
  display: block;
  height: 100%;
  border-radius: 999px;
  background: var(--accent-grad);
}
.fq-resume-ops {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}
.fq-resume-cta {
  min-height: 36px;
  padding: 6px 14px;
  font-size: 13px;
}
.fq-resume-sub {
  min-height: 36px;
  padding: 6px 12px;
  border: 0;
  border-radius: 999px;
  background: rgba(0, 0, 0, 0.05);
  color: var(--text-secondary);
  font: inherit;
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
}
.fq-resume-sub:hover {
  background: rgba(0, 0, 0, 0.08);
  color: var(--text-main);
}

.fq-result-meta {
  font-size: 12px;
  color: var(--text-muted);
  outline: none;
}

/* ==================== 番茄小说 3 列拟真书墙宫格（桌面 5-6 列，手机 3 列） ==================== */
.fq-grid {
  list-style: none;
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(156px, 1fr));
  gap: 22px 20px;
}
.fq-grid-item {
  min-width: 0;
}
.fq-tile {
  display: flex;
  flex-direction: column;
  min-width: 0;
}
.fq-cover-wrap {
  position: relative;
  width: 100%;
}
.fq-cover-btn {
  display: block;
  width: 100%;
  padding: 0;
  border: 0;
  background: transparent;
  cursor: pointer;
}
.fq-cover-btn:active {
  transform: scale(0.97);
  transition: transform 120ms ease;
}
.fq-cover {
  width: 100%;
  aspect-ratio: 3 / 4;
}
.fq-tag-pin {
  position: absolute;
  top: 6px;
  left: 6px;
  z-index: 4;
  padding: 2px 6px;
  border-radius: 5px;
  background: rgba(26, 26, 26, 0.72);
  color: #FFFFFF;
  font-size: 10px;
  font-weight: 600;
  backdrop-filter: blur(4px);
}
.fq-tag-ai {
  position: absolute;
  top: 6px;
  right: 6px;
  z-index: 4;
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 2px 6px;
  border-radius: 5px;
  background: var(--accent);
  color: #FFFFFF;
  font-size: 10px;
  font-weight: 700;
}
.fq-tag-status {
  position: absolute;
  top: 6px;
  right: 6px;
  z-index: 4;
  padding: 2px 6px;
  border-radius: 5px;
  background: rgba(255, 95, 0, 0.88);
  color: #FFFFFF;
  font-size: 10px;
  font-weight: 600;
}
.fq-tag-status.done {
  background: rgba(0, 168, 84, 0.88);
}
.fq-tile-more {
  position: absolute;
  right: 5px;
  bottom: 5px;
  z-index: 5;
  width: 26px;
  height: 26px;
  border: 0;
  border-radius: 999px;
  background: rgba(26, 26, 26, 0.56);
  color: #FFFFFF;
  display: grid;
  place-items: center;
  cursor: pointer;
  backdrop-filter: blur(4px);
}
.fq-tile-more::after {
  content: "";
  position: absolute;
  inset: -8px;
}
.fq-tile-title-btn {
  margin-top: 8px;
  padding: 0;
  border: 0;
  background: transparent;
  text-align: left;
  cursor: pointer;
  min-width: 0;
}
.fq-pin-inline {
  display: inline-block;
  margin-right: 4px;
  padding: 0 5px;
  border-radius: 4px;
  background: var(--accent-soft);
  color: var(--accent);
  font-size: 10.5px;
  font-weight: 700;
  vertical-align: 1px;
}
.fq-tile-title {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  font-size: 13.5px;
  font-weight: 600;
  line-height: 1.35;
  color: var(--text-main);
}
.fq-tile-sub {
  margin-top: 3px;
  font-size: 11.5px;
  color: var(--text-muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.fq-tile-prog {
  color: var(--accent);
  font-weight: 500;
}

/* 书墙末尾「+ 新建作品」虚线格 */
.fq-add-slot {
  display: block;
  width: 100%;
  padding: 0;
  border: 0;
  background: transparent;
  cursor: pointer;
}
.fq-add-box {
  width: 100%;
  aspect-ratio: 3 / 4;
  border-radius: 8px;
  border: 1.5px dashed #D5D9E2;
  background: rgba(255, 255, 255, 0.65);
  color: var(--text-muted);
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 6px;
  font-size: 12.5px;
  font-weight: 500;
  transition: border-color 140ms ease, color 140ms ease, background-color 140ms ease;
}
.fq-add-slot:hover .fq-add-box {
  border-color: var(--accent);
  color: var(--accent);
  background: var(--bg-soft-orange);
}

/* ==================== 番茄清爽列表视图 ==================== */
.fq-list {
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.fq-list-card {
  display: flex;
  align-items: stretch;
  gap: 12px;
  padding: 12px;
  border-radius: 14px;
  background: var(--bg-card);
}
.fq-list-cover-btn {
  padding: 0;
  border: 0;
  background: transparent;
  cursor: pointer;
  flex-shrink: 0;
}
.fq-list-cover {
  width: 64px;
  aspect-ratio: 3 / 4;
}
.fq-list-cover .book-cloth-title {
  font-size: 10px;
  padding: 4px 2px;
}
.fq-list-body {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.fq-list-top {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.fq-list-title-btn {
  flex: 1;
  min-width: 0;
  border: 0;
  padding: 0;
  background: transparent;
  text-align: left;
  cursor: pointer;
}
.fq-list-title-btn strong {
  display: block;
  font-size: 15px;
  font-weight: 700;
  color: var(--text-main);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.fq-inline-ai {
  flex-shrink: 0;
  padding: 2px 7px;
  border-radius: 999px;
  background: var(--accent-soft);
  color: var(--accent);
  font-size: 11px;
  font-weight: 700;
}
.fq-list-more {
  flex-shrink: 0;
  width: 30px;
  height: 30px;
  border: 0;
  border-radius: 999px;
  background: transparent;
  color: var(--text-muted);
  display: grid;
  place-items: center;
  cursor: pointer;
}
.fq-list-more:hover {
  background: var(--bg-elevated);
}
.fq-list-meta {
  font-size: 12px;
  color: var(--text-muted);
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
.fq-list-latest {
  font-size: 12.5px;
  color: var(--text-secondary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.fq-list-foot {
  margin-top: auto;
  padding-top: 4px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.fq-list-prog {
  font-size: 12px;
  color: var(--accent);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.fq-list-read-btn {
  flex-shrink: 0;
  min-height: 30px;
  padding: 4px 12px;
  border: 0;
  border-radius: 999px;
  background: var(--accent-soft);
  color: var(--accent);
  font: inherit;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}
.fq-list-read-btn:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

/* 骨架屏、五态与分页 */
.fq-skeleton-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 16px 12px;
}
.fq-sk-tile {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.fq-sk-cover {
  aspect-ratio: 3 / 4;
  border-radius: 8px;
  background: #E9EBF0;
}
.fq-sk-line {
  height: 12px;
  border-radius: 6px;
  background: #E9EBF0;
}
.fq-sk-line.short {
  width: 62%;
}

.fq-state-box {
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
.fq-state-box.error {
  color: var(--status-danger);
}
.fq-state-box h2 {
  font-size: 16px;
  color: var(--text-main);
}
.fq-state-box p {
  font-size: 13px;
  max-width: 320px;
  line-height: 1.55;
}

.fq-pager {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 12px;
  padding: 6px 0 4px;
}
.fq-pager-num {
  font-size: 13px;
  color: var(--text-secondary);
}

/* 底部操作菜单 Action Sheet */
.sheet-book-head {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}
.sheet-mini-cover {
  width: 38px;
  aspect-ratio: 3 / 4;
  flex-shrink: 0;
}
.sheet-mini-cover .book-cloth-title {
  font-size: 8px;
  padding: 2px;
}
.sheet-book-copy {
  min-width: 0;
}
.sheet-book-copy h2 {
  font-size: 15.5px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sheet-book-copy p {
  margin-top: 2px;
  font-size: 12px;
  color: var(--text-muted);
}
.sheet-actions-body {
  padding: 10px 14px max(16px, env(safe-area-inset-bottom, 0px));
  gap: 10px;
}
.sheet-action-primary {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  width: 100%;
  min-height: 46px;
  padding: 10px 16px;
  border: 0;
  border-radius: 999px;
  background: var(--accent-grad);
  color: #FFFFFF;
  font: inherit;
  font-size: 14.5px;
  font-weight: 700;
  cursor: pointer;
  box-shadow: 0 4px 12px rgba(255, 95, 0, 0.22);
}
.sheet-action-primary:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}
.sheet-action-group {
  border-radius: 14px;
  background: var(--bg-elevated);
  overflow: hidden;
  display: flex;
  flex-direction: column;
}
.sheet-action-item {
  display: flex;
  align-items: center;
  gap: 12px;
  width: 100%;
  min-height: 48px;
  padding: 10px 14px;
  border: 0;
  background: transparent;
  color: var(--text-main);
  font: inherit;
  font-size: 14px;
  font-weight: 500;
  text-align: left;
  cursor: pointer;
}
.sheet-action-item + .sheet-action-item {
  border-top: 1px solid rgba(0, 0, 0, 0.05);
}
.sheet-action-item:active {
  background: rgba(0, 0, 0, 0.04);
}
.sheet-action-item.danger {
  color: var(--status-danger);
}
.sheet-item-copy {
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.sheet-item-copy strong {
  font-weight: 500;
}
.sheet-item-copy small {
  font-size: 12px;
  color: var(--text-muted);
}

@media (max-width: 640px) {
  .fq-search-pill input {
    font-size: 16px;
  }
  .fq-grid {
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 16px 11px;
  }
  .fq-resume-strip {
    flex-direction: column;
    align-items: stretch;
    gap: 10px;
    padding: 11px 12px;
  }
  .fq-resume-ops {
    display: grid;
    grid-template-columns: 1fr auto;
    gap: 8px;
  }
  .fq-sort-box {
    width: 102px;
  }
  .fq-new-pill span {
    display: none;
  }
  .fq-new-pill {
    width: 36px;
    height: 36px;
    padding: 0;
    justify-content: center;
  }
}
</style>
