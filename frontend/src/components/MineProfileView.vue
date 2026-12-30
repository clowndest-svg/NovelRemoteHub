<template>
  <div class="mine-view">
    <div class="mine-scroll">
      <!-- 番茄小说「我的」个人书房名片与统计卡 -->
      <section class="mine-profile-card">
        <div class="mine-user-row">
          <div class="mine-avatar" aria-hidden="true">墨</div>
          <div class="mine-user-copy">
            <h1>墨枢书阁</h1>
            <div class="mine-badges">
              <span class="mine-badge" :class="{ online: isOnline }">
                <span class="mine-dot" aria-hidden="true"></span>
                <span>{{ connectionLabel }} · {{ isCloud ? "云端同步" : "本地桌面" }}</span>
              </span>
            </div>
          </div>
          <button
            type="button"
            class="mine-gear-btn"
            aria-label="打开全局设置"
            @click="emit('open-settings', '')"
          >
            <Settings :size="20" aria-hidden="true" />
          </button>
        </div>

        <div class="mine-stats tabular-nums">
          <div class="mine-stat">
            <strong>{{ shelfCount }}</strong>
            <span>书架藏书</span>
          </div>
          <div class="mine-stat-div" aria-hidden="true"></div>
          <div class="mine-stat">
            <strong>{{ totalChapters }}</strong>
            <span>总章节</span>
          </div>
          <div class="mine-stat-div" aria-hidden="true"></div>
          <div class="mine-stat">
            <strong>{{ formatWordCount(totalWords) }}</strong>
            <span>总字数</span>
          </div>
        </div>
      </section>

      <!-- 分组 1：AI 引擎与创作偏好 -->
      <section class="mine-group" aria-label="创作与引擎配置">
        <button type="button" class="mine-row" @click="emit('open-settings', 'bridge')">
          <span class="mine-row-ico info"><Laptop :size="18" aria-hidden="true" /></span>
          <span class="mine-row-main">
            <strong>{{ isCloud ? "电脑端远程引擎桥接" : "云端远程遥控桥接" }}</strong>
            <small>{{ bridgeSubtitle }}</small>
          </span>
          <span class="mine-row-tag" :class="bridgeTagClass">
            {{ bridgeTagText }}
          </span>
          <ChevronRight :size="17" class="mine-chevron" aria-hidden="true" />
        </button>

        <button type="button" class="mine-row" @click="emit('open-settings', 'deepseek')">
          <span class="mine-row-ico orange"><Sparkles :size="18" aria-hidden="true" /></span>
          <span class="mine-row-main">
            <strong>DeepSeek 官方直连 API</strong>
            <small>{{ deepseekSubtitle }}</small>
          </span>
          <span class="mine-row-tag" :class="{ ok: deepseekReady, warn: !deepseekReady }">
            {{ deepseekReady ? "已就绪" : "去配置" }}
          </span>
          <ChevronRight :size="17" class="mine-chevron" aria-hidden="true" />
        </button>

        <button type="button" class="mine-row" @click="emit('open-settings', '')">
          <span class="mine-row-ico blue"><SlidersHorizontal :size="18" aria-hidden="true" /></span>
          <span class="mine-row-main">
            <strong>全局设置与自动连更</strong>
            <small>默认引擎、思考深度、定时追更巡检</small>
          </span>
          <ChevronRight :size="17" class="mine-chevron" aria-hidden="true" />
        </button>

        <button type="button" class="mine-row" @click="emit('open-guide', 'million')">
          <span class="mine-row-ico gold"><Compass :size="18" aria-hidden="true" /></span>
          <span class="mine-row-main">
            <strong>新书构思与创作 SOP 指南</strong>
            <small>百万长篇 / 中短篇精品 / 爆款短故事方法论</small>
          </span>
          <ChevronRight :size="17" class="mine-chevron" aria-hidden="true" />
        </button>
      </section>

      <!-- 分组 2：数据维护与版本更新 -->
      <section class="mine-group" aria-label="数据与软件更新">
        <button type="button" class="mine-row" @click="emit('open-trash')">
          <span class="mine-row-ico red"><Trash2 :size="18" aria-hidden="true" /></span>
          <span class="mine-row-main">
            <strong>回收站与误删恢复</strong>
            <small>找回软删除的作品与章节正文</small>
          </span>
          <ChevronRight :size="17" class="mine-chevron" aria-hidden="true" />
        </button>

        <button type="button" class="mine-row" @click="onUpdateClick">
          <span class="mine-row-ico green"><Download :size="18" aria-hidden="true" /></span>
          <span class="mine-row-main">
            <strong>软件版本与在线更新</strong>
            <small>{{ updateSubtitle }}</small>
          </span>
          <span v-if="hasNewUpdate" class="mine-row-tag warn">发现新版</span>
          <span v-else class="mine-row-ver tabular-nums">v{{ currentVersion }}</span>
          <ChevronRight :size="17" class="mine-chevron" aria-hidden="true" />
        </button>
      </section>

      <footer class="mine-footer">
        <p>墨枢书阁 · 个人纯小说阅读与本地多引擎 AI 创作空间</p>
      </footer>
    </div>
  </div>
