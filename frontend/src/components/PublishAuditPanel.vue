<template>
  <section class="publish-panel">
    <!-- 顶部章节选择、平台切换与导出操作栏（单 Primary：一键修复并保存） -->
    <header class="pub-toolbar">
      <div class="pub-pick-group">
        <div class="pub-chap-picker">
          <ThemeChoice
            v-model="targetRelPath"
            label="选择审校与发布章节"
            :options="chapterChoices"
            placeholder="请选择章节"
            @change="reloadTargetChapter"
          />
        </div>
        <div class="pub-platforms" role="tablist" aria-label="目标发书平台">
          <button
            v-for="pf in platforms"
            :key="pf.id"
            type="button"
            role="tab"
            class="pub-pf-btn"
            :aria-selected="platform === pf.id"
            :class="{ active: platform === pf.id }"
            @click="switchPlatform(pf.id)"
          >
            {{ pf.label }}
          </button>
        </div>
      </div>

      <div class="pub-export-group">
        <!-- 真实 HTTP GET URL，严禁改为 blob:，保 Android APK 2.5.1 DownloadManager 兼容 -->
        <a :href="exportZipHref" target="_blank" rel="noopener" class="ms-btn pub-link-btn">
          <Download :size="14" aria-hidden="true" />
          <span>导出全本 ZIP</span>
        </a>
        <a :href="userscriptHref" target="_blank" rel="noopener" class="ms-btn pub-link-btn">
          <FileCode2 :size="14" aria-hidden="true" />
          <span>油猴发书脚本</span>
        </a>
        <button type="button" class="ms-btn" @click="openScriptGuide">
          <Bot :size="14" aria-hidden="true" />
          <span>油猴发布指引</span>
        </button>
        <button
          type="button"
          class="ms-btn ms-btn-primary"
          :disabled="!targetRelPath || loadingAudit || fixing"
          @click="runAutoFix()"
        >
          <Wand2 :size="14" aria-hidden="true" />
          <span>{{ fixing ? "修复中…" : "一键修复并保存" }}</span>
        </button>
      </div>
    </header>

    <div v-if="!chapters.length" class="pub-state">当前作品暂无章节，无法执行审校与发布。</div>
    <div v-else class="pub-scroll-body">
      <!-- 1. 三平台标题校验、机审体检汇总与快速建档复制 -->
      <section class="pub-block">
        <div class="pub-block-head">
          <div class="pub-metrics tabular-nums">
            <span class="pub-score">评分 <strong>{{ auditScore }}</strong></span>
            <span>净字数：{{ auditMetrics.wordCount }}</span>
            <span>段落：{{ auditMetrics.paragraphCount }}</span>
            <span>对白占比：{{ auditMetrics.dialogueRatio }}%</span>
            <span>预计阅读：{{ auditMetrics.readMinutes }} 分钟</span>
          </div>
          <div class="pub-head-ops">
            <button type="button" class="ms-btn" :disabled="loadingAudit" @click="runAudit">
              <RefreshCw :size="14" aria-hidden="true" />
              <span>{{ loadingAudit ? "体检中…" : "重新体检" }}</span>
            </button>
            <button type="button" class="ms-btn" :disabled="!targetRelPath || savingCleaned" @click="saveTweakedContent">
              <Save :size="14" aria-hidden="true" />
              <span>{{ savingCleaned ? "保存中…" : "保存微调正文" }}</span>
            </button>
            <button type="button" class="ms-btn" :disabled="!targetRelPath || dispatchingAi" @click="dispatchAiPolish">
              <Sparkles :size="14" aria-hidden="true" />
              <span>AI 深度回炉</span>
            </button>
            <button type="button" class="ms-btn" :disabled="!targetRelPath || dispatchingAi" @click="openRepairModal">
              <Wrench :size="14" aria-hidden="true" />
              <span>驳回重构修复</span>
            </button>
          </div>
        </div>

        <!-- 七猫 20 字纯标题校验条 & 快捷建档/数据包复制 -->
        <div class="pub-title-box" :class="{ invalid: platform === 'qimao' && !qimaoTitleOk }">
          <div class="pub-title-left">
            <span class="pub-tag">{{ platformPreview.label }}</span>
            <strong class="pub-title-text">{{ displayTitle }}</strong>
            <span v-if="platform === 'qimao'" class="pub-qimao-meter tabular-nums" :class="{ ok: qimaoTitleOk, bad: !qimaoTitleOk }">
              纯标题 {{ qimaoTitleLen }} / 20 字（{{ qimaoTitleOk ? "合规" : "超限或为空" }}）
            </span>
          </div>
          <div class="pub-title-ops">
            <button type="button" class="ms-btn" @click="copyText(displayTitle, '标题')">
              <Copy :size="13" aria-hidden="true" />
              <span>复制标题</span>
            </button>
            <button type="button" class="ms-btn" @click="copyText(cleanedText, '正文')">
              <Copy :size="13" aria-hidden="true" />
              <span>复制正文</span>
            </button>
            <button type="button" class="ms-btn" :disabled="copyingArchive" @click="copyBookArchive">
              <ClipboardList :size="13" aria-hidden="true" />
              <span>{{ copyingArchive ? "读取中…" : "复制新书建档档案" }}</span>
            </button>
            <button type="button" class="ms-btn" :disabled="!targetRelPath || copyingPackage" @click="copyPublishPackage">
              <PackageCheck :size="13" aria-hidden="true" />
              <span>{{ copyingPackage ? "打包中…" : "复制发布 JSON 包" }}</span>
            </button>
          </div>
        </div>

        <ul v-if="platformPreview.warnings.length" class="pub-warn-list">
          <li v-for="(w, i) in platformPreview.warnings" :key="i">{{ w }}</li>
        </ul>

        <!-- 5 类机审缺陷筛选胶囊 + 检出列表 + 单条一键替换 -->
        <div v-if="loadingAudit" class="pub-state" role="status">正在扫描敏感词、错别字与排版规范…</div>
        <template v-else>
          <div class="pub-issues-header">
            <div class="pub-subhead tabular-nums">机审检出项（{{ issues.length }} 项）</div>
            <div class="pub-filter-chips" role="tablist" aria-label="机审问题分类筛选">
              <button
                v-for="fc in issueFilterOptions"
                :key="fc.id"
                type="button"
                role="tab"
                class="pub-filter-chip tabular-nums"
                :aria-selected="issueFilter === fc.id"
                :class="{ active: issueFilter === fc.id }"
                @click="issueFilter = fc.id"
              >
                <span>{{ fc.label }}</span>
                <small>{{ issueCountByFilter(fc.id) }}</small>
              </button>
            </div>
          </div>

          <div v-if="filteredIssues.length" class="pub-issues-wrap">
            <div class="pub-issue-chips">
              <div
                v-for="(iss, idx) in filteredIssues"
                :key="idx"
                class="pub-issue-pill"
                :class="iss.severity || iss.level || 'warn'"
              >
                <button type="button" class="pub-issue-jump" @click="focusIssue(iss)">
                  <span class="pub-issue-cat">{{ iss.category_name || categoryLabel(iss) }}</span>
                  <strong>{{ iss.word || iss.wrong || iss.type }}</strong>
                  <span>{{ iss.msg || iss.suggestion || "点击定位" }}</span>
                </button>
                <button
                  v-if="iss.wrong && iss.correct"
                  type="button"
                  class="pub-fix-one"
                  :disabled="fixing"
                  @click="runAutoFix(iss.wrong, iss.correct)"
                >
                  替换为「{{ iss.correct }}」
                </button>
              </div>
            </div>
          </div>
          <p v-else-if="issues.length" class="pub-hint">当前筛选分类下暂无检出问题，可切换「全部」查看。</p>
          <p v-else class="pub-ok-note">未检出敏感词与错别字，已符合 {{ platformPreview.label }} 发书规范。</p>

          <!-- 安全渲染 <mark> 缺陷定位预览 + 可编辑微调正文 -->
          <div class="pub-dual-preview">
            <div class="pub-mark-pane">
              <div class="pub-subhead">机审高亮定位预览（点击高亮定位）</div>
              <div class="pub-mark-box">
                <template v-for="(seg, idx) in markedSegments" :key="idx">
                  <mark
                    v-if="seg.mark"
                    class="pub-mark"
                    :class="seg.level"
                    :title="seg.suggestion || seg.word"
                    @click="selectRangeInEditor(seg.start, seg.end)"
                  >{{ seg.text }}</mark>
                  <span v-else>{{ seg.text }}</span>
                </template>
              </div>
            </div>
            <div class="pub-edit-pane">
              <div class="pub-subhead">{{ platformPreview.label }} 排版正文（可微调后保存）</div>
              <textarea
                ref="bodyRef"
                v-model="cleanedText"
                class="ms-textarea pub-body-area"
                rows="12"
                aria-label="发布正文预览与微调"
              ></textarea>
            </div>
          </div>
        </template>
      </section>

      <!-- 2. 1-4 张水墨插图与作者有话说 / 互动章评 -->
      <section class="pub-block">
        <div class="pub-block-head">
          <div>
            <h4 class="font-serif-tang">章节水墨插图与互动文案</h4>
            <span class="pub-hint">支持 1–4 张 16:9 概念水墨插图、AI 独立生成作者有话说与预设章评</span>
          </div>
          <div class="pub-head-ops">
            <div class="pub-count-pills" role="group" aria-label="生成插图张数">
              <button
                v-for="n in [1, 2, 3, 4]"
                :key="n"
                type="button"
                class="pub-num-pill tabular-nums"
                :class="{ active: illustCount === n }"
                @click="illustCount = n"
              >
                {{ n }} 张
              </button>
            </div>
            <button type="button" class="ms-btn" :disabled="!targetRelPath || dispatchingAi" @click="dispatchNotesOnlyTask">
              <MessageSquarePlus :size="14" aria-hidden="true" />
              <span>AI 生成互动文案</span>
            </button>
            <button type="button" class="ms-btn" :disabled="!targetRelPath || dispatchingAi" @click="dispatchIllustTask">
              <ImagePlus :size="14" aria-hidden="true" />
              <span>AI 绘制插图</span>
            </button>
            <a
              v-if="illustrations.length && targetRelPath"
              :href="illustZipHref"
              target="_blank"
              rel="noopener"
              class="ms-btn pub-link-btn"
            >
              <Download :size="14" aria-hidden="true" />
              <span>打包插图 ZIP</span>
            </a>
          </div>
        </div>

        <div class="pub-extras-grid">
          <div class="pub-notes-col">
            <div class="pub-note-label-row">
              <label class="pub-subhead" for="pub-author-note">作者有话说</label>
              <button type="button" class="pub-mini-copy" @click="copyText(extrasForm.author_note, '作者有话说')">
                复制作者有话说
              </button>
            </div>
            <textarea
              id="pub-author-note"
              v-model="extrasForm.author_note"
              :disabled="loadingExtras"
              class="ms-textarea"
              rows="4"
              placeholder="随章发布的作者感言与互动彩蛋…"
            ></textarea>

            <div class="pub-note-label-row">
              <label class="pub-subhead" for="pub-comments">互动章评预设（每行一条）</label>
              <button type="button" class="pub-mini-copy" @click="copyText(extrasForm.commentsText, '章评')">
                复制章评
              </button>
            </div>
            <textarea
              id="pub-comments"
              v-model="extrasForm.commentsText"
              :disabled="loadingExtras"
              class="ms-textarea"
              rows="3"
              placeholder="每行一条预设章评…"
            ></textarea>

            <div class="pub-notes-ops">
              <button type="button" class="ms-btn" :disabled="loadingExtras || savingExtras || !targetRelPath" @click="saveExtrasNotes">
                <Save :size="14" aria-hidden="true" />
                <span>{{ savingExtras ? "保存中…" : "保存互动文案" }}</span>
              </button>
              <button type="button" class="ms-btn" :disabled="loadingExtras || confirmingExtras || !targetRelPath" @click="confirmExtras">
                <CheckCircle2 :size="14" aria-hidden="true" />
                <span>{{ confirmingExtras ? "确认中…" : "确认可发布" }}</span>
              </button>
            </div>
          </div>

          <div class="pub-gallery-col">
            <div class="pub-subhead tabular-nums">已生成水墨插图（{{ illustrations.length }} / 4 张）</div>
            <div v-if="loadingExtras" class="pub-hint">读取插图素材中…</div>
            <div v-else-if="!illustrations.length" class="pub-empty-gallery">本章暂未绘制概念水墨插图。</div>
            <div v-else class="pub-gallery-grid">
              <button
                v-for="(img, idx) in illustrations"
                :key="img.filename || idx"
                type="button"
                class="pub-img-card"
                @click="openLightbox(fullIllustSrc(img))"
              >
                <img :src="thumbIllustSrc(img)" :alt="img.caption || `插图 ${idx + 1}`" loading="lazy" />
              </button>
            </div>
          </div>
        </div>
      </section>
    </div>

    <!-- 1. 插图大图预览原生对话框 -->
    <Teleport to="body">
      <dialog ref="lightboxRef" class="ms-dialog wide" aria-label="水墨插图预览" @cancel.prevent="closeLightbox" @click.self="closeLightbox">
        <div class="ms-dialog-shell">
          <header class="ms-dialog-head">
            <h2 class="font-serif-tang">水墨插图预览</h2>
            <button type="button" class="tm-dialog-close" aria-label="关闭" @click="closeLightbox">
              <X :size="18" aria-hidden="true" />
            </button>
          </header>
          <div class="ms-dialog-body pub-lb-body">
            <img v-if="lightboxSrc" :src="lightboxSrc" alt="章节插图" class="pub-lb-img" />
          </div>
        </div>
      </dialog>
    </Teleport>

    <!-- 2. 驳回重构修复原生弹窗 -->
    <Teleport to="body">
      <dialog ref="repairDialogRef" class="ms-dialog" aria-label="驳回重构修复" @cancel.prevent="closeRepairModal" @click.self="closeRepairModal">
        <div class="ms-dialog-shell">
          <header class="ms-dialog-head">
            <h2 class="font-serif-tang">驳回重构修复 · {{ formatChapterTitle(activeChapter) }}</h2>
            <button type="button" class="tm-dialog-close" aria-label="关闭" @click="closeRepairModal">
              <X :size="18" aria-hidden="true" />
            </button>
          </header>
          <div class="ms-dialog-body">
            <div class="pub-repair-summary">
              <div class="pub-subhead">本章机审状态摘要</div>
              <p class="pub-repair-summary-text">{{ repairAuditSummary }}</p>
            </div>

            <div class="pub-repair-modes" role="radiogroup" aria-label="重构修复模式">
              <button
                type="button"
                class="pub-repair-mode-btn"
                :class="{ active: repairMode === 'polish' }"
                @click="repairMode = 'polish'"
              >
                <strong>合规脱敏精修 (polish)</strong>
                <small>保留原章剧情主干，精准替换涉敏词与错字</small>
              </button>
              <button
                type="button"
                class="pub-repair-mode-btn"
                :class="{ active: repairMode === 'remake' }"
                @click="repairMode = 'remake'"
              >
                <strong>深度剧情重构 (remake)</strong>
                <small>结合前后章脉络，重写核心冲突与断章钩子</small>
              </button>
            </div>

            <div class="pub-note-label-row">
              <label class="pub-subhead" for="pub-repair-reason">驳回原因与重构要求</label>
              <button type="button" class="pub-mini-copy" @click="fillDetectedIssuesToRepair">
                一键带入机审检出词
              </button>
            </div>
            <textarea
              id="pub-repair-reason"
              v-model="repairReason"
              class="ms-textarea"
              rows="5"
              placeholder="输入平台驳回意见、涉敏词替换要求或剧情修改方向…"
            ></textarea>
          </div>
          <footer class="ms-dialog-foot">
            <button type="button" class="ms-btn" @click="closeRepairModal">取消</button>
            <button type="button" class="ms-btn ms-btn-primary" :disabled="dispatchingAi" @click="submitChapterRepair">
              <Wrench :size="14" aria-hidden="true" />
              <span>{{ dispatchingAi ? "派发中…" : "派发重构修复任务" }}</span>
            </button>
          </footer>
        </div>
      </dialog>
    </Teleport>

    <!-- 3. 油猴自动发布指引弹窗 -->
    <Teleport to="body">
      <dialog ref="guideDialogRef" class="ms-dialog" aria-label="油猴自动发布指引" @cancel.prevent="closeScriptGuide" @click.self="closeScriptGuide">
        <div class="ms-dialog-shell">
          <header class="ms-dialog-head">
            <h2 class="font-serif-tang">网文自动发布助手（油猴脚本指南）</h2>
            <button type="button" class="tm-dialog-close" aria-label="关闭" @click="closeScriptGuide">
              <X :size="18" aria-hidden="true" />
            </button>
          </header>
          <div class="ms-dialog-body">
            <ol class="pub-guide-steps">
              <li>在桌面浏览器安装 <strong>Tampermonkey（篡改猴）</strong> 扩展。</li>
              <li>点击下方「下载 / 安装脚本」链接，或在篡改猴中新建脚本并粘贴源码。</li>
              <li>打开番茄、七猫或书旗作家后台的章节发布页，悬浮助手会自动拉取作品列表与章节包。</li>
              <li>也可在本页点击「复制新书建档档案」或「复制发布 JSON 包」，在作家后台一键秒填。</li>
            </ol>
            <p class="pub-hint">提示：云端模式下脚本已自动嵌入只读 HMAC 派生凭证，不暴露主设备口令。</p>
          </div>
          <footer class="ms-dialog-foot">
            <button type="button" class="ms-btn" :disabled="copyingScript" @click="copyScriptSource">
              <Copy :size="14" aria-hidden="true" />
              <span>{{ copyingScript ? "读取中…" : "复制脚本源码" }}</span>
            </button>
            <a :href="userscriptHref" target="_blank" rel="noopener" class="ms-btn ms-btn-primary pub-link-btn">
              <Download :size="14" aria-hidden="true" />
              <span>安装 / 下载脚本</span>
            </a>
          </footer>
        </div>
      </dialog>
    </Teleport>
  </section>
