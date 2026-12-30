<template>
  <section class="settings-panel">
    <!-- 顶部栏（单 Primary：保存设定） -->
    <header class="ws-bar">
      <div class="ws-bar-left">
        <h3 class="font-serif-tang">00_设定集 · 世界观与大纲</h3>
        <span class="ws-sub tabular-nums">共 {{ docs.length }} 份文档</span>
      </div>
      <div class="ws-bar-right">
        <button type="button" class="ms-btn" :disabled="dispatchingAi" @click="dispatchSettingsAi('settings_expand')">
          <Sparkles :size="14" aria-hidden="true" />
          <span>AI 扩展设定</span>
        </button>
        <button type="button" class="ms-btn" :disabled="dispatchingAi" @click="dispatchSettingsAi('conflict_check')">
          <ShieldAlert :size="14" aria-hidden="true" />
          <span>冲突排查</span>
        </button>
        <button type="button" class="ms-btn" @click="createNewDoc">
          <FilePlus :size="14" aria-hidden="true" />
          <span>新建设定</span>
        </button>
        <button
          type="button"
          class="ms-btn ms-btn-primary"
          :disabled="!activeFile || loadingDoc || savingDoc"
          @click="saveCurrentDoc"
        >
          <Save :size="14" aria-hidden="true" />
          <span>{{ loadingDoc ? "读取中…" : savingDoc ? "保存中…" : "保存设定" }}</span>
        </button>
      </div>
    </header>

    <!-- AI 扩展设定 / 冲突排查任务结果采纳条 -->
    <div v-if="aiResultBanner" class="ws-ai-banner" role="status">
      <div class="ws-ai-banner-head">
        <div class="ws-ai-banner-title">
          <Sparkles :size="14" aria-hidden="true" />
          <strong>{{ aiResultBanner.title }}</strong>
          <span v-if="aiResultBanner.running" class="ws-ai-status">{{ aiResultBanner.stage || "推演中…" }}</span>
          <span v-else-if="aiResultBanner.failed" class="ws-ai-status err">{{ aiResultBanner.error || "执行失败" }}</span>
          <span v-else class="ws-ai-status ok">已完成</span>
        </div>
        <div class="ws-ai-banner-ops">
          <button
            v-if="!aiResultBanner.running && !aiResultBanner.failed && aiResultBanner.content && activeFile"
            type="button"
            class="ms-btn"
            :disabled="savingDoc"
            @click="adoptAiResultToCurrent('replace')"
          >
            覆盖写入当前文档
          </button>
          <button
            v-if="!aiResultBanner.running && !aiResultBanner.failed && aiResultBanner.content && activeFile"
            type="button"
            class="ms-btn"
            :disabled="savingDoc"
            @click="adoptAiResultToCurrent('append')"
          >
            追加至当前文档
          </button>
          <button
            v-if="!aiResultBanner.running && !aiResultBanner.failed && aiResultBanner.content"
            type="button"
            class="ms-btn"
            :disabled="savingDoc"
            @click="adoptAiResultAsNewDoc"
          >
            存为新设定
          </button>
          <button type="button" class="ms-btn ms-btn-ghost ws-close-banner" @click="dismissAiBanner">收起</button>
        </div>
      </div>
      <div v-if="aiResultBanner.failed && aiResultBanner.conflict" class="ws-ai-conflict" role="alert">
        <strong>双端并发修改冲突（已保留双端原稿，未静默覆盖）：</strong>
        <ul v-if="aiResultBanner.conflicts.length" class="ws-ai-conflict-list">
          <li v-for="(cf, idx) in aiResultBanner.conflicts" :key="idx">
            {{ formatConflictEntry(cf) }}
          </li>
        </ul>
      </div>
      <div v-if="aiResultBanner.content || aiResultBanner.summary" class="ws-ai-banner-body">
        {{ aiResultBanner.content || aiResultBanner.summary }}
      </div>
    </div>

    <div v-if="loadingList && !docs.length" class="ws-state" role="status">正在读取设定集…</div>
    <div v-else-if="listError && !docs.length" class="ws-state error" role="alert">
      <span>{{ listError }}</span>
      <button type="button" class="ms-btn" @click="loadList">重试</button>
    </div>

    <div v-else class="ws-body">
      <!-- 左侧 6 大语义分组列表 -->
      <aside class="ws-sidebar" aria-label="设定文档分组">
        <div v-if="!docs.length" class="ws-empty-side">暂无设定文档，请点击「新建设定」。</div>
        <div v-for="group in groupedDocs" :key="group.id" class="ws-group">
          <div class="ws-group-title">{{ group.label }}（{{ group.items.length }}）</div>
          <button
            v-for="doc in group.items"
            :key="doc.filename"
            type="button"
            class="ws-doc-btn"
            :class="{ active: activeFile === doc.filename }"
            @click="openDoc(doc.filename)"
          >
            <ScrollText :size="14" class="ws-doc-ico" aria-hidden="true" />
            <span class="ws-doc-name">{{ doc.title || doc.filename }}</span>
          </button>
        </div>
      </aside>

      <!-- 右侧文档阅读预览 / Markdown 编辑双态区 -->
      <div class="ws-editor-pane">
        <div v-if="!activeFile" class="ws-state">从左侧选择一份设定文档开始查阅或编辑。</div>
        <template v-else>
          <div class="ws-editor-head">
            <span class="ws-active-name">{{ activeFile }}</span>
            <div class="ws-pane-tools">
              <div class="ws-mode-tabs" role="tablist" aria-label="设定文档查看模式">
                <button
                  type="button"
                  role="tab"
                  class="ws-mode-btn"
                  :aria-selected="viewMode === 'preview'"
                  :class="{ active: viewMode === 'preview' }"
                  @click="viewMode = 'preview'"
                >
                  <Eye :size="13" aria-hidden="true" />
                  <span>阅读预览</span>
                </button>
                <button
                  type="button"
                  role="tab"
                  class="ws-mode-btn"
                  :aria-selected="viewMode === 'edit'"
                  :class="{ active: viewMode === 'edit' }"
                  @click="viewMode = 'edit'"
                >
                  <Pencil :size="13" aria-hidden="true" />
                  <span>Markdown 编辑</span>
                </button>
              </div>
              <button
                type="button"
                class="ms-btn ms-btn-danger ws-del-btn"
                :disabled="loadingDoc || savingDoc"
                @click="deleteCurrentDoc"
              >
                <Trash2 :size="14" aria-hidden="true" />
                <span>删除</span>
              </button>
            </div>
          </div>

          <!-- 安全结构化阅读预览（严禁 v-html 与第三方 Markdown 依赖） -->
          <div v-if="viewMode === 'preview'" class="ws-preview-scroll">
            <div v-if="loadingDoc" class="ws-state" role="status">正在读取文档内容…</div>
            <div v-else-if="!parsedPreviewBlocks.length" class="ws-state">当前设定文档为空，可切换至「Markdown 编辑」撰写内容。</div>
            <div v-else class="ws-preview-doc">
              <template v-for="(blk, bIdx) in parsedPreviewBlocks" :key="bIdx">
                <h2 v-if="blk.kind === 'h1'" class="ws-md-h1 font-serif-tang">{{ blk.text }}</h2>
                <h3 v-else-if="blk.kind === 'h2'" class="ws-md-h2 font-serif-tang">{{ blk.text }}</h3>
                <h4 v-else-if="blk.kind === 'h3'" class="ws-md-h3">{{ blk.text }}</h4>
                <hr v-else-if="blk.kind === 'hr'" class="ws-md-hr" />
                <blockquote v-else-if="blk.kind === 'quote'" class="ws-md-quote">
                  <template v-for="(seg, sIdx) in blk.segments" :key="sIdx">
                    <strong v-if="seg.bold">{{ seg.text }}</strong>
                    <span v-else>{{ seg.text }}</span>
                  </template>
                </blockquote>
                <div v-else-if="blk.kind === 'list'" class="ws-md-li">
                  <span class="ws-md-bullet">{{ blk.marker }}</span>
                  <span class="ws-md-li-body">
                    <template v-for="(seg, sIdx) in blk.segments" :key="sIdx">
                      <strong v-if="seg.bold">{{ seg.text }}</strong>
                      <span v-else>{{ seg.text }}</span>
                    </template>
                  </span>
                </div>
                <p v-else class="ws-md-p">
                  <template v-for="(seg, sIdx) in blk.segments" :key="sIdx">
                    <strong v-if="seg.bold">{{ seg.text }}</strong>
                    <span v-else>{{ seg.text }}</span>
                  </template>
                </p>
              </template>
            </div>
          </div>

          <!-- Markdown 编辑态（支持 Ctrl+S 保存） -->
          <textarea
            v-else
            v-model="activeContent"
            class="ws-textarea"
            :disabled="loadingDoc"
            spellcheck="false"
            aria-label="设定文档内容"
            placeholder="在此编写世界观规则、人物卡或分卷细纲（支持 Ctrl+S 快速保存）…"
            @keydown.ctrl.s.prevent="saveCurrentDoc"
          ></textarea>
        </template>
      </div>
    </div>
  </section>
