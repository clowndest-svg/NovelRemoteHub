<template>
  <div
    class="tnr-root"
    :class="[`theme-${prefs.theme}`, `font-${prefs.fontFamily}`]"
  >
    <!-- Brightness Veil (Web fallback + subtle dimming even on desktop) -->
    <div
      v-if="prefs.brightness < 100"
      class="tnr-brightness-veil"
      :style="{ opacity: ((100 - prefs.brightness) / 100) * 0.65 }"
    ></div>

    <!-- Editing Mode -->
    <div v-if="editingChapter" class="tnr-editor-shell">
      <header class="tnr-editor-bar">
        <button type="button" class="tnr-hud-btn" @click="handleBack">
          <ChevronLeft :size="15" aria-hidden="true" />
          <span>返回阅读</span>
        </button>
        <div class="tnr-editor-title">{{ activeChapterTitle }}</div>
        <button type="button" class="tnr-hud-btn gold" :disabled="savingChapter || localSavingEdit" @click="handleSaveEdit">
          <Save :size="14" aria-hidden="true" />
          <span>{{ savingChapter || localSavingEdit ? "保存中…" : "保存正文" }}</span>
        </button>
      </header>
      <textarea v-model="draftContent" class="tnr-editor-textarea" placeholder="编辑章节正文..."></textarea>
    </div>

    <!-- Main Reading Stage -->
    <template v-else>
      <!-- Mode A & B: Paged Reading (仿真翻页 'curl' & 左右平滑 'slide') -->
      <div
        v-if="prefs.pageMode !== 'scroll'"
        ref="pagedStageRef"
        class="tnr-paged-stage"
        :class="`mode-${prefs.pageMode}`"
        @pointerdown="onPagedPointerDown"
        @pointermove="onPagedPointerMove"
        @pointerup="onPagedPointerUp"
        @pointercancel="onPagedPointerCancel"
        @lostpointercapture="onPagedLostPointerCapture"
        @wheel.passive="onPagedWheel"
      >
        <div class="tnr-book-frame" :style="paperStyle">
          <!-- Static Base / Peek Underlayer Page -->
          <div
            v-if="underlayPage"
            class="tnr-page-sheet tnr-underlay"
            :class="{ 'is-dimmed': transitionDir === 'next' }"
          >
            <div class="tnr-micro-top">
              <span class="tnr-micro-chap">{{ underlayChapterTitle }}</span>
              <span class="tnr-micro-mode">{{ pageModeShortLabel }}</span>
            </div>
            <div class="tnr-page-content" :class="{ 'has-note-card': underlayInteraction }" :style="contentTypographyStyle">
              <h2 v-if="underlayPage.isFirstPage" class="tnr-chap-heading font-serif-tang">
                {{ underlayChapterTitle }}
              </h2>
              <p
                v-for="(chunk, idx) in underlayPage.chunks"
                :key="'u-' + idx"
                class="tnr-p"
                :class="{ 'no-indent': chunk.noIndent, 'tts-active': isTtsChunkActive(underlayChapter?.filename, chunk.paraIdx) }"
              >
                {{ chunk.text }}
              </p>
              <aside v-if="underlayInteraction" class="tnr-author-note-card">
                <div class="tnr-author-note-head">作者有话说与互动话题</div>
                <p v-if="underlayInteraction.authorNote" class="tnr-author-note-body">{{ underlayInteraction.authorNote }}</p>
                <ul v-if="underlayInteraction.comments.length" class="tnr-author-comments">
                  <li v-for="(cm, cIdx) in underlayInteraction.comments" :key="cIdx">{{ cm }}</li>
                </ul>
              </aside>
            </div>
            <div class="tnr-micro-bottom">
              <span>{{ underlayPageLabel }}</span>
              <span>{{ clockText }}</span>
            </div>
          </div>

          <!-- Active / Animated Top Page Sheet -->
          <div
            v-if="topSheetPage"
            class="tnr-page-sheet tnr-topsheet"
            :class="{
              'is-animating': isTransitionAnimating,
              'has-edge-shadow': Math.abs(sheetOffsetPx) > 1
            }"
            :style="topSheetTransformStyle"
          >
            <div class="tnr-micro-top">
              <span class="tnr-micro-chap">{{ topSheetChapterTitle }}</span>
              <span class="tnr-micro-mode">{{ pageModeShortLabel }}</span>
            </div>
            <div ref="viewportContentRef" class="tnr-page-content" :class="{ 'has-note-card': topSheetInteraction }" :style="contentTypographyStyle">
              <h2 v-if="topSheetPage.isFirstPage" class="tnr-chap-heading font-serif-tang">
                {{ topSheetChapterTitle }}
              </h2>
              <p
                v-for="(chunk, idx) in topSheetPage.chunks"
                :key="'t-' + idx"
                class="tnr-p"
                :class="{ 'no-indent': chunk.noIndent, 'tts-active': isTtsChunkActive(topSheetChapter?.filename, chunk.paraIdx) }"
              >
                {{ chunk.text }}
              </p>
              <aside v-if="topSheetInteraction" class="tnr-author-note-card">
                <div class="tnr-author-note-head">作者有话说与互动话题</div>
                <p v-if="topSheetInteraction.authorNote" class="tnr-author-note-body">{{ topSheetInteraction.authorNote }}</p>
                <ul v-if="topSheetInteraction.comments.length" class="tnr-author-comments">
                  <li v-for="(cm, cIdx) in topSheetInteraction.comments" :key="cIdx">{{ cm }}</li>
                </ul>
              </aside>
            </div>
            <div class="tnr-micro-bottom">
              <span>{{ topSheetPageLabel }}</span>
              <span>{{ clockText }}</span>
            </div>

            <!-- Simulated Paper Curl Back-Flap & Spine Shadow (仿真翻页视觉质感) -->
            <div
              v-if="prefs.pageMode === 'curl' && Math.abs(sheetOffsetPx) > 2"
              class="tnr-curl-flap"
              :style="curlFlapStyle"
            ></div>
          </div>

          <!-- Hidden Offscreen Pagination Measurement Box -->
          <div
            ref="measureBoxRef"
            class="tnr-measure-box"
            :style="measureBoxStyle"
            aria-hidden="true"
          ></div>

          <!-- Chapter Transition Loading Pill -->
          <div v-if="loadingChapter" class="tnr-loading-pill">正在加载章节正文...</div>
        </div>
      </div>

      <!-- Mode C: Vertical Continuous Smooth Scroll (上下平滑无缝连读) -->
      <div
        v-else
        ref="scrollStageRef"
        class="tnr-scroll-stage"
        @scroll="onStreamScroll"
        @pointerdown="onScrollPointerDown"
        @pointerup="onScrollPointerUp"
      >
        <div class="tnr-micro-top tnr-scroll-sticky-bar">
          <span class="tnr-micro-chap">{{ activeChapterTitle }}</span>
          <span class="tnr-micro-mode">{{ activeChapterIdx + 1 }} / {{ chapters.length }} 章</span>
        </div>

        <div class="tnr-scroll-column" :style="contentTypographyStyle">
          <!-- Load Previous Chapter Trigger at Top -->
          <div v-if="hasPrevStreamChapter" class="tnr-stream-boundary top">
            <button class="tnr-boundary-btn" :disabled="loadingPrevStream" @click.stop="prependPrevChapterToStream">
              {{ loadingPrevStream ? "正在加载上一章..." : prevStreamFailed ? "上一章加载失败，点击重试" : "↑ 加载上一章" }}
            </button>
          </div>

          <article
            v-for="item in streamChapters"
            :key="item.chapter.filename"
            :data-chapter-file="item.chapter.filename"
            class="tnr-stream-chapter"
          >
            <div class="tnr-stream-divider">
              <span class="tnr-stream-vol">{{ item.chapter.volume || bookTitle }}</span>
            </div>
            <h2 class="tnr-chap-heading font-serif-tang">{{ chapterLabel(item.chapter) }}</h2>
            <p
              v-for="(para, pIdx) in item.paragraphs"
              :key="item.chapter.filename + '-' + pIdx"
              class="tnr-p"
              :class="{ 'tts-active': isTtsChunkActive(item.chapter.filename, pIdx) }"
            >
              {{ para }}
            </p>
            <aside v-if="chapterEndInteraction(item.chapter)" class="tnr-author-note-card">
              <div class="tnr-author-note-head">作者有话说与互动话题</div>
              <p v-if="chapterEndInteraction(item.chapter).authorNote" class="tnr-author-note-body">
                {{ chapterEndInteraction(item.chapter).authorNote }}
              </p>
              <ul v-if="chapterEndInteraction(item.chapter).comments.length" class="tnr-author-comments">
                <li v-for="(cm, cIdx) in chapterEndInteraction(item.chapter).comments" :key="cIdx">{{ cm }}</li>
              </ul>
            </aside>
          </article>

          <!-- Auto-load Next Chapter Footer -->
          <div class="tnr-stream-boundary bottom">
            <span v-if="loadingNextStream" class="tnr-boundary-hint">正在无缝加载下一章...</span>
            <button
              v-else-if="hasNextStreamChapter"
              class="tnr-boundary-btn"
              @click.stop="appendNextChapterToStream"
            >
              {{ nextStreamFailed ? "下一章加载失败，点击重试" : "↓ 继续阅读下一章" }}
            </button>
            <span v-else-if="streamChapters.length && streamChapters.at(-1).chapter.filename === chapters.at(-1)?.filename" class="tnr-boundary-hint">✦ 已读至全书最新章 ✦</span>
          </div>
        </div>
      </div>

      <!-- Clickable Backdrop to Dismiss Subpanels When HUD Open -->
      <div v-if="showHud || activeDrawer" class="tnr-hud-backdrop" @click="closeAllOverlays"></div>

      <!-- Tomato Novel Top Floating HUD -->
      <header class="tnr-top-hud" :class="{ visible: showHud }">
        <div class="tnr-hud-left">
          <button class="tnr-hud-btn back" @click.stop="emit('close')">
            <ChevronLeft :size="18" />
            <span>返回</span>
          </button>
          <div class="tnr-hud-bookinfo">
            <div class="tnr-hud-chap">{{ activeChapterTitle }}</div>
            <div class="tnr-hud-sub">《{{ bookTitle }}》· {{ pageModeLabel }}</div>
          </div>
        </div>

        <div class="tnr-hud-actions">
          <button
            type="button"
            class="tnr-hud-btn accent"
            title="在双栏写作台打开本章"
            @click.stop="openInDualEditor"
          >
            <PenSquare :size="14" aria-hidden="true" />
            <span class="hide-xs">双栏写作</span>
          </button>
          <button type="button" class="tnr-hud-btn tnr-hud-quick-edit" title="页内快捷编辑" @click.stop="enterEditMode">
            <Pencil :size="14" aria-hidden="true" />
            <span class="hide-xs">快编</span>
          </button>
          <button type="button" class="tnr-hud-btn gold" title="智能审校" @click.stop="openAuditPanel">
            <ShieldCheck :size="14" aria-hidden="true" />
            <span class="hide-xs">智审</span>
          </button>
          <button
            type="button"
            class="tnr-hud-btn danger"
            title="移入回收站"
            @click.stop="emit('delete-chapter', activeChapter)"
          >
            <Trash2 :size="14" aria-hidden="true" />
          </button>
        </div>
      </header>

      <!-- Tomato Audit Floating Drawer -->
      <div v-if="showAuditPanel && activeAudit" class="tnr-audit-drawer" @click.stop>
        <div class="tnr-audit-head">
          <strong>
            智审评分 {{ activeAudit.score ?? 100 }} 分（风险 {{ (activeAudit.sensitive_hits || []).length }} · 错字
            {{ (activeAudit.typo_hits || []).length }}）
          </strong>
          <div class="tnr-audit-btns">
            <button type="button" class="tnr-mini-pill gold" @click="handleAutoFix">一键修复并保存</button>
            <button type="button" class="tnr-mini-pill" @click="showAuditPanel = false">收起</button>
          </div>
        </div>
      </div>

      <!-- Quick TTS / Auto-scroll Floating Status Pill When Active -->
      <div v-if="(ttsPlaying || autoScrollActive) && !showHud && !activeDrawer" class="tnr-live-float" @click.stop="openSheet('listen')">
        <span v-if="ttsPlaying">听书中 {{ ttsRate }}x</span>
        <span v-else>自动阅读 {{ prefs.autoScrollSpeed }}x</span>
        <button type="button" class="tnr-float-stop" @click.stop="stopListenAndAuto">停止</button>
      </div>

      <!-- Scrub Preview Bubble -->
      <div v-if="isScrubbing" class="tnr-scrub-bubble">
        {{ scrubTargetLabel }}
      </div>

      <!-- Tomato Novel Bottom Floating HUD -->
      <footer class="tnr-bottom-hud" :class="{ visible: showHud }">
        <div class="tnr-progress-row">
          <button
            class="tnr-chap-step"
            :disabled="activeChapterIdx <= 0"
            @click.stop="jumpToChapterByIndex(activeChapterIdx - 1, false)"
          >
            上一章
          </button>
          <input
            type="range"
            class="tnr-chap-slider"
            :min="0"
            :max="Math.max(0, chapters.length - 1)"
            :value="scrubIdx !== null ? scrubIdx : activeChapterIdx"
            @input="onScrubInput"
            @change="onScrubCommit"
          />
          <button
            class="tnr-chap-step"
            :disabled="activeChapterIdx >= chapters.length - 1"
            @click.stop="jumpToChapterByIndex(activeChapterIdx + 1, false)"
          >
            下一章
          </button>
        </div>

        <div class="tnr-bottom-nav">
          <button class="tnr-nav-tab" :class="{ active: activeDrawer === 'toc' }" @click.stop="openSheet('toc')">
            <ListOrdered :size="18" />
            <span>目录</span>
          </button>
          <button class="tnr-nav-tab" :class="{ active: activeDrawer === 'listen' || ttsPlaying || autoScrollActive }" @click.stop="openSheet('listen')">
            <Headphones :size="18" />
            <span>听书/自动</span>
          </button>
          <button class="tnr-nav-tab" @click.stop="toggleDayNight">
            <Sun v-if="prefs.theme === 'obsidian'" :size="18" />
            <Moon v-else :size="18" />
            <span>{{ prefs.theme === "obsidian" ? "日间" : "夜间" }}</span>
          </button>
          <button class="tnr-nav-tab" :class="{ active: activeDrawer === 'settings' }" @click.stop="openSheet('settings')">
            <Settings2 :size="18" />
            <span>设置</span>
          </button>
        </div>
      </footer>

      <!-- Sub-panel 1: Settings Bottom Sheet (亮度 / 字号 / 行距 / 翻页方式 / 6大主题 / 字体 / 音量键) -->
      <section v-if="activeDrawer === 'settings'" class="tnr-sheet" @click.stop>
        <div class="tnr-sheet-row">
          <span class="tnr-sheet-lbl">亮度</span>
          <div class="tnr-sheet-ctrl wide">
            <Sun :size="14" class="dim" />
            <input v-model.number="prefs.brightness" type="range" min="30" max="100" class="tnr-gold-range" />
            <span class="tnr-val-tag">{{ prefs.brightness }}%</span>
          </div>
        </div>

        <div class="tnr-sheet-row">
          <span class="tnr-sheet-lbl">字号</span>
          <div class="tnr-sheet-ctrl">
            <button class="tnr-chip-btn" @click="prefs.fontSize = Math.max(14, prefs.fontSize - 1)">A-</button>
            <span class="tnr-val-tag center">{{ prefs.fontSize }}</span>
            <button class="tnr-chip-btn" @click="prefs.fontSize = Math.min(30, prefs.fontSize + 1)">A+</button>
          </div>
          <span class="tnr-sheet-lbl ml">行距</span>
          <div class="tnr-sheet-ctrl">
            <button
              v-for="lh in lineHeightOptions"
              :key="lh.val"
              class="tnr-chip-btn sm"
              :class="{ active: prefs.lineHeight === lh.val }"
              @click="prefs.lineHeight = lh.val"
            >
              {{ lh.label }}
            </button>
          </div>
        </div>

        <div class="tnr-sheet-row">
          <span class="tnr-sheet-lbl">翻页</span>
          <div class="tnr-sheet-ctrl wide">
            <button
              v-for="m in pageModeOptions"
              :key="m.id"
              class="tnr-chip-btn"
              :class="{ active: prefs.pageMode === m.id }"
              @click="switchPageMode(m.id)"
            >
              {{ m.label }}
            </button>
          </div>
        </div>

        <div class="tnr-sheet-row">
          <span class="tnr-sheet-lbl">背景</span>
          <div class="tnr-theme-swatches">
            <button
              v-for="th in themeOptions"
              :key="th.id"
              class="tnr-swatch"
              :class="[`sw-${th.id}`, { active: prefs.theme === th.id }]"
              @click="selectTheme(th.id)"
            >
              <span>{{ th.label }}</span>
            </button>
          </div>
        </div>

        <div class="tnr-sheet-row">
          <span class="tnr-sheet-lbl">字体</span>
          <div class="tnr-sheet-ctrl wide">
            <button
              v-for="f in fontOptions"
              :key="f.id"
              class="tnr-chip-btn"
              :class="{ active: prefs.fontFamily === f.id }"
              @click="prefs.fontFamily = f.id"
            >
              {{ f.label }}
            </button>
          </div>
        </div>

        <div class="tnr-sheet-row toggles">
          <button
            type="button"
            class="tnr-toggle-pill"
            :class="{ active: prefs.volumeKeyTurn }"
            @click="prefs.volumeKeyTurn = !prefs.volumeKeyTurn"
          >
            <span>音量键翻页：{{ prefs.volumeKeyTurn ? "已开启" : "已关闭" }}</span>
          </button>
          <button
            type="button"
            class="tnr-toggle-pill"
            :class="{ active: prefs.keepScreenOn }"
            @click="prefs.keepScreenOn = !prefs.keepScreenOn"
          >
            <span>屏幕常亮：{{ prefs.keepScreenOn ? "已开启" : "已关闭" }}</span>
          </button>
        </div>
      </section>

      <!-- Sub-panel 2: Listen (TTS) & Auto-Scroll Sheet -->
      <section v-if="activeDrawer === 'listen'" class="tnr-sheet" @click.stop>
        <div class="tnr-listen-grid">
          <div class="tnr-listen-card">
            <div class="tnr-listen-title">语音听书朗读</div>
            <div class="tnr-listen-row">
              <button type="button" class="tnr-chip-btn" :class="{ active: ttsSupported }" :disabled="!ttsSupported" @click="toggleTts">
                {{ !ttsSupported ? "当前环境不支持语音朗读" : ttsPlaying ? "暂停朗读" : "开始听书" }}
              </button>
              <button v-if="ttsPlaying" type="button" class="tnr-chip-btn" @click="stopTts">停止</button>
            </div>
            <p v-if="!ttsSupported" class="tnr-mini-lbl">系统 WebView 未内置语音合成引擎，可使用下方自动阅读滚屏。</p>
            <div v-else class="tnr-listen-row">
              <span class="tnr-mini-lbl">语速</span>
              <button
                v-for="r in [0.9, 1.0, 1.25, 1.5, 2.0]"
                :key="r"
                type="button"
                class="tnr-chip-btn sm"
                :class="{ active: ttsRate === r }"
                @click="setTtsRate(r)"
              >
                {{ r }}x
              </button>
            </div>
          </div>

          <div class="tnr-listen-card">
            <div class="tnr-listen-title">自动阅读（自动翻页 / 滚屏）</div>
            <div class="tnr-listen-row">
              <button type="button" class="tnr-chip-btn" :class="{ active: autoScrollActive }" @click="toggleAutoScroll">
                {{ autoScrollActive ? "停止自动" : "开启自动阅读" }}
              </button>
            </div>
            <div class="tnr-listen-row">
              <span class="tnr-mini-lbl">速度 {{ prefs.autoScrollSpeed }} 档</span>
              <input v-model.number="prefs.autoScrollSpeed" type="range" min="1" max="5" step="1" class="tnr-gold-range" />
            </div>
          </div>
        </div>
      </section>

      <!-- Sub-panel 3: Left Slide-Out Table of Contents Drawer -->
      <aside v-if="activeDrawer === 'toc'" class="tnr-toc-drawer" @click.stop>
        <div class="tnr-toc-head">
          <div>
            <div class="tnr-toc-book font-serif-tang">《{{ bookTitle }}》</div>
            <div class="tnr-toc-meta">共 {{ chapters.length }} 章 · 点击直达</div>
          </div>
          <button class="tnr-chip-btn" @click="tocReversed = !tocReversed">
            {{ tocReversed ? "↓ 倒序" : "↑ 正序" }}
          </button>
        </div>

        <div ref="tocListRef" class="tnr-toc-list">
          <button
            v-for="c in displayedTocChapters"
            :key="chKey(c)"
            class="tnr-toc-item"
            :class="{ active: chKey(c) === chKey(activeChapter) }"
            @click="selectChapterFromToc(c)"
          >
            <span class="tnr-toc-name">{{ chapterLabel(c) }}</span>
            <span v-if="progressEntryFor(c)" class="tnr-toc-cur tabular-nums">已读 {{ progressEntryFor(c).read_percent }}%</span>
            <span v-if="chKey(c) === chKey(activeChapter)" class="tnr-toc-cur">当前</span>
          </button>
        </div>
      </aside>
    </template>
  </div>
