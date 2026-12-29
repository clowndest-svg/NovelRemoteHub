<template>
  <section class="editor-view">
    <!-- 顶部专注工具栏（仅 1 个 Primary：保存章节） -->
    <header class="ed-toolbar">
      <div class="ed-tool-left">
        <div class="ed-chap-picker">
          <ThemeChoice
            v-model="activeRelPath"
            label="选择编辑章节"
            :options="chapterOptions"
            placeholder="请选择章节"
            @change="loadChapter"
          />
        </div>
        <span v-if="loadingChapter" class="ed-badge muted" role="status">读取中…</span>
        <span v-else-if="isDirty" class="ed-badge warn">未保存{{ draftSavedNotice ? " · 本地已暂存" : "" }}</span>
        <span v-else-if="activeRelPath" class="ed-badge ok">已同步</span>
      </div>

      <div class="ed-tool-right">
        <button type="button" class="ms-btn" :disabled="!activeRelPath || loadingChapter" @click="applyFormatNormalize">
          <AlignLeft :size="14" aria-hidden="true" />
          <span>规范排版</span>
        </button>
        <button type="button" class="ms-btn" :disabled="!activeRelPath || loadingChapter" @click="openDiffModal('revisions')">
          <History :size="14" aria-hidden="true" />
          <span>历史 / Diff</span>
        </button>
        <button type="button" class="ms-btn" :disabled="!activeChapter" @click="emit('open-reader', activeChapter)">
          <BookOpen :size="14" aria-hidden="true" />
          <span>沉浸阅读</span>
        </button>
        <button
          type="button"
          class="ms-btn"
          :aria-pressed="drawerOpen"
          @click="drawerOpen = !drawerOpen"
        >
          <PanelRight :size="14" aria-hidden="true" />
          <span>{{ drawerOpen ? "收起参考" : "参考抽屉" }}</span>
        </button>
        <button
          type="button"
          class="ms-btn ms-btn-primary"
          :disabled="!activeRelPath || loadingChapter || saving"
          @click="saveChapter('manual')"
        >
          <Save :size="14" aria-hidden="true" />
          <span>{{ saving ? "保存中…" : "保存章节" }}</span>
        </button>
      </div>
    </header>

    <!-- 未合入 AI 草稿提示条（支持对比采纳、永久丢弃、本次暂隐） -->
    <div v-if="pendingDraft" class="ed-pending-bar" role="status">
      <div class="ed-pending-copy">
        <Sparkles :size="15" aria-hidden="true" />
        <span>检测到未合入的 AI 草稿（来源：{{ pendingDraft.source || "AI 生成" }}），可先左右对比再决定采纳或丢弃。</span>
      </div>
      <div class="ed-pending-ops">
        <button type="button" class="ms-btn" @click="openDiffModal('pending')">对比与采纳</button>
        <button
          type="button"
          class="ms-btn ms-btn-danger"
          :disabled="discardingDraft"
          @click="discardServerPendingDraft"
        >
          <Trash2 :size="13" aria-hidden="true" />
          <span>{{ discardingDraft ? "清理中…" : "丢弃草稿" }}</span>
        </button>
        <button type="button" class="ms-btn ms-btn-ghost" @click="pendingDraft = null">暂不处理</button>
      </div>
    </div>

    <!-- 本地防丢草稿恢复提示条 -->
    <div v-if="recoverableLocalDraft !== null" class="ed-pending-bar local" role="status">
      <div class="ed-pending-copy">
        <FileClock :size="15" aria-hidden="true" />
        <span>发现上次未保存的本地防丢草稿（{{ recoverableLocalDraft.length }} 字符），是否恢复？</span>
      </div>
      <div class="ed-pending-ops">
        <button type="button" class="ms-btn" @click="restoreLocalDraft">恢复草稿</button>
        <button type="button" class="ms-btn ms-btn-ghost" @click="discardLocalDraft">丢弃本地草稿</button>
      </div>
    </div>

    <!-- 双栏主体区（左栏米白护眼纸面编辑器，右栏浅砂可折叠独立滚动参考抽屉） -->
    <div class="ed-workspace">
      <div class="ed-main-pane">
        <div v-if="!chapters.length" class="ed-empty">暂无可编辑章节，请先在「分卷目录」新建章节。</div>
        <div v-else-if="loadError" class="ed-empty error" role="alert">
          <span>{{ loadError }}</span>
          <button type="button" class="ms-btn" @click="loadChapter">重试</button>
        </div>
        <template v-else>
          <textarea
            ref="textareaRef"
            v-model="content"
            class="ed-textarea"
            :disabled="loadingChapter || !activeRelPath"
            spellcheck="false"
            aria-label="章节正文编辑器"
            placeholder="在此专注写作…"
            @keydown.ctrl.s.prevent="saveChapter('manual')"
            @keydown.meta.s.prevent="saveChapter('manual')"
          ></textarea>
          <footer class="ed-statusbar tabular-nums">
            <span>净字数：<strong>{{ metrics.netChars }}</strong> 字</span>
            <span>段落：{{ metrics.paragraphs }} 段</span>
            <span>对白占比：{{ metrics.dialogueRatio }}%</span>
            <span>预计阅读：{{ metrics.estReadMinutes }} 分钟</span>
            <span class="ed-shortcut">Ctrl + S 快捷保存</span>
          </footer>
        </template>
      </div>

      <!-- 右栏浅砂参考抽屉 -->
      <aside v-if="drawerOpen" class="ed-drawer" aria-label="写作参考抽屉">
        <nav class="ed-drawer-tabs" role="tablist">
          <button
            v-for="tab in drawerTabs"
            :key="tab.id"
            type="button"
            role="tab"
            class="ed-dtab"
            :aria-selected="drawerTab === tab.id"
            :class="{ active: drawerTab === tab.id }"
            @click="switchDrawerTab(tab.id)"
          >
            {{ tab.label }}
          </button>
        </nav>

        <div class="ed-drawer-body">
          <!-- Tab 1: 上章末尾 800 字 -->
          <div v-if="drawerTab === 'prev'" class="ed-ref-block">
            <h3 class="ed-ref-title">上一章末尾 800 字速览</h3>
            <p v-if="!prevChapterTail" class="ed-ref-muted">本章已是首章，或暂无上章衔接上下文。</p>
            <pre v-else class="ed-ref-pre">{{ prevChapterTail.slice(-800) }}</pre>
          </div>

          <!-- Tab 2: 设定集与伏笔角色账本速览（适配 { name, detail, source } 与字符串回退） -->
          <div v-else-if="drawerTab === 'memory'" class="ed-ref-block">
            <div class="ed-ref-head">
              <h3 class="ed-ref-title">角色账本与未回收伏笔</h3>
              <button type="button" class="ed-mini-btn" @click="loadMemoryAndSettings">刷新</button>
            </div>
            <div v-if="loadingMemory" class="ed-ref-muted">读取记忆与设定中…</div>
            <template v-else>
              <div v-if="memoryData.last_hook" class="ed-ref-item">
                <strong>上章钩子</strong>
                <p>{{ memoryData.last_hook }}</p>
              </div>
              <div class="ed-ref-subhead">未回收伏笔（{{ memoryData.open_threads.length }}）</div>
              <p v-if="!memoryData.open_threads.length" class="ed-ref-muted">暂无未回收伏笔记录</p>
              <ul v-else class="ed-ref-list">
                <li v-for="(th, i) in memoryData.open_threads.slice(0, 12)" :key="'th-' + i">
                  <strong>{{ typeof th === "string" ? `伏笔 ${i + 1}` : (th.id || th.title || `伏笔 ${i + 1}`) }}</strong>
                  <span>{{ typeof th === "string" ? th : (th.detail || th.summary || "—") }}</span>
                </li>
              </ul>

              <div class="ed-ref-subhead">角色状态（{{ memoryData.characters.length }}）</div>
              <p v-if="!memoryData.characters.length" class="ed-ref-muted">暂无角色账本记录</p>
              <ul v-else class="ed-ref-list">
                <li v-for="(ch, i) in memoryData.characters.slice(0, 12)" :key="'ch-' + i">
                  <div class="ed-ref-item-head">
                    <strong>{{ typeof ch === "string" ? ch : (ch.name || `角色 ${i + 1}`) }}</strong>
                    <span v-if="typeof ch === 'object' && ch?.source" class="ed-ref-source">{{ ch.source }}</span>
                  </div>
                  <span v-if="typeof ch !== 'string'">{{ ch.detail || ch.state || ch.summary || "—" }}</span>
                </li>
              </ul>

              <div class="ed-ref-subhead">设定集文档（{{ settingQuickList.length }}）</div>
              <ul v-if="settingQuickList.length" class="ed-ref-list">
                <li v-for="s in settingQuickList.slice(0, 8)" :key="s.filename || s">
                  <strong>{{ s.title || s.filename || s }}</strong>
                </li>
              </ul>
            </template>
          </div>

          <!-- Tab 3: 实时 <mark> 机审缺陷点击跳转 -->
          <div v-else-if="drawerTab === 'audit'" class="ed-ref-block">
            <div class="ed-ref-head">
              <h3 class="ed-ref-title">机审缺陷定位（{{ auditIssues.length }}）</h3>
              <button type="button" class="ed-mini-btn" :disabled="loadingAudit" @click="runInlineAudit">
                {{ loadingAudit ? "扫描中…" : "重新扫描" }}
              </button>
            </div>
            <div v-if="auditScore !== null" class="ed-audit-score tabular-nums">
              综合评分：<strong>{{ auditScore }} 分</strong>
            </div>
            <p v-if="!auditIssues.length && !loadingAudit" class="ed-ref-muted">未检出明显错别字或敏感词风险。</p>
            <ul v-else class="ed-issue-list">
              <li v-for="(iss, idx) in auditIssues" :key="idx">
                <button type="button" class="ed-issue-btn" :class="iss.severity || iss.level || 'warn'" @click="jumpToIssue(iss)">
                  <strong>{{ iss.word || iss.wrong || iss.type || "提示" }}</strong>
                  <span>{{ iss.suggestion || iss.correct || iss.msg || iss.context || "点击定位" }}</span>
                </button>
              </li>
            </ul>

            <div v-if="highlightedSegments.length && auditIssues.length" class="ed-mark-preview">
              <template v-for="(seg, idx) in highlightedSegments" :key="idx">
                <mark
                  v-if="seg.mark"
                  class="ed-mark"
                  :class="seg.level"
                  :title="seg.suggestion || seg.word"
                  @click="jumpToOffset(seg.start, seg.end)"
                >{{ seg.text }}</mark>
                <span v-else>{{ seg.text }}</span>
              </template>
            </div>
          </div>

          <!-- Tab 4: 作者有话说与章评 -->
          <div v-else-if="drawerTab === 'notes'" class="ed-ref-block">
            <h3 class="ed-ref-title">作者有话说与互动章评</h3>
            <label class="ed-ref-label" for="ed-author-note">作者有话说</label>
            <textarea
              id="ed-author-note"
              v-model="notesForm.author_note"
              class="ms-textarea"
              rows="5"
              placeholder="写给读者的本章感言或互动提问…"
            ></textarea>
            <label class="ed-ref-label" for="ed-comments">预设章评（每行一条）</label>
            <textarea
              id="ed-comments"
              v-model="notesForm.commentsText"
              class="ms-textarea"
              rows="4"
              placeholder="每行一条互动章评…"
            ></textarea>
            <button type="button" class="ms-btn" :disabled="savingNotes || !activeRelPath" @click="saveNotes">
              <Save :size="14" aria-hidden="true" />
              <span>{{ savingNotes ? "保存中…" : "保存互动文案" }}</span>
            </button>
          </div>
        </div>
      </aside>
    </div>

    <!-- 历史版本 / 未合入草稿 左右 Diff 对比弹窗 -->
    <Teleport to="body">
      <dialog ref="diffDialogRef" class="ms-dialog wide" aria-label="版本对比与恢复" @cancel.prevent="closeDiffModal" @click.self="closeDiffModal">
        <div class="ms-dialog-shell">
          <header class="ms-dialog-head">
            <div class="diff-head-tabs">
              <h2 class="font-serif-tang">{{ diffMode === "pending" ? "未合入 AI 草稿对比" : "章节历史快照对比" }}</h2>
              <button
                v-if="pendingDraft"
                type="button"
                class="ed-mini-btn"
                :class="{ active: diffMode === 'pending' }"
                @click="diffMode = 'pending'"
              >
                AI 草稿
              </button>
              <button
                type="button"
                class="ed-mini-btn"
                :class="{ active: diffMode === 'revisions' }"
                @click="switchToRevisionsDiff"
              >
                历史快照 ({{ revisions.length }})
              </button>
            </div>
            <button type="button" class="tm-dialog-close" aria-label="关闭" @click="closeDiffModal">
              <X :size="18" aria-hidden="true" />
            </button>
          </header>

          <div class="ms-dialog-body">
            <div v-if="diffMode === 'revisions'" class="rev-strip">
              <span v-if="loadingRevisions" class="ed-ref-muted">加载快照列表中…</span>
              <span v-else-if="!revisions.length" class="ed-ref-muted">本章暂无历史快照（每次保存或 AI 覆盖前会自动留档）。</span>
              <button
                v-for="rev in revisions"
                :key="rev.id"
                type="button"
                class="rev-chip tabular-nums"
                :class="{ active: selectedRevId === rev.id }"
                @click="selectRevision(rev.id)"
              >
                <span>#{{ rev.id }} · {{ rev.source || "manual" }}</span>
                <small>{{ rev.word_count || 0 }}字 · {{ formatRelativeTime(rev.created_at) }}</small>
              </button>
            </div>

            <div class="diff-columns-head">
              <span>{{ diffMode === "pending" ? "当前正文" : "历史快照内容" }}</span>
              <span>{{ diffMode === "pending" ? "未合入 AI 草稿" : "当前正文" }}</span>
            </div>

            <div v-if="diffRows.length" class="diff-grid">
              <div v-for="(row, i) in diffRows" :key="i" class="diff-row" :class="`diff-${row.type}`">
                <div class="diff-cell left">
                  <span class="diff-ln tabular-nums">{{ row.leftNo ?? "" }}</span>
                  <span class="diff-txt">{{ row.left }}</span>
                </div>
                <div class="diff-cell right">
                  <span class="diff-ln tabular-nums">{{ row.rightNo ?? "" }}</span>
                  <span class="diff-txt">{{ row.right }}</span>
                </div>
              </div>
            </div>
            <p v-else class="ed-ref-muted">选择一条快照即可查看逐行左右对照差异。</p>
          </div>

          <footer class="ms-dialog-foot">
            <button type="button" class="ms-btn" @click="closeDiffModal">关闭</button>
            <button
              v-if="diffMode === 'pending' && pendingDraft"
              type="button"
              class="ms-btn ms-btn-danger"
              :disabled="discardingDraft || saving"
              @click="discardServerPendingDraft"
            >
              <span>{{ discardingDraft ? "清理中…" : "丢弃草稿" }}</span>
            </button>
            <button
              v-if="diffMode === 'pending' && pendingDraft"
              type="button"
              class="ms-btn ms-btn-primary"
              :disabled="saving"
              @click="acceptPendingDraft"
            >
              采纳 AI 草稿并保存
            </button>
            <button
              v-else-if="diffMode === 'revisions' && selectedRevId"
              type="button"
              class="ms-btn ms-btn-primary"
              :disabled="restoringRev"
              @click="restoreSelectedRevision"
            >
              {{ restoringRev ? "回退中…" : "一键回退至此版本" }}
            </button>
          </footer>
        </div>
      </dialog>
    </Teleport>
  </section>