</template>

<script setup>
import { Eye, FilePlus, Pencil, Save, ScrollText, ShieldAlert, Sparkles, Trash2 } from "lucide-vue-next";
import { computed, onBeforeUnmount, ref, watch } from "vue";
import { formatApiError, novelApiFetch } from "../utils/api.js";
import { requestDialog } from "../utils/dialogRequest.js";
import { createLatestRequest } from "../utils/latestRequest.js";

const props = defineProps({
  bookId: { type: String, required: true },
  bookTitle: { type: String, default: "" },
  defaultEngine: { type: String, default: "deepseek" },
  tasks: { type: Array, default: () => [] }
});

const emit = defineEmits(["task-dispatched", "toast"]);

const docs = ref([]);
const loadingList = ref(false);
const listError = ref("");

const activeFile = ref("");
const activeContent = ref("");
const viewMode = ref("preview");
const loadingDoc = ref(false);
const savingDoc = ref(false);
const dispatchingAi = ref(false);

const trackedTaskId = ref("");
const trackedTaskTitle = ref("");
const polledTask = ref(null);
let pollTimer = null;

const listReq = createLatestRequest({ onLoadingChange: (v) => (loadingList.value = v) });
const docReq = createLatestRequest({ onLoadingChange: (v) => (loadingDoc.value = v) });