</template>

<script setup>
import {
  ChevronLeft,
  Headphones,
  ListOrdered,
  Moon,
  PenSquare,
  Pencil,
  Save,
  Settings2,
  ShieldCheck,
  Sun,
  Trash2
} from "lucide-vue-next";
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { safeSessionStorage, safeStorage } from "../utils/urlBase.js";

const PREFS_KEY = "tangmange_novel_reader_prefs_v1";

const props = defineProps({
  bookId: { type: String, default: "" },
  bookTitle: { type: String, default: "小说" },
  chapters: { type: Array, default: () => [] },
  currentChapter: { type: Object, required: true },
  initialContent: { type: String, required: true },
  initialAudit: { type: Object, default: null },
  chapterProgress: { type: Object, required: true },
  fetchChapterContent: { type: Function, required: true },
  fetchChapterExtras: { type: Function, default: null },
  saveChapterContent: { type: Function, default: null },
  savingChapter: { type: Boolean, default: false }
});

const emit = defineEmits([
  "close",
  "chapter-change",
  "reading-progress",
  "save-chapter",
  "run-audit",
  "run-autofix",
  "open-editor",
  "delete-chapter",
  "toast"
]);

function chKey(ch) {
  return ch?.rel_path || ch?.filename || "";
}

function progressEntryFor(ch) {
  const key = chKey(ch);
  return props.chapterProgress?.[key] || (ch?.filename ? props.chapterProgress?.[ch.filename] : null) || null;
}

function openInDualEditor() {
  flushScrollProgress();
  emit("open-editor", activeChapter.value);
}

function loadSavedPrefs() {
  const defaults = {
    pageMode: "curl",
    theme: "ivory",
    lastDayTheme: "sepia",
    fontSize: 19,
    lineHeight: 1.85,
    fontFamily: "sans",
    brightness: 100,
    volumeKeyTurn: true,
    keepScreenOn: true,
    autoScrollSpeed: 2
  };
  try {
    const raw = safeStorage.get(PREFS_KEY);
    if (raw) return { ...defaults, ...JSON.parse(raw) };
  } catch {}
  return defaults;
}

const prefs = reactive(loadSavedPrefs());

const lineHeightOptions = [
  { val: 1.55, label: "紧凑" },
  { val: 1.85, label: "适中" },
  { val: 2.15, label: "宽松" }
];
const pageModeOptions = [
  { id: "curl", label: "仿真翻页" },
  { id: "slide", label: "左右平滑" },
  { id: "scroll", label: "上下平滑" }
];
const themeOptions = [
  { id: "sepia", label: "羊皮纸" },
  { id: "jade", label: "护眼绿" },
  { id: "ivory", label: "米白" },
  { id: "warm", label: "暖橙" },
  { id: "ink", label: "水墨青" },
  { id: "obsidian", label: "玄黑" }
];
const fontOptions = [
  { id: "sans", label: "默认黑体" },
  { id: "serif", label: "经典宋体" },
  { id: "kai", label: "国风楷体" }
];

const pageModeLabel = computed(() => {
  return pageModeOptions.find((m) => m.id === prefs.pageMode)?.label || "仿真翻页";
});
const pageModeShortLabel = computed(() => {
  return { curl: "仿真", slide: "平滑", scroll: "连滚" }[prefs.pageMode] || "仿真";
});

// Active reading state
const activeChapter = ref(props.currentChapter);
let progressReady = false;
let disposed = false;
let scrollSaveTimer;
let pendingScrollPosition;
let lastReportedPosition = "";

function reportReadingPosition(position) {
  position = { book_id: props.bookId, ...position };
  const key = JSON.stringify(position);
  if (key === lastReportedPosition) return;
  lastReportedPosition = key;
  emit("reading-progress", position);
}

function flushScrollProgress() {
  clearTimeout(scrollSaveTimer);
  if (!pendingScrollPosition) return;
  reportReadingPosition(pendingScrollPosition);
  pendingScrollPosition = null;
}

function reportPageProgress() {
  if (!progressReady || prefs.pageMode === "scroll" || loadingChapter.value) return;
  const page = currentPages.value[currentPageIdx.value];
  const total = currentPages.value.at(-1)?.endChar || 0;
  if (!page || !total) return;
  reportReadingPosition({
    rel_path: chKey(activeChapter.value),
    chapter_file: activeChapter.value.filename || chKey(activeChapter.value),
    read_percent: Math.floor(page.endChar / total * 100),
    char_offset: page.startChar,
    scroll_ratio: page.startChar / total
  });
}

function restorePageProgress(offset) {
  currentCharAnchor.value = offset;
  const pages = currentPages.value;
  const index = pages.findIndex(page => offset < page.endChar);
  currentPageIdx.value = index < 0 ? Math.max(0, pages.length - 1) : index;
}

function buildStreamChapterEntry(chapter, paragraphs) {
  const paraLengths = paragraphs.map((p) => String(p || "").trim().length);
  const prefixChars = new Array(paraLengths.length + 1);
  prefixChars[0] = 0;
  for (let i = 0; i < paraLengths.length; i++) {
    prefixChars[i + 1] = prefixChars[i] + paraLengths[i];
  }
  return {
    chapter,
    paragraphs,
    paraLengths,
    prefixChars,
    totalChars: prefixChars[paraLengths.length]
  };
}

function findStreamEntry(chapter) {
  return streamChapters.value.find((item) => item.chapter?.filename === chapter?.filename) || null;
}

function scrollArticle(chapter) {
  return [...(scrollStageRef.value?.querySelectorAll(".tnr-stream-chapter") || [])]
    .find(node => node.dataset.chapterFile === chapter?.filename);
}

function scrollOffsetAt(article, y, cachedEntry = null) {
  const pNodes = article.querySelectorAll(".tnr-p");
  const count = pNodes.length;
  if (!count) return 0;

  // Fast O(1) total lookup when precomputed paragraph prefix sums match DOM
  if (!Number.isFinite(y)) {
    if (cachedEntry && cachedEntry.paraLengths?.length === count) {
      return cachedEntry.totalChars;
    }
    let sum = 0;
    for (let i = 0; i < count; i++) sum += pNodes[i].textContent.trim().length;
    return sum;
  }

  // O(log N) binary search over monotonic vertical paragraph boxes
  if (cachedEntry && cachedEntry.paraLengths?.length === count) {
    let lo = 0;
    let hi = count - 1;
    let hit = count;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      const rect = pNodes[mid].getBoundingClientRect();
      if (y < rect.bottom) {
        hit = mid;
        hi = mid - 1;
      } else {
        lo = mid + 1;
      }
    }
    if (hit >= count) return cachedEntry.totalChars;
    const hitRect = pNodes[hit].getBoundingClientRect();
    const len = cachedEntry.paraLengths[hit];
    const fraction = Math.max(0, Math.min(1, (y - hitRect.top) / Math.max(1, hitRect.height)));
    return cachedEntry.prefixChars[hit] + Math.floor(len * fraction);
  }

  let offset = 0;
  for (const p of pNodes) {
    const length = p.textContent.trim().length;
    const rect = p.getBoundingClientRect();
    if (y < rect.bottom) {
      const fraction = Math.max(0, (y - rect.top) / Math.max(1, rect.height));
      return offset + Math.floor(length * fraction);
    }
    offset += length;
  }
  return offset;
}

