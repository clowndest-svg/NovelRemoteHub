<template>
  <section class="ai-panel">
    <!-- 顶部引擎状态、目标章号角标与操作栏 -->
    <header class="ai-head">
      <div class="ai-head-title-wrap">
        <div class="ai-title-line">
          <h3 class="font-serif-tang">AI 创作调度中枢</h3>
          <span class="ai-next-badge tabular-nums" title="下一待创作章节序号">
            待写第 {{ nextChapterPadded }} 章
          </span>
        </div>
        <p class="ai-sub">三引擎直连 · 长篇记忆账本 · 细纲预检 · SSE 实时流水线</p>
      </div>
      <div class="ai-head-actions">
        <button type="button" class="ms-btn" @click="openSopGuide">
          <BookOpen :size="14" aria-hidden="true" />
          <span>SOP 指南</span>
        </button>
        <button type="button" class="ms-btn" :disabled="wakingEngine" @click="handleWakeEngine">
          <Zap :size="14" aria-hidden="true" />
          <span>{{ wakingEngine ? "检测中…" : "觉醒/连通测试" }}</span>
        </button>
        <button type="button" class="ms-btn" :disabled="refreshingEngines" @click="refreshEngines">
          <RefreshCw :size="14" aria-hidden="true" />
          <span>{{ refreshingEngines ? "探测中…" : "刷新三引擎" }}</span>
        </button>
      </div>
    </header>

    <!-- 单书排他锁与运行中提示 -->
    <div v-if="activeBookTask" class="ai-lock-banner" role="status">
      <div class="ai-lock-info">
        <Lock :size="15" aria-hidden="true" />
        <div>
          <strong>单书创作锁生效中：{{ workflowLabel(activeBookTask.workflow) }}</strong>
          <span class="tabular-nums"> · {{ activeBookTask.stage || activeBookTask.status }}（{{ Math.round(activeBookTask.progress || 0) }}%）</span>
        </div>
      </div>
      <button type="button" class="ms-btn ms-btn-danger" :disabled="cancellingId === activeBookTask.task_id" @click="cancelTask(activeBookTask.task_id)">
        <Square :size="13" aria-hidden="true" />
        <span>{{ cancellingId === activeBookTask.task_id ? "终止中…" : "终止任务" }}</span>
      </button>
    </div>

    <!-- 双端并发修改冲突告警（保留双端原稿，禁止静默覆盖） -->
    <div v-if="conflictBannerTask" class="ai-conflict-banner" role="alert">
      <div class="ai-conflict-head">
        <AlertTriangle :size="16" aria-hidden="true" />
        <strong>检测到双端并发修改冲突（已保护双端原稿）</strong>
      </div>
      <p class="ai-conflict-desc">
        {{ conflictBannerTask.error || "检测到电脑端与云端并发修改冲突，任务已安全终止。" }}
      </p>
      <ul v-if="conflictBannerFiles.length" class="ai-conflict-files">
        <li v-for="(cf, idx) in conflictBannerFiles" :key="idx">{{ cf }}</li>
      </ul>
      <p class="ai-conflict-tip">已保留电脑端与云端双端原稿（未静默覆盖），请在双栏写作的历史快照中核对后再试。</p>
    </div>

    <div class="ai-scroll-body">
      <!-- 1. 四种创作工作流 + 三引擎/模型/思考深度配置 -->
      <section class="ai-block">
        <div class="ai-wf-bar" role="tablist" aria-label="创作工作流">
          <button
            v-for="wf in workflowOptions"
            :key="wf.id"
            type="button"
            role="tab"
            class="ai-wf-btn"
            :aria-selected="form.workflow === wf.id"
            :class="{ active: form.workflow === wf.id }"
            @click="switchWorkflow(wf.id)"
          >
            {{ wf.label }}
          </button>
        </div>

        <div class="ai-select-grid">
          <div class="ai-field">
            <div class="ai-label-row">
              <span class="ai-label">执行引擎</span>
              <span class="ai-eng-pill" :class="currentEngineAvailable ? 'ok' : 'off'">
                {{ currentEngineBadgeText }}
              </span>
            </div>
            <ThemeChoice
              v-model="form.engine"
              label="执行引擎"
              :options="engineChoices"
              @change="onEngineChange"
            />
          </div>
          <div class="ai-field">
            <span class="ai-label">模型选择</span>
            <ThemeChoice
              v-model="form.model"
              label="模型选择"
              :options="modelChoices"
              :placeholder="currentEngineAvailable ? '自动选择默认模型' : '引擎未就绪（暂无模型）'"
              @change="onModelChange"
            />
          </div>
          <div class="ai-field">
            <span class="ai-label">思考等级</span>
            <ThemeChoice
              v-model="form.effort"
              label="思考等级"
              :options="effortChoices"
              :disabled="effortChoices.length < 2"
              :placeholder="effortChoices.length ? '模型默认' : '暂无可选等级'"
              @change="saveAgentPrefs"
            />
          </div>
        </div>

        <!-- 引擎离线/云端模式说明与一键切换/配置引导 -->
        <div
          v-if="!currentEngineAvailable || wakeFeedback.text"
          class="ai-engine-alert"
          :class="wakeFeedback.tone || (currentEngineAvailable ? 'ok' : 'warn')"
          role="status"
        >
          <div class="ai-engine-alert-copy">
            <strong>{{ engineAlertTitle }}</strong>
            <p>{{ wakeFeedback.text || currentEngineReason }}</p>
          </div>
          <div class="ai-engine-alert-ops">
            <button
              v-if="showSwitchToDeepSeekBtn"
              type="button"
              class="ms-btn ai-alert-btn"
              @click="switchToDeepSeek"
            >
              切换至 DeepSeek
            </button>
            <button
              v-if="showConfigBridgeBtn"
              type="button"
              class="ms-btn ai-alert-btn"
              @click="emit('open-settings', 'bridge')"
            >
              配置电脑桥接
            </button>
            <button
              v-if="showConfigDeepSeekBtn"
              type="button"
              class="ms-btn ai-alert-btn"
              @click="emit('open-settings', 'deepseek')"
            >
              配置 DeepSeek API
            </button>
          </div>
        </div>

        <!-- 上章末尾悬念钩子可折叠速览卡片 -->
        <div class="ai-hook-collapse">
          <button
            type="button"
            class="ai-hook-toggle"
            :aria-expanded="hookExpanded"
            @click="hookExpanded = !hookExpanded"
          >
            <span class="ai-hook-toggle-title">
              <span>上章末尾悬念钩子速览</span>
              <span v-if="memory.last_hook" class="ai-hook-ready">已同步</span>
              <span v-else class="ai-hook-none">暂无记录</span>
            </span>
            <ChevronUp v-if="hookExpanded" :size="15" aria-hidden="true" />
            <ChevronDown v-else :size="15" aria-hidden="true" />
          </button>
          <div v-if="hookExpanded" class="ai-hook-collapse-body">
            <p v-if="memory.last_hook" class="ai-hook-text">{{ memory.last_hook }}</p>
            <p v-else class="ai-empty-inline">尚无记录的上一章断章钩子，连载写作后将自动提取沉淀。</p>
          </div>
        </div>

        <!-- 连载/补纲：1~100 批量筹码 -->
        <div v-if="form.workflow === 'serial' || form.workflow === 'outline'" class="ai-batch-wrap">
          <div class="ai-batch-head">
            <span class="ai-label">批量章数（1–100）</span>
            <label class="ai-count-pill">
              <input
                v-model.number="form.count"
                type="number"
                min="1"
                max="100"
                aria-label="自定义连更章数"
                class="ai-count-input tabular-nums"
                @change="clampBatchCount"
              />
              <span>章</span>
            </label>
          </div>
          <div class="ai-chips">
            <button
              v-for="n in batchPresets"
              :key="n"
              type="button"
              class="ai-chip tabular-nums"
              :class="{ active: form.count === n }"
              @click="setBatchCount(n)"
            >
              {{ n }} 章
            </button>
          </div>
        </div>

        <!-- 精修模式：目标章节选择 -->
        <div v-if="form.workflow === 'polish'" class="ai-field">
          <span class="ai-label">精修目标章节</span>
          <ThemeChoice
            v-model="form.target_rel_path"
            label="选择精修章节"
            :options="chapterChoices"
            placeholder="请选择要精修的章节"
          />
        </div>

        <!-- 续写前细纲完备性预检 + 一键补纲 -->
        <div v-if="form.workflow === 'serial'" class="ai-outline-box">
          <div class="ai-outline-head">
            <div class="ai-outline-copy">
              <FileCheck2 :size="15" aria-hidden="true" />
              <span v-if="checkingOutline">正在预检接下来 {{ form.count }} 章细纲完备性…</span>
              <span v-else-if="outlineCheck">
                {{ outlineSummaryText }}
              </span>
              <span v-else>点击预检核查后续细纲是否齐备</span>
            </div>
            <div class="ai-outline-ops">
              <button type="button" class="ms-btn" :disabled="checkingOutline" @click="runOutlineCheck">预检细纲</button>
              <button
                v-if="outlineCheck && !outlineCheck.ready"
                type="button"
                class="ms-btn"
                :disabled="dispatching || Boolean(activeBookTask)"
                @click="quickFillOutline"
              >
                一键补纲
              </button>
            </div>
          </div>
          <label class="ai-check-row">
            <input v-model="form.auto_fill_outline" type="checkbox" />
            <span>缺细纲时在续写前自动补全对应章节细纲</span>
          </label>
        </div>

        <!-- 工作流策略快捷胶囊（Quick Chips） -->
        <div class="ai-strategy-row">
          <span class="ai-label">策略快捷胶囊：</span>
          <div class="ai-chips">
            <button
              v-for="chip in strategyChips"
              :key="chip.id"
              type="button"
              class="ai-chip"
              :class="{ active: selectedChipId === chip.id }"
              @click="applyStrategyChip(chip)"
            >
              {{ chip.label }}
            </button>
          </div>
        </div>

        <!-- 创作指令框（按书+工作流自动缓存至 tmg_wf_draft:*） -->
        <div class="ai-field">
          <label class="ai-label" for="ai-prompt-input">创作指令与剧情要点</label>
          <textarea
            id="ai-prompt-input"
            v-model="form.prompt"
            class="ms-textarea"
            rows="3"
            :placeholder="promptPlaceholder"
          ></textarea>
        </div>

        <div class="ai-submit-row">
          <button
            type="button"
            class="ms-btn ms-btn-primary"
            :disabled="dispatching || Boolean(activeBookTask)"
            @click="dispatchTask()"
          >
            <Sparkles :size="15" aria-hidden="true" />
            <span>{{ dispatching ? "正在派发…" : activeBookTask ? "单书锁占用中" : "立即派发创作任务" }}</span>
          </button>
          <span v-if="dispatchNotice" class="ai-notice" role="status">{{ dispatchNotice }}</span>
        </div>
      </section>

      <!-- 2. .story-memory 角色账本 + open_threads + 最近 50 条审稿溯源 + 上章钩子 -->
      <section class="ai-block">
        <div class="ai-block-head">
          <div class="ai-mem-tabs" role="tablist" aria-label="长篇记忆账本">
            <button
              v-for="mt in memoryTabs"
              :key="mt.id"
              type="button"
              role="tab"
              class="ai-mtab"
              :aria-selected="memoryTab === mt.id"
              :class="{ active: memoryTab === mt.id }"
              @click="memoryTab = mt.id"
            >
              <span>{{ mt.label }}</span>
              <small class="tabular-nums">{{ memoryTabCount(mt.id) }}</small>
            </button>
          </div>
          <button type="button" class="ms-btn ai-mem-refresh" :disabled="loadingMemory" aria-label="刷新记忆" title="刷新记忆" @click="loadWritingMemory">
            <RefreshCw :size="13" aria-hidden="true" />
            <span class="ai-mem-refresh-txt">刷新</span>
          </button>
        </div>

        <div v-if="loadingMemory" class="ai-empty">正在读取 .story-memory 长篇记忆…</div>
        <div v-else-if="memoryTab === 'characters'" class="ai-mem-grid">
          <p v-if="!normalizedCharacters.length" class="ai-empty">暂无角色状态账本记录。</p>
          <div v-for="(item, idx) in normalizedCharacters" :key="'char-' + idx" class="ai-mem-item">
            <div class="ai-mem-item-head">
              <strong>{{ item.name || `角色 ${idx + 1}` }}</strong>
              <span v-if="item.source" class="ai-mem-source">{{ item.source }}</span>
            </div>
            <p>{{ item.detail || "—" }}</p>
          </div>
        </div>

        <div v-else-if="memoryTab === 'threads'" class="ai-mem-grid">
          <p v-if="!memory.open_threads.length" class="ai-empty">当前无未回收伏笔。</p>
          <div v-for="(th, idx) in memory.open_threads" :key="'th-' + idx" class="ai-mem-item">
            <strong>{{ th.id || th.title || `伏笔 #${idx + 1}` }}</strong>
            <p>{{ th.detail || th.summary || String(th) }}</p>
          </div>
        </div>

        <div v-else-if="memoryTab === 'reviews'" class="ai-review-list">
          <p v-if="!recentReviews.length" class="ai-empty">暂无逐章审稿溯源记录。</p>
          <div v-for="(rev, idx) in recentReviews" :key="'rev-' + idx" class="ai-review-row">
            <div class="ai-review-top">
              <strong>{{ rev.chapter || rev.rel_path || `记录 #${idx + 1}` }}</strong>
              <span class="tabular-nums">{{ rev.score != null ? `${rev.score} 分` : rev.status || "已审" }}</span>
            </div>
            <p>{{ rev.summary || rev.feedback || rev.note || String(rev) }}</p>
          </div>
        </div>

        <div v-else class="ai-hook-box">
          <p v-if="!memory.last_hook" class="ai-empty">暂无记录的上一章钩子锚点。</p>
          <p v-else class="ai-hook-text">{{ memory.last_hook }}</p>
        </div>
      </section>

      <!-- 3. SSE 实时日志终端与近期任务 -->
      <section class="ai-block">
        <div class="ai-block-head">
          <div class="ai-term-title">
            <Terminal :size="15" aria-hidden="true" />
            <span>SSE 实时创作流水线终端</span>
            <span class="ai-sse-dot" :class="{ online: sseConnected }">
              {{ sseConnected ? "SSE 已连接" : "轮询兜底" }}
            </span>
          </div>
          <span class="ai-sub tabular-nums">本书任务 {{ bookTasks.length }} 条</span>
        </div>

        <div v-if="!bookTasks.length" class="ai-empty">尚无创作任务日志，派发任务后将在此实时输出流水线进度。</div>
        <div v-else class="ai-tasks-wrap">
          <div v-for="task in bookTasks.slice(0, 6)" :key="task.task_id" class="ai-task-card">
            <div class="ai-task-head">
              <div class="ai-task-meta">
                <strong>{{ workflowLabel(task.workflow) }}</strong>
                <span class="ai-status-pill" :class="task.status">{{ statusLabel(task.status) }}</span>
                <span v-if="isRemoteDesktopTask(task)" class="ai-remote-tag">电脑端执行</span>
                <span class="tabular-nums">{{ task.engine || "—" }}{{ task.model ? ` / ${task.model}` : "" }}</span>
              </div>
              <button
                v-if="task.status === 'queued' || task.status === 'running'"
                type="button"
                class="ms-btn ms-btn-danger ai-mini-cancel"
                :disabled="cancellingId === task.task_id"
                @click="cancelTask(task.task_id)"
              >
                终止
              </button>
            </div>
            <div class="ai-progress-track" aria-hidden="true">
              <div class="ai-progress-fill" :style="{ width: `${Math.min(100, Math.max(4, Number(task.progress || 0)))}%` }"></div>
            </div>
            <pre class="ai-terminal">{{ formatTaskLogs(task) }}</pre>
          </div>
        </div>
      </section>
    </div>
  </section>