const VALID_CATEGORIES = new Set(["world", "characters", "outline", "ledger", "synopsis", "other"]);

function inferCategory(doc) {
  if (VALID_CATEGORIES.has(doc?.category)) return doc.category;
  const name = String(doc?.filename || doc?.title || "");
  if (/账本|伏笔|因果|悬念|线索|ledger|thread|foreshadow/i.test(name)) return "ledger";
  if (/简介|文案|书名|标签|推荐语|synopsis|blurb/i.test(name)) return "synopsis";
  if (/世界|规则|体系|势力|地理|背景|境界|功法|设定|world|setting/i.test(name)) return "world";
  if (/人物|角色|阵营|配角|反派|关系|character|role/i.test(name)) return "characters";
  if (/大纲|细纲|主线|分卷|剧情|节奏|outline|plot/i.test(name)) return "outline";
  return "other";
}

const groupedDocs = computed(() => {
  const buckets = {
    world: { id: "world", label: "世界观规则", items: [] },
    characters: { id: "characters", label: "人物与阵营", items: [] },
    outline: { id: "outline", label: "主线与细纲", items: [] },
    ledger: { id: "ledger", label: "伏笔账本", items: [] },
    synopsis: { id: "synopsis", label: "作品简介", items: [] },
    other: { id: "other", label: "其他资料", items: [] }
  };
  for (const raw of docs.value) {
    const item = typeof raw === "string" ? { filename: raw, title: raw.replace(/\.md$/i, "") } : raw;
    const cat = inferCategory(item);
    buckets[cat].items.push(item);
  }
  return Object.values(buckets).filter((g) => g.items.length > 0);
});

