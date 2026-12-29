<template>
  <div class="reader-shell" :class="{ 'is-immersive': isImmersive }">
    <!-- Sleek Translucent Dark-Gold Top Control Bar (Matching ui_reader.png) -->
    <header class="reader-topbar">
      <div class="topbar-left">
        <button class="pill-btn" @click="leaveReader('back-home')">
          <ChevronLeft :size="15" />
          <span>返回</span>
        </button>

        <div class="vol-selector-wrap">
          <span class="series-mini font-serif-tang">{{ series?.title }}</span>
          <ThemeChoice :model-value="currentVolNum" label="选择漫画卷目" :options="series?.volumes?.map(v => ({value:v.volume_number, label:v.title, detail:v.completed_pages + '/' + v.planned_pages + ' 幕'})) || []" @change="loadVolume($event, 1)" />
        </div>
      </div>

      <div class="topbar-center">
        <button class="pill-btn" :class="{ active: readMode === 'cinema' }" :aria-pressed="readMode === 'cinema'" @click="setReadMode('cinema')">
          <Film :size="14" />
          <span>电影动态漫</span>
        </button>
        <button class="pill-btn" :class="{ active: readMode === 'webtoon' }" :aria-pressed="readMode === 'webtoon'" @click="setReadMode('webtoon')">
          <ScrollText :size="14" />
          <span>条漫长卷</span>
        </button>
      </div>

      <div class="topbar-right">
        <button
          v-if="linkedNovelTarget"
          class="pill-btn novel-link-pill"
          title="跳转阅读对应原著小说章节"
          @click="leaveReader('open-novel', linkedNovelTarget)"
        >
          <BookOpen :size="14" />
          <span>{{ linkedNovelTarget.label }}</span>
        </button>
        <button class="pill-btn mobile-hide" :class="{ active: soundOn }" @click="toggleSound">
          <Volume2 v-if="soundOn" :size="14" />
          <VolumeX v-else :size="14" />
          <span>{{ soundOn ? '音效开' : '音效关' }}</span>
        </button>
        <button class="pill-btn mobile-hide" :class="{ active: showBubbles }" @click="showBubbles = !showBubbles">
          <MessageCircle :size="14" />
          <span>对白气泡</span>
        </button>
        <button class="pill-btn" aria-label="旁白" :aria-pressed="showSubtitles" :class="{ active: showSubtitles }" @click="showSubtitles = !showSubtitles">
          <Captions :size="14" />
          <span>旁白</span>
        </button>
        <button class="pill-btn mobile-hide" :class="{ active: isImmersive }" @click="toggleImmersive">
          <Minimize2 v-if="isImmersive" :size="14" />
          <Maximize2 v-else :size="14" />
          <span>{{ isImmersive ? '退出全屏' : '全屏 (F)' }}</span>
        </button>
        <button v-if="isAdmin" class="pill-btn mobile-hide" :class="{ active: showStudio }" @click="showStudio = !showStudio">
          <SlidersHorizontal :size="14" />
          <span>动效调节</span>
        </button>
      </div>
    </header>

    <div v-if="syncStatus === 'unsynced' && !sessionChanged" class="sync-notice" role="status">
      <span>阅读进度未同步</span>
      <button class="pill-btn" @click="retryProgress">重试同步</button>
      <button v-if="pendingExit" class="pill-btn" @click="completeExit(pendingExit)">不保存并离开</button>
    </div>

    <div class="reader-body" :aria-busy="volume.status === 'loading' && !sessionChanged">
      <div v-if="sessionChanged || volume.status !== 'ready'" class="reader-state">
        <p role="status">{{ stateMessage }}</p>
        <button v-if="!sessionChanged && volume.failure === 'auth'" class="pill-btn" @click="emit('auth-required')">重新登录</button>
        <button v-else-if="!sessionChanged && volume.status === 'error'" class="pill-btn" @click="loadVolume(currentVolNum, volume.targetPage)">重新加载本卷</button>
        <button v-if="sessionChanged || volume.status === 'unavailable'" class="pill-btn" @click="leaveReader('back-home')">返回</button>
      </div>
      <!-- Mode A: Full Uncropped Cinema Stage (Touch swipe enabled on mobile) -->
      <div
        v-else-if="readMode === 'cinema'"
        class="cinema-stage-wrap"
        @touchstart.passive="onTouchStart"
        @touchmove.passive="onTouchMove"
        @touchend="onTouchEnd"
      >
        <button class="nav-arrow left" aria-label="上一幕" :disabled="currentPageIdx <= 0" @click="prevPage">
          <ChevronLeft :size="22" />
        </button>

        <div class="cinema-center">
          <MotionTimelineStage
            v-if="currentPage && currentPageIsTimeline"
            :page="currentPage"
            mode="cinema"
            :active="true"
            :force-static="true"
            :show-bubbles="showBubbles"
            :sound-enabled="false"
          />
          <DynamicMangaFrame
            v-else-if="currentPage"
            :page="currentPage"
            mode="cinema"
            :active="true"
            :show-subtitles="showSubtitles"
            :show-bubbles="showBubbles"
            :speed-multiplier="speedMultiplier"
            :anim-tick="animTick"
          />
        </div>

        <button class="nav-arrow right" aria-label="下一幕" :disabled="currentPageIdx >= pages.length - 1" @click="nextPage">
          <ChevronRight :size="22" />
        </button>
      </div>

      <!-- Mode B: Webtoon Vertical Scroll -->
      <div
        v-else
        ref="webtoonContainer"
        class="webtoon-scroll-wrap"
        :class="{ 'is-timeline-scroll': volumeIsTimeline && !prefersReducedMotion }"
        role="region"
        aria-label="条漫长卷"
        tabindex="0"
        @scroll.passive="onWebtoonScroll"
      >
        <div
          v-for="(p, idx) in pages"
          :key="p.page_number"
          class="webtoon-item"
          :class="{ 'is-timeline-item': isMotionTimeline(p.motion_config) }"
          :style="isMotionTimeline(p.motion_config) ? timelineItemStyle(p) : null"
        >
          <div v-if="isMotionTimeline(p.motion_config)" class="timeline-sticky-slot">
            <MotionTimelineStage
              :page="p"
              mode="webtoon"
              :progress="sceneProgress[p.page_number] ?? 0"
              :active="Math.abs(idx - currentPageIdx) <= 1"
              :show-bubbles="showBubbles"
              :sound-enabled="soundOn && Math.abs(idx - currentPageIdx) <= 1"
              :interaction-completed="isInteractionDone(p)"
              @interaction-complete="markInteractionDone(p)"
            />
          </div>
          <DynamicMangaFrame
            v-else
            :page="p"
            mode="webtoon"
            :active="Math.abs(idx - currentPageIdx) <= 2"
            :show-subtitles="showSubtitles"
            :show-bubbles="showBubbles"
            :speed-multiplier="speedMultiplier"
            :anim-tick="animTick"
          />
        </div>
      </div>

      <!-- Right Glass Panel: Motion Effect Studio (Matching ui_reader.png) -->
      <aside v-if="showStudio && currentPage" class="motion-drawer">
        <div class="drawer-head">
          <SlidersHorizontal :size="15" />
          <span class="font-serif-tang">动效与画面调节</span>
        </div>
        <div v-if="currentPageIsTimeline" class="panel-group">
          <div class="group-title">时间轴动效（只读）</div>
          <p class="drawer-sub">
            第 {{ currentPage.page_number }} 幕使用分层时间轴配置，已保存分镜只读。如需调整，请在「AI创作工坊」对该卷发起重制。
          </p>
        </div>
        <template v-else>
          <p class="drawer-sub">
            第 {{ currentPage.page_number }} 幕 · 保持整图完整无裁切，已标定 {{ (draftMotion.effect_zones || []).length }} 处局部光焰/雾气坐标。
          </p>

          <div class="panel-group">
            <div class="group-title">基础与镜头</div>
            <label class="field-label">镜头稳帧模式</label>
            <ThemeChoice v-model="draftMotion.camera" label="镜头运动" :options="[{value:'still', label:'静止稳帧（推荐 · 零抖动不裁切）'}, {value:'slow_zoom_in', label:'极缓推近 (Slow Zoom In)'}, {value:'slow_zoom_out', label:'极缓拉远 (Slow Zoom Out)'}, {value:'gentle_sway', label:'微风轻拂 (Gentle Sway)'}, {value:'pan_left', label:'轻缓左摇 (Pan Left)'}, {value:'pan_right', label:'轻缓右摇 (Pan Right)'}, {value:'pan_up', label:'轻缓上移 (Pan Up)'}, {value:'pan_down', label:'轻缓下移 (Pan Down)'}, {value:'bounce_zoom', label:'呼吸变焦 (Bounce Zoom)'}, {value:'impact_shake', label:'震撼微颤 (Impact Shake)'}]" />

            <label class="field-label">连播速度：{{ speedMultiplier }}x</label>
            <input v-model.number="speedMultiplier" type="range" min="0.5" max="2.0" step="0.25" class="gold-range" />
          </div>

          <div class="panel-group">
            <div class="group-title">粒子与天气</div>
            <label class="field-label">氛围粒子类型</label>
            <ThemeChoice v-model="draftMotion.particle_type" label="粒子效果" :options="[{value:'snow', label:'漫天飞雪 (Snow)'}, {value:'fireflies_warm', label:'暖光微尘 (Warm Fireflies)'}, {value:'fox_spirit', label:'狐灵妖火 (Fox Spirit)'}, {value:'embers', label:'火星升腾 (Embers)'}, {value:'petals', label:'落花飘掠 (Petals)'}, {value:'dust_gold', label:'晨光金辉 (Gold Dust)'}, {value:'rain', label:'暴雨斜丝 (Storm Rain)'}]" />

            <label class="field-label">粒子密度：{{ draftMotion.particle_density }}</label>
            <input v-model.number="draftMotion.particle_density" type="range" min="8" max="80" class="gold-range" />
          </div>

          <div class="panel-group">
            <div class="group-title">光影与氛围</div>
            <label class="field-label">局部光影滤镜</label>
            <ThemeChoice v-model="draftMotion.light_effect" label="光效" :options="[{value:'lantern_flicker', label:'暖黄油灯摇曳'}, {value:'hearth_glow', label:'灶火温暖呼吸'}, {value:'crimson_well_pulse', label:'老井灵髓赤光'}, {value:'torch_pulse', label:'雪夜火把跳动'}, {value:'rune_flash', label:'古篆金纹闪现'}, {value:'blue_fox_fire', label:'幽蓝狐火闪烁'}, {value:'moonlight_halo', label:'清冷月华光晕'}, {value:'sunbeam_shimmer', label:'晨光穿透柔辉'}, {value:'firecracker_flash', label:'爆竹雷光骤闪'}]" />

            <label class="field-label">古风环境音效</label>
            <ThemeChoice v-model="draftMotion.ambient_sound" label="环境声音" :options="[{value:'winter_wind', label:'终南雪夜寒风'}, {value:'hearth_fire', label:'茅屋灶火微响'}, {value:'mystic_hum', label:'狐灵低鸣古韵'}, {value:'morning_birds', label:'山村晨风'}, {value:'evening_breeze', label:'黄昏微风'}]" />
          </div>

          <button class="btn-save-motion" @click="saveMotionPreset">
            {{ saveTip || '保存本幕动效至工作区' }}
          </button>
        </template>
      </aside>
    </div>

    <!-- Classical Tang Scroll Narration Ribbon + Auto-Play Switch (Decoupled so hiding subtitles keeps autoplay accessible) -->
    <div v-if="currentPage && (showSubtitles || readMode === 'cinema')" class="narration-dock" :class="{ 'is-compact': !showSubtitles }">
      <div v-if="showSubtitles" class="narration-pill">
        <span class="nar-badge font-serif-tang">第 {{ currentPage.page_number }} 幕 · {{ currentPage.title }}</span>
        <span class="nar-text">{{ currentPage.narration || currentPage.title }}</span>
        <span v-if="currentPage.dialogue" class="nar-quote font-serif-tang">{{ currentPage.dialogue }}</span>
      </div>

      <button v-if="readMode === 'cinema'" class="autoplay-pill" :class="{ active: autoPlay }" @click="toggleAutoPlay">
        <Pause v-if="autoPlay" :size="13" />
        <Play v-else :size="13" />
        <span>自动翻页</span>
        <span class="toggle-track"><span class="toggle-dot"></span></span>
      </button>
    </div>

    <!-- Bottom Filmstrip Thumbnail Strip (Desktop) -->
    <footer class="reader-footer">
      <div class="strip-label font-serif-tang">分镜预览</div>
      <div class="thumb-strip">
        <button
          v-for="(p, idx) in pages"
          :key="p.page_number"
          class="thumb-item"
          :class="{ active: idx === currentPageIdx, pending: !p.has_image }"
          @click="jumpToPage(idx)"
        >
          <img v-if="p.has_image" :src="assetUrl(p.thumb_rel_path || p.image_rel_path)" :alt="p.title" loading="lazy" decoding="async" fetchpriority="low" />
          <span v-else class="thumb-num-only">{{ p.page_number }}</span>
          <span class="thumb-badge">{{ String(p.page_number).padStart(2, '0') }}</span>
        </button>
      </div>
      <div class="page-counter">{{ currentPage ? currentPageIdx + 1 : 0 }} / {{ pages.length }}</div>
    </footer>

    <!-- Mobile Reader Playback Control Bar (Matching ui_mobile_apk.png Screen 3) -->
    <nav class="mobile-reader-controls">
      <button v-if="isAdmin" class="mr-btn" @click="showStudio = !showStudio">
        <SlidersHorizontal :size="17" />
        <span>动效</span>
      </button>
      <button class="mr-btn" :disabled="!currentPage || currentPageIdx <= 0" @click="prevPage">
        <ChevronLeft :size="18" />
        <span>上一幕</span>
      </button>
      <button v-if="readMode === 'cinema'" class="mr-play-btn" :disabled="!currentPage" :aria-label="autoPlay ? '停止自动翻页' : '开始自动翻页'" @click="toggleAutoPlay">
        <Pause v-if="autoPlay" :size="19" />
        <Play v-else :size="19" />
      </button>
      <button class="mr-btn" :disabled="!currentPage || currentPageIdx >= pages.length - 1" @click="nextPage">
        <ChevronRight :size="18" />
        <span>下一幕</span>
      </button>
      <button class="mr-btn" @click="setReadMode(readMode === 'cinema' ? 'webtoon' : 'cinema')">
        <ScrollText v-if="readMode === 'cinema'" :size="17" />
        <Film v-else :size="17" />
        <span>{{ readMode === 'cinema' ? '切换条漫' : '切换电影' }}</span>
      </button>
      <button class="mr-btn" :class="{ active: soundOn }" :aria-pressed="soundOn" @click="toggleSound">
        <Volume2 v-if="soundOn" :size="17" />
        <VolumeX v-else :size="17" />
        <span>{{ soundOn ? '音效开' : '音效' }}</span>
      </button>
      <button class="mr-btn" :class="{ active: showBubbles }" @click="showBubbles = !showBubbles">
        <MessageCircle :size="17" />
        <span>气泡</span>
      </button>
    </nav>
  </div>
