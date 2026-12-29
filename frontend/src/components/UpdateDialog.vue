<template>
  <Teleport to="body">
    <dialog
      ref="dialogRef"
      class="ms-dialog"
      aria-labelledby="upd-dialog-title"
      @cancel.prevent="close"
      @click.self="close"
    >
      <div class="ms-dialog-shell">
        <header class="ms-dialog-head">
          <div class="upd-head-copy">
            <h2 id="upd-dialog-title" class="font-serif-tang">{{ modalTitle }}</h2>
            <span class="upd-ver-line tabular-nums">
              当前 v{{ state.current_version || "3.1.1" }}
              <template v-if="targetPkg?.version"> → 最新 v{{ targetPkg.version }}</template>
            </span>
          </div>
          <button type="button" class="tm-dialog-close" aria-label="关闭更新弹窗" @click="close">
            <X :size="18" aria-hidden="true" />
          </button>
        </header>

        <div class="ms-dialog-body upd-body">
          <div class="upd-status-banner" :class="bannerTone" role="status">
            <CheckCircle2 v-if="state.status === 'ready' || state.status === 'latest'" :size="16" aria-hidden="true" />
            <AlertTriangle v-else-if="state.status === 'error'" :size="16" aria-hidden="true" />
            <Download v-else :size="16" aria-hidden="true" />
            <span>{{ state.message || "点击检查服务器最新安装包" }}</span>
          </div>

          <section v-if="targetPkg" class="upd-meta-box">
            <div class="upd-meta-grid">
              <div class="upd-meta-item">
                <span class="upd-meta-label">安装包</span>
                <strong class="upd-meta-val" :title="targetPkg.filename">{{ targetPkg.filename }}</strong>
              </div>
              <div class="upd-meta-item">
                <span class="upd-meta-label">体积</span>
                <strong class="upd-meta-val tabular-nums">{{ formatSizeMb(targetPkg.size) }}</strong>
              </div>
              <div class="upd-meta-item">
                <span class="upd-meta-label">解析方式</span>
                <strong class="upd-meta-val">{{ parseSourceLabel(targetPkg.parse_source) }}</strong>
              </div>
              <div class="upd-meta-item">
                <span class="upd-meta-label">SHA-256 校验</span>
                <strong class="upd-meta-val tabular-nums" :title="targetPkg.sha256">{{ shortSha(targetPkg.sha256) }}</strong>
              </div>
            </div>
            <p class="upd-notes">{{ targetPkg.notes }}</p>
          </section>

          <div v-if="state.status === 'downloading'" class="upd-progress-wrap" aria-live="polite">
            <div class="upd-progress-head tabular-nums">
              <span>下载并校验中…</span>
              <span>{{ state.progress || 0 }}% · {{ formatSizeMb(state.downloaded_bytes) }} / {{ formatSizeMb(state.total_bytes) }}</span>
            </div>
            <div class="upd-progress-track" role="progressbar" :aria-valuenow="state.progress || 0" aria-valuemin="0" aria-valuemax="100">
              <div class="upd-progress-fill" :style="{ width: `${Math.min(100, Math.max(0, state.progress || 0))}%` }"></div>
            </div>
          </div>

          <label v-if="!state.is_cloud" class="upd-auto-check">
            <input
              type="checkbox"
              :checked="Boolean(state.auto_check)"
              :disabled="busy"
              @change="emit('toggle-auto', $event.target.checked)"
            />
            <span>启动时自动检测服务器安装包更新（升级保留本地小说、书架与全部设置）</span>
          </label>
        </div>

        <footer class="ms-dialog-foot">
          <a
            v-if="fallbackDownloadHref && (state.status === 'available' || state.status === 'error' || state.is_cloud)"
            class="ms-btn"
            :href="fallbackDownloadHref"
            target="_blank"
            rel="noopener"
          >
            <ExternalLink :size="14" aria-hidden="true" />
            <span>浏览器下载</span>
          </a>

          <template v-if="state.status === 'downloading'">
            <button type="button" class="ms-btn" @click="emit('cancel')">取消下载</button>
            <button type="button" class="ms-btn ms-btn-primary" @click="close">后台继续</button>
          </template>

          <template v-else-if="state.status === 'ready'">
            <button type="button" class="ms-btn" @click="close">稍后</button>
            <button type="button" class="ms-btn ms-btn-primary" :disabled="busy" @click="emit('apply')">
              <RefreshCw :size="14" aria-hidden="true" />
              <span>{{ state.can_self_replace ? "立即重启并更新" : "打开安装包位置" }}</span>
            </button>
          </template>

          <template v-else-if="state.update && !state.is_cloud">
            <button type="button" class="ms-btn" @click="close">稍后</button>
            <button type="button" class="ms-btn ms-btn-primary" :disabled="busy" @click="emit('download')">
              <Download :size="14" aria-hidden="true" />
              <span>{{ state.status === "error" ? "重试下载更新" : "立即下载更新" }}</span>
            </button>
          </template>

          <template v-else>
            <button type="button" class="ms-btn" @click="close">关闭</button>
            <button
              v-if="!state.is_cloud"
              type="button"
              class="ms-btn ms-btn-primary"
              :disabled="busy || state.status === 'checking'"
              @click="emit('check')"
            >
              <RefreshCw :size="14" aria-hidden="true" />
              <span>{{ state.status === "checking" ? "检查中…" : "重新检查更新" }}</span>
            </button>
          </template>
        </footer>
      </div>
    </dialog>
  </Teleport>