</template>

<script setup>
import {
  Bot,
  CheckCircle2,
  ClipboardList,
  Copy,
  Download,
  FileCode2,
  ImagePlus,
  MessageSquarePlus,
  PackageCheck,
  RefreshCw,
  Save,
  Sparkles,
  Wand2,
  Wrench,
  X
} from "lucide-vue-next";
import { computed, onBeforeUnmount, reactive, ref, watch } from "vue";
import {
  fanqieScriptUrl,
  fetchFanqiePackage,
  fetchNovelSynopsis,
  formatApiError,
  illustrationUrl,
  illustrationsZipUrl,
  novelApiFetch,
  tomatoZipUrl
} from "../utils/api.js";
import { createLatestRequest } from "../utils/latestRequest.js";
import {
  analyzeChapterText,
  buildHighlightedSegments,
  formatBookArchiveText,
  formatChapterTitle,
  formatPlatformPublish,
  getChapterKey
} from "../utils/novelLibrary.js";
import ThemeChoice from "./ThemeChoice.vue";

const props = defineProps({
  bookId: { type: String, required: true },
  bookTitle: { type: String, default: "" },
  chapters: { type: Array, default: () => [] },
  engines: { type: Array, default: () => [] },
  defaultEngine: { type: String, default: "deepseek" }
});

