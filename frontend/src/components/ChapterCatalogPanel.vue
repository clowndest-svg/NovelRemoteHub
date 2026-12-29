<template>
  <section class="catalog-panel">
    <!-- 顶部检索与操作条（单 Primary：新建章节） -->
    <header class="cat-toolbar">
      <div class="cat-search-group">
        <label class="cat-search">
          <Search :size="15" aria-hidden="true" />
          <input
            v-model="searchQuery"
            type="search"
            aria-label="搜索章节标题或分卷"
            placeholder="搜索章名或文件名…"
          />
          <button v-if="searchQuery" type="button" class="cat-clear" aria-label="清空搜索" @click="searchQuery = ''">
            <X :size="13" aria-hidden="true" />
          </button>
        </label>

        <button type="button" class="ms-btn" @click="reversed = !reversed">
          <ArrowDownUp :size="14" aria-hidden="true" />
          <span>{{ reversed ? "倒序" : "正序" }}</span>
        </button>

        <button
          v-if="lastReadRelPath"
          type="button"
          class="ms-btn"
          @click="locateChapter(lastReadRelPath)"
        >
          <Bookmark :size="14" aria-hidden="true" />
          <span>定位续读章</span>
        </button>

        <button
          v-if="chapters.length"
          type="button"
          class="ms-btn"
          @click="locateLatestChapter"
        >
          <CornerDownRight :size="14" aria-hidden="true" />
          <span>最新章</span>
        </button>
      </div>

      <div class="cat-action-group">
        <button type="button" class="ms-btn" :disabled="busy" @click="promptCreateVolume">
          <FolderPlus :size="14" aria-hidden="true" />
          <span>新建分卷</span>
        </button>
        <button type="button" class="ms-btn ms-btn-primary" :disabled="busy" @click="openNewChapterDialog">
          <Plus :size="15" aria-hidden="true" />
          <span>新建章节</span>
        </button>
      </div>
    </header>

    <!-- 目录元统计条 -->
    <div class="cat-stats tabular-nums">
      <span>共 {{ volumes.length }} 卷 · {{ chapters.length }} 章</span>
      <span v-if="useFlatVirtual" class="cat-vbadge">虚拟滚动已启用（定高 56px）</span>
    </div>

    <!-- 五态：加载 / 异常 / 空目录 / 正常列表 -->
    <div v-if="loading && !chapters.length" class="cat-state" role="status">正在载入分卷目录…</div>
    <div v-else-if="error && !chapters.length" class="cat-state error" role="alert">
      <span>{{ error }}</span>
      <button type="button" class="ms-btn" @click="emit('refresh')">重试</button>
    </div>
    <div v-else-if="!chapters.length" class="cat-state">
      <p>当前作品暂无正文章节，可点击右上角「新建章节」或前往 AI 创作生成。</p>
    </div>

    <!-- 模式 A：全书检索 / 倒序 / 超大平铺 -> 56px 定高自研虚拟滚动窗口 -->
    <div
      v-else-if="useFlatVirtual"
      ref="flatScrollRef"
      class="cat-virtual-viewport"
      @scroll="onFlatScroll"
    >
      <div v-if="!flatMatchedChapters.length" class="cat-state">没有匹配的章节，请更换关键词。</div>
      <div v-else class="cat-virtual-spacer" :style="{ height: `${flatMatchedChapters.length * ROW_HEIGHT}px` }">
        <div class="cat-virtual-slice" :style="{ transform: `translateY(${flatWindow.offsetY}px)` }">
          <div
            v-for="ch in flatWindow.items"
            :key="getChapterKey(ch)"
            class="cat-row"
            :class="{
              active: getChapterKey(ch) === lastReadRelPath,
              highlighted: getChapterKey(ch) === highlightedKey
            }"
            :data-rel-path="getChapterKey(ch)"
          >
            <button type="button" class="cat-row-main" @click="emit('open-reader', ch)">
              <span class="cat-vol-pill">{{ ch.volume || "正文" }}</span>
              <span class="cat-row-title">{{ formatChapterTitle(ch) }}</span>
              <span class="cat-row-meta tabular-nums">
                <span>{{ formatWordCount(ch.word_count || ch.char_count) }}</span>
                <span v-if="progressPercent(ch) !== null" class="cat-read-pct">已读 {{ progressPercent(ch) }}%</span>
              </span>
            </button>
            <div class="cat-row-ops">
              <button type="button" class="cat-op-btn" aria-label="双栏写作台打开" title="双栏写作台打开" @click="emit('open-editor', ch)">
                <PenSquare :size="14" aria-hidden="true" />
              </button>
              <button type="button" class="cat-op-btn" aria-label="重命名章节" title="重命名" @click="renameChapter(ch)">
                <Pencil :size="14" aria-hidden="true" />
              </button>
              <button type="button" class="cat-op-btn danger" aria-label="移入回收站" title="移入回收站" @click="emit('delete-chapter', ch)">
                <Trash2 :size="14" aria-hidden="true" />
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- 模式 B：分卷 v-if 懒挂载折叠树（单卷 > 120 章内部自动切 56px 虚拟滚动窗口） -->
    <div v-else ref="treeScrollRef" class="cat-tree-scroll">
      <div v-if="!displayVolumes.length" class="cat-state">没有匹配的章节，请更换关键词。</div>
      <section v-for="vol in displayVolumes" :key="vol.volume" class="vol-section">
        <button
          type="button"
          class="vol-head"
          :aria-expanded="isVolumeExpanded(vol.volume)"
          @click="toggleVolume(vol.volume)"
        >
          <span class="vol-head-left">
            <ChevronDown v-if="isVolumeExpanded(vol.volume)" :size="16" class="vol-ico" aria-hidden="true" />
            <ChevronRight v-else :size="16" class="vol-ico" aria-hidden="true" />
            <FolderOpen :size="15" class="vol-ico" aria-hidden="true" />
            <strong class="font-serif-tang">{{ vol.volume }}</strong>
            <span v-if="vol.chapters.length > VIRTUAL_THRESHOLD" class="cat-vbadge">虚拟窗口</span>
          </span>
          <span class="vol-head-meta tabular-nums">
            {{ vol.chapters.length }} 章 · {{ formatWordCount(vol.word_count || sumVolumeWords(vol.chapters)) }}
          </span>
        </button>

        <!-- v-if 严格控制折叠卷零 DOM 挂载 -->
        <template v-if="isVolumeExpanded(vol.volume)">
          <!-- 单卷超过 120 章：使用 56px 定高虚拟滚动子视口 -->
          <div
            v-if="vol.chapters.length > VIRTUAL_THRESHOLD"
            :ref="(el) => setVolScrollRef(vol.volume, el)"
            class="cat-virtual-viewport in-vol"
            @scroll="(ev) => onVolScroll(vol.volume, ev)"
          >
            <div class="cat-virtual-spacer" :style="{ height: `${vol.chapters.length * ROW_HEIGHT}px` }">
              <div
                class="cat-virtual-slice"
                :style="{ transform: `translateY(${volVirtualSlice(vol).offsetY}px)` }"
              >
                <div
                  v-for="(ch, localIdx) in volVirtualSlice(vol).items"
                  :key="getChapterKey(ch)"
                  class="cat-row"
                  :class="{
                    active: getChapterKey(ch) === lastReadRelPath,
                    highlighted: getChapterKey(ch) === highlightedKey
                  }"
                  :data-rel-path="getChapterKey(ch)"
                >
                  <button type="button" class="cat-row-main" @click="emit('open-reader', ch)">
                    <span class="cat-row-title">{{ formatChapterTitle(ch) }}</span>
                    <span class="cat-row-meta tabular-nums">
                      <span>{{ formatWordCount(ch.word_count || ch.char_count) }}</span>
                      <span v-if="progressPercent(ch) !== null" class="cat-read-pct">已读 {{ progressPercent(ch) }}%</span>
                    </span>
                  </button>
                  <div class="cat-row-ops">
                    <button type="button" class="cat-op-btn" aria-label="双栏写作台打开" title="双栏写作台打开" @click="emit('open-editor', ch)">
                      <PenSquare :size="14" aria-hidden="true" />
                    </button>
                    <button
                      type="button"
                      class="cat-op-btn cat-op-reorder"
                      aria-label="上移章节"
                      title="上移"
                      :disabled="volVirtualSlice(vol).startIdx + localIdx === 0"
                      @click="moveChapter(vol, volVirtualSlice(vol).startIdx + localIdx, -1)"
                    >
                      <ArrowUp :size="14" aria-hidden="true" />
                    </button>
                    <button
                      type="button"
                      class="cat-op-btn cat-op-reorder"
                      aria-label="下移章节"
                      title="下移"
                      :disabled="volVirtualSlice(vol).startIdx + localIdx >= vol.chapters.length - 1"
                      @click="moveChapter(vol, volVirtualSlice(vol).startIdx + localIdx, 1)"
                    >
                      <ArrowDown :size="14" aria-hidden="true" />
                    </button>
                    <button type="button" class="cat-op-btn" aria-label="重命名章节" title="重命名" @click="renameChapter(ch)">
                      <Pencil :size="14" aria-hidden="true" />
                    </button>
                    <button type="button" class="cat-op-btn danger" aria-label="移入回收站" title="移入回收站" @click="emit('delete-chapter', ch)">
                      <Trash2 :size="14" aria-hidden="true" />
                    </button>
                  </div>
                </div>
              </div>
            </div>
          </div>

          <!-- 单卷 ≤ 120 章：直接渲染并配合 content-visibility: auto -->
          <div v-else class="vol-list">
            <div
              v-for="(ch, idx) in vol.chapters"
              :key="getChapterKey(ch)"
              class="cat-row auto-vis"
              :class="{
                active: getChapterKey(ch) === lastReadRelPath,
                highlighted: getChapterKey(ch) === highlightedKey
              }"
              :data-rel-path="getChapterKey(ch)"
            >
              <button type="button" class="cat-row-main" @click="emit('open-reader', ch)">
                <span class="cat-row-title">{{ formatChapterTitle(ch) }}</span>
                <span class="cat-row-meta tabular-nums">
                  <span>{{ formatWordCount(ch.word_count || ch.char_count) }}</span>
                  <span v-if="progressPercent(ch) !== null" class="cat-read-pct">已读 {{ progressPercent(ch) }}%</span>
                </span>
              </button>
              <div class="cat-row-ops">
                <button type="button" class="cat-op-btn" aria-label="双栏写作台打开" title="双栏写作台打开" @click="emit('open-editor', ch)">
                  <PenSquare :size="14" aria-hidden="true" />
                </button>
                <button type="button" class="cat-op-btn cat-op-reorder" aria-label="上移章节" title="上移" :disabled="idx === 0" @click="moveChapter(vol, idx, -1)">
                  <ArrowUp :size="14" aria-hidden="true" />
                </button>
                <button
                  type="button"
                  class="cat-op-btn cat-op-reorder"
                  aria-label="下移章节"
                  title="下移"
                  :disabled="idx >= vol.chapters.length - 1"
                  @click="moveChapter(vol, idx, 1)"
                >
                  <ArrowDown :size="14" aria-hidden="true" />
                </button>
                <button type="button" class="cat-op-btn" aria-label="重命名章节" title="重命名" @click="renameChapter(ch)">
                  <Pencil :size="14" aria-hidden="true" />
                </button>
                <button type="button" class="cat-op-btn danger" aria-label="移入回收站" title="移入回收站" @click="emit('delete-chapter', ch)">
                  <Trash2 :size="14" aria-hidden="true" />
                </button>
              </div>
            </div>
          </div>
        </template>
      </section>
    </div>

    <!-- 新建章节浅色高质感原生弹窗 -->
    <Teleport to="body">
      <dialog ref="newChapDialogRef" class="ms-dialog" aria-label="新建章节" @cancel.prevent="closeNewChapterDialog" @click.self="closeNewChapterDialog">
        <form class="ms-dialog-shell" @submit.prevent="submitNewChapter">
          <header class="ms-dialog-head">
            <h2 class="font-serif-tang">新建章节 · 《{{ bookTitle }}》</h2>
            <button type="button" class="tm-dialog-close" aria-label="关闭" @click="closeNewChapterDialog">
              <X :size="18" aria-hidden="true" />
            </button>
          </header>
          <div class="ms-dialog-body">
            <div class="nc-row-2">
              <div class="nc-field">
                <label class="nc-label" for="nc-vol">所属分卷</label>
                <input id="nc-vol" v-model.trim="newChap.volume" class="ms-input" placeholder="第一卷" />
              </div>
              <div class="nc-field">
                <label class="nc-label" for="nc-file">章节文件名（.md）</label>
                <input id="nc-file" v-model.trim="newChap.filename" class="ms-input" required placeholder="第001章_初入长安.md" />
              </div>
            </div>
            <div class="nc-field">
              <div class="nc-label-row">
                <label class="nc-label" for="nc-body">正文初稿</label>
                <span class="nc-hint">创建后自动留档并可在双栏写作台续写</span>
              </div>
              <textarea id="nc-body" v-model="newChap.content" class="ms-textarea nc-body-area" rows="9" placeholder="# 第001章 初入长安&#10;&#10;　　正文内容…"></textarea>
            </div>
          </div>
          <footer class="ms-dialog-foot">
            <button type="button" class="ms-btn" @click="closeNewChapterDialog">取消</button>
            <button type="submit" class="ms-btn ms-btn-primary" :disabled="busy || !newChap.filename">
              <Plus :size="14" aria-hidden="true" />
              <span>{{ busy ? "保存中…" : "创建并保存" }}</span>
            </button>
          </footer>
        </form>
      </dialog>
    </Teleport>
  </section>