/** 将 **粗体** 安全拆分为纯文本片段数组（零 v-html） */
function parseBoldSegments(line) {
  const segments = [];
  const parts = String(line || "").split(/(\*\*[^*]+\*\*)/g);
  for (const part of parts) {
    if (!part) continue;
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      segments.push({ bold: true, text: part.slice(2, -2) });
    } else {
      segments.push({ bold: false, text: part });
    }
  }
  return segments;
}

const parsedPreviewBlocks = computed(() => {
  const lines = String(activeContent.value || "").split(/\r?\n/);
  const blocks = [];
  for (const raw of lines) {
    const trimmed = raw.trim();
    if (!trimmed) continue;
    if (/^(-{3,}|\*{3,}|_{3,})$/.test(trimmed)) {
      blocks.push({ kind: "hr" });
      continue;
    }
    if (trimmed.startsWith("### ")) {
      blocks.push({ kind: "h3", text: trimmed.slice(4).trim() });
      continue;
    }
    if (trimmed.startsWith("## ")) {
      blocks.push({ kind: "h2", text: trimmed.slice(3).trim() });
      continue;
    }
    if (trimmed.startsWith("# ")) {
      blocks.push({ kind: "h1", text: trimmed.slice(2).trim() });
      continue;
    }
    if (trimmed.startsWith("> ")) {
      blocks.push({ kind: "quote", segments: parseBoldSegments(trimmed.slice(2).trim()) });
      continue;
    }
    const ulMatch = trimmed.match(/^[-*+]\s+(.+)$/);
    if (ulMatch) {
      blocks.push({ kind: "list", marker: "•", segments: parseBoldSegments(ulMatch[1]) });
      continue;
    }
    const olMatch = trimmed.match(/^(\d+\.)\s+(.+)$/);
    if (olMatch) {
      blocks.push({ kind: "list", marker: olMatch[1], segments: parseBoldSegments(olMatch[2]) });
      continue;
    }
    blocks.push({ kind: "p", segments: parseBoldSegments(trimmed) });
  }
  return blocks;
});

const activeTrackedTask = computed(() => {
  if (!trackedTaskId.value) return null;
  const fromProps = (props.tasks || []).find((t) => t.task_id === trackedTaskId.value);
  return fromProps || polledTask.value;
});

const aiResultBanner = computed(() => {
  const t = activeTrackedTask.value;
  if (!t) return null;
  const status = String(t.status || "");
  const running = status === "queued" || status === "running";
  const failed = status === "failed" || status === "cancelled";
  const res = t.result && typeof t.result === "object" ? t.result : {};
  const conflicts = Array.isArray(res.conflicts) ? res.conflicts : [];
  const conflict = Boolean(res.conflict || String(t.error || "").includes("冲突") || conflicts.length);
  return {
    title: trackedTaskTitle.value || "设定 AI 任务",
    running,
    failed,
    conflict,
    conflicts,
    stage: t.stage || status,
    error: t.error || "",
    summary: typeof res.summary === "string" ? res.summary : "",
    content: typeof res.content === "string" ? res.content : ""
  };
});

function formatConflictEntry(cf) {
  if (typeof cf === "string") return cf;
  const kindMap = {
    chapters: "章节",
    settings: "设定",
    memory: "记忆",
    extras: "插图/互动",
    meta: "作品资料",
    cover: "封面"
  };
  const label = kindMap[cf?.kind] || cf?.kind || "文件";
  return cf?.file ? `${label}：${cf.file}` : label;
}

function stopPollingTask() {
  clearInterval(pollTimer);
  pollTimer = null;
}