</template>

<script setup>
import ThemeChoice from "./ThemeChoice.vue";
import {
  BookOpen,
  Captions,
  ChevronLeft,
  ChevronRight,
  Film,
  Maximize2,
  MessageCircle,
  Minimize2,
  Pause,
  Play,
  ScrollText,
  SlidersHorizontal,
  Volume2,
  VolumeX
} from "lucide-vue-next";
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { canUseComicShortcut, comicPosition, createComicProgressQueue, createComicVolumeLoader, visibleComicIndex } from "../utils/comicReader.js";
import { computeRunwayProgress, isMotionTimeline, parseMotionTimeline, sampleWindowIndices, volumeHasMotionTimeline } from "../utils/motionTimeline.js";
import DynamicMangaFrame from "./DynamicMangaFrame.vue";
import MotionTimelineStage from "./MotionTimelineStage.vue";
import { soundEngine } from "../utils/soundEngine";
import { apiFetch, assetUrl, readSessionMarker } from "../utils/urlBase";

const props = defineProps({
  isAdmin: Boolean,
  series: { type: Object, default: null },
  novelsList: { type: Array, default: () => [] },
  initialVolume: { type: Number, default: 1 },
  initialPage: { type: Number, default: 1 }
});

const emit = defineEmits(["back-home", "progress-saved", "toggle-fullscreen", "open-novel", "auth-required"]);