</template>

<script setup>
import {
  ArrowDown,
  ArrowDownUp,
  ArrowUp,
  Bookmark,
  ChevronDown,
  ChevronRight,
  CornerDownRight,
  FolderOpen,
  FolderPlus,
  PenSquare,
  Pencil,
  Plus,
  Search,
  Trash2,
  X
} from "lucide-vue-next";
import { computed, nextTick, reactive, ref, watch } from "vue";
import { formatApiError, novelApiFetch } from "../utils/api.js";
import { requestDialog } from "../utils/dialogRequest.js";
import { formatChapterTitle, formatWordCount, getChapterKey, normalizeSearchText } from "../utils/novelLibrary.js";

const ROW_HEIGHT = 56;
const VIRTUAL_THRESHOLD = 120;
const OVERSCAN = 6;
const DEFAULT_VIEWPORT_HEIGHT = 560;

const props = defineProps({
  bookId: { type: String, required: true },
  bookTitle: { type: String, default: "" },
  volumes: { type: Array, default: () => [] },
  chapters: { type: Array, default: () => [] },
  chapterProgress: { type: Object, default: () => ({}) },
  lastReadRelPath: { type: String, default: "" },
  loading: { type: Boolean, default: false },
  error: { type: String, default: "" }
});

const emit = defineEmits(["open-reader", "open-editor", "refresh", "delete-chapter", "toast"]);