function startPollingTask(taskId) {
  stopPollingTask();
  if (!taskId) return;
  pollTimer = setInterval(async () => {
    if (!trackedTaskId.value || trackedTaskId.value !== taskId) {
      stopPollingTask();
      return;
    }
    // 若上层 props.tasks 已同步完成态则停止轮询
    const propHit = (props.tasks || []).find((t) => t.task_id === taskId);
    if (propHit && !["queued", "running"].includes(propHit.status)) {
      polledTask.value = propHit;
      stopPollingTask();
      return;
    }
    try {
      const res = await novelApiFetch(`/tasks?book=${encodeURIComponent(props.bookId)}&limit=12`);
      if (!res.ok) return;
      const data = await res.json().catch(() => ({}));
      const found = (data.tasks || []).find((t) => t.task_id === taskId);
      if (found) {
        polledTask.value = found;
        if (!["queued", "running"].includes(found.status)) {
          stopPollingTask();
        }
      }
    } catch {}
  }, 2500);
}

async function loadList() {
  const targetBook = props.bookId;
  listError.value = "";
  if (!targetBook) {
    docs.value = [];
    activeFile.value = "";
    activeContent.value = "";
    return;
  }
  return listReq.run(async (ctx) => {
    try {
      const res = await novelApiFetch(`/settings?book=${encodeURIComponent(targetBook)}`, { signal: ctx.signal });
      if (!ctx.isCurrent() || props.bookId !== targetBook) return;
      const data = await res.json().catch(() => ({}));
      if (!res.ok || data?.ok === false) {
        listError.value = formatApiError(res, data, "加载设定列表失败");
        return;
      }
      const list = Array.isArray(data.settings) ? data.settings : Array.isArray(data.files) ? data.files : [];
      docs.value = list.map((s) =>
        typeof s === "string" ? { filename: s, title: s.replace(/\.md$/i, "") } : s
      );
      if (docs.value.length > 0) {
        const stillExists = docs.value.some((d) => d.filename === activeFile.value);
        if (!stillExists) {
          await openDoc(docs.value[0].filename);
        }
      } else {
        activeFile.value = "";
        activeContent.value = "";
      }
    } catch (err) {
      if (!ctx.isCurrent()) return;
      listError.value = err?.message || "加载设定列表失败";
    }
  });
}

async function openDoc(filename) {
  const targetBook = props.bookId;
  if (!targetBook || !filename) return;
  activeFile.value = filename;
  activeContent.value = "";
  return docReq.run(async (ctx) => {
    try {
      const res = await novelApiFetch(
        `/setting?book=${encodeURIComponent(targetBook)}&file=${encodeURIComponent(filename)}`,
        { signal: ctx.signal }
      );
      if (!ctx.isCurrent() || props.bookId !== targetBook || activeFile.value !== filename) return;
      if (res.ok) {
        const data = await res.json().catch(() => ({}));
        if (!ctx.isCurrent() || props.bookId !== targetBook || activeFile.value !== filename) return;
        activeContent.value = typeof data.content === "string" ? data.content : "";
      }
    } catch {}
  });
}

async function saveCurrentDoc() {
  if (!activeFile.value || loadingDoc.value || savingDoc.value) return;
  const targetBook = props.bookId;
  const targetFile = activeFile.value;
  const snapshot = activeContent.value;
  savingDoc.value = true;
  try {
    const res = await novelApiFetch("/setting", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ book: targetBook, file: targetFile, content: snapshot })
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data?.ok === false) {
      emit("toast", formatApiError(res, data, "保存设定失败"));
      return;
    }
    emit("toast", `设定文档「${targetFile}」已保存`);
  } catch {
    emit("toast", "网络异常，未能保存设定");
  } finally {
    savingDoc.value = false;
  }
}

async function createNewDoc() {
  const name = await requestDialog({
    title: "新建设定文档",
    message: "输入 Markdown 文件名（建议含分类前缀，如 01_世界观.md / 02_人物谱.md / 03_主线细纲.md / 04_伏笔账本.md）",
    input: "设定文件名",
    initial: "04_新增设定.md",
    action: "创建"
  });
  if (!name) return;
  const fname = name.trim().endsWith(".md") ? name.trim() : `${name.trim()}.md`;
  docReq.invalidate();
  activeFile.value = fname;
  activeContent.value = `# ${fname.replace(/\.md$/i, "")}\n\n`;
  viewMode.value = "edit";
  await saveCurrentDoc();
  await loadList();
}

