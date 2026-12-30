<template>
  <div class="studio-view">
    <header class="native-bar">
      <div class="native-bar-left">
        <h1 class="native-bar-title">创作中心</h1>
        <span class="native-bar-badge tabular-nums">{{ books.length }} 部作品</span>
      </div>
      <div class="native-bar-right">
        <button type="button" class="studio-new-btn" @click="emit('create-book')">
          <Plus :size="16" aria-hidden="true" />
          <span>新建作品</span>
        </button>
      </div>
    </header>

    <div class="studio-scroll">
      <!-- 番茄作家助手风格数据总览暖橙轻卡 -->
      <section class="studio-hero" aria-label="创作数据概览">
        <div class="studio-hero-head">
          <div>
            <div class="studio-hero-eyebrow">墨枢作家助手</div>
            <p class="studio-hero-sub">{{ engineSummaryText }}</p>
          </div>
          <div class="studio-hero-pills">
            <button
              type="button"
              class="studio-engine-chip"
              :class="{ warn: !hasReadyEngine }"
              @click="emit('open-settings', 'deepseek')"
            >
              <span class="studio-dot" aria-hidden="true"></span>
              <span>{{ hasReadyEngine ? readyEngineLabel : "去配置 AI 引擎" }}</span>
            </button>
            <button
              type="button"
              class="studio-bridge-chip"
              :class="{ ok: bridgeOnline }"
              @click="emit('open-settings', 'bridge')"
            >
              <Laptop :size="13" aria-hidden="true" />
              <span>{{ bridgeChipLabel }}</span>
            </button>
          </div>
        </div>

        <div class="studio-kpi-grid tabular-nums">
          <div class="studio-kpi">
            <strong>{{ books.length }}</strong>
            <span>全部作品</span>
          </div>
          <div class="studio-kpi">
            <strong>{{ totalChapters }}</strong>
            <span>累计章节</span>
          </div>
          <div class="studio-kpi">
            <strong>{{ formatWordCount(totalWords) }}</strong>
            <span>累计字数</span>
          </div>
          <div class="studio-kpi">
            <strong>{{ activeTasksCount }}</strong>
            <span>进行中任务</span>
          </div>
        </div>
      </section>

      <!-- 4 宫格高频快捷入口 -->
      <section class="studio-quick-card" aria-label="快捷创作入口">
        <button type="button" class="quick-tile" @click="openPrimaryBook('ai')">
          <span class="quick-ico orange"><Sparkles :size="19" aria-hidden="true" /></span>
          <span>AI 续写</span>
        </button>
        <button type="button" class="quick-tile" @click="openPrimaryBook('editor')">
          <span class="quick-ico blue"><PenSquare :size="19" aria-hidden="true" /></span>
          <span>双栏码字</span>
        </button>
        <button type="button" class="quick-tile" @click="emit('open-guide', 'million')">
          <span class="quick-ico gold"><Compass :size="19" aria-hidden="true" /></span>
          <span>创作 SOP</span>
        </button>
        <button type="button" class="quick-tile" @click="emit('open-settings', 'deepseek')">
          <span class="quick-ico green"><SlidersHorizontal :size="19" aria-hidden="true" /></span>
          <span>引擎配置</span>
        </button>
      </section>

      <!-- 作品创作管理列表 -->
      <section class="studio-section" aria-label="我的作品创作列表">
        <div class="studio-sec-head">
          <h2>我的作品</h2>
          <span class="studio-sec-tip">点击直达对应创作模块</span>
        </div>

        <div v-if="!books.length" class="studio-empty">
          <BookOpen :size="30" aria-hidden="true" />
          <h3>还没有创建作品</h3>
          <p>新建一部小说，建立世界观与细纲，开启本地或云端 AI 创作。</p>
          <button type="button" class="ms-btn ms-btn-primary" @click="emit('create-book')">
            <Plus :size="15" aria-hidden="true" />
            <span>立即新建作品</span>
          </button>
        </div>

        <ul v-else class="studio-book-list">
          <li v-for="book in sortedBooks" :key="getBookId(book)" class="studio-book-card">
            <button type="button" class="sb-top" @click="emit('open-workspace', { bookId: getBookId(book), panel: 'chapters' })">
              <span class="sb-cover book-cloth" aria-hidden="true">
                <span class="book-cloth-title">{{ book.title || getBookId(book) }}</span>
                <img
                  v-if="bookCoverSrc(book)"
                  :key="bookCoverSrc(book)"
                  :src="bookCoverSrc(book)"
                  alt=""
                  loading="lazy"
                  @error="(e) => (e.currentTarget.hidden = true)"
                />
              </span>
              <span class="sb-info">
                <span class="sb-title-row">
                  <strong class="sb-title">{{ book.title || getBookId(book) }}</strong>
                  <span class="sb-pill" :class="{ done: isBookCompleted(book) }">
                    {{ isBookCompleted(book) ? "已完结" : "连载中" }}
                  </span>
                </span>
                <span class="sb-meta tabular-nums">
                  <span>{{ book.chapter_count || 0 }} 章</span>
                  <span>· {{ formatWordCount(book.word_count) }}</span>
                  <span>· {{ novelTypeLabel(book.novel_type || book.scale_type) }}</span>
                </span>
                <span class="sb-latest">
                  {{ book.latest_chapter_title ? `最新：${book.latest_chapter_title}` : "尚未写作正文章节" }}
                </span>
              </span>
              <ChevronRight :size="18" class="sb-arrow" aria-hidden="true" />
            </button>

            <div class="sb-actions">
              <button type="button" class="sb-act-btn" @click="emit('open-workspace', { bookId: getBookId(book), panel: 'editor' })">
                <PenSquare :size="14" aria-hidden="true" />
                <span>写章节</span>
              </button>
              <button type="button" class="sb-act-btn accent" @click="emit('open-workspace', { bookId: getBookId(book), panel: 'ai' })">
                <Sparkles :size="14" aria-hidden="true" />
                <span>AI 创作</span>
              </button>
              <button type="button" class="sb-act-btn" @click="emit('open-workspace', { bookId: getBookId(book), panel: 'settings' })">
                <ScrollText :size="14" aria-hidden="true" />
                <span>设定集</span>
              </button>
              <button type="button" class="sb-act-btn" @click="emit('open-workspace', { bookId: getBookId(book), panel: 'publish' })">
                <CheckCircle2 :size="14" aria-hidden="true" />
                <span>智审发布</span>
              </button>
            </div>
          </li>
        </ul>
      </section>
    </div>
  </div>