</template>

<script setup>
import {
  AlignLeft,
  BookOpen,
  FileClock,
  History,
  PanelRight,
  Save,
  Sparkles,
  Trash2,
  X
} from "lucide-vue-next";
import { computed, nextTick, onBeforeUnmount, reactive, ref, watch } from "vue";
import { discardPendingDraft, formatApiError, novelApiFetch, safeStorage } from "../utils/api.js";
import { requestChapter } from "../utils/chapterContent.js";
import { createLatestRequest } from "../utils/latestRequest.js";
import {
  analyzeChapterText,
  buildHighlightedSegments,
  computeLineDiff,
  formatChapterTitle,
  formatRelativeTime,
  getChapterKey,
  normalizeNovelFormatting
} from "../utils/novelLibrary.js";
import ThemeChoice from "./ThemeChoice.vue";

const props = defineProps({
  bookId: { type: String, required: true },
  chapters: { type: Array, default: () => [] },
  initialChapter: { type: Object, default: null }
});

const emit = defineEmits(["saved", "open-reader", "toast"]);

const textareaRef = ref(null);
const diffDialogRef = ref(null);

const activeRelPath = ref("");
const content = ref("");
const serverContent = ref("");
const prevChapterTail = ref("");
const pendingDraft = ref(null);
const recoverableLocalDraft = ref(null);