const emit = defineEmits(["chapter-updated", "task-dispatched", "toast"]);

const platforms = [
  { id: "tomato", label: "番茄小说" },
  { id: "qimao", label: "七猫小说" },
  { id: "shuqi", label: "书旗小说" }
];

const issueFilterOptions = [
  { id: "all", label: "全部" },
  { id: "danger", label: "高危风控" },
  { id: "typo", label: "错别字" },
  { id: "punct", label: "标点排版" },
  { id: "length", label: "篇幅字数" }
];

const targetRelPath = ref("");
const platform = ref("tomato");
const issueFilter = ref("all");
const bodyRef = ref(null);
const lightboxRef = ref(null);
const lightboxSrc = ref("");
const repairDialogRef = ref(null);
const guideDialogRef = ref(null);

const loadingAudit = ref(false);
const fixing = ref(false);
const savingCleaned = ref(false);
const dispatchingAi = ref(false);
const copyingArchive = ref(false);
const copyingPackage = ref(false);
const copyingScript = ref(false);
const auditData = ref(null);
const cleanedText = ref("");

const repairMode = ref("polish");
const repairReason = ref("");

const loadingExtras = ref(false);
const savingExtras = ref(false);
const confirmingExtras = ref(false);
const illustCount = ref(2);
const extrasMeta = ref(null);
const extrasForm = reactive({ author_note: "", commentsText: "" });