const searchQuery = ref("");
const reversed = ref(false);
const expandedVols = reactive({});
const highlightedKey = ref("");
const busy = ref(false);

const flatScrollRef = ref(null);
const flatScrollTop = ref(0);
const treeScrollRef = ref(null);
const volScrollRefs = new Map();
const volScrollTops = reactive({});

const newChapDialogRef = ref(null);
const newChap = reactive({ volume: "第一卷", filename: "", content: "" });

/** 计算默认展开分卷：仅展开上次续读所在卷与最新连载卷，节省大书 DOM 开销 */
function resetDefaultExpandedVolumes() {
  for (const k of Object.keys(expandedVols)) delete expandedVols[k];
  const vols = props.volumes || [];
  if (!vols.length) return;
  const latestVolName = vols[vols.length - 1]?.volume;
  let resumeVolName = "";
  if (props.lastReadRelPath) {
    const found = vols.find((v) => (v.chapters || []).some((c) => getChapterKey(c) === props.lastReadRelPath));
    if (found) resumeVolName = found.volume;
  }
  for (const v of vols) {
    expandedVols[v.volume] = v.volume === latestVolName || v.volume === resumeVolName || vols.length <= 2;
  }
}

watch(
  () => [props.bookId, props.volumes?.length, props.lastReadRelPath],
  () => {
    resetDefaultExpandedVolumes();
  },
  { immediate: true }
);