</template>

<script setup>
import {
  BookOpen,
  CheckCircle2,
  ChevronRight,
  Compass,
  Laptop,
  PenSquare,
  Plus,
  ScrollText,
  SlidersHorizontal,
  Sparkles
} from "lucide-vue-next";
import { computed } from "vue";
import { coverUrl } from "../utils/api.js";
import { formatWordCount, getBookId, isBookCompleted, novelTypeLabel } from "../utils/novelLibrary.js";

const props = defineProps({
  books: { type: Array, default: () => [] },
  engines: { type: Array, default: () => [] },
  activeTasksCount: { type: Number, default: 0 },
  isCloud: { type: Boolean, default: false },
  bridge: { type: Object, default: null }
});

const emit = defineEmits(["open-workspace", "create-book", "open-guide", "open-settings"]);

const totalChapters = computed(() =>
  (props.books || []).reduce((acc, b) => acc + (Number(b?.chapter_count) || 0), 0)
);
const totalWords = computed(() =>
  (props.books || []).reduce((acc, b) => acc + (Number(b?.word_count) || 0), 0)
);
const sortedBooks = computed(() =>
  [...(props.books || [])].sort(
    (a, b) =>
      Number(Boolean(b?.is_pinned)) - Number(Boolean(a?.is_pinned)) ||
      (Number(b?.updated_at) || 0) - (Number(a?.updated_at) || 0)
  )
);