const auditReq = createLatestRequest({ onLoadingChange: (v) => (loadingAudit.value = v) });
const extrasReq = createLatestRequest({ onLoadingChange: (v) => (loadingExtras.value = v) });

const chapterChoices = computed(() =>
  (props.chapters || []).map((c) => ({
    value: getChapterKey(c),
    label: formatChapterTitle(c),
    detail: c.volume || ""
  }))
);

const activeChapter = computed(
  () => (props.chapters || []).find((c) => getChapterKey(c) === targetRelPath.value) || null
);

// 保持真实 HTTP GET URL，绝不使用 blob:
const exportZipHref = computed(() => tomatoZipUrl(props.bookId));
const userscriptHref = computed(() => fanqieScriptUrl());
const illustZipHref = computed(() => illustrationsZipUrl(props.bookId, targetRelPath.value));

const rawTitle = computed(() => auditData.value?.title || formatChapterTitle(activeChapter.value));

const platformPreview = computed(() =>
  formatPlatformPublish(platform.value, rawTitle.value, cleanedText.value)
);

const displayTitle = computed(() => {
  if (platform.value === "qimao" && auditData.value?.pure_title) return auditData.value.pure_title;
  return platformPreview.value.title;
});

const qimaoTitleLen = computed(() => {
  if (typeof auditData.value?.qimao_title_len === "number") return auditData.value.qimao_title_len;
  return platformPreview.value.pureTitleLength;
});

const qimaoTitleOk = computed(() => {
  if (typeof auditData.value?.qimao_title_ok === "boolean") return auditData.value.qimao_title_ok;
  return platformPreview.value.titleValid;
});

const auditScore = computed(() => auditData.value?.audit?.score ?? 100);

const auditMetrics = computed(() => {
  const local = analyzeChapterText(cleanedText.value);
  return {
    wordCount: auditData.value?.word_count ?? local.netChars,
    paragraphCount: auditData.value?.paragraph_count ?? local.paragraphs,
    dialogueRatio: auditData.value?.dialogue_ratio ?? local.dialogueRatio,
    readMinutes: auditData.value?.read_minutes ?? local.estReadMinutes
  };
});

const issues = computed(() => {
  if (Array.isArray(auditData.value?.issues)) return auditData.value.issues;
  if (Array.isArray(auditData.value?.audit?.issues)) return auditData.value.audit.issues;
  return [];
});

function matchIssueFilter(iss, filterId) {
  if (filterId === "all") return true;
  const cat = String(iss?.category || "").toLowerCase();
  const type = String(iss?.type || "").toLowerCase();
  const sev = String(iss?.severity || iss?.level || "").toLowerCase();
  if (filterId === "danger") {
    return cat === "danger" || cat === "warn" || sev === "danger" || sev === "high" || type.startsWith("sensitive");
  }
  if (filterId === "typo") {
    return cat === "typo" || type === "typo";
  }
  if (filterId === "punct") {
    return cat === "punct" || type === "punctuation" || type === "layout";
  }
  if (filterId === "length") {
    return cat === "length" || cat === "title" || type === "word_count" || type === "qimao_title";
  }
  return true;
}

function categoryLabel(iss) {
  const cat = String(iss?.category || "");
  return (
    {
      danger: "高危风控",
      warn: "违规警告",
      typo: "错别字",
      punct: "标点排版",
      length: "篇幅字数",
      title: "七猫标题"
    }[cat] || "机审提示"
  );
}

const filteredIssues = computed(() => issues.value.filter((iss) => matchIssueFilter(iss, issueFilter.value)));

function issueCountByFilter(filterId) {
  if (filterId === "all") return issues.value.length;
  return issues.value.filter((iss) => matchIssueFilter(iss, filterId)).length;
}

const markedSegments = computed(() => buildHighlightedSegments(cleanedText.value, filteredIssues.value));

const repairAuditSummary = computed(() => {
  const list = issues.value;
  if (!list.length) {
    return "当前章节机审零缺陷；若因剧情或编辑意见需返工精修，可直接选择重构模式并输入修改要求。";
  }
  const dangers = list.filter((i) => matchIssueFilter(i, "danger"));
  const typos = list.filter((i) => matchIssueFilter(i, "typo"));
  const parts = [];
  if (dangers.length) parts.push(`高危/风控 ${dangers.length} 处（${dangers.map((d) => `「${d.word || d.wrong}」`).join("、")}）`);
  if (typos.length) parts.push(`错别字 ${typos.length} 处`);
  const rest = list.length - dangers.length - typos.length;
  if (rest > 0) parts.push(`标点/字数等 ${rest} 项`);
  return parts.join(" · ");
});

const illustrations = computed(() => {
  const list = extrasMeta.value?.illustrations;
  return Array.isArray(list) ? list.slice(0, 4) : [];
});

function thumbIllustSrc(img) {
  return illustrationUrl(props.bookId, targetRelPath.value, img.thumbnail_filename || img.filename);
}

function fullIllustSrc(img) {
  return illustrationUrl(props.bookId, targetRelPath.value, img.filename);
}