const loadingChapter = ref(false);
const loadError = ref("");
const saving = ref(false);
const discardingDraft = ref(false);
const draftSavedNotice = ref(false);

const isCompactViewport =
  typeof window !== "undefined" && typeof window.innerWidth === "number" && window.innerWidth <= 960;
const drawerOpen = ref(!isCompactViewport);
const drawerTab = ref("prev"); // 'prev' | 'memory' | 'audit' | 'notes'
const drawerTabs = [
  { id: "prev", label: "上章末尾" },
  { id: "memory", label: "设定伏笔" },
  { id: "audit", label: "实时机审" },
  { id: "notes", label: "作者有话说" }
];

// 150ms 去抖写作指标
const metrics = reactive({ netChars: 0, paragraphs: 0, dialogueRatio: 0, estReadMinutes: 0 });
let metricsTimer = null;
let draftTimer = null;
let auditDebounceTimer = null;

// 右栏数据
const loadingMemory = ref(false);
const memoryData = reactive({ characters: [], open_threads: [], last_hook: "" });
const settingQuickList = ref([]);

const loadingAudit = ref(false);
const auditScore = ref(null);
const auditIssues = ref([]);

const savingNotes = ref(false);
const notesForm = reactive({ author_note: "", commentsText: "" });

// 历史快照 & Diff
const diffMode = ref("revisions");
const revisions = ref([]);
const loadingRevisions = ref(false);
const selectedRevId = ref(null);
const selectedRevDetail = ref(null);
const restoringRev = ref(false);