function isVolumeExpanded(volName) {
  return expandedVols[volName] === true;
}

function toggleVolume(volName) {
  expandedVols[volName] = !isVolumeExpanded(volName);
}

const flatMatchedChapters = computed(() => {
  const q = normalizeSearchText(searchQuery.value);
  const base = reversed.value ? [...(props.chapters || [])].reverse() : props.chapters || [];
  if (!q) return base;
  return base.filter((c) => {
    const hay = normalizeSearchText(`${formatChapterTitle(c)} ${getChapterKey(c)} ${c.volume || ""}`);
    return hay.includes(q);
  });
});

// 搜索模式或倒序模式且条目较多时，自动切至 56px 定高平铺虚拟窗口
const useFlatVirtual = computed(() => {
  const hasSearch = Boolean(searchQuery.value.trim());
  if (hasSearch || reversed.value) return true;
  return props.volumes.length <= 1 && props.chapters.length > VIRTUAL_THRESHOLD;
});

function computeVirtualWindow(items, scrollTop, viewportHeight = DEFAULT_VIEWPORT_HEIGHT) {
  const total = items.length;
  const visibleCount = Math.ceil(viewportHeight / ROW_HEIGHT);
  const rawStart = Math.floor(scrollTop / ROW_HEIGHT) - OVERSCAN;
  const startIdx = Math.max(0, rawStart);
  const endIdx = Math.min(total, startIdx + visibleCount + OVERSCAN * 2);
  return {
    startIdx,
    endIdx,
    offsetY: startIdx * ROW_HEIGHT,
    items: items.slice(startIdx, endIdx)
  };
}