function queueScrollProgress() {
  const stage = scrollStageRef.value;
  const article = scrollArticle(activeChapter.value);
  if (!progressReady || !stage || !article || loadingChapter.value) return;
  const entry = findStreamEntry(activeChapter.value);
  const rect = stage.getBoundingClientRect();
  const total = scrollOffsetAt(article, Infinity, entry);
  if (!total) return;
  const offset = scrollOffsetAt(article, rect.top, entry);
  const bottomOffset = scrollOffsetAt(article, rect.bottom, entry);
  if (pendingScrollPosition?.chapter_file !== (activeChapter.value.filename || chKey(activeChapter.value))) flushScrollProgress();
  pendingScrollPosition = {
    rel_path: chKey(activeChapter.value),
    chapter_file: activeChapter.value.filename || chKey(activeChapter.value),
    read_percent: Math.min(100, Math.floor(bottomOffset / total * 100)),
    char_offset: offset,
    scroll_ratio: offset / total
  };
  clearTimeout(scrollSaveTimer);
  scrollSaveTimer = setTimeout(flushScrollProgress, 350);
}

function restoreScrollProgress(chapter, offset) {
  const stage = scrollStageRef.value;
  const article = scrollArticle(chapter);
  if (!stage || !article || offset <= 0) return;
  for (const p of article.querySelectorAll(".tnr-p")) {
    const length = p.textContent.trim().length;
    const rect = p.getBoundingClientRect();
    if (offset < length) {
      stage.scrollTo({
        top: stage.scrollTop + rect.top - stage.getBoundingClientRect().top + rect.height * offset / length,
        behavior: "instant"
      });
      return;
    }
    offset -= length;
  }
  stage.scrollTo({
    top: stage.scrollTop + article.getBoundingClientRect().bottom - stage.getBoundingClientRect().top,
    behavior: "instant"
  });
}
const chapterCache = reactive(Object.create(null));
const chapterRev = reactive(Object.create(null));
const extrasCache = reactive(Object.create(null));
const pagesSignatureMap = Object.create(null);
const pendingChapters = new Map();
const pendingExtras = new Map();

function splitBodyAndAuthorNote(text) {
  const raw = String(text || "");
  const m1 = raw.indexOf("【作者有话说】");
  const m2 = raw.indexOf("【作家的话】");
  let idx = -1;
  let markerLen = 0;
  if (m1 >= 0 && (m2 < 0 || m1 <= m2)) {
    idx = m1;
    markerLen = "【作者有话说】".length;
  } else if (m2 >= 0) {
    idx = m2;
    markerLen = "【作家的话】".length;
  }
  if (idx < 0) return { body: raw, note: "" };
  const body = raw.slice(0, idx).trimEnd();
  const note = raw
    .slice(idx + markerLen)
    .replace(/^[\s:：]+/, "")
    .trim();
  return { body, note };
}

function writeChapterCache(filename, content, audit = null) {
  if (!filename || typeof content !== "string") return;
  const { note } = splitBodyAndAuthorNote(content);
  chapterCache[filename] = { content, audit, parsedNote: note };
  chapterRev[filename] = (chapterRev[filename] || 0) + 1;
  delete pagesSignatureMap[filename];
}

function ensureChapterExtras(ch) {
  if (typeof props.fetchChapterExtras !== "function" || !ch) return;
  const key = chKey(ch);
  if (!key || extrasCache[key] !== undefined || pendingExtras.has(key)) return;
  const req = Promise.resolve()
    .then(() => props.fetchChapterExtras(ch))
    .then((meta) => {
      if (disposed) return;
      if (!meta || meta.notes_stale) {
        extrasCache[key] = null;
        return;
      }
      const author_note = typeof meta.author_note === "string" ? meta.author_note.trim() : "";
      const chapter_comments = Array.isArray(meta.chapter_comments)
        ? meta.chapter_comments.map((x) => String(x || "").trim()).filter(Boolean)
        : [];
      extrasCache[key] = author_note || chapter_comments.length ? { author_note, chapter_comments } : null;
    })
    .catch(() => {
      extrasCache[key] = null;
    })
    .finally(() => pendingExtras.delete(key));
  pendingExtras.set(key, req);
}

function chapterEndInteraction(ch) {
  if (!ch) return null;
  const key = chKey(ch);
  const ext = key ? extrasCache[key] : null;
  const parsedNote = ch.filename ? chapterCache[ch.filename]?.parsedNote || "" : "";
  const authorNote = ext?.author_note || parsedNote || "";
  const comments = ext?.chapter_comments || [];
  if (!authorNote && !comments.length) return null;
  return { authorNote, comments };
}

if (props.currentChapter?.filename && typeof props.initialContent === "string") {
  writeChapterCache(props.currentChapter.filename, props.initialContent, props.initialAudit || null);
}

const editingChapter = ref(false);
const localSavingEdit = ref(false);
const draftContent = ref(props.initialContent || "");
let preEditCharOffset = 0;
const showHud = ref(false);
const activeDrawer = ref(""); // '' | 'settings' | 'toc' | 'listen'
const showAuditPanel = ref(false);
const loadingChapter = ref(false);
const tocReversed = ref(false);

// Pagination state (for 'curl' & 'slide')
const pagedStageRef = ref(null);
const viewportContentRef = ref(null);
const measureBoxRef = ref(null);
const tocListRef = ref(null);
const stageSize = reactive({ width: 0, height: 0 });
const contentBoxSize = reactive({ width: 0, height: 0 });
const pagesMap = reactive({}); // { [filename]: Array<{ isFirstPage, chunks, startChar, endChar }> }
const currentPageIdx = ref(0);
const currentCharAnchor = ref(0);

// Swipe & 3D Curl animation state
const dragState = reactive({
  active: false,
  pointerId: null,
  startX: 0,
  startY: 0,
  currentX: 0,
  moved: false,
  lockedAxis: "", // 'h' | 'v' | ''
  startTime: 0
});
const transitionDir = ref(""); // '' | 'next' | 'prev'
const sheetOffsetPx = ref(0);
const isTransitionAnimating = ref(false);
const peekTarget = ref(null); // { chapter, page, pageIndex, totalPages }

// Scroll continuous stream state (for 'scroll')
const scrollStageRef = ref(null);
const streamChapters = ref([]);
const loadingNextStream = ref(false);
const loadingPrevStream = ref(false);
const nextStreamFailed = ref(false);
const prevStreamFailed = ref(false);
let scrollPointerDownPos = { x: 0, y: 0, t: 0 };

// Chapter Scrub state
const isScrubbing = ref(false);
const scrubIdx = ref(null);

// Clock
const clockText = ref(formatClock());
let clockTimer = null;

// TTS & Auto-scroll state
const ttsPlaying = ref(false);
const ttsRate = ref(1.0);
const ttsState = reactive({ filename: "", paraIdx: -1 });
let ttsGen = 0;
const autoScrollActive = ref(false);
let autoTimer = null;
let autoRaf = null;
let autoLastTs = 0;
let autoScrollCarry = 0;
let streamScrollRaf = null;
let turnTimer = null;
let turnRaf = null;
let turnGen = 0;
let resizeObserver = null;
let lastWheelTime = 0;

function getSpeechSynth() {
  if (typeof window !== "undefined" && window.speechSynthesis) return window.speechSynthesis;
  if (typeof globalThis !== "undefined" && globalThis.speechSynthesis) return globalThis.speechSynthesis;
  return null;
}

const ttsSupported = computed(() => {
  return Boolean(getSpeechSynth() && typeof globalThis.SpeechSynthesisUtterance !== "undefined");
});

function cancelTurnAnimation() {
  if (turnTimer !== null) {
    clearTimeout(turnTimer);
    turnTimer = null;
  }
  if (turnRaf !== null && typeof cancelAnimationFrame === "function") {
    cancelAnimationFrame(turnRaf);
    turnRaf = null;
  }
  turnGen++;
  isTransitionAnimating.value = false;
  transitionDir.value = "";
  sheetOffsetPx.value = 0;
  peekTarget.value = null;
}