async function deleteCurrentDoc() {
  if (!activeFile.value) return;
  const fname = activeFile.value;
  const ok = await requestDialog({
    title: "删除设定文档",
    message: `确认将设定文档「${fname}」移入回收站？`,
    action: "移入回收站",
    danger: true
  });
  if (!ok) return;
  try {
    const res = await novelApiFetch(
      `/setting?book=${encodeURIComponent(props.bookId)}&file=${encodeURIComponent(fname)}`,
      { method: "DELETE" }
    );
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data?.ok === false) {
      emit("toast", formatApiError(res, data, "删除设定失败"));
      return;
    }
    activeFile.value = "";
    activeContent.value = "";
    emit("toast", `已将「${fname}」移入回收站`);
    await loadList();
  } catch {
    emit("toast", "网络异常，未能删除设定");
  }
}

async function dispatchSettingsAi(workflow) {
  if (dispatchingAi.value || !props.bookId) return;
  const isExpand = workflow === "settings_expand";
  const prompt = await requestDialog({
    title: isExpand ? "AI 扩展设定" : "AI 全书吃书冲突排查",
    message: isExpand
      ? `将结合${activeFile.value ? `「${activeFile.value}」与` : ""}全书设定扩展细节，请输入扩展方向：`
      : "可补充重点核查范围（留空或保持默认则全面比对设定集与正文冲突）：",
    input: isExpand ? "扩展方向" : "重点核查说明（可选）",
    initial: isExpand ? "补充核心反派动机、关键配角关系与中后期势力地图" : "全面排查人物境界、时间线与伏笔前后矛盾",
    action: "派发 AI 任务"
  });
  if (!prompt) return;

  dispatchingAi.value = true;
  try {
    const res = await novelApiFetch("/tasks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        book_id: props.bookId,
        workflow,
        engine: props.defaultEngine || "deepseek",
        prompt,
        params: activeFile.value ? { target_doc: activeFile.value } : {}
      })
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data?.ok === false) {
      emit("toast", formatApiError(res, data, "任务派发失败"));
      return;
    }
    const taskObj = data.task || { task_id: data.task_id, status: "queued" };
    trackedTaskId.value = String(taskObj.task_id || data.task_id || "");
    trackedTaskTitle.value = isExpand ? "AI 设定扩展结果" : "AI 冲突排查报告";
    polledTask.value = taskObj;
    startPollingTask(trackedTaskId.value);
    emit("task-dispatched", taskObj);
    emit("toast", isExpand ? "已派发 AI 设定扩展任务" : "已派发全书冲突排查任务");
  } catch {
    emit("toast", "网络异常，任务派发失败");
  } finally {
    dispatchingAi.value = false;
  }
}

async function adoptAiResultToCurrent(mode) {
  const txt = aiResultBanner.value?.content;
  if (!txt || !activeFile.value) return;
  if (mode === "replace") {
    activeContent.value = txt;
  } else {
    activeContent.value = activeContent.value.trim() ? `${activeContent.value.trimEnd()}\n\n${txt}` : txt;
  }
  await saveCurrentDoc();
}

async function adoptAiResultAsNewDoc() {
  const txt = aiResultBanner.value?.content;
  if (!txt) return;
  const name = await requestDialog({
    title: "将 AI 产出保存为新设定文档",
    message: "输入新建 Markdown 设定文件名：",
    input: "设定文件名",
    initial: trackedTaskTitle.value.includes("冲突") ? "99_冲突排查报告.md" : "05_AI扩展设定.md",
    action: "写入并保存"
  });
  if (!name) return;
  const fname = name.trim().endsWith(".md") ? name.trim() : `${name.trim()}.md`;
  docReq.invalidate();
  activeFile.value = fname;
  activeContent.value = txt;
  await saveCurrentDoc();
  await loadList();
}