</template>

<script setup>
import {
  AlertTriangle,
  BookOpen,
  ChevronDown,
  ChevronUp,
  FileCheck2,
  Lock,
  RefreshCw,
  Sparkles,
  Square,
  Terminal,
  Zap
} from "lucide-vue-next";
import { computed, onBeforeUnmount, reactive, ref, watch } from "vue";
import { formatApiError, novelApiFetch, safeStorage, wakeEngine } from "../utils/api.js";
import { createLatestRequest } from "../utils/latestRequest.js";
import { catalogModels, chosenEffort, effortDisplayLabel, modelForId } from "../utils/modelCatalog.js";
import { formatChapterTitle, getChapterKey } from "../utils/novelLibrary.js";
import { AGENT_PREFS_KEY } from "../utils/storageMigration.js";
import ThemeChoice from "./ThemeChoice.vue";

const props = defineProps({
  bookId: { type: String, required: true },
  bookTitle: { type: String, default: "" },
  novelType: { type: String, default: "" },
  chapters: { type: Array, default: () => [] },
  engines: { type: Array, default: () => [] },
  tasks: { type: Array, default: () => [] },
  sseConnected: { type: Boolean, default: false },
  isCloud: { type: Boolean, default: false }
});

const emit = defineEmits(["refresh-engines", "refresh-tasks", "refresh-chapters", "open-guide", "open-settings", "toast"]);