</template>

<script setup>
import {
  ChevronRight,
  Compass,
  Download,
  Laptop,
  Settings,
  SlidersHorizontal,
  Sparkles,
  Trash2
} from "lucide-vue-next";
import { computed } from "vue";
import { formatWordCount } from "../utils/novelLibrary.js";

const props = defineProps({
  books: { type: Array, default: () => [] },
  engines: { type: Array, default: () => [] },
  isOnline: { type: Boolean, default: true },
  isCloud: { type: Boolean, default: false },
  bridge: { type: Object, default: null },
  connectionLabel: { type: String, default: "服务在线" },
  updateState: { type: Object, default: () => ({}) }
});

const emit = defineEmits(["open-settings", "open-trash", "open-guide", "open-update", "check-update"]);

const shelfCount = computed(() => (props.books || []).filter((b) => b?.in_bookshelf).length);
const totalChapters = computed(() =>
  (props.books || []).reduce((acc, b) => acc + (Number(b?.chapter_count) || 0), 0)
);
const totalWords = computed(() =>
  (props.books || []).reduce((acc, b) => acc + (Number(b?.word_count) || 0), 0)
);

const deepseekEngine = computed(() => (props.engines || []).find((e) => e?.id === "deepseek") || null);
const deepseekReady = computed(() => Boolean(deepseekEngine.value && deepseekEngine.value.available !== false));
const deepseekSubtitle = computed(() =>
  deepseekReady.value ? "云端与手机端已连通" : "填入 API Key 开启手机端 AI 创作"
);

const bridgeOnline = computed(() =>
  props.isCloud
    ? Boolean(props.bridge?.online) || (props.engines || []).some((e) => e?.id !== "deepseek" && e?.available !== false)
    : Boolean(props.bridge?.connected)
);
const bridgeTagClass = computed(() => (bridgeOnline.value ? "ok" : "warn"));
const bridgeTagText = computed(() => {
  if (props.isCloud) {
    if (bridgeOnline.value) return "在线";
    if (props.bridge?.paired) return "离线";
    return "去配对";
  }
  return bridgeOnline.value ? "已连接" : "去配对";
});
const bridgeSubtitle = computed(() => {
  if (props.isCloud) {
    if (bridgeOnline.value) return `已连接：${props.bridge?.desktop_name || "Windows 电脑"}`;
    if (props.bridge?.paired) return "已配对，等待电脑端开启墨枢书阁";
    return "配对 Windows 电脑以遥控 Antigravity / Codex";
  }
  return bridgeOnline.value
    ? "已接入云端，支持手机端远程遥控本机引擎"
    : "输入手机配对码接入云端，开放远程遥控";
});

const currentVersion = computed(() => props.updateState?.current_version || "3.3.0");
const hasNewUpdate = computed(() => {
  const st = props.updateState?.status;
  return st === "available" || st === "downloading" || st === "ready";
});
const updateSubtitle = computed(() => {
  if (hasNewUpdate.value && props.updateState?.update?.version) {
    return `发现新版 v${props.updateState.update.version}，点击更新`;
  }
  if (props.isCloud) return "云端实时同步 · 检查客户端新包";
  return "自动解析安装包 · 支持一键升级";
});

function onUpdateClick() {
  if (typeof window !== "undefined" && typeof window.MoShuNative?.checkUpdate === "function") {
    window.MoShuNative.checkUpdate();
    return;
  }
  if (hasNewUpdate.value) emit("open-update");
  else emit("check-update");
}
</script>

<style scoped>
.mine-view {
  height: 100%;
  overflow: hidden;
  background: var(--bg-deep);
}
.mine-scroll {
  height: 100%;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: max(16px, env(safe-area-inset-top, 0px)) clamp(12px, 3vw, 28px) 32px;
  display: flex;
  flex-direction: column;
  gap: 14px;
  width: 100%;
}
.mine-scroll > * {
  width: 100%;
  max-width: 820px;
  margin-inline: auto;
}