const chapterReq = createLatestRequest({ onLoadingChange: (v) => (loadingChapter.value = v) });
const auditReq = createLatestRequest({ onLoadingChange: (v) => (loadingAudit.value = v) });
const revReq = createLatestRequest();

const chapterOptions = computed(() =>
  (props.chapters || []).map((c) => ({
    value: getChapterKey(c),
    label: formatChapterTitle(c),
    detail: c.volume || ""
  }))
);

const activeChapter = computed(
  () => (props.chapters || []).find((c) => getChapterKey(c) === activeRelPath.value) || null
);

const isDirty = computed(() => Boolean(activeRelPath.value) && content.value !== serverContent.value);

const highlightedSegments = computed(() => {
  if (!drawerOpen.value || drawerTab.value !== "audit") return [];
  return buildHighlightedSegments(content.value, auditIssues.value);
});

const diffRows = computed(() => {
  if (diffMode.value === "pending" && pendingDraft.value) {
    return computeLineDiff(content.value, pendingDraft.value.content || "");
  }
  if (diffMode.value === "revisions" && selectedRevDetail.value) {
    return computeLineDiff(selectedRevDetail.value.content || "", content.value);
  }
  return [];
});

function localDraftKey(relPath = activeRelPath.value) {
  return `tmg_draft:${props.bookId}:${relPath}`;
}

function updateMetricsNow() {
  Object.assign(metrics, analyzeChapterText(content.value));
}

// 150ms 去抖统计 + 400ms 防丢草稿 + 500ms 按需机审
watch(content, (val) => {
  clearTimeout(metricsTimer);
  metricsTimer = setTimeout(updateMetricsNow, 150);

  if (activeRelPath.value && !loadingChapter.value) {
    clearTimeout(draftTimer);
    draftTimer = setTimeout(() => {
      if (!activeRelPath.value) return;
      const key = localDraftKey();
      if (val !== serverContent.value) {
        safeStorage.set(key, val);
        draftSavedNotice.value = true;
      } else {
        safeStorage.remove(key);
        draftSavedNotice.value = false;
      }
    }, 400);

    if (drawerOpen.value && drawerTab.value === "audit") {
      clearTimeout(auditDebounceTimer);
      auditDebounceTimer = setTimeout(() => {
        runInlineAudit();
      }, 500);
    }
  }
});

async function loadChapter() {
  const targetBook = props.bookId;
  const relPath = activeRelPath.value;
  loadError.value = "";
  pendingDraft.value = null;
  recoverableLocalDraft.value = null;
  draftSavedNotice.value = false;
  if (!targetBook || !relPath) return;

  return chapterReq.run(async (ctx) => {
    try {
      const data = await requestChapter(
        (path, init) => novelApiFetch(path, { ...init, signal: ctx.signal }),
        targetBook,
        relPath
      );
      if (!ctx.isCurrent() || props.bookId !== targetBook || activeRelPath.value !== relPath) return;
      serverContent.value = data.content;
      content.value = data.content;
      prevChapterTail.value = data.prevChapterTail || "";
      pendingDraft.value = data.pendingDraft || null;
      updateMetricsNow();

      // 检查本地防丢草稿（兼容旧 :filename 键）
      const stashed =
        safeStorage.get(localDraftKey(relPath)) ??
        safeStorage.get(`tmg_draft:${targetBook}:${relPath.split("/").pop()}`);
      if (typeof stashed === "string" && stashed !== data.content) {
        recoverableLocalDraft.value = stashed;
      }

      if (drawerOpen.value && drawerTab.value === "audit") runInlineAudit();
      if (drawerOpen.value && drawerTab.value === "notes") loadNotes();
    } catch (err) {
      if (!ctx.isCurrent()) return;
      loadError.value = err?.message || "读取章节失败";
    }
  });
}