</template>

<script setup>
import { AlertTriangle, CheckCircle2, Download, ExternalLink, RefreshCw, X } from "lucide-vue-next";
import { computed, nextTick, ref, watch } from "vue";
import { updateDownloadUrl } from "../utils/api.js";

const props = defineProps({
  open: { type: Boolean, default: false },
  state: {
    type: Object,
    default: () => ({
      status: "idle",
      current_version: "3.1.1",
      auto_check: true,
      progress: 0,
      downloaded_bytes: 0,
      total_bytes: 0,
      message: "",
      update: null,
      server_package: null,
      can_self_replace: false,
      is_cloud: false
    })
  },
  busy: { type: Boolean, default: false }
});

const emit = defineEmits(["close", "check", "download", "cancel", "apply", "toggle-auto"]);

const dialogRef = ref(null);
const targetPkg = computed(() => props.state?.update || props.state?.server_package || null);
const fallbackDownloadHref = computed(() => updateDownloadUrl(targetPkg.value));

const modalTitle = computed(() => {
  const st = props.state?.status;
  if (st === "downloading") return "正在下载新版安装包";
  if (st === "ready") return `v${targetPkg.value?.version || ""} 已校验就绪`;
  if (st === "applying") return "正在替换为新版本";
  if (st === "error") return "更新检查或下载异常";
  if (props.state?.update?.version) return `发现新版本 v${props.state.update.version}`;
  return "软件版本与在线更新";
});

const bannerTone = computed(() => {
  const st = props.state?.status;
  if (st === "ready" || st === "latest") return "ok";
  if (st === "error") return "danger";
  return "info";
});

function formatSizeMb(bytes) {
  const num = Number(bytes || 0);
  if (!Number.isFinite(num) || num <= 0) return "—";
  return `${(num / (1024 * 1024)).toFixed(1)} MB`;
}

function shortSha(sha) {
  const s = String(sha || "").trim();
  if (!s) return "—";
  return s.length > 16 ? `${s.slice(0, 12)}…${s.slice(-6)}` : s;
}

function parseSourceLabel(src) {
  const s = String(src || "");
  if (s.includes("pyinstaller")) return "内置元数据自动解析";
  if (s.includes("pe_version")) return "PE 版本资源自动解析";
  if (s.includes("apk_manifest")) return "APK 清单自动解析";
  if (s.includes("filename")) return "文件名语义解析";
  return "服务器自动解析";
}

function close() {
  if (dialogRef.value?.open) dialogRef.value.close();
  emit("close");
}

watch(
  () => props.open,
  async (isOpen) => {
    if (isOpen) {
      await nextTick();
      if (dialogRef.value && !dialogRef.value.open) {
        dialogRef.value.showModal();
      }
    } else if (dialogRef.value?.open) {
      dialogRef.value.close();
    }
  },
  { immediate: true }
);
</script>

<style scoped>
.upd-head-copy {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}
.upd-ver-line {
  font-size: 12px;
  color: var(--text-muted);
}
.upd-body {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.upd-status-banner {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 12px;
  border-radius: 10px;
  font-size: 13px;
  line-height: 1.5;
  border: 1px solid var(--ink-border);
  background: var(--bg-panel);
  color: var(--text-main);
}
.upd-status-banner.ok {
  background: var(--status-ok-bg);
  border-color: rgba(30, 126, 76, 0.25);
  color: var(--status-ok);
}
.upd-status-banner.danger {
  background: var(--status-danger-bg);
  border-color: rgba(197, 48, 48, 0.28);
  color: var(--status-danger);
}
.upd-status-banner.info {
  background: var(--status-info-bg);
  border-color: rgba(30, 100, 155, 0.22);
  color: var(--status-info);
}
.upd-meta-box {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 12px 14px;
  border-radius: 10px;
  background: var(--bg-panel);
  border: 1px solid var(--ink-border);
}
.upd-meta-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px 14px;
}
.upd-meta-item {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}
.upd-meta-label {
  font-size: 11.5px;
  color: var(--text-muted);
}
.upd-meta-val {
  font-size: 13px;
  color: var(--text-main);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.upd-notes {
  margin: 0;
  padding-top: 10px;
  border-top: 1px solid var(--ink-border);
  font-size: 13px;
  line-height: 1.65;
  color: var(--text-secondary);
  white-space: pre-wrap;
  word-break: break-word;
}
.upd-progress-wrap {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.upd-progress-head {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  font-size: 12px;
  color: var(--text-secondary);
}
.upd-progress-track {
  height: 8px;
  border-radius: 999px;
  background: var(--bg-elevated);
  border: 1px solid var(--ink-border);
  overflow: hidden;
}
.upd-progress-fill {
  height: 100%;
  background: var(--accent);
  border-radius: 999px;
  transition: width 0.2s ease;
}
.upd-auto-check {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  font-size: 12.5px;
  line-height: 1.5;
  color: var(--text-secondary);
  cursor: pointer;
}
.upd-auto-check input {
  margin-top: 2px;
  accent-color: var(--accent);
}
@media (max-width: 520px) {
  .upd-meta-grid {
    grid-template-columns: 1fr;
  }
}
</style>