async function runAudit() {
  const targetBook = props.bookId;
  const relPath = targetRelPath.value;
  if (!targetBook || !relPath) return;
  return auditReq.run(async (ctx) => {
    try {
      const res = await novelApiFetch(
        `/tomato_clean?book=${encodeURIComponent(targetBook)}&rel_path=${encodeURIComponent(relPath)}&platform=${encodeURIComponent(platform.value)}`,
        { signal: ctx.signal }
      );
      if (!ctx.isCurrent() || props.bookId !== targetBook || targetRelPath.value !== relPath) return;
      if (res.ok) {
        const data = await res.json().catch(() => ({}));
        if (!ctx.isCurrent()) return;
        auditData.value = data;
        cleanedText.value = typeof data.content === "string" ? data.content : "";
      }
    } catch {}
  });
}

async function loadExtras() {
  const targetBook = props.bookId;
  const relPath = targetRelPath.value;
  extrasMeta.value = null;
  extrasForm.author_note = "";
  extrasForm.commentsText = "";
  if (!targetBook || !relPath) return;
  return extrasReq.run(async (ctx) => {
    try {
      const res = await novelApiFetch(
        `/chapter_extras?book=${encodeURIComponent(targetBook)}&rel_path=${encodeURIComponent(relPath)}`,
        { signal: ctx.signal }
      );
      if (!ctx.isCurrent() || props.bookId !== targetBook || targetRelPath.value !== relPath) return;
      if (res.ok) {
        const data = await res.json().catch(() => ({}));
        if (!ctx.isCurrent()) return;
        const meta = data.meta || data;
        extrasMeta.value = meta;
        extrasForm.author_note = meta.author_note || "";
        extrasForm.commentsText = Array.isArray(meta.chapter_comments) ? meta.chapter_comments.join("\n") : "";
      }
    } catch {}
  });
}

async function reloadTargetChapter() {
  await Promise.all([runAudit(), loadExtras()]);
}

function switchPlatform(pfId) {
  platform.value = pfId;
  runAudit();
}

async function runAutoFix(wrongWord, correctWord) {
  if (fixing.value || loadingAudit.value || !targetRelPath.value) return;
  const targetBook = props.bookId;
  const relPath = targetRelPath.value;
  const snapshot = cleanedText.value;
  fixing.value = true;
  try {
    const body = {
      book: targetBook,
      rel_path: relPath,
      file: activeChapter.value?.filename || relPath.split("/").pop(),
      content: snapshot,
      save: true
    };
    if (wrongWord && correctWord) {
      body.wrong_word = wrongWord;
      body.correct_word = correctWord;
    }
    const res = await novelApiFetch("/tomato_autofix", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body)
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data?.ok === false) {
      emit("toast", formatApiError(res, data, "修复并保存失败"));
      return;
    }
    if (props.bookId === targetBook && targetRelPath.value === relPath) {
      auditData.value = { ...(auditData.value || {}), ...data };
      if (typeof data.content === "string") cleanedText.value = data.content;
    }
    emit("chapter-updated", { relPath, content: data.content, audit: data.audit });
    emit(
      "toast",
      wrongWord
        ? `已将「${wrongWord}」修正为「${correctWord}」`
        : `已一键修复 ${data.replaced_count ?? 0} 处并写盘保存`
    );
  } catch {
    emit("toast", "网络异常，未能保存修复结果");
  } finally {
    fixing.value = false;
  }
}

async function saveTweakedContent() {
  if (savingCleaned.value || loadingAudit.value || !targetRelPath.value) return;
  const targetBook = props.bookId;
  const relPath = targetRelPath.value;
  const snapshot = cleanedText.value;
  savingCleaned.value = true;
  try {
    const res = await novelApiFetch("/save_chapter", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        book: targetBook,
        rel_path: relPath,
        file: activeChapter.value?.filename || relPath.split("/").pop(),
        content: snapshot,
        source: "publish_edit",
        note: "智审工作台微调写盘"
      })
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data?.ok === false) {
      emit("toast", formatApiError(res, data, "保存微调正文失败"));
      return;
    }
    emit("chapter-updated", { relPath, content: snapshot, audit: data.audit });
    emit("toast", "微调正文已直接写盘保存");
    await runAudit();
  } catch {
    emit("toast", "网络异常，未能保存微调正文");
  } finally {
    savingCleaned.value = false;
  }
}

async function dispatchAiPolish() {
  if (dispatchingAi.value || !targetRelPath.value) return;
  dispatchingAi.value = true;
  try {
    const res = await novelApiFetch("/tasks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        book_id: props.bookId,
        workflow: "polish",
        engine: props.defaultEngine || "deepseek",
        target_rel_path: targetRelPath.value,
        prompt: `针对 ${platformPreview.value.label} 审核规范，对本章进行错别字纠偏、敏感风险规避与节奏精修。`
      })
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data?.ok === false) {
      emit("toast", formatDispatchFailure(res, data, "AI 精修派发失败"));
      return;
    }
    emit("task-dispatched", data.task || { task_id: data.task_id });
    emit("toast", "已派发 AI 深度精修回炉任务");
  } catch {
    emit("toast", "网络异常，任务派发失败");
  } finally {
    dispatchingAi.value = false;
  }
}

function openRepairModal() {
  if (!targetRelPath.value) return;
  if (!repairReason.value.trim()) {
    fillDetectedIssuesToRepair(true);
  }
  if (repairDialogRef.value && !repairDialogRef.value.open) {
    repairDialogRef.value.showModal();
  }
}

function closeRepairModal() {
  if (repairDialogRef.value?.open) repairDialogRef.value.close();
}

function fillDetectedIssuesToRepair(silent = false) {
  const list = issues.value;
  if (!list.length) {
    repairReason.value = "请结合前后章剧情脉络对本章进行深度精修重构，强化对白张力、节奏紧凑度与章末断章悬念。";
    if (!silent) emit("toast", "已填入默认精修重构建议");
    return;
  }
  const dangers = list.filter((i) => matchIssueFilter(i, "danger"));
  const typos = list.filter((i) => matchIssueFilter(i, "typo"));
  const others = list.filter((i) => !matchIssueFilter(i, "danger") && !matchIssueFilter(i, "typo"));
  const parts = [];
  if (dangers.length) {
    parts.push(
      "【高危风控脱敏】\n" +
        dangers.map((d) => `- 原词「${d.word || d.wrong}」：${d.msg || d.suggestion || "请替换为合规委婉表达"}`).join("\n")
    );
  }
  if (typos.length) {
    parts.push(
      "【错别字规范修正】\n" +
        typos.map((t) => `- 原词「${t.word || t.wrong}」建议替换为「${t.correct || t.replacement || ""}」`).join("\n")
    );
  }
  if (others.length) {
    parts.push("【排版与篇幅优化】\n" + others.map((o) => `- ${o.msg || o.suggestion || o.word}`).join("\n"));
  }
  parts.push("【整体要求】保留主线冲突与关键爽点，确保符合番茄短段落阅读规范与中文全角标点。");
  repairReason.value = parts.join("\n\n");
  if (!silent) emit("toast", "已带入机审检出词至重构要求框");
}