function dismissAiBanner() {
  stopPollingTask();
  trackedTaskId.value = "";
  polledTask.value = null;
}

watch(
  () => props.bookId,
  () => {
    docReq.invalidate();
    dismissAiBanner();
    activeFile.value = "";
    activeContent.value = "";
    loadList();
  },
  { immediate: true }
);

onBeforeUnmount(() => {
  stopPollingTask();
  listReq.invalidate();
  docReq.invalidate();
});

defineExpose({ loadList, openDoc });
</script>

<style scoped>
.settings-panel {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  gap: 12px;
}

.ws-bar {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
}
.ws-bar-left {
  display: flex;
  align-items: baseline;
  gap: 10px;
}
.ws-bar-left h3 {
  font-size: 16.5px;
  color: var(--text-main);
}
.ws-sub {
  font-size: 12.5px;
  color: var(--text-muted);
}
.ws-bar-right {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.ws-ai-banner {
  flex-shrink: 0;
  border-radius: var(--radius-md);
  border: 1px solid var(--gold-dim);
  background: var(--gold-soft);
  padding: 10px 14px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.ws-ai-banner-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}
.ws-ai-banner-title {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font-size: 13px;
  color: var(--text-main);
}
.ws-ai-status {
  font-size: 11.5px;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--status-warn-bg);
  color: var(--status-warn);
}
.ws-ai-status.ok {
  background: var(--status-ok-bg);
  color: var(--status-ok);
}
.ws-ai-status.err {
  background: var(--status-danger-bg);
  color: var(--status-danger);
}
.ws-ai-banner-ops {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}
.ws-close-banner {
  min-height: 30px;
  padding: 4px 8px;
  font-size: 12px;
}
.ws-ai-banner-body {
  max-height: 140px;
  overflow-y: auto;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--bg-card);
  border: 1px solid var(--ink-border);
  font-size: 12.5px;
  line-height: 1.65;
  color: var(--text-secondary);
  white-space: pre-wrap;
}
.ws-ai-conflict {
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--status-danger-bg);
  border: 1px solid rgba(229, 57, 53, 0.25);
  color: var(--status-danger);
  font-size: 12.5px;
  line-height: 1.55;
}
.ws-ai-conflict-list {
  margin: 4px 0 0;
  padding-left: 18px;
}

.ws-body {
  flex: 1;
  min-height: 0;
  display: flex;
  gap: 12px;
  overflow: hidden;
}
.ws-sidebar {
  width: 248px;
  flex-shrink: 0;
  min-height: 0;
  overflow-y: auto;
  padding: 12px;
  border: 0;
  border-radius: 16px;
  background: var(--bg-card);
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.ws-group {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.ws-group-title {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--gold-bright);
  padding: 2px 6px;
}
.ws-doc-btn {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  min-height: 36px;
  padding: 6px 8px;
  border-radius: 8px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--text-secondary);
  font: inherit;
  font-size: 13px;
  text-align: left;
  cursor: pointer;
  transition: background-color 150ms ease, color 150ms ease;
}
.ws-doc-btn:hover {
  background: var(--bg-card);
  color: var(--text-main);
}
.ws-doc-btn.active {
  background: var(--accent-soft);
  border-color: transparent;
  color: var(--accent);
  font-weight: 700;
}
.ws-doc-ico {
  flex-shrink: 0;
  color: var(--gold);
}
.ws-doc-btn.active .ws-doc-ico {
  color: var(--accent);
}
.ws-doc-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ws-empty-side {
  padding: 16px 8px;
  font-size: 12.5px;
  color: var(--text-muted);
  text-align: center;
}