function restoreLocalDraft() {
  if (recoverableLocalDraft.value === null) return;
  content.value = recoverableLocalDraft.value;
  recoverableLocalDraft.value = null;
  draftSavedNotice.value = true;
  updateMetricsNow();
  emit("toast", "已恢复本地未保存草稿");
}

function discardLocalDraft() {
  safeStorage.remove(localDraftKey());
  recoverableLocalDraft.value = null;
}

function applyFormatNormalize() {
  if (!content.value) return;
  content.value = normalizeNovelFormatting(content.value);
  updateMetricsNow();
  emit("toast", "已规范段首全角缩进与中文引号标点");
}

async function saveChapter(source = "manual", extra = {}) {
  if (saving.value || !activeRelPath.value || loadingChapter.value) return false;
  const targetBook = props.bookId;
  const relPath = activeRelPath.value;
  const snapshot = content.value;
  saving.value = true;
  try {
    const res = await novelApiFetch("/save_chapter", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        book: targetBook,
        rel_path: relPath,
        file: activeChapter.value?.filename || relPath.split("/").pop(),
        volume: activeChapter.value?.volume || undefined,
        content: snapshot,
        source,
        ...extra
      })
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data?.ok === false) {
      emit("toast", formatApiError(res, data, "保存章节失败，本地草稿已保留"));
      return false;
    }
    if (props.bookId === targetBook && activeRelPath.value === relPath) {
      serverContent.value = snapshot;
      safeStorage.remove(localDraftKey(relPath));
      draftSavedNotice.value = false;
      if (extra.discard_pending_draft) pendingDraft.value = null;
    }
    emit("saved", { relPath, wordCount: data.word_count, revisionId: data.revision_id });
    emit("toast", data.revision_id ? `章节已保存（已自动留档快照 #${data.revision_id}）` : "章节已保存");
    return true;
  } catch {
    emit("toast", "网络异常，未能保存，本地草稿已保留");
    return false;
  } finally {
    saving.value = false;
  }
}

async function loadMemoryAndSettings() {
  if (!props.bookId) return;
  loadingMemory.value = true;
  try {
    const [memRes, setRes] = await Promise.all([
      novelApiFetch(`/writing_memory?book=${encodeURIComponent(props.bookId)}`).catch(() => null),
      novelApiFetch(`/settings?book=${encodeURIComponent(props.bookId)}`).catch(() => null)
    ]);
    if (memRes?.ok) {
      const m = await memRes.json().catch(() => ({}));
      memoryData.characters = Array.isArray(m.characters) ? m.characters : [];
      memoryData.open_threads = Array.isArray(m.open_threads) ? m.open_threads : [];
      memoryData.last_hook = m.last_hook || "";
    }
    if (setRes?.ok) {
      const s = await setRes.json().catch(() => ({}));
      settingQuickList.value = Array.isArray(s.settings) ? s.settings : [];
    }
  } finally {
    loadingMemory.value = false;
  }
}

async function runInlineAudit() {
  const targetBook = props.bookId;
  const relPath = activeRelPath.value;
  if (!targetBook || !relPath) return;
  return auditReq.run(async (ctx) => {
    try {
      const res = await novelApiFetch(
        `/tomato_clean?book=${encodeURIComponent(targetBook)}&rel_path=${encodeURIComponent(relPath)}&platform=tomato`,
        { signal: ctx.signal }
      );
      if (!ctx.isCurrent() || props.bookId !== targetBook || activeRelPath.value !== relPath) return;
      if (!res.ok) return;
      const data = await res.json().catch(() => ({}));
      if (!ctx.isCurrent()) return;
      auditScore.value = data.audit?.score ?? 100;
      auditIssues.value = Array.isArray(data.issues)
        ? data.issues
        : Array.isArray(data.audit?.issues)
          ? data.audit.issues
          : [];
    } catch {}
  });
}

function jumpToOffset(start, end) {
  const el = textareaRef.value;
  if (!el || start < 0) return;
  el.focus();
  try {
    el.setSelectionRange(start, Math.max(start, end));
    // 估算行滚动偏移使目标段落进入可视区中部
    const beforeLines = content.value.slice(0, start).split("\n").length;
    el.scrollTop = Math.max(0, (beforeLines - 4) * 28);
  } catch {}
}

function jumpToIssue(iss) {
  if (Number.isInteger(iss?.start) && iss.start >= 0) {
    jumpToOffset(iss.start, iss.end ?? iss.start + String(iss.word || iss.wrong || "").length);
    return;
  }
  const word = String(iss?.word || iss?.wrong || "").trim();
  if (!word) return;
  const idx = content.value.indexOf(word);
  if (idx >= 0) jumpToOffset(idx, idx + word.length);
  else emit("toast", `当前正文中未定位到「${word}」`);
}

async function loadNotes() {
  if (!props.bookId || !activeRelPath.value) return;
  try {
    const res = await novelApiFetch(
      `/chapter_extras?book=${encodeURIComponent(props.bookId)}&rel_path=${encodeURIComponent(activeRelPath.value)}`
    );
    if (!res.ok) return;
    const data = await res.json().catch(() => ({}));
    const meta = data.meta || data;
    notesForm.author_note = meta.author_note || "";
    notesForm.commentsText = Array.isArray(meta.chapter_comments) ? meta.chapter_comments.join("\n") : "";
  } catch {}
}