const volume = ref({ status: 'unavailable', volume_number: props.initialVolume, pages: [] });
const currentVolNum = computed(() => volume.value.volume_number);
const sessionChanged = ref(false);
const pages = computed(() => sessionChanged.value ? [] : volume.value.pages);
const syncStatus = ref('synced');
const pendingExit = ref(null);
const stateMessage = computed(() => {
  if (sessionChanged.value) return '登录状态已变化，请返回后重新打开漫画。';
  if (volume.value.status === 'loading') return `正在加载第 ${currentVolNum.value} 卷…`;
  if (volume.value.failure === 'auth') return '登录已失效，请重新登录。';
  if (volume.value.failure === 'forbidden') return '当前账号无法访问本卷。';
  if (volume.value.failure === 'missing') return '找不到本卷，请返回目录或选择其他卷。';
  if (volume.value.failure === 'invalid') return '本卷返回的数据不完整，请重试。';
  if (volume.value.failure === 'timeout' || volume.value.failure === 'network') return '读取本卷时连接超时或中断，请重试。';
  if (volume.value.status === 'error') return `第 ${currentVolNum.value} 卷加载失败，可重新加载或切换卷目。`;
  if (volume.value.status === 'empty') return '本卷还没有分镜，可在上方选择其他卷目。';
  return '暂无可阅读的漫画。';
});
const currentPageIdx = ref(0);
const readMode = ref("cinema");
const userChosenReadMode = ref(false);
const autoPlay = ref(false);
const speedMultiplier = ref(1.0);
const soundOn = ref(false);
const showSubtitles = ref(true);
const showBubbles = ref(true);
const showStudio = ref(false);
const isImmersive = ref(false);
const animTick = ref(0);
const saveTip = ref("");
const webtoonContainer = ref(null);
const sceneProgress = reactive({});
const completedInteractions = reactive(new Set());