async function submitChapterRepair() {
  if (dispatchingAi.value || !targetRelPath.value) return;
  const reason = repairReason.value.trim();
  if (!reason) {
    emit("toast", "请输入驳回原因或重构要求");
    return;
  }
  dispatchingAi.value = true;
  try {
    const res = await novelApiFetch("/tasks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        book_id: props.bookId,
        workflow: "repair_chapter",
        engine: props.defaultEngine || "deepseek",
        target_rel_path: targetRelPath.value,
        prompt: reason,
        params: {
          repair_mode: repairMode.value,
          rejection_reason: reason,
          audit_issues: issues.value
        }
      })
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data?.ok === false) {
      emit("toast", formatDispatchFailure(res, data, "驳回重构任务派发失败"));
      return;
    }
    closeRepairModal();
    emit("task-dispatched", data.task || { task_id: data.task_id });
    emit("toast", repairMode.value === "remake" ? "已派发深度剧情重构任务" : "已派发合规脱敏精修任务");
  } catch {
    emit("toast", "网络异常，任务派发失败");
  } finally {
    dispatchingAi.value = false;
  }
}

async function copyBookArchive() {
  if (copyingArchive.value || !props.bookId) return;
  copyingArchive.value = true;
  try {
    const synopsis = await fetchNovelSynopsis(props.bookId);
    const formatted = formatBookArchiveText(synopsis);
    await copyText(formatted, "新书建档档案", true);
  } catch (err) {
    emit("toast", err?.message || "读取新书建档档案失败");
  } finally {
    copyingArchive.value = false;
  }
}

async function copyPublishPackage() {
  if (copyingPackage.value || !props.bookId || !targetRelPath.value) return;
  copyingPackage.value = true;
  try {
    const pkg = await fetchFanqiePackage(props.bookId, targetRelPath.value);
    await copyText(JSON.stringify(pkg, null, 2), "发布 JSON 数据包", true);
  } catch (err) {
    emit("toast", err?.message || "获取发布数据包失败");
  } finally {
    copyingPackage.value = false;
  }
}

function openScriptGuide() {
  if (guideDialogRef.value && !guideDialogRef.value.open) guideDialogRef.value.showModal();
}

function closeScriptGuide() {
  if (guideDialogRef.value?.open) guideDialogRef.value.close();
}

async function copyScriptSource() {
  if (copyingScript.value) return;
  copyingScript.value = true;
  try {
    const resp = await fetch(userscriptHref.value, { credentials: "include" });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const code = await resp.text();
    await copyText(code, "油猴脚本源码", true);
  } catch (err) {
    emit("toast", err?.message || "获取油猴脚本源码失败");
  } finally {
    copyingScript.value = false;
  }
}

async function dispatchNotesOnlyTask() {
  if (dispatchingAi.value || !targetRelPath.value) return;
  dispatchingAi.value = true;
  try {
    const res = await novelApiFetch("/tasks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        book_id: props.bookId,
        workflow: "extras",
        engine: props.defaultEngine || "deepseek",
        target_rel_path: targetRelPath.value,
        params: { notes_only: true }
      })
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data?.ok === false) {
      emit("toast", formatDispatchFailure(res, data, "派发互动文案生成失败"));
      return;
    }
    emit("task-dispatched", data.task || { task_id: data.task_id });
    emit("toast", "已派发 AI 互动文案生成任务");
  } catch {
    emit("toast", "网络异常，未能派发任务");
  } finally {
    dispatchingAi.value = false;
  }
}

function resolveIllustrationEngine() {
  const list = Array.isArray(props.engines) ? props.engines : [];
  const remoteIds = ["antigravity", "codex"];
  if (!list.length) {
    return remoteIds.includes(props.defaultEngine) ? props.defaultEngine : "antigravity";
  }
  const preferred = list.find(
    (e) => e?.id === props.defaultEngine && remoteIds.includes(e.id) && e.available !== false
  );
  if (preferred) return preferred.id;
  const online = list.find((e) => remoteIds.includes(e?.id) && e.available !== false);
  if (online) return online.id;
  return "";
}

function formatDispatchFailure(res, data, fallback) {
  const base = formatApiError(res, data, fallback);
  if (data?.conflict && Array.isArray(data?.conflicts) && data.conflicts.length) {
    const names = data.conflicts.map((c) => c?.file || c?.kind || String(c)).join("、");
    return `${base}（冲突文件：${names}）`;
  }
  return base;
}

async function dispatchIllustTask() {
  if (dispatchingAi.value || !targetRelPath.value) return;
  const illuEngine = resolveIllustrationEngine();
  if (!illuEngine) {
    emit(
      "toast",
      "AI 绘制插图需使用 Antigravity 或 Codex，当前电脑端离线或引擎未就绪，请先打开电脑端并连接桥接。"
    );
    return;
  }
  dispatchingAi.value = true;
  try {
    const res = await novelApiFetch("/tasks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        book_id: props.bookId,
        workflow: "extras",
        engine: illuEngine,
        target_rel_path: targetRelPath.value,
        params: { image_count: illustCount.value }
      })
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data?.ok === false) {
      emit("toast", formatDispatchFailure(res, data, "派发插图绘制任务失败"));
      return;
    }
    emit("task-dispatched", data.task || { task_id: data.task_id });
    emit("toast", `已派发 ${illustCount.value} 张水墨插图绘制任务`);
  } catch {
    emit("toast", "网络异常，未能派发插图任务");
  } finally {
    dispatchingAi.value = false;
  }
}

async function saveExtrasNotes() {
  if (savingExtras.value || loadingExtras.value || !targetRelPath.value) return;
  savingExtras.value = true;
  try {
    const comments = extrasForm.commentsText
      .split("\n")
      .map((s) => s.trim())
      .filter(Boolean);
    const res = await novelApiFetch("/save_chapter_notes", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        book: props.bookId,
        rel_path: targetRelPath.value,
        file: activeChapter.value?.filename || targetRelPath.value.split("/").pop(),
        author_note: extrasForm.author_note,
        chapter_comments: comments
      })
    });
    const data = await res.json().catch(() => ({}));
    if (res.ok && data?.ok !== false) emit("toast", "作者有话说与章评已保存");
    else emit("toast", formatApiError(res, data, "保存互动文案失败"));
  } catch {
    emit("toast", "网络异常，未能保存互动文案");
  } finally {
    savingExtras.value = false;
  }
}