const workflowOptions = [
  { id: "serial", label: "连载续写" },
  { id: "polish", label: "章节精修" },
  { id: "outline", label: "推演补纲" },
  { id: "freeform", label: "自由指令" }
];
const batchPresets = [1, 3, 5, 10, 20, 50, 100];
const memoryTabs = [
  { id: "characters", label: "角色账本" },
  { id: "threads", label: "未回收伏笔" },
  { id: "reviews", label: "审稿溯源" },
  { id: "hook", label: "上章钩子" }
];

const form = reactive({
  workflow: "serial",
  engine: "deepseek",
  model: "",
  effort: "",
  count: 1,
  target_rel_path: "",
  auto_fill_outline: true,
  prompt: ""
});

const refreshingEngines = ref(false);
const wakingEngine = ref(false);
const wakeFeedback = reactive({ tone: "", text: "" });
const dispatching = ref(false);
const dispatchNotice = ref("");
const cancellingId = ref("");
const hookExpanded = ref(false);
const selectedChipId = ref("");

const checkingOutline = ref(false);
const outlineCheck = ref(null);
const outlineReq = createLatestRequest({ onLoadingChange: (v) => (checkingOutline.value = v) });

const loadingMemory = ref(false);
const memoryTab = ref("characters");
const memory = reactive({
  characters: [],
  open_threads: [],
  review_history: [],
  last_hook: "",
  summary_stats: {}
});
const memoryReq = createLatestRequest({ onLoadingChange: (v) => (loadingMemory.value = v) });

const engineList = computed(() =>
  props.engines?.length
    ? props.engines
    : [
        {
          id: "deepseek",
          name: "DeepSeek",
          available: true,
          default_model: "deepseek-flash",
          models: [{ id: "deepseek-flash", label: "DeepSeek-V4.1-Flash" }]
        },
        { id: "antigravity", name: "Antigravity", available: false, models: [] },
        { id: "codex", name: "Codex", available: false, models: [] }
      ]
);

const engineChoices = computed(() =>
  engineList.value.map((e) => ({
    value: e.id,
    label: e.name || e.id,
    detail:
      e.available === false
        ? props.isCloud && e.id !== "deepseek"
          ? "电脑端离线"
          : e.reason || e.error || "离线"
        : props.isCloud && e.id !== "deepseek"
          ? "电脑在线可用"
          : "在线可用"
  }))
);

const currentEngineObj = computed(
  () => engineList.value.find((e) => e.id === form.engine) || engineList.value[0] || null
);

const currentEngineAvailable = computed(() => currentEngineObj.value?.available !== false);

const currentEngineBadgeText = computed(() => {
  const e = currentEngineObj.value;
  if (!e) return "未探测";
  if (e.available !== false) {
    return props.isCloud && e.id !== "deepseek" ? "电脑在线可用" : "在线可用";
  }
  if (e.id === "deepseek") return "未配置 API";
  if (props.isCloud && e.id !== "deepseek") return "电脑端离线";
  return "当前离线";
});

const currentEngineReason = computed(() => {
  const e = currentEngineObj.value;
  if (!e) return "";
  if (e.reason || e.error) return String(e.reason || e.error);
  if (e.id === "deepseek") return "DeepSeek 官方 API 尚未启用，请在「全局设置」中填入 API Key 并保存。";
  if (props.isCloud) {
    return `Windows 电脑桌面端当前离线，暂无法通过桥接使用 ${e.name || e.id}。请打开电脑端「墨枢书阁」并保持云端桥接在线，或切换 DeepSeek API。`;
  }
  return `${e.name || e.id} 当前未连接，请先启动对应客户端或点击「觉醒/连通测试」。`;
});

const engineAlertTitle = computed(() => {
  if (wakeFeedback.tone === "ok") return "引擎连通检测通过";
  if (wakeFeedback.tone === "error") return "引擎连通检测未通过";
  const e = currentEngineObj.value;
  if (e?.id === "deepseek") return "需先配置 DeepSeek 官方 API Key";
  if (props.isCloud && e?.id !== "deepseek") return "电脑端离线，暂无法使用远程本地引擎";
  return "所选创作引擎暂未就绪";
});