async function saveNotes() {
  if (savingNotes.value || !activeRelPath.value) return;
  savingNotes.value = true;
  try {
    const comments = notesForm.commentsText
      .split("\n")
      .map((s) => s.trim())
      .filter(Boolean);
    const res = await novelApiFetch("/save_chapter_notes", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        book: props.bookId,
        rel_path: activeRelPath.value,
        file: activeChapter.value?.filename || activeRelPath.value.split("/").pop(),
        author_note: notesForm.author_note,
        chapter_comments: comments
      })
    });
    const data = await res.json().catch(() => ({}));
    if (res.ok && data?.ok !== false) emit("toast", "作者有话说与章评已保存");
    else emit("toast", formatApiError(res, data, "保存互动文案失败"));
  } catch {
    emit("toast", "网络异常，未能保存互动文案");
  } finally {
    savingNotes.value = false;
  }
}

function switchDrawerTab(tabId) {
  drawerTab.value = tabId;
  if (tabId === "memory") loadMemoryAndSettings();
  else if (tabId === "audit") runInlineAudit();
  else if (tabId === "notes") loadNotes();
}

async function openDiffModal(mode = "revisions") {
  diffMode.value = mode === "pending" && pendingDraft.value ? "pending" : "revisions";
  await nextTick();
  if (diffDialogRef.value && !diffDialogRef.value.open) {
    diffDialogRef.value.showModal();
  }
  await loadRevisions();
}

function closeDiffModal() {
  if (diffDialogRef.value?.open) diffDialogRef.value.close();
}

async function switchToRevisionsDiff() {
  diffMode.value = "revisions";
  await loadRevisions();
}

async function loadRevisions() {
  if (!props.bookId || !activeRelPath.value) return;
  loadingRevisions.value = true;
  try {
    const res = await novelApiFetch(
      `/revisions?book=${encodeURIComponent(props.bookId)}&rel_path=${encodeURIComponent(activeRelPath.value)}`
    );
    if (!res.ok) return;
    const data = await res.json().catch(() => ({}));
    revisions.value = Array.isArray(data.revisions) ? data.revisions : [];
    if (revisions.value.length && !selectedRevId.value) {
      await selectRevision(revisions.value[0].id);
    }
  } finally {
    loadingRevisions.value = false;
  }
}

async function selectRevision(revId) {
  selectedRevId.value = revId;
  selectedRevDetail.value = null;
  return revReq.run(async (ctx) => {
    try {
      const res = await novelApiFetch(`/revisions/${encodeURIComponent(revId)}`, { signal: ctx.signal });
      if (!ctx.isCurrent() || selectedRevId.value !== revId) return;
      if (res.ok) {
        const data = await res.json().catch(() => ({}));
        selectedRevDetail.value = data.revision || data;
      }
    } catch {}
  });
}