const flatWindow = computed(() => {
  const vh = flatScrollRef.value?.clientHeight || DEFAULT_VIEWPORT_HEIGHT;
  return computeVirtualWindow(flatMatchedChapters.value, flatScrollTop.value, vh);
});

const displayVolumes = computed(() => props.volumes || []);

function volVirtualSlice(vol) {
  const el = volScrollRefs.get(vol.volume);
  const vh = el?.clientHeight || DEFAULT_VIEWPORT_HEIGHT;
  const top = volScrollTops[vol.volume] || 0;
  return computeVirtualWindow(vol.chapters || [], top, vh);
}

function onFlatScroll(ev) {
  flatScrollTop.value = ev.target?.scrollTop || 0;
}

function setVolScrollRef(volName, el) {
  if (el) volScrollRefs.set(volName, el);
  else volScrollRefs.delete(volName);
}

function onVolScroll(volName, ev) {
  volScrollTops[volName] = ev.target?.scrollTop || 0;
}

function progressPercent(ch) {
  const key = getChapterKey(ch);
  const entry = props.chapterProgress?.[key] || (ch?.filename ? props.chapterProgress?.[ch.filename] : null);
  const pct = entry?.read_percent ?? ch?.read_percent;
  if (pct == null || pct === "" || !Number.isFinite(Number(pct))) return null;
  if (Number(pct) <= 0 && !entry) return null;
  return Math.round(Number(pct));
}

function sumVolumeWords(chaps) {
  return (chaps || []).reduce((acc, c) => acc + (Number(c.word_count || c.char_count) || 0), 0);
}

function flashHighlight(key) {
  highlightedKey.value = key;
  setTimeout(() => {
    if (highlightedKey.value === key) highlightedKey.value = "";
  }, 1800);
}

/** O(1) 定位指定章节（兼容虚拟窗口与折叠卷） */
async function locateChapter(relPath) {
  if (!relPath) return;
  flashHighlight(relPath);

  if (useFlatVirtual.value) {
    const idx = flatMatchedChapters.value.findIndex((c) => getChapterKey(c) === relPath);
    if (idx < 0) return;
    const targetTop = Math.max(0, idx * ROW_HEIGHT - ROW_HEIGHT * 2);
    flatScrollTop.value = targetTop;
    await nextTick();
    if (flatScrollRef.value) flatScrollRef.value.scrollTop = targetTop;
    return;
  }

  const vol = (props.volumes || []).find((v) => (v.chapters || []).some((c) => getChapterKey(c) === relPath));
  if (!vol) return;
  expandedVols[vol.volume] = true;
  await nextTick();

  const idx = vol.chapters.findIndex((c) => getChapterKey(c) === relPath);
  if (vol.chapters.length > VIRTUAL_THRESHOLD) {
    const targetTop = Math.max(0, idx * ROW_HEIGHT - ROW_HEIGHT * 2);
    volScrollTops[vol.volume] = targetTop;
    await nextTick();
    const el = volScrollRefs.get(vol.volume);
    if (el) el.scrollTop = targetTop;
  } else {
    const targetEl = treeScrollRef.value?.querySelector?.(`[data-rel-path="${CSS.escape ? CSS.escape(relPath) : relPath}"]`);
    targetEl?.scrollIntoView?.({ block: "center", behavior: "smooth" });
  }
}