const showSwitchToDeepSeekBtn = computed(
  () =>
    !currentEngineAvailable.value &&
    form.engine !== "deepseek" &&
    engineList.value.some((e) => e.id === "deepseek")
);

const showConfigBridgeBtn = computed(
  () => props.isCloud && !currentEngineAvailable.value && form.engine !== "deepseek"
);

const showConfigDeepSeekBtn = computed(
  () =>
    !currentEngineAvailable.value &&
    (form.engine === "deepseek" ||
      (props.isCloud && !engineList.value.some((e) => e.id === "deepseek" && e.available !== false)))
);

const currentModels = computed(() => catalogModels(currentEngineObj.value));

const modelChoices = computed(() =>
  currentModels.value.map((m) => ({
    value: m.id,
    label: m.name || m.label || m.id,
    disabled: Boolean(m.disabled),
    detail: m.disabled ? "不可用" : ""
  }))
);

const currentModelObj = computed(
  () =>
    modelForId(currentModels.value, form.model) ||
    currentModels.value.find((m) => !m.disabled) ||
    currentModels.value[0] ||
    null
);

const effortChoices = computed(() =>
  (currentModelObj.value?.efforts || []).map((e) => ({
    value: e.id,
    label: effortDisplayLabel(e.id, e.name)
  }))
);

const chapterChoices = computed(() =>
  (props.chapters || []).map((c) => ({
    value: getChapterKey(c),
    label: formatChapterTitle(c),
    detail: c.volume || ""
  }))
);

const nextChapterNumber = computed(() => {
  if (Number(outlineCheck.value?.start_chapter) > 0) {
    return Number(outlineCheck.value.start_chapter);
  }
  let maxNo = 0;
  for (const ch of props.chapters || []) {
    const raw = `${ch?.filename || ""} ${ch?.title || ""}`;
    const m = raw.match(/第\s*(\d+)\s*章/);
    if (m) maxNo = Math.max(maxNo, Number(m[1]));
  }
  return maxNo > 0 ? maxNo + 1 : (props.chapters?.length || 0) + 1;
});

const nextChapterPadded = computed(() => String(nextChapterNumber.value).padStart(3, "0"));

// 兼容 { name, detail, source } 与旧字符串条目
const normalizedCharacters = computed(() =>
  (memory.characters || []).map((item, idx) => {
    if (typeof item === "string") {
      return { name: item, detail: "", source: "" };
    }
    if (item && typeof item === "object") {
      return {
        name: String(item.name || item.character || `角色 ${idx + 1}`),
        detail: String(item.detail || item.state || item.summary || ""),
        source: String(item.source || "")
      };
    }
    return { name: `角色 ${idx + 1}`, detail: String(item || ""), source: "" };
  })
);

const strategyChips = computed(() => {
  const nType = props.novelType || "million_long";
  if (form.workflow === "serial") {
    if (nType === "short_story") {
      return [
        { id: "s_fast", label: "极速反转 (2000-3000字)", text: "围绕核心隐秘线索推进，保持冷峻张力与高频反转（2000-3000字），章末留真相反转钩子。" },
        { id: "s_open", label: "黄金三秒开篇冲突", text: "开篇直接切入强冲突场景，零冗余铺垫，迅速树立主角困境与反击目标。" },
        { id: "s_reveal", label: "撕开反派伪装", text: "集中揭露反派伪善面具与证据链关键一环，推高情绪压迫与爽感。" },
        { id: "s_kill", label: "终局绝地反杀", text: "收束前文关键伏笔完成反杀闭环，逻辑自洽且情绪冲击拉满。" }
      ];
    }
    if (nType === "mid_short") {
      return [
        { id: "m_fast", label: "精炼快奏 (2500-3500字)", text: "单主线高速推进，绝不注水拖沓，每章 2500-3500 字，对话紧凑。" },
        { id: "m_slap", label: "强爽打脸单主线", text: "聚焦主角反制打脸与实力跃迁，节奏明快，段落精炼。" },
        { id: "m_turn", label: "密集小高潮反转", text: "每两到三章设置一次阶梯反转与危机升级，保持高追读留存。" },
        { id: "m_hook", label: "高压卡点断章", text: "章末卡在情节最高压或致命悬念节点，形成强力追更牵引。" }
      ];
    }
    return [
      { id: "l_std", label: "标准篇幅 (4000-5000字)", text: "严格贴合细纲与记忆账本创作 4000-5000 字，番茄短段落黄金排版与中文全角双引号“”。" },
      { id: "l_burst", label: "爆发长章 (6000-8000字)", text: "本节进入卷内大高潮，扩展至 6000-8000 字充分渲染群像交锋与世界观厚度。" },
      { id: "l_contrast", label: "强化角色反差笑点", text: "在紧张推演中穿插人物性格反差与生动对白互动，调剂节奏增强人物记忆点。" },
      { id: "l_hook", label: "强力断章钩子", text: "章末留下一眼抓人的新危机或真相线索，确保下章承接流畅。" }
    ];
  }
  if (form.workflow === "polish") {
    return [
      { id: "p_keep", label: "黄金留存节奏优化", text: "压缩开头拖沓交代，前 500 字直入核心冲突，优化短段落移动端阅读节奏。" },
      { id: "p_dialog", label: "对白张力与潜台词", text: "打磨人物对白质感，减少干瘪说教旁白，通过动作神态与交锋传递信息。" },
      { id: "p_hook", label: "重塑章末悬念钩子", text: "重写本章结尾三段，把平淡收尾升级为强冲突或意外揭示型断章钩子。" },
      { id: "p_punct", label: "全角标点与错字纠偏", text: "全面排查错别字、重字病句与半角标点，统一规范为中文全角引号“”。" }
    ];
  }
  if (form.workflow === "outline") {
    return [
      { id: "o_5", label: "细化后续 5 章逐章细纲", text: "为接下来 5 章补全逐章细纲：明确每章目标冲突、爽点落位、出场角色与章末钩子。" },
      { id: "o_10", label: "规划 10 章小高潮卷纲", text: "规划未来 10 章阶段剧情阶梯，确保前中后高潮递进且不偏离主线。" },
      { id: "o_thread", label: "伏笔回收节点排期", text: "对照未回收伏笔账本，在后续细纲中逐一安排显性线索与回收章节节点。" },
      { id: "o_villain", label: "反派博弈升级线", text: "设计高智商反派的应对策略与多方势力博弈，提升冲突含金量。" }
    ];
  }
  return [
    { id: "f_brain", label: "剧情走向多方案推演", text: "基于当前记忆账本，提供 3 种不同走向的后续剧情发展方案并比较利弊。" },
    { id: "f_diag", label: "节奏与人设卡点诊断", text: "审视近期章节节奏拖沓处与人设一致性风险，给出可落地的修改建议。" },
    { id: "f_scene", label: "名场面与高光台词设计", text: "为下一阶段核心高潮设计 2 组高燃名场面分镜节奏与角色高光台词。" },
    { id: "f_check", label: "战力与时间线查漏", text: "核查当前境界体系、道具数值与时间线跨度，标注潜在矛盾。" }
  ];
});