const reducedQuery = typeof window !== "undefined" && typeof window.matchMedia === "function"
  ? window.matchMedia("(prefers-reduced-motion: reduce)")
  : null;
const prefersReducedMotion = ref(Boolean(reducedQuery?.matches));
function onReducedMotionChange(event) {
  prefersReducedMotion.value = Boolean(event?.matches);
}

let autoTimer = null;
let scrollFrame = 0;
let leaving = false;
let alive = true;
let motionController = null;
let tipTimer = null;

function clearTimelineRuntime() {
  for (const key of Object.keys(sceneProgress)) {
    delete sceneProgress[key];
  }
  completedInteractions.clear();
}

// apiFetch selects the session at dispatch time. Check before each dispatch AND after
// each await, including cookie-only sessions and account changes in another tab.
function sessionMarker() {
  return readSessionMarker();
}
const originalSession = sessionMarker();
function isCurrentSession() {
  if (!alive || sessionChanged.value) return false;
  if (originalSession !== null && sessionMarker() === originalSession) return true;
  sessionChanged.value = true;
  stopAutoPlay();
  pendingExit.value = null;
  return false;
}

const volumeLoader = createComicVolumeLoader({ request: apiFetch, isCurrentSession, onState(state) {
  if (state.status === 'loading' || state.status === 'ready') {
    clearTimelineRuntime();
  }
  if (state.status === 'ready' && !userChosenReadMode.value) {
    readMode.value = volumeHasMotionTimeline(state.pages) ? 'webtoon' : 'cinema';
  }
  volume.value = state;
  currentPageIdx.value = state.index;
} });
const progress = createComicProgressQueue({ request: apiFetch, isCurrentSession,
  onStatus(status) { syncStatus.value = status; },
  onSaved(position) { emit('progress-saved', position); }
});

const draftMotion = reactive({
  camera: "still",
  duration_ms: 6200,
  particle_type: "snow",
  particle_density: 32,
  light_effect: "lantern_flicker",
  ambient_sound: "winter_wind",
  parallax_depth: 6,
  effect_zones: []
});

const currentPage = computed(() => pages.value[currentPageIdx.value] || null);
const volumeIsTimeline = computed(() => volumeHasMotionTimeline(pages.value));
const currentPageIsTimeline = computed(() => isMotionTimeline(currentPage.value?.motion_config));

function timelineItemStyle(page) {
  if (prefersReducedMotion.value) return {};
  const parsed = parseMotionTimeline(page?.motion_config);
  if (!parsed) return {};
  return { height: `calc(100% + ${parsed.runway_vh}%)` };
}

function interactionKey(page) {
  return `${volume.value.series_id || ''}:${volume.value.volume_number || ''}:${page?.page_number || ''}`;
}

function isInteractionDone(page) {
  return completedInteractions.has(interactionKey(page));
}

function markInteractionDone(page) {
  if (!page) return;
  completedInteractions.add(interactionKey(page));
}

const linkedNovelTarget = computed(() => {
  const s = props.series;
  if (!s || !currentPage.value) return null;
  const bookId = s.source_book_id;
  const matchNovel = props.novelsList.find(
    (n) => (bookId && n.book_id === bookId) || (n.linked_comics || []).some((l) => l.series_id === s.series_id)
  );
  if (!matchNovel && !bookId) return null;
  const bid = matchNovel?.book_id || bookId;
  const cmap = matchNovel?.chapter_comic_map || {};
  const pNum = currentPage.value?.page_number || 1;
  let matchedChap = "";
  for (const [fname, info] of Object.entries(cmap)) {
    if (Number(info.volume_number) === Number(currentVolNum.value) && pNum >= info.page_start && pNum <= info.page_end) {
      matchedChap = fname;
      break;
    }
  }
  if (!matchedChap) {
    matchedChap = Number(currentVolNum.value) === 1 ? (s.source_chapter_file || "") : "";
  }
  const cLabel = matchedChap ? matchedChap.replace(/\.md$/i, "").split("_")[0] : "原著";
  return { bookId: bid, chapterFile: matchedChap, label: `读对应小说 (${cLabel})` };
});

watch(
  currentPage,
  (val) => {
    saveTip.value = '';
    if (!val) return;
    if (isMotionTimeline(val.motion_config)) {
      soundEngine.setEnabled(false);
      return;
    }
    Object.assign(draftMotion, {
      camera: "still",
      duration_ms: 6200,
      particle_type: "snow",
      particle_density: 32,
      light_effect: "lantern_flicker",
      ambient_sound: "winter_wind",
      parallax_depth: 6,
      effect_zones: [],
      ...(val.motion_config || {})
    });
    if (soundOn.value) {
      soundEngine.setEnabled(true, draftMotion.ambient_sound || "winter_wind");
      soundEngine.playPageChime(val.page_number);
    } else {
      soundEngine.setEnabled(false);
    }
  },
  { immediate: true }
);