async function confirmExtras() {
  if (confirmingExtras.value || !targetRelPath.value) return;
  confirmingExtras.value = true;
  try {
    const res = await novelApiFetch("/confirm_chapter_extras", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        book: props.bookId,
        rel_path: targetRelPath.value,
        file: activeChapter.value?.filename || targetRelPath.value.split("/").pop()
      })
    });
    const data = await res.json().catch(() => ({}));
    if (res.ok && data?.ok !== false) emit("toast", "本章互动文案与插图已确认可发布");
    else emit("toast", formatApiError(res, data, "确认失败"));
  } catch {
    emit("toast", "网络异常，确认失败");
  } finally {
    confirmingExtras.value = false;
  }
}

function selectRangeInEditor(start, end) {
  const el = bodyRef.value;
  if (!el || start < 0) return;
  el.focus();
  try {
    el.setSelectionRange(start, Math.max(start, end));
  } catch {}
}

function focusIssue(iss) {
  if (Number.isInteger(iss?.start) && iss.start >= 0 && iss.end > iss.start) {
    selectRangeInEditor(iss.start, iss.end);
    return;
  }
  const w = String(iss?.word || iss?.wrong || "").trim();
  if (!w) return;
  const idx = cleanedText.value.indexOf(w);
  if (idx >= 0) selectRangeInEditor(idx, idx + w.length);
}

async function copyText(str, label, rawLabel = false) {
  if (!str) {
    emit("toast", `${label}为空，无需复制`);
    return;
  }
  try {
    await navigator.clipboard?.writeText(str);
    emit("toast", rawLabel ? `已复制${label}` : `已复制${platformPreview.value.label}${label}`);
  } catch {
    emit("toast", "剪贴板写入受限，请手动选中复制");
  }
}

function openLightbox(src) {
  lightboxSrc.value = src;
  if (lightboxRef.value && !lightboxRef.value.open) lightboxRef.value.showModal();
}

function closeLightbox() {
  if (lightboxRef.value?.open) lightboxRef.value.close();
  lightboxSrc.value = "";
}

watch(
  () => [props.bookId, props.chapters?.length],
  () => {
    if (!props.chapters?.length) {
      targetRelPath.value = "";
      auditData.value = null;
      cleanedText.value = "";
      return;
    }
    const exists = props.chapters.some((c) => getChapterKey(c) === targetRelPath.value);
    if (!exists) {
      targetRelPath.value = getChapterKey(props.chapters[props.chapters.length - 1]);
    }
    reloadTargetChapter();
  },
  { immediate: true }
);

onBeforeUnmount(() => {
  auditReq.invalidate();
  extrasReq.invalidate();
});

defineExpose({
  exportZipHref,
  userscriptHref,
  platform,
  qimaoTitleOk,
  qimaoTitleLen
});
</script>

<style scoped>
.publish-panel {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  gap: 12px;
}

.pub-toolbar {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
}
.pub-pick-group,
.pub-export-group {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  min-width: 0;
}
.pub-chap-picker {
  width: min(260px, 60vw);
}
.pub-chap-picker :deep(.tm-choice-trigger) {
  min-height: 36px;
  padding: 5px 10px;
  font-size: 13px;
}
.pub-platforms {
  display: inline-flex;
  gap: 4px;
  padding: 3px;
  border-radius: 999px;
  background: var(--bg-card);
  border: 0;
}
.pub-pf-btn {
  min-height: 32px;
  padding: 4px 12px;
  border-radius: 999px;
  border: 0;
  background: transparent;
  color: var(--text-secondary);
  font: inherit;
  font-size: 12.5px;
  cursor: pointer;
}
.pub-pf-btn.active {
  background: var(--accent-soft);
  color: var(--accent);
  font-weight: 700;
}
.pub-link-btn {
  text-decoration: none;
}

.pub-scroll-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 16px;
  padding-right: 4px;
}
.pub-block {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 16px;
  border-radius: 16px;
  border: 0;
  background: var(--bg-card);
}
.pub-block-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
}
.pub-block-head h4 {
  font-size: 15.5px;
  color: var(--text-main);
}
.pub-hint {
  font-size: 12px;
  color: var(--text-muted);
}
.pub-metrics {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
  font-size: 12.5px;
  color: var(--text-secondary);
}
.pub-score strong {
  color: var(--accent);
  font-size: 16px;
}
.pub-head-ops {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.pub-title-box {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  padding: 10px 12px;
  border-radius: var(--radius-md);
  background: var(--bg-panel);
  border: 1px solid var(--ink-border);
}
.pub-title-box.invalid {
  border-color: rgba(197, 48, 48, 0.45);
  background: var(--status-danger-bg);
}
.pub-title-left {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  min-width: 0;
}
.pub-tag {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 7px;
  border-radius: 5px;
  background: var(--gold-soft);
  color: var(--gold-bright);
}
.pub-title-text {
  font-size: 14px;
  color: var(--text-main);
  word-break: break-word;
}
.pub-qimao-meter {
  font-size: 12px;
  padding: 2px 8px;
  border-radius: 999px;
}
.pub-qimao-meter.ok {
  color: var(--status-ok);
  background: var(--status-ok-bg);
}
.pub-qimao-meter.bad {
  color: var(--status-danger);
  background: #FAD8D8;
  font-weight: 600;
}
.pub-title-ops {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.pub-warn-list {
  list-style: disc;
  padding-left: 18px;
  font-size: 12.5px;
  color: var(--status-danger);
}
.pub-subhead {
  font-size: 12.5px;
  font-weight: 600;
  color: var(--text-secondary);
}

.pub-issues-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}
.pub-filter-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.pub-filter-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-height: 30px;
  padding: 3px 10px;
  border-radius: 999px;
  border: 1px solid var(--ink-border);
  background: var(--bg-panel);
  color: var(--text-secondary);
  font: inherit;
  font-size: 12px;
  cursor: pointer;
}
.pub-filter-chip.active {
  border-color: rgba(214, 75, 50, 0.42);
  background: var(--accent-soft);
  color: var(--accent);
  font-weight: 600;
}