const bookTasks = computed(() =>
  (props.tasks || []).filter((t) => !t.book_id || t.book_id === props.bookId)
);

const activeBookTask = computed(
  () => bookTasks.value.find((t) => t.status === "queued" || t.status === "running") || null
);

const activeOrLatestBookTask = computed(() => activeBookTask.value || bookTasks.value[0] || null);

const conflictBannerTask = computed(() => {
  const t = activeOrLatestBookTask.value;
  if (!t || t.status !== "failed") return null;
  if (t.result?.conflict || String(t.error || "").includes("冲突")) return t;
  return null;
});

const conflictBannerFiles = computed(() => {
  const list = conflictBannerTask.value?.result?.conflicts;
  if (!Array.isArray(list)) return [];
  const kindMap = {
    chapters: "章节",
    settings: "设定",
    memory: "记忆",
    extras: "插图/互动",
    meta: "作品资料",
    cover: "封面"
  };
  return list.map((item) => {
    if (typeof item === "string") return item;
    const kindLabel = kindMap[item?.kind] || item?.kind || "文件";
    return item?.file ? `${kindLabel}：${item.file}` : kindLabel;
  });
});

function isRemoteDesktopTask(task) {
  return task?.execution_mode === "remote_desktop" || task?.params?.execution_mode === "remote_desktop";
}

const recentReviews = computed(() => (memory.review_history || []).slice(-50).reverse());

const promptPlaceholder = computed(() => {
  const map = {
    serial: "例：承接上章结尾伏笔，推进冲突升级并在章末留下悬念钩子。",
    polish: "例：收紧对白节奏、修正错别字与冗余描写，保留原剧情脉络。",
    outline: "例：为接下来 5 章补全逐章细纲，明确每章爽点与伏笔回收节点。",
    freeform: "输入任意针对本书的 AI 创作、世界观推演或剧情分析指令。"
  };
  return map[form.workflow] || map.freeform;
});

const outlineSummaryText = computed(() => {
  const c = outlineCheck.value;
  if (!c) return "";
  if (c.summary) return c.summary;
  const start = Number(c.start_chapter || 1);
  const end = start + Math.max(1, Number(c.target_count || form.count)) - 1;
  if (c.ready) return `第 ${start}–${end} 章细纲齐备，可直接开写。`;
  const missing = Array.isArray(c.missing_chapters) ? c.missing_chapters : [];
  if (missing.length) return `缺少第 ${missing.join("、")} 章细纲，建议先一键补纲。`;
  return "部分章节细纲缺失，建议补纲后再续写。";
});

function openSopGuide() {
  const tab = props.novelType === "short_story" ? "short" : props.novelType === "mid_short" ? "mid" : "million";
  emit("open-guide", tab);
}

function applyStrategyChip(chip) {
  selectedChipId.value = chip.id;
  const cur = form.prompt.trim();
  if (!cur) {
    form.prompt = chip.text;
  } else if (!cur.includes(chip.text)) {
    form.prompt = `${cur}\n${chip.text}`;
  }
}

function workflowLabel(wf) {
  return (
    {
      serial: "连载续写",
      polish: "章节精修",
      repair_chapter: "驳回重构",
      outline: "推演补纲",
      freeform: "自由指令",
      settings_expand: "设定扩展",
      conflict_check: "冲突排查",
      create_new_novel: "新书架构初始化",
      extras: "插图与互动文案"
    }[wf] || wf || "创作任务"
  );
}

function statusLabel(st) {
  return (
    {
      queued: "排队中",
      running: "执行中",
      completed: "已完成",
      failed: "失败",
      cancelled: "已取消"
    }[st] || st
  );
}

function memoryTabCount(id) {
  if (id === "characters") return normalizedCharacters.value.length;
  if (id === "threads") return memory.open_threads.length;
  if (id === "reviews") return recentReviews.value.length;
  return memory.last_hook ? 1 : 0;
}

function formatTaskLogs(task) {
  const logs = Array.isArray(task?.logs) ? task.logs : [];
  if (logs.length) {
    return logs
      .slice(-18)
      .map((item) => (typeof item === "string" ? item : item?.line || item?.message || item?.text || JSON.stringify(item)))
      .join("\n");
  }
  if (task?.error) return `[错误] ${task.error}`;
  return task?.stage ? `当前阶段：${task.stage}` : "等待任务执行日志…";
}

function wfDraftKey(wf = form.workflow) {
  return `tmg_wf_draft:${props.bookId}:${wf}`;
}

function loadWorkflowDraft() {
  if (!props.bookId) return;
  form.prompt = safeStorage.get(wfDraftKey()) || "";
}

let wfDraftTimer = null;
watch(
  () => form.prompt,
  (val) => {
    if (!props.bookId) return;
    clearTimeout(wfDraftTimer);
    wfDraftTimer = setTimeout(() => {
      const k = wfDraftKey();
      if (val.trim()) safeStorage.set(k, val);
      else safeStorage.remove(k);
    }, 300);
  }
);

function loadSavedAgentPrefs() {
  try {
    return JSON.parse(safeStorage.get(AGENT_PREFS_KEY) || "{}");
  } catch {
    return {};
  }
}

function saveAgentPrefs() {
  try {
    const prefs = loadSavedAgentPrefs();
    prefs._engine = form.engine;
    prefs[form.engine] = { model: form.model, effort: form.effort };
    safeStorage.set(AGENT_PREFS_KEY, JSON.stringify(prefs));
  } catch {}
}

function syncEngineSelection(manual = false) {
  const prevEngine = form.engine;
  const prefs = loadSavedAgentPrefs();
  const findById = (id) => engineList.value.find((e) => e.id === id) || null;
  if (!manual) {
    const savedEng = prefs._engine ? findById(prefs._engine) : null;
    const firstAvail = engineList.value.find((e) => e.available !== false) || null;
    const dsEng = findById("deepseek");
    const current = findById(form.engine);
    if (savedEng && savedEng.available !== false && !form.model) {
      form.engine = savedEng.id;
    } else if (current && current.available !== false) {
      // 当前已选引擎（含在线的云端远程引擎）保持选中，不强制切走
    } else if (firstAvail && (!current || current.available === false)) {
      form.engine = firstAvail.id;
    } else if (props.isCloud && dsEng && (!current || current.available === false)) {
      // 电脑端与本地引擎均离线时优先回落 DeepSeek，避免静默卡死
      form.engine = dsEng.id;
    } else if (savedEng && !form.model) {
      form.engine = savedEng.id;
    } else if (!current && engineList.value.length) {
      form.engine = engineList.value[0].id;
    }
  } else if (!findById(form.engine) && engineList.value.length) {
    form.engine = (engineList.value.find((e) => e.available !== false) || engineList.value[0]).id;
  }
  // 当切换引擎或当前引擎恢复为在线可用（如刚保存 DeepSeek API Key）时，立即清除过期的失败横幅
  const activeEng = findById(form.engine);
  if (form.engine !== prevEngine || (activeEng && activeEng.available !== false && wakeFeedback.tone === "error")) {
    wakeFeedback.tone = "";
    wakeFeedback.text = "";
  }
  const models = currentModels.value;
  const saved = prefs[form.engine] || {};
  const active =
    modelForId(models, form.model) ||
    modelForId(models, saved.model) ||
    modelForId(models, currentEngineObj.value?.default_model) ||
    models.find((m) => !m.disabled) ||
    models[0];
  form.model = active?.id || "";
  form.effort = chosenEffort(active, saved.effort || form.effort);
}