function formatClock() {
  const d = new Date();
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

function chapterLabel(ch) {
  if (!ch) return "";
  return ch.title || ch.filename?.replace(/\.md$/i, "").replace(/_/g, " ") || "";
}

const activeChapterTitle = computed(() => chapterLabel(activeChapter.value));
const activeChapterIdx = computed(() => {
  const fn = activeChapter.value?.filename;
  if (!fn) return 0;
  const idx = props.chapters.findIndex((c) => c.filename === fn);
  return idx >= 0 ? idx : 0;
});

const activeAudit = computed(() => {
  const fn = activeChapter.value?.filename;
  return (fn && chapterCache[fn]?.audit) || props.initialAudit || null;
});

const displayedTocChapters = computed(() => {
  return tocReversed.value ? [...props.chapters].reverse() : props.chapters;
});

const scrubTargetLabel = computed(() => {
  if (scrubIdx.value === null) return "";
  const c = props.chapters[scrubIdx.value];
  return c ? chapterLabel(c) : "";
});

// Typography & frame styling
const isDesktopWide = computed(() => stageSize.width >= 820);
const frameWidthPx = computed(() => {
  if (!stageSize.width) return 390;
  return isDesktopWide.value ? Math.min(760, stageSize.width - 64) : Math.min(760, stageSize.width);
});
const padH = computed(() => (isDesktopWide.value ? 42 : 20));
const padTop = computed(() => (isDesktopWide.value ? 48 : 44));
const padBottom = computed(() => (isDesktopWide.value ? 38 : 34));

function resolvePaginationBox() {
  const domW = contentBoxSize.width || viewportContentRef.value?.clientWidth || 0;
  const domH = contentBoxSize.height || viewportContentRef.value?.clientHeight || 0;
  if (domW > 0 && domH > 0) {
    return { width: domW, height: domH, exactDom: true };
  }
  if (!stageSize.height) return null;
  return {
    width: Math.max(240, frameWidthPx.value - padH.value * 2),
    height: Math.max(180, stageSize.height - padTop.value - padBottom.value - 4),
    exactDom: false
  };
}

const paperStyle = computed(() => ({
  maxWidth: "760px"
}));

const contentTypographyStyle = computed(() => ({
  fontSize: `${prefs.fontSize}px`,
  lineHeight: String(prefs.lineHeight)
}));

const measureBoxStyle = computed(() => {
  const domW = contentBoxSize.width || viewportContentRef.value?.clientWidth || 0;
  const w = domW > 0 ? domW : Math.max(240, frameWidthPx.value - padH.value * 2);
  return {
    width: `${w}px`,
    fontSize: `${prefs.fontSize}px`,
    lineHeight: String(prefs.lineHeight)
  };
});

function splitParagraphs(text, ch = null) {
  const { body } = splitBodyAndAuthorNote(text);
  const lines = String(body || "")
    .split(/\n+/)
    .map((l) => l.replace(/^#+\s*/, "").trim())
    .filter(Boolean);
  if (lines.length > 0 && ch) {
    const titleNorm = chapterLabel(ch).replace(/[\s_:：·\-]/g, "");
    const firstNorm = lines[0].replace(/[\s_:：·\-]/g, "");
    if (
      firstNorm === titleNorm ||
      (titleNorm.length >= 3 && firstNorm.startsWith(titleNorm) && lines[0].length <= titleNorm.length + 24)
    ) {
      lines.shift();
    }
  }
  return lines;
}

const currentPages = computed(() => {
  const fn = activeChapter.value?.filename;
  if (!fn) return [];
  return pagesMap[fn] || [];
});

// Sheet rendering logic for Curl & Slide
const underlayChapter = computed(() => {
  if (transitionDir.value === "next") return peekTarget.value?.chapter || null;
  if (transitionDir.value === "prev") return activeChapter.value;
  return null;
});
const underlayPage = computed(() => {
  if (transitionDir.value === "next") return peekTarget.value?.page || null;
  if (transitionDir.value === "prev") return currentPages.value[currentPageIdx.value] || null;
  return null;
});
const underlayChapterTitle = computed(() => chapterLabel(underlayChapter.value));
const underlayPageLabel = computed(() => {
  if (transitionDir.value === "next" && peekTarget.value) {
    return `${peekTarget.value.pageIndex + 1} / ${peekTarget.value.totalPages} 页`;
  }
  if (transitionDir.value === "prev") {
    return `${currentPageIdx.value + 1} / ${Math.max(1, currentPages.value.length)} 页`;
  }
  return "";
});

const topSheetChapter = computed(() => {
  if (transitionDir.value === "prev") return peekTarget.value?.chapter || activeChapter.value;
  return activeChapter.value;
});
const topSheetPage = computed(() => {
  if (transitionDir.value === "prev") return peekTarget.value?.page || null;
  return currentPages.value[currentPageIdx.value] || { isFirstPage: true, chunks: [{ text: "正在加载...", noIndent: false, paraIdx: 0 }] };
});
const underlayInteraction = computed(() => {
  if (transitionDir.value === "next" && peekTarget.value) {
    return peekTarget.value.pageIndex >= peekTarget.value.totalPages - 1
      ? chapterEndInteraction(peekTarget.value.chapter)
      : null;
  }
  if (transitionDir.value === "prev" && currentPageIdx.value >= Math.max(0, currentPages.value.length - 1)) {
    return chapterEndInteraction(activeChapter.value);
  }
  return null;
});
const topSheetInteraction = computed(() => {
  if (transitionDir.value === "prev" && peekTarget.value) {
    return peekTarget.value.pageIndex >= peekTarget.value.totalPages - 1
      ? chapterEndInteraction(peekTarget.value.chapter)
      : null;
  }
  const total = currentPages.value.length;
  if (!total || currentPageIdx.value < total - 1) return null;
  return chapterEndInteraction(activeChapter.value);
});
const topSheetChapterTitle = computed(() => chapterLabel(topSheetChapter.value));
const topSheetPageLabel = computed(() => {
  if (transitionDir.value === "prev" && peekTarget.value) {
    return `${peekTarget.value.pageIndex + 1} / ${peekTarget.value.totalPages} 页`;
  }
  const total = Math.max(1, currentPages.value.length);
  const cur = Math.min(currentPageIdx.value + 1, total);
  const pct = Math.round((cur / total) * 100);
  return `${cur} / ${total} 页 · 本章 ${pct}%`;
});

const topSheetTransformStyle = computed(() => {
  const tx = sheetOffsetPx.value;
  if (tx === 0 && !transitionDir.value) return {};
  if (prefs.pageMode === "curl" && transitionDir.value === "next") {
    const ratio = Math.min(1, Math.abs(tx) / Math.max(1, frameWidthPx.value));
    const skew = (-ratio * 1.4).toFixed(2);
    return {
      transform: `translate3d(${tx}px, 0, 0) skewY(${skew}deg)`
    };
  }
  return {
    transform: `translate3d(${tx}px, 0, 0)`
  };
});

const curlFlapStyle = computed(() => {
  const fw = Math.max(1, frameWidthPx.value);
  const ratio = Math.min(1, Math.max(0, 1 - (fw + sheetOffsetPx.value) / fw));
  const flapW = Math.min(68, Math.max(18, Math.abs(sheetOffsetPx.value) * 0.22));
  return {
    width: `${flapW}px`,
    opacity: Math.min(0.95, 0.35 + ratio * 0.6)
  };
});

// Load & cache chapter content
async function ensureChapterLoaded(ch) {
  const file = ch?.filename;
  if (!file) throw new Error("未找到章节，请刷新目录后重试");
  if (chapterCache[file]) return chapterCache[file];
  if (!pendingChapters.has(file)) {
    const pending = props.fetchChapterContent(ch).then((data) => {
      if (typeof data?.content !== "string") throw new Error("章节数据异常，请重试");
      writeChapterCache(file, data.content, data.audit ?? null);
      return chapterCache[file];
    }).finally(() => pendingChapters.delete(file));
    pendingChapters.set(file, pending);
  }
  return pendingChapters.get(file);
}

function scheduleIdlePrepaginate(ch) {
  // Never fall back to setTimeout here: chapterNavigation.test.js mocks setTimeout for fetch timeouts!
  if (disposed || prefs.pageMode === "scroll" || typeof requestIdleCallback !== "function") return;
  requestIdleCallback(() => {
    if (!disposed && prefs.pageMode !== "scroll" && ch?.filename && chapterCache[ch.filename]) {
      paginateChapter(ch);
    }
  });
}

function preloadNeighbors(idx) {
  const nextCh = props.chapters[idx + 1];
  const prevCh = props.chapters[idx - 1];
  if (nextCh) {
    if (!chapterCache[nextCh.filename]) {
      ensureChapterLoaded(nextCh).then(() => scheduleIdlePrepaginate(nextCh)).catch(() => {});
    } else {
      scheduleIdlePrepaginate(nextCh);
    }
  }
  if (prevCh) {
    if (!chapterCache[prevCh.filename]) {
      ensureChapterLoaded(prevCh).then(() => scheduleIdlePrepaginate(prevCh)).catch(() => {});
    } else {
      scheduleIdlePrepaginate(prevCh);
    }
  }
}

// Measure & paginate a loaded chapter into exact viewport-fitting pages
function paginateChapter(ch, { force = false } = {}) {
  const fn = ch?.filename;
  const cached = fn ? chapterCache[fn] : null;
  const box = measureBoxRef.value;
  const boxMetrics = resolvePaginationBox();
  if (!fn || !cached || !box || !boxMetrics) return [];

  const sig = `${Math.round(boxMetrics.width)}x${Math.round(boxMetrics.height)}:${prefs.fontSize}:${prefs.lineHeight}:${prefs.fontFamily}:${chapterRev[fn] || 0}`;
  if (!force && pagesMap[fn] && pagesSignatureMap[fn] === sig) {
    return pagesMap[fn];
  }
  if (box.style && typeof box.style === "object") {
    box.style.width = `${boxMetrics.width}px`;
  }
  const maxH = boxMetrics.height;
  const paragraphs = splitParagraphs(cached.content, ch);
  if (paragraphs.length === 0) {
    const empty = [{ isFirstPage: true, chunks: [{ text: "（本章暂无正文）", noIndent: false, paraIdx: 0 }], startChar: 0, endChar: 0 }];
    pagesMap[fn] = empty;
    pagesSignatureMap[fn] = sig;
    return empty;
  }

  const pages = [];
  let pageIdx = 0;
  let pCursor = 0;
  let splitOffset = 0;
  let charCounter = 0;

  while (pCursor < paragraphs.length) {
    const isFirstPage = pageIdx === 0;
    const pageChunks = [];
    const pageStartChar = charCounter;
    box.innerHTML = "";

    if (isFirstPage) {
      const h2 = document.createElement("h2");
      h2.className = "tnr-chap-heading font-serif-tang";
      h2.textContent = chapterLabel(ch);
      box.appendChild(h2);
    }

    while (pCursor < paragraphs.length) {
      const fullPara = paragraphs[pCursor];
      const remText = splitOffset > 0 ? fullPara.slice(splitOffset) : fullPara;
      const pEl = document.createElement("p");
      pEl.className = splitOffset > 0 ? "tnr-p no-indent" : "tnr-p";
      pEl.textContent = remText;
      box.appendChild(pEl);

      if (box.scrollHeight <= maxH) {
        pageChunks.push({ text: remText, noIndent: splitOffset > 0, paraIdx: pCursor });
        charCounter += remText.length;
        pCursor++;
        splitOffset = 0;
      } else {
        // Overflowed! Binary search max fitting slice of remText on this page
        let lo = 1;
        let hi = remText.length - 1;
        let best = 0;
        while (lo <= hi) {
          const mid = (lo + hi) >> 1;
          pEl.textContent = remText.slice(0, mid);
          if (box.scrollHeight <= maxH) {
            best = mid;
            lo = mid + 1;
          } else {
            hi = mid - 1;
          }
        }

        if (best >= 12 || pageChunks.length === 0) {
          const take = Math.max(1, best || Math.min(remText.length, 40));
          const head = remText.slice(0, take);
          pageChunks.push({ text: head, noIndent: splitOffset > 0, paraIdx: pCursor });
          charCounter += head.length;
          splitOffset += take;
          if (splitOffset >= fullPara.length) {
            pCursor++;
            splitOffset = 0;
          }
        } else {
          // Put entire paragraph on next page cleanly
          box.removeChild(pEl);
        }
        break;
      }
    }

    pages.push({
      isFirstPage,
      chunks: pageChunks,
      startChar: pageStartChar,
      endChar: charCounter
    });
    pageIdx++;
    if (pageIdx > 500) break; // safety cap
  }

  pagesMap[fn] = pages;
  pagesSignatureMap[fn] = sig;
  return pages;
}

function repaginateCurrentAndRestoreAnchor() {
  if (prefs.pageMode === "scroll" || !activeChapter.value) return;
  const pages = paginateChapter(activeChapter.value);
  if (!pages.length) return;
  const anchor = currentCharAnchor.value;
  let targetIdx = pages.findIndex((p) => anchor >= p.startChar && anchor < p.endChar);
  if (targetIdx < 0) targetIdx = Math.min(currentPageIdx.value, pages.length - 1);
  currentPageIdx.value = Math.max(0, targetIdx);
}

watch(
  [() => prefs.fontSize, () => prefs.lineHeight, () => prefs.fontFamily],
  () => {
    nextTick(() => repaginateCurrentAndRestoreAnchor());
  }
);

watch(
  currentPageIdx,
  (idx) => {
    const p = currentPages.value[idx];
    if (p) currentCharAnchor.value = p.startChar;
  }
);

watch([currentPageIdx, activeChapter], reportPageProgress, { flush: "post" });

// Measure container size & sync real .tnr-page-content inner dimensions
function updateStageMetrics() {
  if (!pagedStageRef.value) return;
  const rect = pagedStageRef.value.getBoundingClientRect();
  const cW = viewportContentRef.value?.clientWidth || 0;
  const cH = viewportContentRef.value?.clientHeight || 0;
  let changed = false;
  if (rect.width > 0 && rect.height > 0) {
    if (Math.abs(rect.width - stageSize.width) > 1 || Math.abs(rect.height - stageSize.height) > 1) {
      changed = true;
    }
    stageSize.width = rect.width;
    stageSize.height = rect.height;
  }
  if (cW > 0 && cH > 0) {
    if (Math.abs(cW - contentBoxSize.width) > 1 || Math.abs(cH - contentBoxSize.height) > 1) {
      changed = true;
    }
    contentBoxSize.width = cW;
    contentBoxSize.height = cH;
  }
  if (changed) {
    repaginateCurrentAndRestoreAnchor();
  }
}

function bindPagedStageObserver(el, oldEl = null) {
  if (oldEl && resizeObserver) {
    try { resizeObserver.unobserve(oldEl); } catch {}
  }
  if (!el) {
    contentBoxSize.width = 0;
    contentBoxSize.height = 0;
    return;
  }
  updateStageMetrics();
  if (!resizeObserver && typeof ResizeObserver !== "undefined") {
    resizeObserver = new ResizeObserver(() => updateStageMetrics());
  }
  resizeObserver?.observe(el);
}

watch(
  pagedStageRef,
  (el, oldEl) => bindPagedStageObserver(el, oldEl),
  { flush: "post" }
);

// Only prepare a swipe preview from local data. A slow fetch belongs to the
// committed turn (pointerup), never to a gesture that may already be over.
function resolveTargetPage(direction) {
  const pages = currentPages.value;
  const chapterIdx = props.chapters.findIndex((ch) => ch.filename === activeChapter.value?.filename);
  if (chapterIdx < 0 || !pages[currentPageIdx.value]) return undefined;
  const step = direction === "next" ? 1 : -1;
  const idx = currentPageIdx.value + step;
  if (pages[idx]) return { chapter: activeChapter.value, pageIndex: idx, totalPages: pages.length, page: pages[idx] };
  const chapter = props.chapters[chapterIdx + step];
  if (!chapter) return null; // The only case that means a real book boundary.
  const neighborPages = paginateChapter(chapter);
  const pageIndex = step > 0 ? 0 : Math.max(0, neighborPages.length - 1);
  return { chapter, pageIndex, totalPages: neighborPages.length, page: neighborPages[pageIndex] };
}

function showChapterLoadError(error) {
  stopAutoScroll();
  if (!disposed) emit("toast", error?.message || "章节加载失败，请重试");
}

function commitActiveChapter(ch) {
  if (!ch || ch.filename === activeChapter.value?.filename) return;
  activeChapter.value = ch;
  emit("chapter-change", ch);
  ensureChapterExtras(ch);
  preloadNeighbors(activeChapterIdx.value);
}

async function animateTurn(direction) {
  if (transitionDir.value || isTransitionAnimating.value || loadingChapter.value || dragState.active) return;
  let target = resolveTargetPage(direction);
  if (target === null) {
    emit("toast", direction === "next" ? "已是全书最新章末页" : "已是全书第一章首页");
    stopAutoScroll();
    return;
  }
  if (target && !target.page) {
    loadingChapter.value = true;
    try {
      await ensureChapterLoaded(target.chapter);
      if (disposed || prefs.pageMode === "scroll") return;
      target = resolveTargetPage(direction);
    } catch (error) {
      showChapterLoadError(error);
      return;
    } finally {
      loadingChapter.value = false;
    }
  }
  if (!target?.page) {
    showChapterLoadError(new Error("章节尚未就绪，请重试"));
    return;
  }

  const gen = ++turnGen;
  const fw = frameWidthPx.value;
  peekTarget.value = target;
  transitionDir.value = direction;
  isTransitionAnimating.value = false;
  sheetOffsetPx.value = direction === "next" ? 0 : -fw;

  await nextTick();
  if (disposed || gen !== turnGen) return;

  if (typeof requestAnimationFrame === "function") {
    turnRaf = requestAnimationFrame(() => {
      turnRaf = null;
      if (disposed || gen !== turnGen) return;
      isTransitionAnimating.value = true;
      sheetOffsetPx.value = direction === "next" ? -fw : 0;
    });
  } else {
    isTransitionAnimating.value = true;
    sheetOffsetPx.value = direction === "next" ? -fw : 0;
  }

  turnTimer = setTimeout(() => {
    turnTimer = null;
    if (disposed || gen !== turnGen) return;
    const chChanged = target.chapter.filename !== activeChapter.value?.filename;
    commitActiveChapter(target.chapter);
    currentPageIdx.value = target.pageIndex;
    currentCharAnchor.value = target.page?.startChar || 0;
    isTransitionAnimating.value = false;
    transitionDir.value = "";
    sheetOffsetPx.value = 0;
    peekTarget.value = null;
    hapticFeedback();
    if (chChanged) {
      emit("toast", `已翻入：${chapterLabel(target.chapter)}`);
    }
  }, 240);
}

function hapticFeedback() {
  try {
    window.TangManGeNative?.hapticTick?.();
  } catch {}
}

// Paged Pointer / Touch Swipe & 3-Zone Tap
async function onPagedPointerDown(e) {
  if (e.button !== undefined && e.button !== 0) return;
  if (activeDrawer.value) return;
  if (isTransitionAnimating.value || loadingChapter.value) return;
  if (e.pointerId !== undefined) {
    try { e.currentTarget?.setPointerCapture?.(e.pointerId); } catch {}
  }
  dragState.active = true;
  dragState.pointerId = e.pointerId;
  dragState.startX = e.clientX;
  dragState.startY = e.clientY;
  dragState.currentX = e.clientX;
  dragState.moved = false;
  dragState.lockedAxis = "";
  dragState.startTime = performance.now();
}

async function onPagedPointerMove(e) {
  if (!dragState.active || e.pointerId !== dragState.pointerId) return;
  const dx = e.clientX - dragState.startX;
  const dy = e.clientY - dragState.startY;
  if (!dragState.lockedAxis) {
    if (Math.abs(dx) < 8 && Math.abs(dy) < 8) return;
    dragState.lockedAxis = Math.abs(dx) >= Math.abs(dy) ? "h" : "v";
    if (dragState.lockedAxis === "h") {
      dragState.moved = true;
      showHud.value = false;
      const dir = dx < 0 ? "next" : "prev";
      const target = resolveTargetPage(dir);
      if (target?.page) {
        peekTarget.value = target;
        transitionDir.value = dir;
        isTransitionAnimating.value = false;
      }
    }
  }
  if (dragState.lockedAxis === "h" && transitionDir.value) {
    const fw = frameWidthPx.value;
    if (transitionDir.value === "next") {
      sheetOffsetPx.value = Math.min(0, Math.max(-fw, dx));
    } else {
      sheetOffsetPx.value = Math.min(0, Math.max(-fw, -fw + Math.max(0, dx)));
    }
  }
  dragState.currentX = e.clientX;
}

async function onPagedPointerUp(e) {
  if (!dragState.active || e.pointerId !== dragState.pointerId) return;
  const dx = e.clientX - dragState.startX;
  const dt = Math.max(1, performance.now() - dragState.startTime);
  const velocity = Math.abs(dx) / dt;
  const wasMoved = dragState.moved;
  dragState.active = false;

  if (wasMoved && transitionDir.value && peekTarget.value) {
    const fw = frameWidthPx.value;
    const commit = Math.abs(dx) > fw * 0.18 || velocity > 0.45;
    const dir = transitionDir.value;
    isTransitionAnimating.value = true;
    const gen = ++turnGen;
    if (commit) {
      sheetOffsetPx.value = dir === "next" ? -fw : 0;
      const target = peekTarget.value;
      turnTimer = setTimeout(() => {
        turnTimer = null;
        if (disposed || gen !== turnGen) return;
        const chChanged = target.chapter.filename !== activeChapter.value?.filename;
        commitActiveChapter(target.chapter);
        currentPageIdx.value = target.pageIndex;
        currentCharAnchor.value = target.page?.startChar || 0;
        isTransitionAnimating.value = false;
        transitionDir.value = "";
        sheetOffsetPx.value = 0;
        peekTarget.value = null;
        hapticFeedback();
        if (chChanged) emit("toast", `已翻入：${chapterLabel(target.chapter)}`);
      }, 220);
    } else {
      // Cancel & bounce back
      sheetOffsetPx.value = dir === "next" ? 0 : -fw;
      turnTimer = setTimeout(() => {
        turnTimer = null;
        if (disposed || gen !== turnGen) return;
        isTransitionAnimating.value = false;
        transitionDir.value = "";
        sheetOffsetPx.value = 0;
        peekTarget.value = null;
      }, 200);
    }
    return;
  }

  // Without a cached preview, resolve the actual turn only on a committed swipe.
  if (wasMoved) {
    if (Math.abs(dx) > frameWidthPx.value * 0.18 || velocity > 0.45) {
      await animateTurn(dx < 0 ? "next" : "prev");
    }
    return;
  }

  // Click / Tap in 3 Zones
  if (showHud.value || activeDrawer.value) {
    closeAllOverlays();
    return;
  }

  const stageRect = pagedStageRef.value?.getBoundingClientRect();
  const relX = stageRect ? (e.clientX - stageRect.left) / Math.max(1, stageRect.width) : 0.5;
  if (relX < 0.3) {
    animateTurn("prev");
  } else if (relX > 0.7) {
    animateTurn("next");
  } else {
    showHud.value = true;
  }
}

function onPagedPointerCancel() {
  dragState.active = false;
  cancelTurnAnimation();
}

function onPagedLostPointerCapture() {
  // Normal pointerup releases capture automatically; only cancel when an active drag lost capture mid-gesture!
  if (dragState.active) {
    onPagedPointerCancel();
  }
}

function onPagedWheel(e) {
  if (activeDrawer.value || editingChapter.value) return;
  const now = performance.now();
  if (now - lastWheelTime < 170) return;
  if (Math.abs(e.deltaY) < 12 && Math.abs(e.deltaX) < 12) return;
  lastWheelTime = now;
  const delta = Math.abs(e.deltaY) >= Math.abs(e.deltaX) ? e.deltaY : e.deltaX;
  if (delta > 0) animateTurn("next");
  else animateTurn("prev");
}

// ===========================================
// Mode C: Continuous Vertical Smooth Scroll
// ===========================================
const hasNextStreamChapter = computed(() => {
  if (!streamChapters.value.length) return false;
  const lastFn = streamChapters.value[streamChapters.value.length - 1].chapter.filename;
  const idx = props.chapters.findIndex((c) => c.filename === lastFn);
  return idx >= 0 && idx < props.chapters.length - 1;
});

const hasPrevStreamChapter = computed(() => {
  if (!streamChapters.value.length) return false;
  const firstFn = streamChapters.value[0].chapter.filename;
  const idx = props.chapters.findIndex((c) => c.filename === firstFn);
  return idx > 0;
});

async function initScrollStream(ch, offset = 0) {
  loadingChapter.value = true;
  try {
    const loaded = await ensureChapterLoaded(ch);
    nextStreamFailed.value = prevStreamFailed.value = false;
    streamChapters.value = [buildStreamChapterEntry(ch, splitParagraphs(loaded.content, ch))];
    await nextTick();
    scrollStageRef.value?.scrollTo({ top: 0, behavior: "instant" });
    // Also proactively append next chapter if current is short so scrolling is immediately rich
    await nextTick();
    if (scrollStageRef.value && (offset > 0 || scrollStageRef.value.scrollHeight < scrollStageRef.value.clientHeight + 480)) {
      await appendNextChapterToStream();
    }
    await nextTick();
    restoreScrollProgress(ch, offset);
  } finally {
    loadingChapter.value = false;
  }
}

async function appendNextChapterToStream() {
  if (loadingNextStream.value || !streamChapters.value.length) return;
  const lastFn = streamChapters.value[streamChapters.value.length - 1].chapter.filename;
  const idx = props.chapters.findIndex((c) => c.filename === lastFn);
  if (idx < 0 || idx >= props.chapters.length - 1) return;
  const nextCh = props.chapters[idx + 1];
  const stream = streamChapters.value;
  loadingNextStream.value = true;
  try {
    const loaded = await ensureChapterLoaded(nextCh);
    if (stream !== streamChapters.value || disposed) return false;
    stream.push(buildStreamChapterEntry(nextCh, splitParagraphs(loaded.content, nextCh)));
    nextStreamFailed.value = false;
    preloadNeighbors(idx + 1);
    return true;
  } catch (error) {
    if (stream === streamChapters.value && !disposed) {
      nextStreamFailed.value = true;
      showChapterLoadError(error);
    }
    return false;
  } finally {
    loadingNextStream.value = false;
  }
}

async function prependPrevChapterToStream() {
  if (loadingPrevStream.value || !streamChapters.value.length) return;
  const firstFn = streamChapters.value[0].chapter.filename;
  const idx = props.chapters.findIndex((c) => c.filename === firstFn);
  if (idx <= 0) return;
  const prevCh = props.chapters[idx - 1];
  const stream = streamChapters.value;
  loadingPrevStream.value = true;
  try {
    const el = scrollStageRef.value;
    const prevScrollHeight = el ? el.scrollHeight : 0;
    const prevScrollTop = el ? el.scrollTop : 0;
    const loaded = await ensureChapterLoaded(prevCh);
    if (stream !== streamChapters.value || disposed) return;
    stream.unshift(buildStreamChapterEntry(prevCh, splitParagraphs(loaded.content, prevCh)));
    prevStreamFailed.value = false;
    await nextTick();
    if (el) el.scrollTop = prevScrollTop + el.scrollHeight - prevScrollHeight;
  } catch (error) {
    if (stream === streamChapters.value && !disposed) {
      prevStreamFailed.value = true;
      showChapterLoadError(error);
    }
  } finally {
    loadingPrevStream.value = false;
  }
}

function processStreamScroll() {
  streamScrollRaf = null;
  const el = scrollStageRef.value;
  if (!el || loadingChapter.value || disposed) return;
  const remain = el.scrollHeight - el.scrollTop - el.clientHeight;
  if (remain < 520 && hasNextStreamChapter.value && !nextStreamFailed.value) {
    appendNextChapterToStream();
  }
  const midY = el.getBoundingClientRect().top + Math.min(220, el.clientHeight * 0.35);
  const articleEls = el.querySelectorAll(".tnr-stream-chapter");
  let visibleFn = "";
  for (const node of articleEls) {
    const r = node.getBoundingClientRect();
    if (r.top <= midY && r.bottom >= midY - 40) {
      visibleFn = node.getAttribute("data-chapter-file") || "";
      break;
    }
  }
  if (!visibleFn && articleEls.length > 0) {
    visibleFn = articleEls[0].getAttribute("data-chapter-file") || "";
  }
  if (visibleFn && visibleFn !== activeChapter.value?.filename) {
    const found = props.chapters.find((c) => c.filename === visibleFn);
    if (found) commitActiveChapter(found);
  }
  queueScrollProgress();
}

function onStreamScroll() {
  if (typeof requestAnimationFrame !== "function") {
    processStreamScroll();
    return;
  }
  if (streamScrollRaf === null) {
    streamScrollRaf = requestAnimationFrame(processStreamScroll);
  }
}

function onScrollPointerDown(e) {
  scrollPointerDownPos = { x: e.clientX, y: e.clientY, t: performance.now() };
}

function onScrollPointerUp(e) {
  const dx = Math.abs(e.clientX - scrollPointerDownPos.x);
  const dy = Math.abs(e.clientY - scrollPointerDownPos.y);
  const dt = performance.now() - scrollPointerDownPos.t;
  if (dx < 8 && dy < 8 && dt < 360) {
    if (showHud.value || activeDrawer.value) {
      closeAllOverlays();
    } else {
      showHud.value = true;
    }
  }
}

// ===========================================
// Chapter Jump & Controls
// ===========================================
async function jumpToChapterByIndex(idx, closeOverlaysAfter = true) {
  if (idx < 0 || idx >= props.chapters.length || loadingChapter.value) return false;
  if (transitionDir.value) cancelTurnAnimation();
  const ch = props.chapters[idx];
  flushScrollProgress();
  loadingChapter.value = true;
  try {
    await ensureChapterLoaded(ch);
    if (disposed) return false;
    const offset = progressEntryFor(ch)?.char_offset || 0;
    if (prefs.pageMode === "scroll") {
      await initScrollStream(ch, offset);
      commitActiveChapter(ch);
    } else {
      if (!paginateChapter(ch).length) throw new Error("章节尚未就绪，请重试");
      commitActiveChapter(ch);
      restorePageProgress(offset);
    }
  } catch (error) {
    if (ttsPlaying.value) stopTts();
    showChapterLoadError(error);
    return false;
  } finally {
    loadingChapter.value = false;
  }
  if (prefs.pageMode === "scroll") queueScrollProgress();
  else reportPageProgress();
  if (closeOverlaysAfter) closeAllOverlays();
  if (ttsPlaying.value) {
    restartTtsForActiveChapter();
  }
  return true;
}

async function selectChapterFromToc(ch) {
  const idx = props.chapters.findIndex((c) => c.filename === ch.filename);
  if (idx >= 0) await jumpToChapterByIndex(idx, true);
}

async function switchPageMode(mode) {
  if (prefs.pageMode === mode || loadingChapter.value) return;
  if (transitionDir.value) cancelTurnAnimation();
  const article = scrollArticle(activeChapter.value);
  const stage = scrollStageRef.value;
  const offset = article && stage
    ? scrollOffsetAt(article, stage.getBoundingClientRect().top, findStreamEntry(activeChapter.value))
    : currentPages.value[currentPageIdx.value]?.startChar || 0;
  flushScrollProgress();
  prefs.pageMode = mode;
  await nextTick();
  if (mode === "scroll") {
    await initScrollStream(activeChapter.value, offset);
    queueScrollProgress();
  } else {
    updateStageMetrics();
    paginateChapter(activeChapter.value);
    restorePageProgress(offset);
    reportPageProgress();
  }
}

function selectTheme(id) {
  prefs.theme = id;
  if (id !== "obsidian") prefs.lastDayTheme = id;
}

function toggleDayNight() {
  if (prefs.theme === "obsidian") {
    prefs.theme = prefs.lastDayTheme && prefs.lastDayTheme !== "obsidian" ? prefs.lastDayTheme : "sepia";
  } else {
    prefs.lastDayTheme = prefs.theme;
    prefs.theme = "obsidian";
  }
}

function onScrubInput(e) {
  isScrubbing.value = true;
  scrubIdx.value = Number(e.target.value);
}

async function onScrubCommit(e) {
  const target = Number(e.target.value);
  isScrubbing.value = false;
  scrubIdx.value = null;
  await jumpToChapterByIndex(target, false);
}

function openSheet(name) {
  activeDrawer.value = activeDrawer.value === name ? "" : name;
  showHud.value = true;
  if (activeDrawer.value === "toc") {
    nextTick(() => {
      const cur = tocListRef.value?.querySelector(".tnr-toc-item.active");
      cur?.scrollIntoView({ block: "center" });
    });
  }
}

function closeAllOverlays() {
  activeDrawer.value = "";
  showAuditPanel.value = false;
  showHud.value = false;
}

// ===========================================
// Edit / Audit / Comic / Delete
// ===========================================
function draftStorageKey(ch) {
  return `tmg_draft:${props.bookId || "book"}:${ch?.filename || ""}`;
}

watch(draftContent, (val) => {
  if (!editingChapter.value || !activeChapter.value?.filename) return;
  const saved = chapterCache[activeChapter.value.filename]?.content ?? "";
  const key = draftStorageKey(activeChapter.value);
  if (val === saved) safeSessionStorage.remove(key);
  else safeSessionStorage.set(key, val);
});

async function enterEditMode() {
  cancelTurnAnimation();
  stopListenAndAuto();
  const article = scrollArticle(activeChapter.value);
  const stage = scrollStageRef.value;
  preEditCharOffset =
    prefs.pageMode === "scroll" && article && stage
      ? scrollOffsetAt(article, stage.getBoundingClientRect().top, findStreamEntry(activeChapter.value))
      : currentCharAnchor.value;

  const loaded = await ensureChapterLoaded(activeChapter.value);
  const baseText = loaded?.content ?? props.initialContent ?? "";
  const stashed = safeSessionStorage.get(draftStorageKey(activeChapter.value));
  if (typeof stashed === "string" && stashed !== baseText) {
    draftContent.value = stashed;
    emit("toast", "已恢复上次未保存的编辑草稿");
  } else {
    draftContent.value = baseText;
  }
  editingChapter.value = true;
  showHud.value = false;
  activeDrawer.value = "";
  syncNativeHardware();
}

async function handleSaveEdit() {
  if (localSavingEdit.value || props.savingChapter) return;
  const targetCh = activeChapter.value;
  const targetFile = targetCh?.filename;
  const nextText = draftContent.value;
  const anchorToRestore = preEditCharOffset;
  if (!targetFile) return;

  localSavingEdit.value = true;
  let returnedAudit;
  try {
    if (typeof props.saveChapterContent === "function") {
      const res = await props.saveChapterContent({ chapter: targetCh, content: nextText });
      if (res === false || res?.ok === false) {
        return;
      }
      if (res && typeof res === "object" && "audit" in res) {
        returnedAudit = res.audit;
      }
    } else {
      emit("save-chapter", { chapter: targetCh, content: nextText });
    }
  } catch (err) {
    emit("toast", err?.message || "章节保存失败，编辑草稿已保留在本地");
    return;
  } finally {
    localSavingEdit.value = false;
  }

  safeSessionStorage.remove(draftStorageKey(targetCh));
  const auditVal = returnedAudit !== undefined ? returnedAudit : activeAudit.value;
  writeChapterCache(targetFile, nextText, auditVal);

  // Exit editing FIRST so v-else mounts measureBoxRef / viewportContentRef / scrollStageRef
  editingChapter.value = false;
  syncNativeHardware();
  await nextTick();
  if (disposed || activeChapter.value?.filename !== targetFile) return;

  if (prefs.pageMode === "scroll") {
    await initScrollStream(activeChapter.value, anchorToRestore);
    queueScrollProgress();
  } else {
    updateStageMetrics();
    paginateChapter(activeChapter.value, { force: true });
    restorePageProgress(anchorToRestore);
    reportPageProgress();
  }
}

function applyChapterContent(filename, content, audit = undefined) {
  if (!filename || typeof content !== "string") return false;
  const prevAudit = chapterCache[filename]?.audit ?? null;
  writeChapterCache(filename, content, audit !== undefined ? audit : prevAudit);
  safeSessionStorage.remove(`tmg_draft:${props.bookId || "book"}:${filename}`);

  // Update continuous stream in place without resetting scrollTop to 0
  const idx = streamChapters.value.findIndex((item) => item.chapter?.filename === filename);
  if (idx >= 0) {
    const chObj = streamChapters.value[idx].chapter;
    streamChapters.value.splice(idx, 1, buildStreamChapterEntry(chObj, splitParagraphs(content, chObj)));
  }

  if (editingChapter.value && activeChapter.value?.filename === filename) {
    draftContent.value = content;
    return true;
  }
  if (!editingChapter.value && activeChapter.value?.filename === filename && prefs.pageMode !== "scroll") {
    repaginateCurrentAndRestoreAnchor();
  }
  return true;
}

async function openAuditPanel() {
  emit("run-audit", activeChapter.value);
  showAuditPanel.value = true;
}

async function handleAutoFix() {
  const loaded = await ensureChapterLoaded(activeChapter.value);
  emit("run-autofix", {
    chapter: activeChapter.value,
    content: loaded?.content || draftContent.value
  });
}

// ===========================================
// TTS & Auto-Scroll / Auto-Page
// ===========================================
function isTtsChunkActive(fn, pIdx) {
  return ttsPlaying.value && ttsState.filename === fn && ttsState.paraIdx === pIdx;
}

function resolveScrollStartPara() {
  const stage = scrollStageRef.value;
  const article = scrollArticle(activeChapter.value);
  if (!stage || !article) return 0;
  const topLine = stage.getBoundingClientRect().top + 42;
  const pNodes = article.querySelectorAll(".tnr-p");
  for (let i = 0; i < pNodes.length; i++) {
    if (pNodes[i].getBoundingClientRect().bottom > topLine) return i;
  }
  return 0;
}

function scrollActiveTtsIntoView() {
  if (prefs.pageMode !== "scroll" || !scrollStageRef.value) return;
  nextTick(() => {
    const activeEl = scrollStageRef.value?.querySelector?.(".tnr-p.tts-active");
    activeEl?.scrollIntoView?.({ block: "center", behavior: "smooth" });
  });
}

function toggleTts() {
  if (ttsPlaying.value) {
    stopTts();
    return;
  }
  if (!ttsSupported.value) {
    emit("toast", "当前环境未内置语音朗读引擎，可使用自动阅读滚屏");
    return;
  }
  stopAutoScroll();
  ttsPlaying.value = true;
  const startPara =
    prefs.pageMode === "scroll"
      ? resolveScrollStartPara()
      : currentPages.value[currentPageIdx.value]?.chunks?.[0]?.paraIdx || 0;
  speakParagraphFrom(activeChapter.value, startPara);
}

function restartTtsForActiveChapter() {
  const synth = getSpeechSynth();
  if (!synth) return;
  ttsGen++;
  try { synth.cancel(); } catch {}
  speakParagraphFrom(activeChapter.value, 0);
}

async function advanceTtsToNextChapter(nextIdx) {
  if (!ttsPlaying.value || disposed) return;
  if (loadingChapter.value) {
    stopTts();
    emit("toast", "正在加载章节，朗读已暂停");
    return;
  }
  const ok = await jumpToChapterByIndex(nextIdx, false);
  if (!ok && ttsPlaying.value) {
    stopTts();
  }
}

function speakParagraphFrom(ch, pIdx) {
  if (!ttsPlaying.value || !ch?.filename || disposed) return;
  const synth = getSpeechSynth();
  const UtterCtor = globalThis.SpeechSynthesisUtterance;
  if (!synth || typeof UtterCtor !== "function") {
    stopTts();
    return;
  }
  const loaded = chapterCache[ch.filename];
  const paras = splitParagraphs(loaded?.content || "", ch);
  if (pIdx >= paras.length) {
    const idx = props.chapters.findIndex((c) => c.filename === ch.filename);
    if (idx >= 0 && idx < props.chapters.length - 1) {
      void advanceTtsToNextChapter(idx + 1);
    } else {
      stopTts();
      emit("toast", "全书朗读完毕");
    }
    return;
  }
  ttsState.filename = ch.filename;
  ttsState.paraIdx = pIdx;

  if (prefs.pageMode !== "scroll") {
    const targetPage = currentPages.value.findIndex((pg) => pg.chunks.some((ck) => ck.paraIdx === pIdx));
    if (targetPage >= 0 && targetPage !== currentPageIdx.value) {
      currentPageIdx.value = targetPage;
    }
  } else {
    scrollActiveTtsIntoView();
  }

  const gen = ++ttsGen;
  const utter = new UtterCtor(paras[pIdx]);
  utter.lang = "zh-CN";
  utter.rate = ttsRate.value;
  utter.onend = () => {
    if (disposed || !ttsPlaying.value || gen !== ttsGen) return;
    speakParagraphFrom(ch, pIdx + 1);
  };
  utter.onerror = (ev) => {
    if (gen !== ttsGen) return;
    const code = String(ev?.error || "").toLowerCase();
    if (code === "canceled" || code === "cancelled" || code === "interrupted") {
      return;
    }
    ttsPlaying.value = false;
    ttsState.filename = "";
    ttsState.paraIdx = -1;
  };
  try { synth.cancel(); } catch {}
  synth.speak(utter);
}

function setTtsRate(r) {
  ttsRate.value = r;
  if (ttsPlaying.value) {
    speakParagraphFrom(activeChapter.value, Math.max(0, ttsState.paraIdx));
  }
}

function stopTts() {
  ttsGen++;
  ttsPlaying.value = false;
  ttsState.filename = "";
  ttsState.paraIdx = -1;
  try {
    getSpeechSynth()?.cancel();
  } catch {}
}

function clearAutoScrollTimers() {
  clearInterval(autoTimer);
  autoTimer = null;
  if (autoRaf !== null && typeof cancelAnimationFrame === "function") {
    cancelAnimationFrame(autoRaf);
  }
  autoRaf = null;
  autoLastTs = 0;
  autoScrollCarry = 0;
}

function stepSmoothAutoScroll(ts) {
  autoRaf = null;
  if (!autoScrollActive.value || prefs.pageMode !== "scroll" || disposed) return;
  const el = scrollStageRef.value;
  if (el) {
    const dt = autoLastTs > 0 ? Math.min(80, Math.max(4, ts - autoLastTs)) : 16.67;
    const pxPerSec = 18 + prefs.autoScrollSpeed * 22;
    autoScrollCarry += (pxPerSec * dt) / 1000;
    const wholePx = Math.trunc(autoScrollCarry);
    if (wholePx >= 1) {
      el.scrollTop += wholePx;
      autoScrollCarry -= wholePx;
    }
  }
  autoLastTs = ts;
  if (typeof requestAnimationFrame === "function") {
    autoRaf = requestAnimationFrame(stepSmoothAutoScroll);
  }
}

function toggleAutoScroll() {
  if (autoScrollActive.value) {
    stopAutoScroll();
  } else {
    stopTts();
    autoScrollActive.value = true;
    closeAllOverlays();
    scheduleAutoScrollTick();
  }
}

function scheduleAutoScrollTick() {
  clearAutoScrollTimers();
  if (!autoScrollActive.value) return;
  if (prefs.pageMode === "scroll") {
    if (typeof requestAnimationFrame === "function") {
      autoRaf = requestAnimationFrame(stepSmoothAutoScroll);
    } else {
      autoTimer = setInterval(() => {
        if (scrollStageRef.value) scrollStageRef.value.scrollTop += prefs.autoScrollSpeed * 1.2;
      }, 32);
    }
  } else {
    const intervalMs = Math.max(2500, (7 - prefs.autoScrollSpeed) * 1800);
    autoTimer = setInterval(() => {
      animateTurn("next");
    }, intervalMs);
  }
}

function stopAutoScroll() {
  autoScrollActive.value = false;
  clearAutoScrollTimers();
}

function stopListenAndAuto() {
  stopTts();
  stopAutoScroll();
}

watch(
  () => [prefs.autoScrollSpeed, prefs.pageMode],
  () => {
    if (autoScrollActive.value) scheduleAutoScrollTick();
  }
);

// ===========================================
// Volume Key, Keyboard & Native Bridge Hooks
// ===========================================
function prevPageOrScrollUp() {
  if (editingChapter.value) return;
  if (prefs.pageMode === "scroll") {
    const el = scrollStageRef.value;
    if (!el) return;
    if (el.scrollTop <= 10 && hasPrevStreamChapter.value) {
      prependPrevChapterToStream();
    } else {
      el.scrollBy({ top: -Math.round(el.clientHeight * 0.82), behavior: "smooth" });
    }
  } else {
    animateTurn("prev");
  }
}

function nextPageOrScrollDown() {
  if (editingChapter.value) return;
  if (prefs.pageMode === "scroll") {
    const el = scrollStageRef.value;
    if (!el) return;
    const remain = el.scrollHeight - el.scrollTop - el.clientHeight;
    if (remain < 120 && hasNextStreamChapter.value) {
      appendNextChapterToStream().then((appended) => {
        if (appended) el.scrollBy({ top: Math.round(el.clientHeight * 0.82), behavior: "smooth" });
      });
    } else {
      el.scrollBy({ top: Math.round(el.clientHeight * 0.82), behavior: "smooth" });
    }
  } else {
    animateTurn("next");
  }
}

function onRootKeyDown(e) {
  if (e.defaultPrevented || e.isComposing || document.querySelector("dialog[open]")) return;
  if (e.key === "Escape") {
    e.preventDefault();
    if (!e.repeat) handleBack();
    return;
  }
  if (editingChapter.value || activeDrawer.value || e.target?.closest?.("input, textarea, select, [contenteditable=true]")) return;
  if (e.key === " " && showHud.value && e.target?.closest?.("button")) return;
  if (e.key === "ArrowRight" || e.key === "PageDown" || (e.key === " " && prefs.pageMode !== "scroll")) {
    e.preventDefault();
    nextPageOrScrollDown();
  } else if (e.key === "ArrowLeft" || e.key === "PageUp") {
    e.preventDefault();
    prevPageOrScrollUp();
  }
}

function readerThemeBarHex(themeId) {
  return (
    {
      ivory: "#F8F5EE",
      sepia: "#EFE4CE",
      jade: "#CCE0CD",
      warm: "#F2DEBE",
      ink: "#D7E4E7",
      obsidian: "#141416"
    }[themeId] || "#F8F5EE"
  );
}

function syncNativeHardware() {
  try {
    const nat = window.MoShuNative || window.TangManGeNative;
    if (!nat) return;
    const volOn = Boolean(prefs.volumeKeyTurn && !editingChapter.value);
    nat.setVolumeTurnEnabled?.(volOn);
    nat.setVolumeKeyIntercept?.(volOn);
    nat.setKeepScreenOn?.(Boolean(prefs.keepScreenOn));
    nat.setImmersiveMode?.(true);
    nat.setSystemBarTheme?.(prefs.theme === "obsidian", readerThemeBarHex(prefs.theme));
    if (prefs.brightness < 100) {
      nat.setScreenBrightness?.(Math.max(0.15, prefs.brightness / 100));
    } else {
      nat.setScreenBrightness?.(-1);
    }
  } catch {}
}

watch(
  prefs,
  () => {
    safeStorage.set(PREFS_KEY, JSON.stringify({ ...prefs }));
    syncNativeHardware();
  },
  { deep: true }
);

watch(
  () => props.initialAudit,
  (val) => {
    const firstFile = props.currentChapter?.filename;
    if (firstFile && chapterCache[firstFile]) {
      chapterCache[firstFile].audit = val;
    }
  }
);

function handleBack() {
  if (editingChapter.value) {
    editingChapter.value = false;
    syncNativeHardware();
    nextTick(() => {
      if (!disposed && prefs.pageMode !== "scroll") {
        updateStageMetrics();
      }
    });
    return true;
  }
  if (activeDrawer.value) {
    activeDrawer.value = "";
    return true;
  }
  if (showAuditPanel.value) {
    showAuditPanel.value = false;
    return true;
  }
  if (showHud.value) {
    showHud.value = false;
    return true;
  }
  emit("close");
  return true;
}

const flushReadingProgress = flushScrollProgress;
defineExpose({ handleBack, flushReadingProgress, applyChapterContent });

onMounted(async () => {
  clockTimer = setInterval(() => {
    clockText.value = formatClock();
  }, 20000);

  window.__onNativeVolumeKey = (dir) => {
    if (dir === "up") prevPageOrScrollUp();
    else nextPageOrScrollDown();
  };
  window.addEventListener("keydown", onRootKeyDown);
  syncNativeHardware();

  await ensureChapterLoaded(activeChapter.value);
  ensureChapterExtras(activeChapter.value);
  await nextTick();
  if (pagedStageRef.value) {
    updateStageMetrics();
    if (!resizeObserver && typeof ResizeObserver !== "undefined") {
      resizeObserver = new ResizeObserver(() => updateStageMetrics());
    }
    resizeObserver?.observe(pagedStageRef.value);
  }
  const offset = progressEntryFor(activeChapter.value)?.char_offset || 0;
  if (prefs.pageMode === "scroll") {
    await initScrollStream(activeChapter.value, offset);
  } else {
    paginateChapter(activeChapter.value);
    restorePageProgress(offset);
  }
  progressReady = true;
  if (prefs.pageMode === "scroll") queueScrollProgress();
  else reportPageProgress();
  window.addEventListener("pagehide", flushScrollProgress);
  preloadNeighbors(activeChapterIdx.value);
});

onBeforeUnmount(() => {
  disposed = true;
  cancelTurnAnimation();
  if (streamScrollRaf !== null && typeof cancelAnimationFrame === "function") {
    cancelAnimationFrame(streamScrollRaf);
    streamScrollRaf = null;
  }
  flushScrollProgress();
  progressReady = false;
  window.removeEventListener("pagehide", flushScrollProgress);
  clearInterval(clockTimer);
  stopListenAndAuto();
  resizeObserver?.disconnect();
  resizeObserver = null;
  window.removeEventListener("keydown", onRootKeyDown);
  if (window.__onNativeVolumeKey) delete window.__onNativeVolumeKey;
  try {
    const nat = window.MoShuNative || window.TangManGeNative;
    if (nat) {
      nat.setVolumeTurnEnabled?.(false);
      nat.setVolumeKeyIntercept?.(false);
      nat.setKeepScreenOn?.(false);
      nat.setImmersiveMode?.(false);
      nat.setSystemBarTheme?.(false, "#FFFFFF");
      nat.setScreenBrightness?.(-1);
    }
  } catch {}
});
</script>

<style scoped>
/* Root & 6 Tomato Themes（默认高质感浅色纸白 ivory，支持一键切换 6 主题与夜间 obsidian） */
.tnr-root {
  --tnr-bg: #ebe7de;
  --tnr-paper: #f8f5ee;
  --tnr-text: #1f1f1f;
  --tnr-muted: #827c72;
  --tnr-accent: #ff5f00;
  --tnr-gold: #d97706;
  --tnr-border: rgba(0, 0, 0, 0.06);
  --tnr-hud-bg: rgba(255, 255, 255, 0.96);
  --tnr-hud-text: #1a1a1a;
  --tnr-hud-sub: #8a919f;
  --tnr-sheet-bg: #ffffff;
  --tnr-card-bg: #f6f7f9;
  --tnr-chip-bg: #f2f3f5;
  --tnr-chip-border: transparent;
  --tnr-active-bg: rgba(255, 95, 0, 0.1);

  position: fixed;
  inset: 0;
  z-index: 260;
  background: var(--tnr-bg);
  color: var(--tnr-text);
  overflow: hidden;
  user-select: none;
  -webkit-tap-highlight-color: transparent;
}

.tnr-root.theme-sepia {
  --tnr-bg: #dfd1b8;
  --tnr-paper: #efe4ce;
  --tnr-text: #2e2418;
  --tnr-muted: #756450;
  --tnr-accent: #b85124;
  --tnr-border: rgba(117, 90, 52, 0.24);
  --tnr-hud-bg: rgba(248, 240, 224, 0.96);
  --tnr-sheet-bg: #fbf5e9;
  --tnr-card-bg: #f3ead7;
}
.tnr-root.theme-jade {
  --tnr-bg: #c1d8c2;
  --tnr-paper: #cce0cd;
  --tnr-text: #1c2e20;
  --tnr-muted: #56735c;
  --tnr-accent: #2c6f46;
  --tnr-border: rgba(44, 111, 70, 0.24);
  --tnr-hud-bg: rgba(235, 244, 235, 0.96);
  --tnr-sheet-bg: #f4faf4;
  --tnr-card-bg: #e6f1e7;
}
.tnr-root.theme-ivory {
  --tnr-bg: #ebe7de;
  --tnr-paper: #f8f5ee;
  --tnr-text: #1f1f1f;
  --tnr-muted: #827c72;
  --tnr-accent: #ff5f00;
}
.tnr-root.theme-warm {
  --tnr-bg: #e7cfac;
  --tnr-paper: #f2debe;
  --tnr-text: #352312;
  --tnr-muted: #846142;
  --tnr-accent: #9b4f15;
  --tnr-hud-bg: rgba(249, 238, 220, 0.96);
  --tnr-sheet-bg: #fcf4e7;
  --tnr-card-bg: #f5e8d2;
}
.tnr-root.theme-ink {
  --tnr-bg: #cad9dd;
  --tnr-paper: #d7e4e7;
  --tnr-text: #1d2c30;
  --tnr-muted: #546c72;
  --tnr-accent: #256474;
  --tnr-hud-bg: rgba(237, 243, 245, 0.96);
  --tnr-sheet-bg: #f5f9fa;
  --tnr-card-bg: #e8f0f2;
}
.tnr-root.theme-obsidian {
  --tnr-bg: #141416;
  --tnr-paper: #141416;
  --tnr-text: #c8c8cc;
  --tnr-muted: #7c7c84;
  --tnr-accent: #ff7a18;
  --tnr-gold: #f5b95b;
  --tnr-border: rgba(255, 255, 255, 0.08);
  --tnr-hud-bg: rgba(20, 20, 22, 0.96);
  --tnr-hud-text: #f3f3f5;
  --tnr-hud-sub: #8f9099;
  --tnr-sheet-bg: #1c1c1f;
  --tnr-card-bg: rgba(255, 255, 255, 0.05);
  --tnr-chip-bg: rgba(255, 255, 255, 0.08);
  --tnr-chip-border: transparent;
  --tnr-active-bg: rgba(255, 122, 24, 0.18);
}

.tnr-root.font-sans {
  font-family: "PingFang SC", "Microsoft YaHei", system-ui, sans-serif;
}
.tnr-root.font-serif {
  font-family: "STZhongsong", "Songti SC", "Noto Serif SC", "SimSun", serif;
}
.tnr-root.font-kai {
  font-family: "Kaiti SC", "STKaiti", "KaiTi", "FangSong", serif;
}

.tnr-brightness-veil {
  position: fixed;
  inset: 0;
  z-index: 295;
  background: #000;
  pointer-events: none;
}

/* Paged Stage (Curl & Slide) */
.tnr-paged-stage {
  position: relative;
  width: 100%;
  height: 100%;
  display: flex;
  justify-content: center;
  touch-action: pan-y;
}

.tnr-book-frame {
  position: relative;
  width: 100%;
  height: 100%;
  overflow: hidden;
  background: var(--tnr-paper);
  box-shadow: 0 0 32px rgba(31, 27, 22, 0.12);
}

.tnr-page-sheet {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  padding: calc(66px + env(safe-area-inset-top, 0px)) 20px calc(34px + env(safe-area-inset-bottom, 0px));
  background: var(--tnr-paper);
  overflow: hidden;
}

@media (min-width: 820px) {
  .tnr-page-sheet {
    padding: calc(48px + env(safe-area-inset-top, 0px)) 42px calc(38px + env(safe-area-inset-bottom, 0px));
  }
}

.tnr-underlay {
  z-index: 1;
}
.tnr-underlay.is-dimmed::after {
  content: "";
  position: absolute;
  inset: 0;
  background: linear-gradient(90deg, rgba(0, 0, 0, 0.22) 0%, rgba(0, 0, 0, 0.04) 36%, transparent 75%);
  pointer-events: none;
}

.tnr-topsheet {
  z-index: 2;
  will-change: transform;
  transform-origin: left center;
}
.tnr-topsheet.is-animating {
  transition: transform 0.24s cubic-bezier(0.22, 0.85, 0.32, 1);
}
.tnr-topsheet.has-edge-shadow {
  box-shadow: 16px 0 36px rgba(0, 0, 0, 0.52);
}

.tnr-curl-flap {
  position: absolute;
  top: 0;
  right: 0;
  bottom: 0;
  background: linear-gradient(
    90deg,
    rgba(0, 0, 0, 0.06) 0%,
    rgba(255, 255, 255, 0.14) 38%,
    rgba(0, 0, 0, 0.28) 82%,
    rgba(0, 0, 0, 0.48) 100%
  );
  border-left: 1px solid rgba(255, 255, 255, 0.12);
  pointer-events: none;
}

.tnr-micro-top {
  position: absolute;
  top: env(safe-area-inset-top, 0px);
  left: 20px;
  right: 20px;
  height: 38px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 11.5px;
  color: var(--tnr-muted);
  pointer-events: none;
}
@media (min-width: 820px) {
  .tnr-micro-top,
  .tnr-micro-bottom {
    left: 42px;
    right: 42px;
  }
}

.tnr-micro-chap {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 78%;
}
.tnr-micro-mode {
  font-size: 10.5px;
  opacity: 0.78;
}

.tnr-micro-bottom {
  position: absolute;
  bottom: env(safe-area-inset-bottom, 0px);
  left: 20px;
  right: 20px;
  height: 30px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 11px;
  color: var(--tnr-muted);
  pointer-events: none;
}

.tnr-page-content {
  flex: 1;
  overflow: hidden;
}
.tnr-page-content.has-note-card {
  overflow-y: auto;
}

/* 章末「作者有话说与互动话题」卡片 */
.tnr-author-note-card {
  position: relative;
  margin-top: 22px;
  padding: 14px 16px 14px 18px;
  border-radius: 12px;
  background: var(--tnr-card-bg);
  border: 0;
  font-size: 13.5px;
  line-height: 1.75;
  color: var(--tnr-text);
  user-select: text;
}
.tnr-author-note-card::before {
  content: "";
  position: absolute;
  left: 0;
  top: 12px;
  bottom: 12px;
  width: 3.5px;
  border-radius: 999px;
  background: var(--tnr-accent);
}
.tnr-author-note-head {
  font-size: 13.5px;
  font-weight: 700;
  color: var(--tnr-accent);
  margin-bottom: 6px;
}
.tnr-author-note-body {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-word;
}
.tnr-author-comments {
  margin: 10px 0 0;
  padding-left: 18px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12.5px;
  color: var(--tnr-muted);
}

.tnr-chap-heading,
.tnr-measure-box :deep(.tnr-chap-heading) {
  font-size: 1.32em;
  line-height: 1.42;
  font-weight: 700;
  margin: 0 0 0.85em 0;
  color: var(--tnr-text);
}

.tnr-p,
.tnr-measure-box :deep(.tnr-p) {
  margin: 0 0 0.72em 0;
  text-indent: 2em;
  text-align: justify;
  word-break: break-word;
}
.tnr-page-content .tnr-p:last-child,
.tnr-measure-box :deep(.tnr-p:last-child) {
  margin-bottom: 0;
}
.tnr-p.no-indent,
.tnr-measure-box :deep(.tnr-p.no-indent) {
  text-indent: 0;
}
.tnr-p.tts-active {
  background: rgba(216, 177, 110, 0.18);
  border-radius: 6px;
}

/* Offscreen Exact Measurement Box */
.tnr-measure-box {
  position: fixed;
  left: -99999px;
  top: -99999px;
  visibility: hidden;
  pointer-events: none;
  white-space: normal;
  word-break: break-word;
}

.tnr-loading-pill {
  position: absolute;
  left: 50%;
  top: 50%;
  transform: translate(-50%, -50%);
  z-index: 15;
  padding: 8px 16px;
  border-radius: 999px;
  background: var(--tnr-sheet-bg);
  border: 1px solid var(--tnr-border);
  color: var(--tnr-accent);
  box-shadow: 0 8px 24px rgba(31, 27, 22, 0.14);
  font-size: 12.5px;
}

/* Continuous Vertical Scroll Mode */
.tnr-scroll-stage {
  position: relative;
  width: 100%;
  height: 100%;
  overflow-y: auto;
  overflow-anchor: none;
  background: var(--tnr-paper);
  -webkit-overflow-scrolling: touch;
}

.tnr-scroll-sticky-bar {
  position: sticky;
  top: 0;
  left: 0;
  right: 0;
  padding: 0 20px;
  background: var(--tnr-paper);
  z-index: 5;
  border-bottom: 1px solid rgba(128, 128, 128, 0.14);
}

.tnr-scroll-column {
  max-width: 760px;
  margin: 0 auto;
  padding: 14px 20px 64px;
}
@media (min-width: 820px) {
  .tnr-scroll-column {
    padding: 20px 42px 80px;
  }
}

.tnr-stream-chapter {
  padding-bottom: 24px;
}

.tnr-stream-divider {
  display: flex;
  align-items: center;
  justify-content: center;
  margin: 18px 0 10px;
  font-size: 11px;
  color: var(--tnr-muted);
}
.tnr-stream-divider::before,
.tnr-stream-divider::after {
  content: "";
  flex: 1;
  height: 1px;
  background: currentColor;
  opacity: 0.18;
  margin: 0 10px;
}

.tnr-stream-boundary {
  display: flex;
  justify-content: center;
  padding: 12px 0;
}
.tnr-boundary-btn {
  cursor: pointer;
  padding: 6px 16px;
  border-radius: 999px;
  border: 1px solid var(--tnr-border);
  background: rgba(216, 177, 110, 0.1);
  color: var(--tnr-accent);
  font-size: 12px;
}
.tnr-boundary-hint {
  font-size: 12px;
  color: var(--tnr-muted);
}

/* HUD Overlays */
.tnr-hud-backdrop {
  position: fixed;
  inset: 0;
  z-index: 264;
  background: transparent;
}

.tnr-top-hud {
  position: fixed;
  top: 0;
  left: 0;
  right: 0;
  z-index: 270;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: max(10px, env(safe-area-inset-top)) 14px 10px;
  background: var(--tnr-hud-bg);
  backdrop-filter: blur(12px);
  border-bottom: 1px solid var(--tnr-border);
  color: var(--tnr-hud-text);
  transform: translateY(-108%);
  transition: transform 0.22s ease;
}
.tnr-top-hud.visible {
  transform: translateY(0);
}

.tnr-hud-left {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  flex: 1;
}
.tnr-hud-bookinfo {
  min-width: 0;
}
.tnr-hud-chap {
  font-size: 13px;
  font-weight: 700;
  color: var(--tnr-hud-text);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.tnr-hud-sub {
  font-size: 10.5px;
  color: var(--tnr-hud-sub);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.tnr-hud-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}
.tnr-hud-btn {
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  min-height: 34px;
  padding: 5px 9px;
  border-radius: 999px;
  border: 0;
  background: transparent;
  color: var(--tnr-hud-text);
  font-size: 12.5px;
  white-space: nowrap;
  flex-shrink: 0;
}
.tnr-hud-btn:hover {
  background: var(--tnr-chip-bg);
}
.tnr-hud-btn.gold {
  background: var(--tnr-active-bg);
  color: var(--tnr-accent);
  font-weight: 600;
}
.tnr-hud-btn.accent {
  background: transparent;
  color: var(--tnr-hud-text);
}
.tnr-hud-btn.danger {
  color: var(--tnr-hud-sub);
}
.tnr-hud-btn.danger:hover {
  color: #e53935;
}

.tnr-bottom-hud {
  position: fixed;
  left: 0;
  right: 0;
  bottom: 0;
  z-index: 270;
  padding: 10px 14px max(10px, env(safe-area-inset-bottom));
  background: var(--tnr-hud-bg);
  backdrop-filter: blur(12px);
  border-top: 1px solid var(--tnr-border);
  color: var(--tnr-hud-text);
  transform: translateY(108%);
  transition: transform 0.22s ease;
}
.tnr-bottom-hud.visible {
  transform: translateY(0);
}

.tnr-progress-row {
  display: flex;
  align-items: center;
  gap: 10px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--tnr-border);
}
.tnr-chap-step {
  cursor: pointer;
  background: transparent;
  border: 0;
  color: var(--tnr-hud-text);
  font-size: 12.5px;
  padding: 4px 6px;
  white-space: nowrap;
}
.tnr-chap-step:disabled {
  opacity: 0.36;
  cursor: not-allowed;
}
.tnr-chap-slider {
  flex: 1;
  accent-color: var(--tnr-accent);
  height: 4px;
}

.tnr-bottom-nav {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  padding-top: 8px;
}
.tnr-nav-tab {
  cursor: pointer;
  background: transparent;
  border: 0;
  color: var(--tnr-hud-sub);
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 3px;
  font-size: 11px;
  padding: 4px 0;
}
.tnr-nav-tab.active {
  color: var(--tnr-accent);
  font-weight: 600;
}

/* Scrub Bubble */
.tnr-scrub-bubble {
  position: fixed;
  left: 50%;
  bottom: 128px;
  transform: translateX(-50%);
  z-index: 280;
  padding: 8px 16px;
  border-radius: 12px;
  background: var(--tnr-sheet-bg);
  border: 1px solid var(--tnr-border);
  color: var(--tnr-hud-text);
  font-size: 13px;
  max-width: 84vw;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  box-shadow: 0 10px 28px rgba(31, 27, 22, 0.16);
}

/* Settings & Listen Bottom Sheet */
.tnr-sheet {
  position: fixed;
  left: 0;
  right: 0;
  bottom: 106px;
  z-index: 274;
  max-width: 760px;
  margin: 0 auto;
  padding: 14px 16px;
  background: var(--tnr-sheet-bg);
  border: 1px solid var(--tnr-border);
  border-radius: 18px 18px 0 0;
  color: var(--tnr-hud-text);
  display: flex;
  flex-direction: column;
  gap: 11px;
  box-shadow: 0 -10px 32px rgba(31, 27, 22, 0.14);
}

.tnr-sheet-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.tnr-sheet-row.toggles {
  justify-content: space-between;
}
.tnr-sheet-lbl {
  font-size: 12px;
  color: var(--tnr-hud-sub);
  width: 34px;
  flex-shrink: 0;
}
.tnr-sheet-lbl.ml {
  margin-left: 6px;
}
.tnr-sheet-ctrl {
  display: flex;
  align-items: center;
  gap: 6px;
}
.tnr-sheet-ctrl.wide {
  flex: 1;
}
.tnr-gold-range {
  flex: 1;
  accent-color: var(--tnr-accent);
}
.tnr-val-tag {
  font-size: 12px;
  color: var(--tnr-accent);
  font-weight: 600;
  min-width: 34px;
}
.tnr-val-tag.center {
  text-align: center;
  min-width: 24px;
}

.tnr-chip-btn {
  cursor: pointer;
  padding: 5px 12px;
  border-radius: 999px;
  border: 1px solid var(--tnr-chip-border);
  background: var(--tnr-chip-bg);
  color: var(--tnr-hud-text);
  font-size: 12px;
}
.tnr-chip-btn.sm {
  padding: 4px 9px;
  font-size: 11.5px;
}
.tnr-chip-btn.active {
  background: var(--tnr-accent);
  color: #ffffff;
  border-color: transparent;
  font-weight: 700;
}
.tnr-root.theme-obsidian .tnr-chip-btn.active {
  background: linear-gradient(135deg, #f3d8a0, #c49245);
  color: #1a1209;
}

.tnr-theme-swatches {
  flex: 1;
  display: grid;
  grid-template-columns: repeat(6, 1fr);
  gap: 6px;
}
.tnr-swatch {
  cursor: pointer;
  height: 30px;
  border-radius: 8px;
  border: 1.5px solid var(--tnr-chip-border);
  font-size: 10.5px;
  display: flex;
  align-items: center;
  justify-content: center;
}
.tnr-swatch.active {
  border-color: var(--tnr-accent);
  box-shadow: 0 0 0 2px var(--tnr-active-bg);
}
.tnr-swatch.sw-sepia { background: #efe4ce; color: #2e2418; }
.tnr-swatch.sw-jade { background: #cce0cd; color: #1c2e20; }
.tnr-swatch.sw-ivory { background: #f8f5ee; color: #24211c; }
.tnr-swatch.sw-warm { background: #f2debe; color: #352312; }
.tnr-swatch.sw-ink { background: #d7e4e7; color: #1d2c30; }
.tnr-swatch.sw-obsidian { background: #1a1612; color: #f4ebd9; }

.tnr-toggle-pill {
  cursor: pointer;
  flex: 1;
  padding: 7px 10px;
  border-radius: 10px;
  border: 1px solid var(--tnr-chip-border);
  background: var(--tnr-chip-bg);
  color: var(--tnr-hud-sub);
  font-size: 11.5px;
}
.tnr-toggle-pill.active {
  border-color: var(--tnr-accent);
  background: var(--tnr-active-bg);
  color: var(--tnr-accent);
  font-weight: 600;
}

/* Listen & Auto sheet */
.tnr-listen-grid {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.tnr-listen-card {
  background: var(--tnr-card-bg);
  border: 1px solid var(--tnr-border);
  border-radius: 12px;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.tnr-listen-title {
  font-size: 13px;
  font-weight: 700;
  color: var(--tnr-hud-text);
}
.tnr-listen-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.tnr-mini-lbl {
  font-size: 11.5px;
  color: var(--tnr-hud-sub);
}

/* Left Slide-out TOC Drawer */
.tnr-toc-drawer {
  position: fixed;
  top: 0;
  left: 0;
  bottom: 0;
  width: min(82vw, 340px);
  z-index: 285;
  background: var(--tnr-sheet-bg);
  border-right: 1px solid var(--tnr-border);
  display: flex;
  flex-direction: column;
  padding-top: env(safe-area-inset-top);
  padding-bottom: env(safe-area-inset-bottom);
  box-shadow: 12px 0 36px rgba(31, 27, 22, 0.16);
}
.tnr-toc-head {
  padding: 16px 14px;
  border-bottom: 1px solid var(--tnr-border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.tnr-toc-book {
  font-size: 15px;
  font-weight: 700;
  color: var(--tnr-hud-text);
}
.tnr-toc-meta {
  font-size: 11.5px;
  color: var(--tnr-hud-sub);
  margin-top: 2px;
}
.tnr-toc-list {
  flex: 1;
  overflow-y: auto;
  padding: 8px 10px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.tnr-toc-item {
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 10px 10px;
  border-radius: 10px;
  border: 0;
  background: transparent;
  color: var(--tnr-hud-text);
  font-size: 13px;
  text-align: left;
}
.tnr-toc-item:hover {
  background: var(--tnr-card-bg);
}
.tnr-toc-item.active {
  background: var(--tnr-active-bg);
  color: var(--tnr-accent);
  font-weight: 700;
}
.tnr-toc-name {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.tnr-toc-cur {
  font-size: 10.5px;
  padding: 2px 7px;
  border-radius: 999px;
  background: var(--tnr-active-bg);
  color: var(--tnr-accent);
  flex-shrink: 0;
}

/* Audit Drawer & Float Pill */
.tnr-audit-drawer {
  position: fixed;
  top: 64px;
  left: 50%;
  transform: translateX(-50%);
  width: min(92vw, 680px);
  z-index: 276;
  background: var(--tnr-sheet-bg);
  border: 1px solid var(--tnr-border);
  border-radius: 12px;
  padding: 10px 14px;
  color: var(--tnr-hud-text);
  font-size: 12.5px;
  box-shadow: 0 10px 30px rgba(31, 27, 22, 0.14);
}
.tnr-audit-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}
.tnr-audit-btns {
  display: flex;
  gap: 6px;
}
.tnr-mini-pill {
  cursor: pointer;
  padding: 4px 10px;
  border-radius: 999px;
  border: 1px solid var(--tnr-chip-border);
  background: var(--tnr-chip-bg);
  color: var(--tnr-hud-text);
  font-size: 11.5px;
}
.tnr-mini-pill.gold {
  background: var(--tnr-accent);
  color: #ffffff;
  border-color: transparent;
  font-weight: 700;
}

.tnr-live-float {
  position: fixed;
  right: 16px;
  bottom: calc(44px + env(safe-area-inset-bottom, 0px));
  z-index: 268;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 12px;
  border-radius: 999px;
  background: var(--tnr-sheet-bg);
  border: 1px solid var(--tnr-border);
  color: var(--tnr-accent);
  box-shadow: 0 4px 16px rgba(31, 27, 22, 0.12);
  font-size: 11.5px;
  cursor: pointer;
}
.tnr-float-stop {
  cursor: pointer;
  border: 0;
  border-radius: 999px;
  background: rgba(197, 48, 48, 0.14);
  color: #c53030;
  padding: 2px 8px;
  font-size: 11px;
}
.tnr-root.theme-obsidian .tnr-float-stop {
  background: rgba(239, 68, 68, 0.25);
  color: #fecaca;
}

/* Fullscreen Editor */
.tnr-editor-shell {
  width: 100%;
  height: 100%;
  display: flex;
  flex-direction: column;
  background: var(--tnr-paper);
}
.tnr-editor-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: max(10px, env(safe-area-inset-top)) 14px 10px;
  background: var(--tnr-hud-bg);
  border-bottom: 1px solid var(--tnr-border);
}
.tnr-editor-title {
  font-size: 13.5px;
  font-weight: 700;
  color: var(--tnr-hud-text);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.tnr-editor-textarea {
  flex: 1;
  width: 100%;
  max-width: 820px;
  margin: 0 auto;
  padding: 18px;
  background: var(--tnr-paper);
  border: 0;
  outline: none;
  color: var(--tnr-text);
  font-size: 15px;
  line-height: 1.85;
  resize: none;
  user-select: text;
}

@media (max-width: 480px) {
  .hide-xs {
    display: none;
  }
  .tnr-hud-quick-edit,
  .tnr-hud-btn.danger {
    display: none;
  }
}
</style>