const availableEngines = computed(() => (props.engines || []).filter((e) => e?.available !== false));
const hasReadyEngine = computed(() => availableEngines.value.length > 0);
const bridgeOnline = computed(() =>
  props.isCloud
    ? Boolean(props.bridge?.online) || (props.engines || []).some((e) => e?.id !== "deepseek" && e?.available !== false)
    : Boolean(props.bridge?.connected)
);
const bridgeChipLabel = computed(() => {
  if (props.isCloud) {
    if (bridgeOnline.value) return "电脑端在线";
    if (props.bridge?.paired) return "电脑端离线";
    return "配置电脑桥接";
  }
  return bridgeOnline.value ? "云端桥接已连" : "配置云端桥接";
});
const readyEngineLabel = computed(() => {
  if (!availableEngines.value.length) return "未配置引擎";
  if (availableEngines.value.length === 1) return `${availableEngines.value[0].name || availableEngines.value[0].id} 在线`;
  return `${availableEngines.value.length} 引擎就绪`;
});
const engineSummaryText = computed(() => {
  if (props.isCloud) {
    if (bridgeOnline.value && hasReadyEngine.value) return "电脑端桥接在线 · 支持手机遥控 Antigravity / Codex";
    return hasReadyEngine.value
      ? "云端直连 DeepSeek 创作就绪（电脑端当前离线）"
      : "请配置 DeepSeek API Key 或配对电脑桥接开启 AI 写作";
  }
  return hasReadyEngine.value ? "本地多引擎直连 · 长篇记忆账本守护" : "请先唤醒本地引擎或配置 DeepSeek API Key";
});

function bookCoverSrc(book) {
  if (!book) return "";
  return book.cover_url || coverUrl(getBookId(book), book.cover_version || 0, "thumb");
}

function openPrimaryBook(panel) {
  const first = sortedBooks.value[0];
  if (!first) {
    emit("create-book");
    return;
  }
  emit("open-workspace", { bookId: getBookId(first), panel });
}
</script>

<style scoped>
.studio-view {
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
  border-bottom: 1px solid var(--ink-border);
}
.native-bar-left {
  display: flex;
  align-items: baseline;
  gap: 8px;
  min-width: 0;
}
.native-bar-title {
  font-size: 20px;
  font-weight: 800;
  color: var(--text-main);
  letter-spacing: -0.01em;
}
.native-bar-badge {
  font-size: 12px;
  color: var(--text-muted);
}
.studio-new-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  min-height: 36px;
  padding: 6px 12px;
  border-radius: 999px;
  border: 0;
  background: var(--accent-soft);
  color: var(--accent);
  font: inherit;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}
.studio-new-btn:active {
  transform: scale(0.96);
}

.studio-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  scroll-padding-bottom: 24px;
  padding: 14px clamp(12px, 3vw, 28px) 28px;
  display: flex;
  flex-direction: column;
  gap: 14px;
  width: 100%;
}
.studio-scroll > * {
  width: 100%;
  max-width: 1080px;
  margin-inline: auto;
}

.studio-hero {
  padding: 16px;
  border-radius: 16px;
  background: linear-gradient(135deg, #FFF5EE 0%, #FFFFFF 68%);
  box-shadow: 0 2px 10px rgba(255, 95, 0, 0.06);
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.studio-hero-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}
.studio-hero-eyebrow {
  font-size: 15px;
  font-weight: 700;
  color: var(--text-main);
}
.studio-hero-sub {
  margin-top: 3px;
  font-size: 12.5px;
  color: var(--text-secondary);
}
.studio-hero-pills {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}
.studio-bridge-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-height: 30px;
  padding: 4px 11px;
  border-radius: 999px;
  border: 0;
  background: var(--bg-elevated);
  color: var(--text-secondary);
  font: inherit;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}