function onEngineChange() {
  wakeFeedback.tone = "";
  wakeFeedback.text = "";
  form.model = "";
  form.effort = "";
  syncEngineSelection(true);
  saveAgentPrefs();
}

function switchToDeepSeek() {
  form.engine = "deepseek";
  onEngineChange();
}

function onModelChange() {
  form.effort = chosenEffort(currentModelObj.value, form.effort);
  saveAgentPrefs();
}

function switchWorkflow(wfId) {
  form.workflow = wfId;
  selectedChipId.value = "";
  loadWorkflowDraft();
  if (wfId === "serial") runOutlineCheck();
  if (wfId === "polish" && !form.target_rel_path && props.chapters.length) {
    form.target_rel_path = getChapterKey(props.chapters[props.chapters.length - 1]);
  }
}

function setBatchCount(n) {
  form.count = Math.max(1, Math.min(100, Number(n) || 1));
  if (form.workflow === "serial") runOutlineCheck();
}

function clampBatchCount() {
  setBatchCount(form.count);
}

async function handleWakeEngine() {
  if (wakingEngine.value) return;
  wakingEngine.value = true;
  wakeFeedback.tone = "";
  wakeFeedback.text = "";
  try {
    const res = await wakeEngine(form.engine);
    const ok = Boolean(res?.ok);
    const fallbackOff =
      !ok && props.isCloud && form.engine !== "deepseek" ? currentEngineReason.value : "所选引擎暂未就绪";
    const msg = res?.message || (ok ? "所选引擎连通正常" : fallbackOff);
    wakeFeedback.tone = ok ? "ok" : "error";
    wakeFeedback.text = msg;
    emit("toast", msg);
    if (ok) emit("refresh-engines", { refresh: !res?.pending });
  } catch (err) {
    const msg =
      err?.message ||
      (props.isCloud && form.engine !== "deepseek" ? currentEngineReason.value : "") ||
      "引擎连通检测失败";
    wakeFeedback.tone = "error";
    wakeFeedback.text = msg;
    emit("toast", msg);
  } finally {
    wakingEngine.value = false;
  }
}

async function refreshEngines() {
  if (refreshingEngines.value) return;
  refreshingEngines.value = true;
  wakeFeedback.tone = "";
  wakeFeedback.text = "";
  try {
    const res = await novelApiFetch("/engines/refresh", { method: "POST" });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data?.ok === false) {
      emit("toast", formatApiError(res, data, "引擎刷新失败，请稍后重试"));
      return;
    }
    emit("refresh-engines");
    const list = Array.isArray(data.engines) ? data.engines : [];
    const online = list.filter((e) => e.available !== false);
    if (!list.length) {
      emit("toast", "已刷新引擎目录");
    } else if (online.length > 0) {
      emit("toast", `三引擎已刷新：${online.map((e) => e.name || e.id).join("、")} 在线可用`);
    } else {
      emit("toast", props.isCloud ? "已刷新：请先在全局设置配置 DeepSeek API Key" : "已刷新：当前暂无在线引擎，请启动客户端或配置 DeepSeek");
    }
  } catch {
    emit("toast", "引擎刷新失败，请稍后重试");
  } finally {
    refreshingEngines.value = false;
  }
}

async function runOutlineCheck() {
  const targetBook = props.bookId;
  if (!targetBook) return;
  const count = Math.max(1, Math.min(100, Number(form.count) || 1));
  return outlineReq.run(async (ctx) => {
    try {
      const res = await novelApiFetch(
        `/outline_check?book=${encodeURIComponent(targetBook)}&count=${count}`,
        { signal: ctx.signal }
      );
      if (!ctx.isCurrent() || props.bookId !== targetBook) return;
      if (res.ok) {
        const data = await res.json().catch(() => ({}));
        outlineCheck.value = data.check || data;
      }
    } catch {}
  });
}

async function loadWritingMemory() {
  const targetBook = props.bookId;
  if (!targetBook) return;
  return memoryReq.run(async (ctx) => {
    try {
      const res = await novelApiFetch(`/writing_memory?book=${encodeURIComponent(targetBook)}`, { signal: ctx.signal });
      if (!ctx.isCurrent() || props.bookId !== targetBook) return;
      if (res.ok) {
        const data = await res.json().catch(() => ({}));
        memory.characters = Array.isArray(data.characters) ? data.characters : [];
        memory.open_threads = Array.isArray(data.open_threads) ? data.open_threads : [];
        memory.review_history = Array.isArray(data.review_history) ? data.review_history : [];
        memory.last_hook = data.last_hook || "";
        memory.summary_stats = data.summary_stats || {};
      }
    } catch {}
  });
}

async function dispatchTask(override = {}) {
  if (dispatching.value || activeBookTask.value || !props.bookId) return;
  if (!currentEngineAvailable.value) {
    const msg = currentEngineReason.value || "当前所选引擎未就绪，请先切换可用引擎或配置 DeepSeek API Key";
    dispatchNotice.value = msg;
    emit("toast", msg);
    return;
  }
  dispatching.value = true;
  dispatchNotice.value = "";
  const wf = override.workflow || form.workflow;
  const count = Math.max(1, Math.min(100, Number(override.count ?? form.count) || 1));
  const dispatchModel = currentModelObj.value?.effort_models?.[form.effort] || form.model || undefined;

  try {
    const res = await novelApiFetch("/tasks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        book_id: props.bookId,
        workflow: wf,
        engine: form.engine,
        model: dispatchModel,
        effort: form.effort || undefined,
        count,
        target_rel_path: wf === "polish" ? form.target_rel_path || undefined : undefined,
        prompt: (override.prompt ?? form.prompt).trim() || promptPlaceholder.value,
        auto_fill_outline: form.auto_fill_outline
      })
    });
    const data = await res.json().catch(() => ({}));
    if (res.status === 409) {
      dispatchNotice.value = formatApiError(res, data, "当前书籍已有进行中的创作任务（单书锁）");
      emit("refresh-tasks");
      return;
    }
    if (!res.ok || data?.ok === false) {
      dispatchNotice.value = formatApiError(res, data, "创作任务派发失败");
      return;
    }
    if (!override.workflow) {
      safeStorage.remove(wfDraftKey());
      form.prompt = "";
      selectedChipId.value = "";
    }
    dispatchNotice.value = `任务 #${data.task_id || ""} 已派发入列`;
    emit("refresh-tasks");
    emit("toast", "AI 创作任务已派发");
  } catch {
    dispatchNotice.value = "网络异常，未能派发任务";
  } finally {
    dispatching.value = false;
  }
}