function locateLatestChapter() {
  const last = props.chapters[props.chapters.length - 1];
  if (last) locateChapter(getChapterKey(last));
}

async function promptCreateVolume() {
  const name = await requestDialog({
    title: "新建分卷",
    message: "输入新分卷目录名（例如：第二卷_星海初鸣）",
    input: "分卷名称",
    initial: `第${(props.volumes?.length || 0) + 1}卷`,
    action: "创建分卷"
  });
  if (!name) return;
  busy.value = true;
  try {
    const res = await novelApiFetch("/volumes", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ book: props.bookId, volume: name.trim() })
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data?.ok === false) {
      emit("toast", formatApiError(res, data, "新建分卷失败"));
      return;
    }
    emit("toast", `分卷「${name.trim()}」已创建`);
    emit("refresh");
  } catch {
    emit("toast", "网络异常，未能新建分卷");
  } finally {
    busy.value = false;
  }
}

function openNewChapterDialog() {
  newChap.volume = props.volumes[props.volumes.length - 1]?.volume || "第一卷";
  const nextNum = String((props.chapters?.length || 0) + 1).padStart(3, "0");
  newChap.filename = `第${nextNum}章_新章节.md`;
  newChap.content = `# 第${nextNum}章 新章节\n\n\u3000\u3000`;
  if (newChapDialogRef.value && !newChapDialogRef.value.open) {
    newChapDialogRef.value.showModal();
  }
}

function closeNewChapterDialog() {
  if (newChapDialogRef.value?.open) newChapDialogRef.value.close();
}

async function submitNewChapter() {
  if (busy.value || !newChap.filename.trim()) return;
  const fname = newChap.filename.trim().endsWith(".md") ? newChap.filename.trim() : `${newChap.filename.trim()}.md`;
  busy.value = true;
  try {
    const res = await novelApiFetch("/save_chapter", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        book: props.bookId,
        volume: newChap.volume.trim() || "第一卷",
        file: fname,
        content: newChap.content,
        source: "manual"
      })
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data?.ok === false) {
      emit("toast", formatApiError(res, data, "新建章节失败"));
      return;
    }
    closeNewChapterDialog();
    emit("toast", `章节「${fname}」已创建`);
    emit("refresh");
  } catch {
    emit("toast", "网络异常，未能创建章节");
  } finally {
    busy.value = false;
  }
}

async function renameChapter(ch) {
  const relPath = getChapterKey(ch);
  const currentName = ch.filename || relPath.split("/").pop() || "";
  const nextName = await requestDialog({
    title: "重命名章节",
    message: "输入新的章节文件名（自动补全 .md 后缀）",
    input: "新文件名",
    initial: currentName,
    action: "确认重命名"
  });
  if (!nextName || nextName.trim() === currentName) return;
  const finalName = nextName.trim().endsWith(".md") ? nextName.trim() : `${nextName.trim()}.md`;
  busy.value = true;
  try {
    const res = await novelApiFetch("/chapters/rename", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        book: props.bookId,
        rel_path: relPath,
        new_filename: finalName,
        new_volume: ch.volume || undefined
      })
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data?.ok === false) {
      emit("toast", formatApiError(res, data, "章节重命名失败"));
      return;
    }
    emit("toast", `已重命名为「${finalName}」`);
    emit("refresh");
  } catch {
    emit("toast", "网络异常，未能重命名章节");
  } finally {
    busy.value = false;
  }
}