.mine-profile-card {
  padding: 18px 16px 16px;
  border-radius: 18px;
  background: linear-gradient(155deg, #FFF4EC 0%, #FFFFFF 55%);
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.mine-user-row {
  display: flex;
  align-items: center;
  gap: 12px;
}
.mine-avatar {
  width: 52px;
  height: 52px;
  border-radius: 16px;
  background: var(--accent-grad);
  color: #FFFFFF;
  font-size: 24px;
  font-weight: 800;
  display: grid;
  place-items: center;
  flex-shrink: 0;
  box-shadow: 0 6px 16px rgba(255, 95, 0, 0.24);
}
.mine-user-copy {
  flex: 1;
  min-width: 0;
}
.mine-user-copy h1 {
  font-size: 19px;
  font-weight: 800;
  color: var(--text-main);
}
.mine-badges {
  margin-top: 5px;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}
.mine-badge {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--bg-elevated);
  color: var(--text-secondary);
  font-size: 11.5px;
  font-weight: 500;
}
.mine-badge.online {
  background: var(--status-ok-bg);
  color: var(--status-ok);
}
.mine-badge.soft {
  background: rgba(255, 95, 0, 0.08);
  color: var(--accent);
}
.mine-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: currentColor;
}
.mine-gear-btn {
  width: 40px;
  height: 40px;
  border: 0;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.85);
  color: var(--text-main);
  display: grid;
  place-items: center;
  cursor: pointer;
}
.mine-gear-btn:hover {
  background: var(--bg-elevated);
}

.mine-stats {
  display: flex;
  align-items: center;
  justify-content: space-around;
  padding-top: 14px;
  border-top: 1px solid rgba(255, 95, 0, 0.1);
}
.mine-stat {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 2px;
}
.mine-stat strong {
  font-size: clamp(15px, 4.2vw, 18px);
  font-weight: 800;
  color: var(--text-main);
  white-space: nowrap;
}
.mine-stat span {
  font-size: 11.5px;
  color: var(--text-muted);
}
.mine-stat-div {
  width: 1px;
  height: 24px;
  background: var(--ink-border);
}

.mine-group {
  border-radius: 16px;
  background: var(--bg-card);
  overflow: hidden;
  display: flex;
  flex-direction: column;
}
.mine-row {
  position: relative;
  display: flex;
  align-items: center;
  gap: 12px;
  width: 100%;
  min-height: 60px;
  padding: 12px 14px;
  border: 0;
  background: transparent;
  color: var(--text-main);
  font: inherit;
  text-align: left;
  cursor: pointer;
  transition: background-color 140ms ease;
}
.mine-row + .mine-row::before {
  content: "";
  position: absolute;
  top: 0;
  left: 62px;
  right: 14px;
  height: 1px;
  background: var(--ink-border);
}
.mine-row:hover {
  background: #FAFBFD;
}
.mine-row:active {
  background: var(--bg-elevated);
}
.mine-row-ico {
  width: 36px;
  height: 36px;
  border-radius: 11px;
  display: grid;
  place-items: center;
  flex-shrink: 0;
}
.mine-row-ico.orange {
  background: #FFF1E6;
  color: #FF5F00;
}
.mine-row-ico.info {
  background: #EAF2FF;
  color: #165DFF;
}
.mine-row-ico.blue {
  background: #EAF2FF;
  color: #165DFF;
}
.mine-row-ico.gold {
  background: #FFF6E0;
  color: #D97706;
}
.mine-row-ico.red {
  background: #FFECEB;
  color: #E53935;
}
.mine-row-ico.green {
  background: #EBF9F1;
  color: #00A854;
}
.mine-row-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.mine-row-main strong {
  font-size: 14.5px;
  font-weight: 600;
  color: var(--text-main);
}
.mine-row-main small {
  font-size: 12px;
  color: var(--text-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.mine-row-tag {
  flex-shrink: 0;
  padding: 3px 9px;
  border-radius: 999px;
  font-size: 11.5px;
  font-weight: 600;
}
.mine-row-tag.ok {
  background: var(--status-ok-bg);
  color: var(--status-ok);
}
.mine-row-tag.warn {
  background: var(--accent-soft);
  color: var(--accent);
}
.mine-row-ver {
  flex-shrink: 0;
  font-size: 12.5px;
  color: var(--text-muted);
}
.mine-chevron {
  flex-shrink: 0;
  color: var(--text-dim);
}

.mine-footer {
  margin-top: 8px;
  text-align: center;
  font-size: 12px;
  color: var(--text-dim);
}
</style>