function quickFillOutline() {
  const missing = outlineCheck.value?.missing_chapters || [];
  const prompt = missing.length
    ? `请为第 ${missing.join("、")} 章补全分章细纲，紧扣现有设定集与未回收伏笔。`
    : `请补全接下来 ${form.count} 章的详细分章细纲。`;
  return dispatchTask({ workflow: "outline", count: form.count, prompt });
}

async function cancelTask(taskId) {
  if (!taskId || cancellingId.value) return;
  cancellingId.value = taskId;
  try {
    const res = await novelApiFetch(`/tasks/${encodeURIComponent(taskId)}/cancel`, { method: "POST" });
    const data = await res.json().catch(() => ({}));
    if (res.ok && data?.ok !== false) {
      emit("toast", "已请求终止创作任务");
      emit("refresh-tasks");
    } else {
      emit("toast", formatApiError(res, data, "终止任务失败"));
    }
  } catch {
    emit("toast", "网络异常，未能终止任务");
  } finally {
    cancellingId.value = "";
  }
}

watch(() => [props.engines, props.isCloud], () => syncEngineSelection(false), { immediate: true });

watch(
  () => props.bookId,
  () => {
    outlineCheck.value = null;
    selectedChipId.value = "";
    loadWorkflowDraft();
    loadWritingMemory();
    if (form.workflow === "serial") runOutlineCheck();
  },
  { immediate: true }
);

onBeforeUnmount(() => {
  clearTimeout(wfDraftTimer);
  outlineReq.invalidate();
  memoryReq.invalidate();
});

defineExpose({ dispatchTask, runOutlineCheck, loadWritingMemory, form });
</script>

<style scoped>
.ai-panel {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  gap: 12px;
}

.ai-head {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
}
.ai-head-title-wrap {
  min-width: 0;
}
.ai-title-line {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.ai-head h3 {
  font-size: 16.5px;
  color: var(--text-main);
}
.ai-next-badge {
  display: inline-flex;
  align-items: center;
  padding: 2px 9px;
  border-radius: 999px;
  background: var(--accent-soft);
  border: 0;
  color: var(--accent);
  font-size: 12px;
  font-weight: 700;
}
.ai-sub {
  margin-top: 2px;
  font-size: 12.5px;
  color: var(--text-muted);
}
.ai-head-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.ai-lock-banner {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  padding: 10px 14px;
  border-radius: var(--radius-md);
  border: 1px solid rgba(168, 100, 10, 0.32);
  background: var(--status-warn-bg);
  color: var(--status-warn);
  font-size: 13px;
}
.ai-lock-info {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.ai-conflict-banner {
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 12px 14px;
  border-radius: 12px;
  border: 1px solid rgba(229, 57, 53, 0.28);
  background: var(--status-danger-bg);
  color: var(--status-danger);
  font-size: 13px;
}
.ai-conflict-head {
  display: flex;
  align-items: center;
  gap: 7px;
}
.ai-conflict-desc {
  color: var(--text-main);
  font-size: 12.5px;
  line-height: 1.5;
  word-break: break-word;
}
.ai-conflict-files {
  margin: 0;
  padding-left: 18px;
  color: var(--status-danger);
  font-size: 12px;
  line-height: 1.55;
}
.ai-conflict-tip {
  font-size: 12px;
  color: var(--text-secondary);
}

.ai-remote-tag {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 7px;
  border-radius: 999px;
  background: var(--status-info-bg);
  color: var(--status-info);
}

.ai-scroll-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  align-content: start;
  gap: 14px;
  padding-right: 4px;
}
@media (min-width: 1120px) {
  .ai-scroll-body {
    grid-template-columns: minmax(0, 1.32fr) minmax(320px, 0.92fr);
    align-items: start;
    gap: 16px;
  }
  .ai-scroll-body > .ai-block:first-child {
    grid-row: span 2;
  }
}

.ai-block {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 16px;
  border-radius: 16px;
  border: 0;
  background: var(--bg-card);
}
.ai-block-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}

.ai-wf-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.ai-wf-btn {
  min-height: 36px;
  padding: 6px 14px;
  border-radius: 999px;
  border: 1px solid transparent;
  background: var(--bg-elevated);
  color: var(--text-secondary);
  font: inherit;
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  transition: background-color 140ms ease, color 140ms ease;
}
.ai-wf-btn:hover {
  background: #E7E9EE;
  color: var(--text-main);
}
.ai-wf-btn.active {
  background: var(--accent-soft);
  border-color: rgba(255, 95, 0, 0.28);
  color: var(--accent);
  font-weight: 700;
}

.ai-select-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}
.ai-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}
.ai-label-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.ai-label {
  font-size: 12.5px;
  color: var(--text-secondary);
  font-weight: 500;
}
.ai-eng-pill {
  font-size: 11px;
  font-weight: 600;
  padding: 1px 7px;
  border-radius: 999px;
  white-space: nowrap;
}
.ai-eng-pill.ok {
  background: var(--status-ok-bg);
  color: var(--status-ok);
}
.ai-eng-pill.off {
  background: var(--status-warn-bg);
  color: var(--status-warn);
}

.ai-engine-alert {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  padding: 11px 13px;
  border-radius: 12px;
  border: 0;
  background: var(--status-warn-bg);
  color: var(--text-main);
}
.ai-engine-alert.error {
  background: var(--status-danger-bg);
}
.ai-engine-alert.ok {
  background: var(--status-ok-bg);
}
.ai-engine-alert-copy {
  flex: 1 1 220px;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.ai-engine-alert-copy strong {
  font-size: 13px;
  color: var(--status-warn);
}
.ai-engine-alert.error .ai-engine-alert-copy strong {
  color: var(--status-danger);
}
.ai-engine-alert.ok .ai-engine-alert-copy strong {
  color: var(--status-ok);
}
.ai-engine-alert-copy p {
  font-size: 12.5px;
  line-height: 1.5;
  color: var(--text-secondary);
  word-break: break-word;
}
.ai-engine-alert-ops {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.ai-alert-btn {
  min-height: 36px;
  padding: 5px 11px;
  font-size: 12.5px;
}

.ai-hook-collapse {
  border-radius: 12px;
  border: 0;
  background: var(--bg-elevated);
  overflow: hidden;
}
.ai-hook-toggle {
  width: 100%;
  min-height: 38px;
  padding: 8px 12px;
  border: 0;
  background: transparent;
  color: var(--text-main);
  font: inherit;
  font-size: 12.5px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  cursor: pointer;
}
.ai-hook-toggle:hover {
  background: var(--bg-elevated);
}
.ai-hook-toggle-title {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-weight: 600;
}
.ai-hook-ready {
  font-size: 11px;
  font-weight: 500;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--status-ok-bg);
  color: var(--status-ok);
}
.ai-hook-none {
  font-size: 11px;
  font-weight: 500;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--bg-elevated);
  color: var(--text-muted);
}
.ai-hook-collapse-body {
  padding: 10px 12px 12px;
  border-top: 1px solid var(--ink-border);
  background: var(--bg-card);
}
.ai-empty-inline {
  font-size: 12.5px;
  color: var(--text-muted);
}