watch(
  draftMotion,
  (val) => {
    if (currentPage.value && !isMotionTimeline(currentPage.value.motion_config)) {
      currentPage.value.motion_config = { ...val };
    }
  },
  { deep: true }
);

function loadVolume(volNum, targetPage = 1) {
  stopAutoPlay();
  cancelAnimationFrame(scrollFrame);
  scrollFrame = 0;
  pendingExit.value = null;
  return volumeLoader.load(props.series?.series_id, volNum, targetPage);
}

watch([() => props.series?.series_id, () => props.initialVolume, () => props.initialPage],
  ([, vol, page]) => loadVolume(vol, page), { immediate: true });

watch([volume, readMode], () => {
  if (readMode.value === 'webtoon') {
    stopAutoPlay();
    alignWebtoon(currentPageIdx.value);
  }
}, { flush: 'post' });

watch([volume, currentPageIdx, readMode], ([loaded, index, mode]) => {
  progress.enqueue(comicPosition(loaded, index, mode));
}, { flush: 'post' });

async function flushReadingProgress() {
  stopAutoPlay();
  // A natural scroll can be newer than its animation-frame callback; a new
  // volume/mode can also be waiting for Vue to mount and align its frames.
  await nextTick();
  if (!isCurrentSession()) return false;
  if (webtoonContainer.value) syncWebtoonPosition();
  await nextTick();
  return progress.flush();
}

function completeExit(intent) {
  pendingExit.value = null;
  if (alive && intent) emit(intent.event, intent.payload);
}
async function leaveReader(event, payload) {
  if (leaving) return;
  if (!isCurrentSession()) return completeExit({ event: 'back-home' });
  leaving = true;
  const intent = { event, payload };
  try {
    if (await flushReadingProgress()) completeExit(intent);
    else if (isCurrentSession()) pendingExit.value = intent;
  } finally { leaving = false; }
}
async function retryProgress() {
  if (await flushReadingProgress()) completeExit(pendingExit.value);
}

async function saveMotionPreset() {
  const page = currentPage.value;
  if (!page || isMotionTimeline(page.motion_config) || !isCurrentSession() || !props.isAdmin) return;
  motionController?.abort();
  const controller = new AbortController();
  motionController = controller;
  clearTimeout(tipTimer);
  const { series_id, volume_number } = volume.value;
  const stillHere = () => isCurrentSession() && motionController === controller && currentPage.value === page;
  try {
    const res = await apiFetch(`/api/series/${encodeURIComponent(series_id)}/volumes/${volume_number}/pages/${page.page_number}/motion`, {
      method: 'PUT', signal: controller.signal, headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ motion_config: { ...draftMotion } })
    });
    if (!res.ok) {
      if (res.status === 409 && stillHere()) {
        saveTip.value = (await res.json().catch(() => ({}))).detail || '分镜暂不可修改';
        return;
      }
      throw new Error('Motion not saved');
    }
    if (stillHere()) {
      saveTip.value = '本幕动效已保存';
      tipTimer = setTimeout(() => { saveTip.value = ''; }, 2000);
    }
  } catch {
    if (stillHere()) saveTip.value = '本幕动效未保存，点此重试';
  }
}

let touchStartX = 0;
let touchStartY = 0;
let touchMulti = false;
function onTouchStart(e) {
  touchMulti = (e.touches?.length || 0) > 1;
  if (!touchMulti && e.changedTouches && e.changedTouches[0]) {
    touchStartX = e.changedTouches[0].clientX;
    touchStartY = e.changedTouches[0].clientY;
  }
}
function onTouchMove(e) {
  if ((e.touches?.length || 0) > 1) touchMulti = true;
}
function onTouchEnd(e) {
  if (touchMulti || !e.changedTouches || !e.changedTouches[0]) return;
  const dx = e.changedTouches[0].clientX - touchStartX;
  const dy = e.changedTouches[0].clientY - touchStartY;
  if (Math.abs(dx) <= 45 || Math.abs(dx) <= Math.abs(dy) * 1.3) return;
  if (dx < 0) nextPage();
  else prevPage();
}

function nextPage() {
  if (currentPageIdx.value < pages.value.length - 1) jumpToPage(currentPageIdx.value + 1);
  else stopAutoPlay();
}

function prevPage() {
  if (currentPageIdx.value > 0) jumpToPage(currentPageIdx.value - 1);
}

function jumpToPage(idx) {
  if (!pages.value[idx] || !isCurrentSession()) return;
  currentPageIdx.value = idx;
  if (readMode.value === 'webtoon') alignWebtoon(idx);
  else animTick.value++;
}

function setReadMode(mode) {
  if (mode === readMode.value) return;
  userChosenReadMode.value = true;
  if (readMode.value === 'webtoon') syncWebtoonPosition();
  readMode.value = mode;
}

function sampleNearbyTimelineProgress(container, centerIdx) {
  if (!container) return;
  const containerRect = container.getBoundingClientRect();
  const items = container.children;
  for (const idx of sampleWindowIndices(centerIdx, pages.value.length, 1)) {
    const page = pages.value[idx];
    const item = items[idx];
    if (!page || !item || !isMotionTimeline(page.motion_config)) continue;
    sceneProgress[page.page_number] = prefersReducedMotion.value
      ? 0
      : computeRunwayProgress(item.getBoundingClientRect(), containerRect);
  }
}