.studio-bridge-chip.ok {
  background: var(--status-info-bg);
  color: var(--status-info);
}
.studio-engine-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 30px;
  padding: 4px 11px;
  border-radius: 999px;
  border: 0;
  background: var(--status-ok-bg);
  color: var(--status-ok);
  font: inherit;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
}
.studio-engine-chip.warn {
  background: var(--accent-soft);
  color: var(--accent);
}
.studio-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
}
.studio-kpi-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
  padding-top: 12px;
  border-top: 1px solid rgba(255, 95, 0, 0.1);
}
.studio-kpi {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
  text-align: center;
}
.studio-kpi strong {
  font-size: clamp(14px, 4vw, 18px);
  font-weight: 800;
  color: var(--text-main);
  white-space: nowrap;
}
.studio-kpi span {
  font-size: 11.5px;
  color: var(--text-muted);
}

.studio-quick-card {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 6px;
  padding: 6px 2px;
  border-radius: 16px;
  background: transparent;
}
.quick-tile {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 7px;
  padding: 6px 4px;
  border: 0;
  border-radius: 12px;
  background: transparent;
  color: var(--text-main);
  font: inherit;
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
}
.quick-tile:hover {
  background: var(--bg-elevated);
}
.quick-ico {
  width: 42px;
  height: 42px;
  border-radius: 14px;
  display: grid;
  place-items: center;
}
.quick-ico.orange {
  background: #FFF1E6;
  color: #FF5F00;
}
.quick-ico.blue {
  background: #EAF2FF;
  color: #165DFF;
}
.quick-ico.gold {
  background: #FFF6E0;
  color: #D97706;
}
.quick-ico.green {
  background: #EBF9F1;
  color: #00A854;
}

.studio-section {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.studio-sec-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  padding: 2px 4px;
}
.studio-sec-head h2 {
  font-size: 16px;
  font-weight: 700;
  color: var(--text-main);
}
.studio-sec-tip {
  font-size: 12px;
  color: var(--text-muted);
}

.studio-empty {
  padding: 36px 20px;
  border-radius: 16px;
  background: var(--bg-card);
  display: flex;
  flex-direction: column;
  align-items: center;
  text-align: center;
  gap: 10px;
  color: var(--text-muted);
}
.studio-empty h3 {
  font-size: 16px;
  color: var(--text-main);
}
.studio-empty p {
  font-size: 13px;
  max-width: 320px;
  line-height: 1.55;
}

.studio-book-list {
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.studio-book-card {
  border-radius: 16px;
  background: var(--bg-card);
  overflow: hidden;
  display: flex;
  flex-direction: column;
}
.sb-top {
  display: flex;
  align-items: center;
  gap: 12px;
  width: 100%;
  padding: 14px 14px 12px;
  border: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  text-align: left;
  cursor: pointer;
}
.sb-cover {
  width: 48px;
  aspect-ratio: 3 / 4;
  flex-shrink: 0;
}
.sb-cover .book-cloth-title {
  font-size: 9.5px;
  padding: 3px 2px;
}
.sb-info {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.sb-title-row {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.sb-title {
  font-size: 15px;
  font-weight: 700;
  color: var(--text-main);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sb-pill {
  flex-shrink: 0;
  font-size: 10.5px;
  font-weight: 600;
  padding: 2px 7px;
  border-radius: 999px;
  background: var(--accent-soft);
  color: var(--accent);
}
.sb-pill.done {
  background: var(--status-ok-bg);
  color: var(--status-ok);
}
.sb-meta {
  font-size: 12px;
  color: var(--text-muted);
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}
.sb-latest {
  font-size: 12px;
  color: var(--text-secondary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sb-arrow {
  flex-shrink: 0;
  color: var(--text-dim);
}
.sb-actions {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 6px;
  padding: 0 12px 12px;
}
.sb-act-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  min-height: 36px;
  padding: 5px 4px;
  border: 0;
  border-radius: 999px;
  background: var(--bg-elevated);
  color: var(--text-secondary);
  font: inherit;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
}
.sb-act-btn:hover {
  background: #E7E9EE;
  color: var(--text-main);
}
.sb-act-btn.accent {
  background: var(--accent-soft);
  color: var(--accent);
  font-weight: 700;
}
</style>