.ai-batch-wrap {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.ai-batch-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.ai-count-pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 10px 2px 6px;
  border-radius: 999px;
  background: var(--bg-elevated);
  font-size: 12.5px;
  color: var(--text-secondary);
}
.ai-count-input {
  width: 48px;
  min-height: 28px;
  padding: 2px 4px;
  border: 0;
  outline: none;
  background: transparent;
  color: var(--text-main);
  font: inherit;
  font-size: 13.5px;
  font-weight: 700;
  text-align: center;
}
.ai-strategy-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}
.ai-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.ai-chip {
  min-height: 32px;
  padding: 4px 12px;
  border-radius: 999px;
  border: 0;
  background: var(--bg-elevated);
  color: var(--text-secondary);
  font: inherit;
  font-size: 12.5px;
  cursor: pointer;
  transition: background-color 140ms ease, color 140ms ease;
}
.ai-chip:hover {
  background: #E7E9EE;
  color: var(--text-main);
}
.ai-chip.active {
  background: var(--accent-soft);
  color: var(--accent);
  font-weight: 700;
}
.ai-count-input {
  width: 84px;
  min-height: 34px;
  padding: 4px 8px;
}

.ai-outline-box {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px 12px;
  border-radius: 12px;
  background: var(--bg-elevated);
  border: 0;
}
.ai-outline-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}
.ai-outline-copy {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: var(--text-main);
}
.ai-outline-ops {
  display: inline-flex;
  gap: 6px;
}
.ai-check-row {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
  color: var(--text-secondary);
  cursor: pointer;
}
.ai-check-row input {
  accent-color: var(--accent);
}

.ai-submit-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
}
.ai-notice {
  font-size: 13px;
  color: var(--gold-bright);
  font-weight: 500;
}

.ai-mem-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  flex: 1;
  min-width: 0;
}
.ai-mem-refresh {
  min-height: 30px;
  padding: 4px 10px;
  font-size: 12px;
  flex-shrink: 0;
}
.ai-mtab {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-height: 32px;
  padding: 4px 10px;
  border-radius: 7px;
  border: 1px solid var(--ink-border);
  background: var(--bg-panel);
  color: var(--text-secondary);
  font: inherit;
  font-size: 12.5px;
  cursor: pointer;
}
.ai-mtab.active {
  border-color: var(--gold);
  background: var(--gold-soft);
  color: var(--gold-bright);
  font-weight: 600;
}
.ai-mem-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
  gap: 8px;
}
.ai-mem-item {
  padding: 10px 12px;
  border-radius: 12px;
  background: var(--bg-elevated);
  border: 0;
  font-size: 12.5px;
  line-height: 1.55;
  min-width: 0;
}
.ai-mem-item-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  margin-bottom: 4px;
}
.ai-mem-item strong {
  color: var(--text-main);
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ai-mem-source {
  flex-shrink: 0;
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 4px;
  background: var(--bg-elevated);
  color: var(--text-muted);
}
.ai-mem-item p {
  color: var(--text-secondary);
  word-break: break-word;
}
.ai-review-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: 260px;
  overflow-y: auto;
}
.ai-review-row {
  padding: 9px 11px;
  border-radius: 8px;
  background: var(--bg-panel);
  border: 1px solid var(--ink-border);
  font-size: 12.5px;
}
.ai-review-top {
  display: flex;
  justify-content: space-between;
  color: var(--gold-bright);
  font-weight: 600;
  margin-bottom: 3px;
}
.ai-review-row p {
  color: var(--text-secondary);
  line-height: 1.55;
}
.ai-hook-box {
  padding: 10px 12px;
  border-radius: 8px;
  background: var(--bg-panel);
  border: 1px solid var(--ink-border);
}
.ai-hook-text {
  font-size: 13px;
  line-height: 1.7;
  color: var(--text-main);
  white-space: pre-wrap;
}

.ai-term-title {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 13.5px;
  font-weight: 600;
  color: var(--text-main);
}
.ai-sse-dot {
  font-size: 11px;
  font-weight: 500;
  padding: 2px 7px;
  border-radius: 999px;
  background: var(--bg-elevated);
  color: var(--text-muted);
  border: 1px solid var(--ink-border);
}
.ai-sse-dot.online {
  color: var(--status-ok);
  background: var(--status-ok-bg);
  border-color: rgba(30, 126, 76, 0.28);
}
.ai-tasks-wrap {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.ai-task-card {
  padding: 10px 12px;
  border-radius: 12px;
  background: var(--bg-elevated);
  border: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.ai-task-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.ai-task-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 12.5px;
  color: var(--text-secondary);
}
.ai-task-meta strong {
  color: var(--text-main);
}
.ai-status-pill {
  font-size: 11px;
  padding: 2px 7px;
  border-radius: 999px;
  background: var(--bg-elevated);
  color: var(--text-muted);
}
.ai-status-pill.running,
.ai-status-pill.queued {
  color: var(--status-warn);
  background: var(--status-warn-bg);
}
.ai-status-pill.completed {
  color: var(--status-ok);
  background: var(--status-ok-bg);
}
.ai-status-pill.failed {
  color: var(--status-danger);
  background: var(--status-danger-bg);
}
.ai-mini-cancel {
  min-height: 28px;
  padding: 2px 8px;
  font-size: 12px;
}
.ai-progress-track {
  height: 5px;
  border-radius: 999px;
  background: var(--bg-elevated);
  overflow: hidden;
}
.ai-progress-fill {
  height: 100%;
  background: var(--accent);
  transition: width 200ms ease;
}
.ai-terminal {
  margin: 0;
  padding: 10px 12px;
  border-radius: 8px;
  background: #231F1A;
  color: #F3ECE0;
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 12px;
  line-height: 1.55;
  max-height: 160px;
  overflow-y: auto;
  white-space: pre-wrap;
  word-break: break-word;
}
.ai-empty {
  font-size: 13px;
  color: var(--text-muted);
  padding: 10px 0;
}

@media (max-width: 768px) {
  /* 移动端取消内层独立滚动，随工作台单滚动容器自然展开，彻底消除小窗窥孔感 */
  .ai-panel {
    height: auto;
    overflow: visible;
    gap: 10px;
  }
  .ai-scroll-body {
    flex: none;
    overflow: visible;
    padding-right: 0;
    gap: 12px;
  }
  .ai-head {
    gap: 8px;
  }
  .ai-head-actions {
    width: 100%;
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 6px;
  }
  .ai-head-actions .ms-btn {
    min-height: 40px;
    padding: 6px 4px;
    font-size: 12px;
    gap: 4px;
  }
  .ai-block {
    padding: 12px;
    gap: 10px;
  }
  .ai-select-grid {
    grid-template-columns: 1fr;
    gap: 10px;
  }
  .ai-wf-bar {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 6px;
  }
  .ai-wf-btn,
  .ai-chip,
  .ai-mtab {
    min-height: 40px;
    justify-content: center;
  }
  .ai-engine-alert-ops {
    width: 100%;
  }
  .ai-alert-btn {
    flex: 1 1 auto;
    min-height: 44px;
  }
}
</style>