async function moveChapter(vol, idx, delta) {
  const targetIdx = idx + delta;
  if (targetIdx < 0 || targetIdx >= vol.chapters.length || busy.value) return;
  const order = vol.chapters.map((c) => getChapterKey(c));
  [order[idx], order[targetIdx]] = [order[targetIdx], order[idx]];
  busy.value = true;
  try {
    const res = await novelApiFetch("/chapters/reorder", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        book: props.bookId,
        volume: vol.volume,
        order
      })
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data?.ok === false) {
      emit("toast", formatApiError(res, data, "调整章节顺序失败"));
      return;
    }
    emit("toast", "章节顺序已更新");
    emit("refresh");
  } catch {
    emit("toast", "网络异常，未能调整章节顺序");
  } finally {
    busy.value = false;
  }
}

defineExpose({
  locateChapter,
  locateLatestChapter,
  VIRTUAL_THRESHOLD,
  ROW_HEIGHT
});
</script>

<style scoped>
.catalog-panel {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  min-width: 0;
  gap: 10px;
}

.cat-toolbar {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}
.cat-search-group,
.cat-action-group {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  min-width: 0;
}
.cat-search {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 38px;
  padding: 0 12px;
  border-radius: 999px;
  border: 1px solid transparent;
  background: var(--bg-card);
  color: var(--text-muted);
  width: min(260px, 100%);
  transition: border-color 150ms ease;
}
.cat-search:focus-within {
  border-color: var(--accent);
}
.cat-search input {
  flex: 1;
  min-width: 0;
  border: 0;
  background: transparent;
  color: var(--text-main);
  font: inherit;
  font-size: 13.5px;
  outline: none;
}
.cat-search input::placeholder {
  color: var(--text-dim);
}
.cat-clear {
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
.cat-clear:hover {
  background: var(--bg-elevated);
  color: var(--text-main);
}

.cat-stats {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 12.5px;
  color: var(--text-muted);
}
.cat-vbadge {
  flex-shrink: 0;
  white-space: nowrap;
  font-size: 11px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--gold-soft);
  color: var(--gold-bright);
  border: 1px solid var(--gold-dim);
}

.cat-tree-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding-right: 2px;
}
.cat-virtual-viewport {
  flex: 1;
  min-height: 280px;
  overflow-y: auto;
  overscroll-behavior: contain;
  position: relative;
  border: 0;
  border-radius: 14px;
  background: var(--bg-card);
}
.cat-virtual-viewport.in-vol {
  flex: none;
  height: min(560px, 60vh);
  border-radius: 0 0 14px 14px;
  border: 0;
  border-top: 1px solid var(--ink-border);
}
.cat-virtual-spacer {
  position: relative;
  width: 100%;
}
.cat-virtual-slice {
  position: absolute;
  top: 0;
  left: 0;
  right: 0;
  will-change: transform;
}