async function restoreSelectedRevision() {
  if (!selectedRevId.value || restoringRev.value) return;
  restoringRev.value = true;
  try {
    const res = await novelApiFetch(`/revisions/${encodeURIComponent(selectedRevId.value)}/restore`, {
      method: "POST"
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data?.ok === false) {
      emit("toast", formatApiError(res, data, "版本回退失败"));
      return;
    }
    if (typeof data.content === "string") {
      content.value = data.content;
      serverContent.value = data.content;
      safeStorage.remove(localDraftKey());
      updateMetricsNow();
    }
    closeDiffModal();
    emit("saved", { relPath: activeRelPath.value, wordCount: data.word_count });
    emit("toast", "已回退至所选历史快照，旧版本已自动备份");
  } catch {
    emit("toast", "网络异常，版本回退失败");
  } finally {
    restoringRev.value = false;
  }
}

/** 采纳未合入 AI 草稿并附带 draft_id，通知后端清理 .generation-drafts 暂存文件 */
async function acceptPendingDraft() {
  if (!pendingDraft.value) return;
  const draftId = pendingDraft.value.draft_id || "";
  content.value = pendingDraft.value.content || "";
  updateMetricsNow();
  const ok = await saveChapter("accept_draft", {
    discard_pending_draft: true,
    ...(draftId ? { draft_id: draftId } : {})
  });
  if (ok) closeDiffModal();
}

/** 显式永久丢弃服务端未合入 AI 草稿 */
async function discardServerPendingDraft() {
  if (!pendingDraft.value || discardingDraft.value) return;
  const draftId = pendingDraft.value.draft_id;
  if (!draftId) {
    pendingDraft.value = null;
    if (diffMode.value === "pending") closeDiffModal();
    return;
  }
  discardingDraft.value = true;
  try {
    await discardPendingDraft(props.bookId, draftId);
    pendingDraft.value = null;
    if (diffMode.value === "pending") closeDiffModal();
    emit("toast", "已丢弃并清理未合入 AI 草稿");
  } catch (err) {
    emit("toast", err?.message || "清理未合入草稿失败");
  } finally {
    discardingDraft.value = false;
  }
}

watch(
  () => [props.bookId, props.initialChapter, props.chapters?.length],
  () => {
    const initKey = getChapterKey(props.initialChapter);
    if (initKey && initKey !== activeRelPath.value) {
      activeRelPath.value = initKey;
      loadChapter();
      return;
    }
    if (!activeRelPath.value && props.chapters?.length) {
      activeRelPath.value = getChapterKey(props.chapters[props.chapters.length - 1]);
      loadChapter();
    }
  },
  { immediate: true }
);

onBeforeUnmount(() => {
  clearTimeout(metricsTimer);
  clearTimeout(draftTimer);
  clearTimeout(auditDebounceTimer);
  chapterReq.invalidate();
  auditReq.invalidate();
  revReq.invalidate();
});

defineExpose({
  saveChapter,
  applyFormatNormalize,
  jumpToOffset,
  metrics
});
</script>

<style scoped>
.editor-view {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  min-width: 0;
  gap: 10px;
}

.ed-toolbar {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}
.ed-tool-left,
.ed-tool-right {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  min-width: 0;
}
.ed-chap-picker {
  width: min(280px, 60vw);
  min-width: 0;
}
.ed-chap-picker :deep(.tm-choice-trigger) {
  min-height: 36px;
  padding: 5px 10px;
  font-size: 13px;
}
.ed-badge {
  font-size: 12px;
  font-weight: 500;
  padding: 3px 9px;
  border-radius: 999px;
  border: 1px solid var(--ink-border);
  white-space: nowrap;
}
.ed-badge.ok {
  color: var(--status-ok);
  background: var(--status-ok-bg);
  border-color: rgba(30, 126, 76, 0.28);
}
.ed-badge.warn {
  color: var(--status-warn);
  background: var(--status-warn-bg);
  border-color: rgba(168, 100, 10, 0.28);
}
.ed-badge.muted {
  color: var(--text-muted);
  background: var(--bg-card);
}

.ed-pending-bar {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  padding: 9px 14px;
  border-radius: var(--radius-md);
  border: 1px solid rgba(168, 100, 10, 0.32);
  background: var(--status-warn-bg);
  color: var(--status-warn);
  font-size: 13px;
}
.ed-pending-bar.local {
  border-color: rgba(30, 100, 155, 0.28);
  background: var(--status-info-bg);
  color: var(--status-info);
}
.ed-pending-copy {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  flex: 1;
}
.ed-pending-ops {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 6px;
}

.ed-workspace {
  flex: 1;
  min-height: 0;
  min-width: 0;
  display: flex;
  gap: 12px;
  overflow: hidden;
}

/* 米白护眼纸面写作区 */
.ed-main-pane {
  flex: 1;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  border: 1px solid var(--ink-border);
  border-radius: var(--radius-lg);
  background: #FCFBF8;
  overflow: hidden;
  box-shadow: 0 2px 10px rgba(31, 27, 22, 0.03);
}
.ed-textarea {
  flex: 1;
  min-height: 0;
  width: 100%;
  padding: 20px 24px;
  border: 0;
  outline: none;
  background: transparent;
  color: var(--text-main);
  font-family: "PingFang SC", "Microsoft YaHei", "Noto Sans SC", system-ui, sans-serif;
  font-size: 15.5px;
  line-height: 1.9;
  resize: none;
  overflow-y: auto;
  overscroll-behavior: contain;
}
.ed-textarea::placeholder {
  color: var(--text-dim);
}
.ed-statusbar {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 14px;
  padding: 8px 18px;
  border-top: 1px solid var(--ink-border);
  background: var(--bg-panel);
  font-size: 12px;
  color: var(--text-muted);
}
.ed-statusbar strong {
  color: var(--accent);
}
.ed-shortcut {
  margin-left: auto;
  color: var(--text-dim);
}

/* 右侧浅砂参考抽屉 */
.ed-drawer {
  width: 340px;
  flex-shrink: 0;
  min-height: 0;
  min-width: 0;
  display: flex;
  flex-direction: column;
  border: 1px solid var(--ink-border);
  border-radius: var(--radius-lg);
  background: var(--bg-panel);
  overflow: hidden;
}
.ed-drawer-tabs {
  flex-shrink: 0;
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  border-bottom: 1px solid var(--ink-border);
  background: var(--bg-elevated);
}
.ed-dtab {
  border: 0;
  border-bottom: 2px solid transparent;
  background: transparent;
  color: var(--text-secondary);
  font: inherit;
  font-size: 12px;
  font-weight: 500;
  min-height: 40px;
  padding: 6px 4px;
  cursor: pointer;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  transition: color 140ms ease, background-color 140ms ease;
}
.ed-dtab:hover {
  color: var(--text-main);
}
.ed-dtab.active {
  background: var(--bg-panel);
  color: var(--accent);
  border-bottom-color: var(--accent);
  font-weight: 600;
}
.ed-drawer-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 14px;
}
.ed-ref-block {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: 0;
}
.ed-ref-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.ed-ref-title {
  font-size: 13.5px;
  color: var(--text-main);
  font-weight: 600;
}
.ed-ref-subhead {
  font-size: 12px;
  color: var(--gold-bright);
  margin-top: 4px;
  font-weight: 600;
}
.ed-ref-muted {
  font-size: 12.5px;
  color: var(--text-muted);
  line-height: 1.6;
}
.ed-ref-label {
  font-size: 12.5px;
  font-weight: 500;
  color: var(--text-secondary);
}
.ed-ref-pre {
  white-space: pre-wrap;
  word-break: break-word;
  font-family: inherit;
  font-size: 13px;
  line-height: 1.75;
  color: var(--text-secondary);
  padding: 10px 12px;
  border-radius: 8px;
  background: var(--bg-card);
  border: 1px solid var(--ink-border);
}
.ed-ref-item {
  padding: 9px 11px;
  border-radius: 8px;
  background: var(--bg-card);
  border: 1px solid var(--ink-border);
  font-size: 12.5px;
  line-height: 1.55;
  color: var(--text-secondary);
}
.ed-ref-item strong {
  display: block;
  color: var(--text-main);
  margin-bottom: 2px;
}
.ed-ref-list {
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.ed-ref-list li {
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--bg-card);
  border: 1px solid var(--ink-border);
  font-size: 12px;
  line-height: 1.5;
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
}
.ed-ref-item-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  min-width: 0;
}
.ed-ref-list strong {
  color: var(--text-main);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ed-ref-source {
  flex-shrink: 0;
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--bg-elevated);
  color: var(--text-muted);
}
.ed-ref-list span {
  color: var(--text-secondary);
  word-break: break-word;
}