.pub-issues-wrap {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.pub-issue-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.pub-issue-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 8px;
  border-radius: 8px;
  background: var(--bg-panel);
  border: 1px solid var(--ink-border);
}
.pub-issue-pill.danger,
.pub-issue-pill.error,
.pub-issue-pill.high {
  border-color: rgba(197, 48, 48, 0.35);
  background: var(--status-danger-bg);
}
.pub-issue-jump {
  border: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  font-size: 12px;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
  text-align: left;
}
.pub-issue-cat {
  font-size: 11px;
  padding: 1px 5px;
  border-radius: 4px;
  background: var(--bg-elevated);
  color: var(--text-muted);
  white-space: nowrap;
  flex-shrink: 0;
}
.pub-issue-jump strong {
  color: var(--text-main);
}
.pub-issue-jump span:last-child {
  color: var(--text-secondary);
}
.pub-fix-one {
  border: 1px solid rgba(214, 75, 50, 0.35);
  border-radius: 6px;
  background: var(--accent-soft);
  color: var(--accent);
  font: inherit;
  font-size: 11.5px;
  font-weight: 600;
  padding: 2px 8px;
  white-space: nowrap;
  flex-shrink: 0;
  cursor: pointer;
}
.pub-fix-one:hover:not(:disabled) {
  background: var(--accent);
  color: #FFFFFF;
}
.pub-ok-note {
  font-size: 13px;
  color: var(--status-ok);
  font-weight: 500;
}

.pub-dual-preview {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
.pub-mark-pane,
.pub-edit-pane {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}
.pub-mark-box {
  height: 280px;
  overflow-y: auto;
  padding: 12px;
  border-radius: var(--radius-md);
  background: var(--bg-panel);
  border: 1px solid var(--ink-border);
  font-size: 13.5px;
  line-height: 1.85;
  white-space: pre-wrap;
  color: var(--text-main);
}
.pub-mark {
  cursor: pointer;
  padding: 0 3px;
  border-radius: 4px;
  background: #FEF3C7;
  color: #78350F;
  border-bottom: 1.5px solid #D97706;
}
.pub-mark.danger,
.pub-mark.error,
.pub-mark.high {
  background: #FAD8D8;
  color: #8A1C1C;
  border-bottom-color: #C53030;
}
.pub-body-area {
  height: 280px;
  resize: none;
}

.pub-count-pills {
  display: inline-flex;
  gap: 4px;
}
.pub-num-pill {
  min-height: 32px;
  padding: 4px 9px;
  border-radius: 7px;
  border: 1px solid var(--ink-border);
  background: var(--bg-panel);
  color: var(--text-secondary);
  font: inherit;
  font-size: 12px;
  cursor: pointer;
}
.pub-num-pill.active {
  border-color: var(--gold);
  background: var(--gold-soft);
  color: var(--gold-bright);
  font-weight: 600;
}

.pub-extras-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 16px;
}
.pub-notes-col,
.pub-gallery-col {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}
.pub-note-label-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.pub-mini-copy {
  border: 1px solid var(--ink-border);
  background: var(--bg-panel);
  color: var(--text-secondary);
  border-radius: 6px;
  padding: 2px 8px;
  font: inherit;
  font-size: 11.5px;
  cursor: pointer;
}
.pub-mini-copy:hover {
  border-color: var(--gold);
  color: var(--text-main);
}
.pub-notes-ops {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
.pub-empty-gallery {
  padding: 28px 12px;
  border-radius: var(--radius-md);
  border: 1px dashed var(--border-strong);
  background: var(--bg-panel);
  text-align: center;
  font-size: 13px;
  color: var(--text-muted);
}
.pub-gallery-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}
.pub-img-card {
  padding: 0;
  border: 1px solid var(--ink-border);
  border-radius: 8px;
  overflow: hidden;
  background: var(--bg-panel);
  aspect-ratio: 16 / 9;
  cursor: pointer;
}
.pub-img-card img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}
.pub-lb-body {
  align-items: center;
}
.pub-lb-img {
  max-width: 100%;
  max-height: 70dvh;
  object-fit: contain;
  border-radius: 8px;
}
.pub-state {
  padding: 24px 12px;
  text-align: center;
  font-size: 13px;
  color: var(--text-muted);
}

.pub-repair-summary {
  padding: 10px 12px;
  border-radius: var(--radius-md);
  background: var(--bg-panel);
  border: 1px solid var(--ink-border);
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.pub-repair-summary-text {
  font-size: 12.5px;
  line-height: 1.6;
  color: var(--text-secondary);
}
.pub-repair-modes {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}
.pub-repair-mode-btn {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 10px 12px;
  border-radius: var(--radius-md);
  border: 1px solid var(--ink-border);
  background: var(--bg-panel);
  color: var(--text-secondary);
  font: inherit;
  text-align: left;
  cursor: pointer;
}
.pub-repair-mode-btn strong {
  font-size: 13px;
  color: var(--text-main);
}
.pub-repair-mode-btn small {
  font-size: 11.5px;
  color: var(--text-muted);
}
.pub-repair-mode-btn.active {
  border-color: var(--accent);
  background: var(--accent-soft);
}
.pub-repair-mode-btn.active strong {
  color: var(--accent);
}
.pub-guide-steps {
  margin: 0;
  padding-left: 20px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  font-size: 13.5px;
  line-height: 1.65;
  color: var(--text-main);
}

@media (max-width: 900px) {
  .pub-dual-preview,
  .pub-extras-grid,
  .pub-repair-modes {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 768px) {
  .publish-panel {
    height: auto;
    overflow: visible;
    padding-right: 0;
  }
  .pub-scroll-body {
    flex: none;
    overflow: visible;
    padding-right: 0;
  }
  .pub-chap-picker {
    width: 100%;
  }
  .pub-chap-picker :deep(.tm-choice-trigger) {
    min-height: 44px;
    padding: 8px 12px;
    font-size: 16px;
  }
  .pub-pf-btn,
  .pub-num-pill {
    min-height: 44px;
    padding: 6px 12px;
  }
  .pub-filter-chip {
    min-height: 38px;
    padding: 5px 12px;
  }
  .pub-issue-pill {
    flex-wrap: wrap;
    gap: 6px;
    align-items: center;
    max-width: 100%;
  }
  .pub-issue-jump {
    flex-wrap: wrap;
    min-width: 0;
    max-width: 100%;
  }
  .pub-fix-one {
    min-height: 36px;
    padding: 4px 10px;
  }
  .pub-title-box {
    border: 0;
    border-top: 1px solid var(--ink-border);
    border-radius: 8px;
    padding: 10px 8px;
  }
  .pub-mark-box {
    height: auto;
    max-height: none;
    overflow: visible;
  }
}
</style>