.vol-section {
  flex-shrink: 0;
  border: 0;
  border-radius: 14px;
  background: var(--bg-card);
  overflow: hidden;
}
.vol-head {
  width: 100%;
  min-height: 46px;
  padding: 10px 14px;
  border: 0;
  background: var(--bg-card);
  color: var(--text-main);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  font: inherit;
  cursor: pointer;
  transition: background-color 140ms ease;
}
.vol-head:hover {
  background: var(--bg-elevated);
}
.vol-head-left {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.vol-head-left strong {
  font-size: 14.5px;
  color: var(--text-main);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.vol-ico {
  flex-shrink: 0;
  color: var(--gold-bright);
}
.vol-head-meta {
  flex-shrink: 0;
  font-size: 12px;
  color: var(--text-muted);
}

.vol-list {
  display: flex;
  flex-direction: column;
}
.cat-row {
  height: 56px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 0 12px;
  border-top: 1px solid var(--ink-border);
  background: var(--bg-card);
  transition: background-color 140ms ease;
}
.cat-row.auto-vis {
  content-visibility: auto;
  contain-intrinsic-size: 56px;
}
.cat-row:hover {
  background: var(--bg-panel);
}
.cat-row.active {
  background: var(--accent-soft);
}
.cat-row.active .cat-row-title {
  color: var(--accent);
  font-weight: 600;
}
.cat-row.highlighted {
  background: var(--gold-soft);
}
.cat-row-main {
  flex: 1;
  min-width: 0;
  height: 100%;
  border: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  text-align: left;
  display: flex;
  align-items: center;
  gap: 10px;
  cursor: pointer;
}
.cat-vol-pill {
  flex-shrink: 0;
  font-size: 11px;
  padding: 2px 7px;
  border-radius: 5px;
  background: var(--bg-elevated);
  border: 1px solid var(--ink-border);
  color: var(--text-secondary);
  max-width: 88px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.cat-row-title {
  flex: 1;
  min-width: 0;
  font-size: 14px;
  color: var(--text-main);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.cat-row-meta {
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: var(--text-muted);
}
.cat-read-pct {
  color: var(--accent);
  font-weight: 500;
}
.cat-row-ops {
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  gap: 2px;
}
.cat-op-btn {
  display: grid;
  place-items: center;
  width: 36px;
  height: 36px;
  border-radius: 7px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--text-muted);
  cursor: pointer;
  transition: border-color 140ms ease, background-color 140ms ease, color 140ms ease;
}
.cat-op-btn:hover:not(:disabled) {
  border-color: var(--ink-border);
  background: var(--bg-elevated);
  color: var(--text-main);
}
.cat-op-btn:disabled {
  opacity: 0.3;
  cursor: not-allowed;
}
.cat-op-btn.danger:hover:not(:disabled) {
  color: var(--status-danger);
  background: var(--status-danger-bg);
  border-color: rgba(197, 48, 48, 0.35);
}

.cat-state {
  padding: 36px 16px;
  text-align: center;
  color: var(--text-muted);
  font-size: 13.5px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  border-radius: var(--radius-md);
  background: var(--bg-card);
  border: 1px dashed var(--border-strong);
}
.cat-state.error {
  color: var(--status-danger);
  background: var(--status-danger-bg);
  border-color: rgba(197, 48, 48, 0.35);
}

.nc-row-2 {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
.nc-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}
.nc-label-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.nc-label {
  font-size: 13px;
  font-weight: 500;
  color: var(--text-secondary);
}
.nc-hint {
  font-size: 11.5px;
  color: var(--text-muted);
}
.nc-body-area {
  min-height: 180px;
  font-size: 14.5px;
  line-height: 1.75;
}

@media (hover: hover) {
  .cat-row-ops {
    opacity: 0.45;
    transition: opacity 140ms ease;
  }
  .cat-row:hover .cat-row-ops,
  .cat-row:focus-within .cat-row-ops {
    opacity: 1;
  }
}

@media (max-width: 768px) {
  .catalog-panel {
    height: auto;
    overflow: visible;
  }
  .cat-tree-scroll {
    flex: none;
    overflow: visible;
    padding-right: 0;
  }
  .cat-virtual-viewport,
  .cat-virtual-viewport.in-vol {
    flex: none;
    height: min(64dvh, 520px);
    max-height: min(64dvh, 520px);
  }
  .cat-search-group {
    width: 100%;
    gap: 6px;
  }
  .cat-search {
    width: 100%;
    min-height: 40px;
  }
  .cat-search input {
    font-size: 15px;
  }
  .cat-clear {
    width: 36px;
    height: 36px;
  }
  .cat-action-group {
    width: 100%;
    justify-content: flex-end;
    gap: 6px;
  }
  .cat-toolbar .ms-btn {
    min-height: 34px;
    padding: 5px 11px;
    font-size: 12.5px;
  }
  .cat-op-btn {
    width: 36px;
    height: 36px;
  }
  .cat-op-btn.danger,
  .cat-op-btn[aria-label="重命名章节"] {
    display: none;
  }
  .cat-row-meta {
    display: none;
  }
  .nc-row-2 {
    grid-template-columns: 1fr;
  }
  .nc-hint {
    display: none;
  }
}
@media (max-width: 520px) {
  .vol-head {
    flex-direction: column;
    align-items: flex-start;
    gap: 4px;
    padding: 10px 12px;
  }
  .vol-head-left {
    width: 100%;
  }
  .vol-head-meta {
    padding-left: 22px;
    font-size: 11.5px;
  }
  .cat-op-reorder {
    display: none;
  }
}
</style>