.ws-editor-pane {
  flex: 1;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  border: 0;
  border-radius: 16px;
  background: var(--bg-card);
  overflow: hidden;
}
.ws-editor-head {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  padding: 8px 14px;
  border-bottom: 1px solid var(--ink-border);
  background: var(--bg-panel);
}
.ws-active-name {
  font-size: 13px;
  font-weight: 600;
  color: var(--text-main);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  min-width: 0;
}
.ws-pane-tools {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.ws-mode-tabs {
  display: inline-flex;
  padding: 2px;
  border-radius: 8px;
  background: var(--bg-elevated);
  border: 1px solid var(--ink-border);
  gap: 2px;
}
.ws-mode-btn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-height: 30px;
  padding: 4px 10px;
  border-radius: 6px;
  border: 0;
  background: transparent;
  color: var(--text-secondary);
  font: inherit;
  font-size: 12px;
  cursor: pointer;
}
.ws-mode-btn.active {
  background: var(--bg-card);
  color: var(--text-main);
  font-weight: 600;
  box-shadow: 0 1px 3px rgba(31, 27, 22, 0.08);
}
.ws-del-btn {
  min-height: 32px;
  padding: 4px 10px;
  font-size: 12px;
}

.ws-preview-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 18px 22px;
}
.ws-preview-doc {
  max-width: 780px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  color: var(--text-main);
  font-size: 14.5px;
  line-height: 1.85;
}
.ws-md-h1 {
  font-size: 20px;
  font-weight: 700;
  color: var(--text-main);
  padding-bottom: 6px;
  border-bottom: 1px solid var(--ink-border);
  margin-top: 6px;
}
.ws-md-h2 {
  font-size: 17px;
  font-weight: 700;
  color: var(--accent);
  margin-top: 8px;
}
.ws-md-h3 {
  font-size: 15px;
  font-weight: 700;
  color: var(--gold-bright);
  margin-top: 4px;
}
.ws-md-hr {
  border: 0;
  border-top: 1px dashed var(--border-strong);
  margin: 6px 0;
}
.ws-md-quote {
  margin: 2px 0;
  padding: 8px 12px;
  border-left: 3px solid var(--gold);
  background: var(--bg-panel);
  color: var(--text-secondary);
  border-radius: 0 8px 8px 0;
}
.ws-md-li {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding-left: 4px;
}
.ws-md-bullet {
  flex-shrink: 0;
  color: var(--accent);
  font-weight: 700;
}
.ws-md-li-body {
  flex: 1;
  min-width: 0;
  word-break: break-word;
}
.ws-md-p {
  margin: 0;
  word-break: break-word;
}

.ws-textarea {
  flex: 1;
  min-height: 0;
  width: 100%;
  padding: 16px 18px;
  border: 0;
  outline: none;
  background: var(--bg-card);
  color: var(--text-main);
  font-family: "PingFang SC", "Microsoft YaHei", system-ui, sans-serif;
  font-size: 14.5px;
  line-height: 1.85;
  resize: none;
  overflow-y: auto;
}

.ws-state {
  margin: auto;
  padding: 28px 16px;
  text-align: center;
  color: var(--text-muted);
  font-size: 13.5px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
}
.ws-state.error {
  color: var(--status-danger);
}

@media (max-width: 768px) {
  /* 移动端随工作台单一滚动容器自然展开，彻底避免设定预览区被压扁为 80px */
  .settings-panel {
    height: auto;
    overflow: visible;
  }
  .ws-bar-right {
    width: 100%;
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 6px;
  }
  .ws-bar-right .ms-btn {
    min-height: 40px;
    padding: 6px 8px;
    font-size: 13px;
  }
  .ws-body {
    flex: none;
    flex-direction: column;
    overflow: visible;
  }
  .ws-sidebar {
    width: 100%;
    max-height: 210px;
  }
  .ws-editor-pane {
    flex: none;
    min-height: 380px;
    overflow: visible;
  }
  .ws-preview-scroll {
    flex: none;
    overflow: visible;
    min-height: 260px;
    padding: 14px 14px 18px;
  }
  .ws-textarea {
    flex: none;
    min-height: 320px;
    font-size: 16px;
  }
}
</style>