function alignWebtoon(idx) {
  const container = webtoonContainer.value;
  const item = container?.children[idx];
  if (!item) return;
  cancelAnimationFrame(scrollFrame);
  scrollFrame = 0;
  // An instant, container-local jump avoids saving every intermediate frame.
  const rect = item.getBoundingClientRect();
  const containerTop = container.getBoundingClientRect().top;
  if (isMotionTimeline(pages.value[idx]?.motion_config)) {
    container.scrollTop += rect.top - containerTop;
  } else {
    container.scrollTop += rect.top - containerTop + (rect.height - container.clientHeight) / 2;
  }
  sampleNearbyTimelineProgress(container, idx);
}

function syncWebtoonPosition() {
  cancelAnimationFrame(scrollFrame);
  scrollFrame = 0;
  if (!webtoonContainer.value || readMode.value !== 'webtoon' || !isCurrentSession()) return;
  const idx = visibleComicIndex(webtoonContainer.value);
  if (pages.value[idx]) currentPageIdx.value = idx;
  sampleNearbyTimelineProgress(webtoonContainer.value, idx >= 0 ? idx : currentPageIdx.value);
}

function onWebtoonScroll() {
  if (!scrollFrame) scrollFrame = requestAnimationFrame(syncWebtoonPosition);
}

function scrollWebtoonBy(fraction) {
  const container = webtoonContainer.value;
  if (!container) return;
  container.scrollTop += Math.round((container.clientHeight || 600) * fraction);
  syncWebtoonPosition();
}

function toggleAutoPlay() {
  if (!currentPage.value || readMode.value !== 'cinema') return;
  autoPlay.value = !autoPlay.value;
  if (autoPlay.value) scheduleNextAuto();
  else stopAutoPlay();
}

function scheduleNextAuto() {
  clearTimeout(autoTimer);
  if (!autoPlay.value) return;
  const waitMs = Math.max(2800, Number(draftMotion.duration_ms || 6000) / speedMultiplier.value);
  autoTimer = setTimeout(() => {
    if (currentPageIdx.value < pages.value.length - 1) {
      nextPage();
      scheduleNextAuto();
    } else {
      autoPlay.value = false;
    }
  }, waitMs);
}

function stopAutoPlay() {
  autoPlay.value = false;
  clearTimeout(autoTimer);
}

function toggleSound() {
  soundOn.value = !soundOn.value;
  if (currentPageIsTimeline.value) {
    soundEngine.setEnabled(false);
  } else {
    soundEngine.setEnabled(soundOn.value, draftMotion.ambient_sound || "winter_wind");
  }
}

let usedNativeFullscreen = false;
function onFullscreenChange() {
  if (typeof document === "undefined") return;
  if (usedNativeFullscreen && !document.fullscreenElement && isImmersive.value) {
    usedNativeFullscreen = false;
    isImmersive.value = false;
    emit("toggle-fullscreen", false);
  }
}

function toggleImmersive() {
  isImmersive.value = !isImmersive.value;
  emit("toggle-fullscreen", isImmersive.value);
  if (isImmersive.value && typeof document !== "undefined" && document.documentElement?.requestFullscreen) {
    usedNativeFullscreen = true;
    document.documentElement.requestFullscreen().catch(() => {
      usedNativeFullscreen = false;
    });
  } else if (!isImmersive.value) {
    usedNativeFullscreen = false;
    if (typeof document !== "undefined" && document.fullscreenElement) {
      document.exitFullscreen?.().catch(() => {});
    }
  }
}

function onKeyDown(e) {
  if (!canUseComicShortcut(e) || document.querySelector('dialog[open], [role="dialog"][aria-modal="true"]')) return;
  if (e.key.toLowerCase() === 'f') {
    if (!e.repeat) toggleImmersive();
    return;
  }
  if (e.key === 'Escape' && isImmersive.value) {
    toggleImmersive();
    return;
  }
  if (!currentPage.value) return;
  if (readMode.value === 'cinema') {
    if (e.key === 'ArrowRight' || e.key === ' ') {
      e.preventDefault();
      nextPage();
    } else if (e.key === 'ArrowLeft') {
      e.preventDefault();
      prevPage();
    }
    return;
  }
  if (readMode.value === 'webtoon') {
    if (e.key === 'ArrowRight') {
      e.preventDefault();
      nextPage();
    } else if (e.key === 'ArrowLeft') {
      e.preventDefault();
      prevPage();
    } else if (e.key === 'ArrowDown') {
      e.preventDefault();
      scrollWebtoonBy(0.22);
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      scrollWebtoonBy(-0.22);
    } else if (e.key === 'PageDown' || e.key === ' ') {
      e.preventDefault();
      scrollWebtoonBy(0.72);
    } else if (e.key === 'PageUp') {
      e.preventDefault();
      scrollWebtoonBy(-0.72);
    }
  }
}

function handleBack() {
  if (showStudio.value) {
    showStudio.value = false;
    return true;
  }
  if (isImmersive.value) {
    toggleImmersive();
    return true;
  }
  void leaveReader('back-home');
  return true;
}

defineExpose({ handleBack, flushReadingProgress });

onMounted(() => {
  window.addEventListener('keydown', onKeyDown);
  window.addEventListener('storage', isCurrentSession);
  if (typeof document !== 'undefined') {
    document.addEventListener('fullscreenchange', onFullscreenChange);
  }
  reducedQuery?.addEventListener?.('change', onReducedMotionChange);
});

onBeforeUnmount(() => {
  alive = false;
  volumeLoader.dispose();
  progress.dispose();
  motionController?.abort();
  clearTimeout(tipTimer);
  cancelAnimationFrame(scrollFrame);
  stopAutoPlay();
  soundEngine.setEnabled(false);
  emit('toggle-fullscreen', false);
  window.removeEventListener('keydown', onKeyDown);
  window.removeEventListener('storage', isCurrentSession);
  if (typeof document !== 'undefined') {
    document.removeEventListener('fullscreenchange', onFullscreenChange);
  }
  reducedQuery?.removeEventListener?.('change', onReducedMotionChange);
});
</script>