.ed-mini-btn {
  min-height: 30px;
  padding: 4px 9px;
  border-radius: 6px;
  border: 1px solid var(--border-strong);
  background: var(--bg-card);
  color: var(--text-secondary);
  font: inherit;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: border-color 140ms ease, background-color 140ms ease, color 140ms ease;
}
.ed-mini-btn:hover:not(:disabled) {
  border-color: var(--gold);
  background: var(--bg-elevated);
  color: var(--text-main);
}
.ed-mini-btn.active {
  border-color: rgba(214, 75, 50, 0.35);
  color: var(--accent);
  background: var(--accent-soft);
  font-weight: 600;
}

.ed-audit-score {
  font-size: 13px;
  color: var(--text-secondary);
}
.ed-audit-score strong {
  color: var(--accent);
}
.ed-issue-list {
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.ed-issue-btn {
  width: 100%;
  text-align: left;
  padding: 8px 10px;
  border-radius: 8px;
  border: 1px solid var(--ink-border);
  background: var(--bg-card);
  color: var(--text-main);
  font: inherit;
  font-size: 12px;
  display: flex;
  flex-direction: column;
  gap: 2px;
  cursor: pointer;
  transition: border-color 140ms ease, background-color 140ms ease;
}
.ed-issue-btn:hover {
  border-color: var(--gold);
  background: var(--bg-elevated);
}
.ed-issue-btn.danger,
.ed-issue-btn.error {
  border-color: rgba(197, 48, 48, 0.38);
  background: var(--status-danger-bg);
}
.ed-issue-btn span {
  color: var(--text-secondary);
}
.ed-mark-preview {
  padding: 10px 12px;
  border-radius: 8px;
  background: var(--bg-card);
  border: 1px solid var(--ink-border);
  font-size: 12.5px;
  line-height: 1.75;
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 240px;
  overflow-y: auto;
  color: var(--text-secondary);
}
.ed-mark {
  cursor: pointer;
  padding: 1px 3px;
  border-radius: 3px;
  background: #FBE4B4;
  color: #5E3600;
  font-weight: 600;
}
.ed-mark.danger {
  background: #FAD4D4;
  color: #8E1B1B;
}

.ed-empty {
  margin: auto;
  padding: 24px;
  text-align: center;
  color: var(--text-muted);
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
}
.ed-empty.error {
  color: var(--status-danger);
}

.diff-head-tabs {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.rev-strip {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
.rev-chip {
  padding: 6px 10px;
  border-radius: 8px;
  border: 1px solid var(--ink-border);
  background: var(--dialog-field);
  color: var(--text-secondary);
  font: inherit;
  font-size: 12px;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  cursor: pointer;
}
.rev-chip.active {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--accent);
}
.rev-chip small {
  font-size: 11px;
  color: var(--text-muted);
}
.diff-columns-head {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
  font-size: 12px;
  font-weight: 600;
  color: var(--text-secondary);
}
.diff-grid {
  border: 1px solid var(--ink-border);
  border-radius: 8px;
  overflow: hidden;
  background: var(--bg-card);
  font-size: 12.5px;
  line-height: 1.6;
}
.diff-row {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  border-top: 1px solid var(--ink-border);
}
.diff-row:first-child {
  border-top: 0;
}
.diff-cell {
  display: flex;
  gap: 8px;
  padding: 5px 8px;
  min-width: 0;
  word-break: break-word;
}
.diff-cell.left {
  border-right: 1px solid var(--ink-border);
}
.diff-row.diff-del .diff-cell.left {
  background: var(--status-danger-bg);
}
.diff-row.diff-add .diff-cell.right {
  background: var(--status-ok-bg);
}
.diff-row.diff-mod .diff-cell.left {
  background: #FEF0F0;
}
.diff-row.diff-mod .diff-cell.right {
  background: #EDF9F2;
}
.diff-ln {
  flex-shrink: 0;
  width: 28px;
  color: var(--text-dim);
  text-align: right;
  user-select: none;
}
.diff-txt {
  flex: 1;
  min-width: 0;
  white-space: pre-wrap;
}

@media (max-width: 960px) {
  .ed-workspace {
    flex-direction: column;
    overflow-y: auto;
  }
  .ed-main-pane {
    min-height: 280px;
    flex: 1 0 auto;
  }
  .ed-textarea {
    min-height: 240px;
  }
  .ed-drawer {
    width: 100%;
    max-height: 40dvh;
    flex-shrink: 0;
  }
}
@media (max-width: 768px) {
  .editor-view {
    height: auto;
    overflow: visible;
  }
  .ed-workspace {
    flex: none;
    overflow: visible;
  }
  .ed-main-pane {
    flex: none;
    min-height: 360px;
  }
  .ed-drawer {
    max-height: none;
    overflow: visible;
  }
  .ed-drawer-body {
    max-height: 360px;
  }
  .ed-chap-picker {
    width: 100%;
  }
  .ed-chap-picker :deep(.tm-choice-trigger) {
    min-height: 44px;
    font-size: 16px;
  }
  .ed-pending-bar {
    flex-direction: column;
    align-items: stretch;
    gap: 8px;
  }
  .ed-pending-copy {
    flex: none;
  }
  .ed-pending-ops {
    flex-wrap: wrap;
    justify-content: flex-end;
  }
  .ed-textarea {
    min-height: 300px;
    font-size: 16px;
    padding: 14px;
  }
  .ed-dtab {
    min-height: 44px;
  }
  .ed-mini-btn {
    min-height: 36px;
    padding: 6px 10px;
  }
  .ed-shortcut {
    display: none;
  }
  .diff-columns-head,
  .diff-row {
    grid-template-columns: 1fr;
  }
  .diff-cell.left {
    border-right: 0;
    border-bottom: 1px dashed var(--ink-border);
  }
}
</style>