<style scoped>
.reader-shell {
  display: flex;
  flex-direction: column;
  height: 100%;
  background: radial-gradient(circle at center, #17130f 0%, #0b0907 100%);
}

.reader-topbar {
  height: 54px;
  padding: 0 18px;
  border-bottom: 1px solid rgba(216, 177, 110, 0.2);
  background: rgba(20, 16, 13, 0.92);
  backdrop-filter: blur(8px);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-shrink: 0;
}

.topbar-left,
.topbar-center,
.topbar-right {
  display: flex;
  align-items: center;
  gap: 8px;
}

.series-mini {
  font-size: 13.5px;
  color: #f4d9a3;
  font-weight: 700;
  margin-right: 6px;
}

.pill-btn {
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  border: 1px solid rgba(216, 177, 110, 0.28);
  background: rgba(255, 255, 255, 0.04);
  color: #e6dac6;
  font-size: 12px;
  padding: 5px 12px;
  border-radius: 999px;
  transition: all 0.2s;
  white-space: nowrap;
}
.pill-btn:hover {
  background: rgba(216, 177, 110, 0.14);
}
.pill-btn.active {
  background: linear-gradient(135deg, rgba(216, 177, 110, 0.26), rgba(216, 177, 110, 0.1));
  border-color: rgba(242, 206, 138, 0.72);
  color: #fff2d6;
  font-weight: 600;
}

.tang-select {
  background: #211b15;
  color: #f2e5ce;
  border: 1px solid rgba(216, 177, 110, 0.32);
  border-radius: 999px;
  padding: 5px 12px;
  font-size: 12px;
  outline: none;
}

.tang-select.full {
  width: 100%;
  border-radius: 8px;
  margin-bottom: 10px;
}

.reader-body {
  flex: 1;
  min-height: 0;
  display: flex;
  position: relative;
}

.cinema-stage-wrap {
  flex: 1;
  min-height: 0;
  min-width: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 10px 18px;
  gap: 16px;
}

.cinema-center {
  flex: 1;
  height: 100%;
  min-height: 0;
  min-width: 0;
  display: flex;
  align-items: center;
  justify-content: center;
}

.nav-arrow {
  cursor: pointer;
  width: 40px;
  height: 40px;
  flex-shrink: 0;
  border-radius: 50%;
  background: rgba(26, 21, 16, 0.88);
  border: 1px solid rgba(216, 177, 110, 0.42);
  color: #f4d9a3;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: all 0.2s;
}
.nav-arrow:hover:not(:disabled) {
  background: rgba(216, 177, 110, 0.22);
}
.nav-arrow:disabled {
  opacity: 0.22;
  cursor: not-allowed;
}

.reader-state {
  flex: 1;
  margin: auto;
  padding: 20px;
  text-align: center;
  color: #e6dac6;
}
.reader-state p { margin: 0 0 10px; }
.sync-notice {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 4px 10px;
  background: #211b15;
  color: #f4d9a3;
  font-size: 13px;
}
.reader-shell button:focus-visible { outline: 2px solid #f4d9a3; outline-offset: -2px; }
.webtoon-scroll-wrap {
  flex: 1;
  min-width: 0;
  overflow-y: auto;
  overflow-anchor: none;
  scroll-behavior: auto;
  padding: 20px;
}
.webtoon-scroll-wrap.is-timeline-scroll {
  padding: 0 16px;
  container-type: size;
}
.webtoon-item { display: flow-root; }
.webtoon-item.is-timeline-item {
  display: block;
  margin: 0 auto;
}
.timeline-sticky-slot {
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 14px 0;
  box-sizing: border-box;
}
.is-timeline-scroll .timeline-sticky-slot {
  position: sticky;
  top: 0;
  height: 100cqh;
  container-type: size;
}

/* Right Glass Motion Studio Drawer */
.motion-drawer {
  width: 286px;
  border-left: 1px solid rgba(216, 177, 110, 0.28);
  background: rgba(23, 18, 14, 0.94);
  backdrop-filter: blur(12px);
  padding: 16px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.drawer-head {
  display: flex;
  align-items: center;
  gap: 8px;
  color: #f5dda9;
  font-size: 15px;
  font-weight: 700;
}

.drawer-sub {
  font-size: 11.5px;
  line-height: 1.5;
  color: #a39480;
}

.panel-group {
  background: rgba(255, 255, 255, 0.03);
  border: 1px solid rgba(216, 177, 110, 0.16);
  border-radius: 10px;
  padding: 10px 12px;
}

.group-title {
  font-size: 12px;
  font-weight: 700;
  color: #e6c484;
  margin-bottom: 8px;
}

.field-label {
  display: block;
  font-size: 11.5px;
  color: #d6c5ab;
  margin-bottom: 4px;
}

.gold-range {
  width: 100%;
  margin-bottom: 4px;
  accent-color: #d8b16e;
}

.btn-save-motion {
  cursor: pointer;
  width: 100%;
  padding: 10px;
  border-radius: 999px;
  border: none;
  background: linear-gradient(135deg, #f3d8a0, #c49245);
  color: #1a140c;
  font-weight: 700;
  font-size: 12.5px;
}

.narration-dock {
  flex-shrink: 0;
  padding: 7px 20px;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 14px;
  background: rgba(18, 14, 11, 0.95);
  border-top: 1px solid rgba(216, 177, 110, 0.16);
}
.narration-dock.is-compact {
  justify-content: flex-end;
  padding-block: 5px;
}

.narration-pill {
  flex: 1;
  max-width: 820px;
  padding: 6px 16px;
  border-radius: 999px;
  border: 1px solid rgba(216, 177, 110, 0.34);
  background: rgba(29, 24, 19, 0.85);
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 12.5px;
}

.nar-badge {
  background: rgba(216, 177, 110, 0.18);
  border: 1px solid rgba(216, 177, 110, 0.4);
  color: #f4d9a3;
  font-size: 11px;
  padding: 1px 8px;
  border-radius: 6px;
  flex-shrink: 0;
}

.nar-text {
  color: #e6dccb;
}

.nar-quote {
  color: #ffd898;
  font-weight: 600;
}

.autoplay-pill {
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 6px 12px;
  border-radius: 999px;
  border: 1px solid rgba(216, 177, 110, 0.32);
  background: #1d1813;
  color: #e6d8c3;
  font-size: 12px;
}

.toggle-track {
  width: 28px;
  height: 15px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.16);
  position: relative;
  display: inline-block;
}
.autoplay-pill.active .toggle-track {
  background: #d8b16e;
}
.toggle-dot {
  position: absolute;
  top: 2px;
  left: 2px;
  width: 11px;
  height: 11px;
  border-radius: 50%;
  background: #fff;
  transition: transform 0.2s;
}
.autoplay-pill.active .toggle-dot {
  transform: translateX(13px);
}

.reader-footer {
  height: 66px;
  flex-shrink: 0;
  border-top: 1px solid rgba(216, 177, 110, 0.16);
  background: #13100d;
  padding: 6px 18px;
  display: flex;
  align-items: center;
  gap: 14px;
}

.reader-shell.is-immersive .reader-footer {
  height: 0;
  padding: 0;
  overflow: hidden;
  border-top: none;
}

.strip-label {
  font-size: 12px;
  color: #d9bf8e;
  flex-shrink: 0;
}

.thumb-strip {
  display: flex;
  gap: 7px;
  overflow-x: auto;
  flex: 1;
}

.thumb-item {
  position: relative;
  cursor: pointer;
  width: 39px;
  height: 50px;
  flex-shrink: 0;
  border-radius: 6px;
  overflow: hidden;
  border: 2px solid transparent;
  background: #231d17;
  display: flex;
  align-items: center;
  justify-content: center;
}

.thumb-item.active {
  border-color: #f4d9a3;
  box-shadow: 0 0 12px rgba(216, 177, 110, 0.52);
}

.thumb-item img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.thumb-num-only {
  font-size: 11px;
  color: #8a7d6a;
}

.thumb-badge {
  position: absolute;
  bottom: 1px;
  right: 1px;
  font-size: 9px;
  padding: 0 3px;
  border-radius: 3px;
  background: rgba(12, 10, 8, 0.85);
  color: #f0d7a7;
}

.page-counter {
  font-size: 12px;
  color: #cdb998;
  flex-shrink: 0;
}

.mobile-reader-controls {
  display: none;
}

@media (max-width: 768px) {
  .reader-topbar {
    height: 48px;
    flex-wrap: nowrap;
    padding: 0 8px;
    gap: 6px;
    overflow: hidden;
  }
  .topbar-left {
    flex: 1;
    min-width: 0;
    gap: 6px;
  }
  .vol-selector-wrap {
    flex: 1;
    min-width: 0;
  }
  .vol-selector-wrap .tang-select {
    width: 100%;
    max-width: 100%;
    min-width: 0;
    font-size: 11.5px;
    padding: 4px 8px;
  }
  .topbar-center {
    display: none;
  }
  .topbar-right {
    flex-shrink: 0;
    gap: 4px;
  }
  /* Keep mobile top bar strictly 1 line: hide toggles that live inside drawer/bottom bar */
  .topbar-right .pill-btn.mobile-hide {
    display: none;
  }
  .topbar-right .pill-btn span {
    display: none;
  }
  .series-mini,
  .strip-label {
    display: none;
  }
  .cinema-stage-wrap {
    padding: 4px 4px;
    gap: 2px;
    min-height: 0;
  }
  .nav-arrow {
    width: 24px;
    height: 24px;
  }
  .narration-dock {
    padding: 4px 10px 6px;
    flex-shrink: 0;
  }
  .narration-pill {
    flex-direction: column;
    align-items: flex-start;
    border-radius: 14px;
    padding: 7px 11px;
    font-size: 11.5px;
    gap: 3px;
    max-height: 92px;
    overflow-y: auto;
  }
  .narration-dock.is-compact {
    display: none;
  }
  .autoplay-pill {
    display: none;
  }
  .reader-footer {
    display: none;
  }
  .mobile-reader-controls {
    display: flex;
    align-items: center;
    justify-content: space-around;
    height: calc(58px + env(safe-area-inset-bottom, 0px));
    padding-bottom: env(safe-area-inset-bottom, 0px);
    background: rgba(18, 14, 10, 0.96);
    border-top: 1px solid rgba(216, 177, 110, 0.25);
    padding-inline: 4px;
    flex-shrink: 0;
  }
  .webtoon-scroll-wrap.is-timeline-scroll {
    padding: 0 8px;
  }
  .timeline-sticky-slot {
    padding: 6px 0;
  }
  .mr-btn {
    flex: 1 1 0;
    min-height: 44px;
    min-width: 0;
    padding: 0 2px;
    justify-content: center;
    cursor: pointer;
    background: none;
    border: none;
    color: #cdb998;
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 2px;
    font-size: 10.5px;
    white-space: nowrap;
  }
  .mr-btn.active {
    color: #f7dda9;
  }
  .mr-btn:disabled {
    opacity: 0.35;
  }
  .mr-play-btn {
    cursor: pointer;
    width: 42px;
    height: 42px;
    border-radius: 50%;
    border: 1px solid #fff0cf;
    background: linear-gradient(135deg, #f7dfad, #c49245);
    color: #191107;
    display: flex;
    align-items: center;
    justify-content: center;
    box-shadow: 0 4px 16px rgba(216, 177, 110, 0.45);
  }
  .motion-drawer {
    position: absolute;
    right: 0;
    top: 0;
    bottom: 120px;
    z-index: 30;
  }
}
</style>
