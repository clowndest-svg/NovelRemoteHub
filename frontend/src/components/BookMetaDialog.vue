<template>
  <Teleport to="body">
    <dialog
      ref="dialogRef"
      class="ms-dialog"
      :aria-label="mode === 'create' ? '新建小说作品' : '编辑作品资料与封面'"
      @cancel.prevent="close"
      @click.self="close"
    >
      <form class="ms-dialog-shell" @submit.prevent="submit">
        <header class="ms-dialog-head">
          <h2 class="font-serif-tang">{{ mode === "create" ? "新建小说作品" : "编辑作品资料与封面" }}</h2>
          <button type="button" class="tm-dialog-close" aria-label="关闭" @click="close">
            <X :size="18" aria-hidden="true" />
          </button>
        </header>

        <div class="ms-dialog-body">
          <div class="meta-field">
            <label class="meta-label" for="book-meta-title">作品名称</label>
            <input
              id="book-meta-title"
              v-model.trim="form.title"
              type="text"
              class="ms-input"
              required
              maxlength="80"
              placeholder="例如：太虚问道录"
            />
          </div>

          <div class="meta-row-2">
            <div class="meta-field">
              <label class="meta-label" for="book-meta-author">作者 / 笔名</label>
              <input
                id="book-meta-author"
                v-model.trim="form.author"
                type="text"
                class="ms-input"
                maxlength="60"
                placeholder="笔名"
              />
            </div>
            <div class="meta-field">
              <label class="meta-label" for="book-meta-genre">题材分类</label>
              <input
                id="book-meta-genre"
                v-model.trim="form.genre"
                type="text"
                class="ms-input"
                maxlength="80"
                placeholder="仙侠 / 都市 / 历史"
              />
            </div>
          </div>

          <div class="meta-row-2">
            <div class="meta-field">
              <span class="meta-label">作品体量策略</span>
              <ThemeChoice v-model="form.novel_type" label="作品体量策略" :options="typeOptions" />
            </div>
            <div class="meta-field">
              <span class="meta-label">连载状态</span>
              <ThemeChoice v-model="form.status" label="连载状态" :options="statusOptions" />
            </div>
          </div>

          <div class="meta-field">
            <label class="meta-label" for="book-meta-tags">标签（逗号或空格分隔）</label>
            <input
              id="book-meta-tags"
              v-model.trim="form.tagsText"
              type="text"
              class="ms-input"
              placeholder="如：群像, 权谋, 慢热"
            />
          </div>

          <div class="meta-field">
            <label class="meta-label" for="book-meta-desc">作品简介</label>
            <textarea
              id="book-meta-desc"
              v-model="form.description"
              class="ms-textarea"
              rows="3"
              placeholder="简要记录核心卖点、主角目标、金手指与世界观冲突…"
            ></textarea>
          </div>

          <!-- 建书可选：AI 按体量初始化四件套设定 -->
          <div v-if="mode === 'create'" class="meta-ai-init">
            <label class="meta-switch">
              <input v-model="form.init_ai_settings" type="checkbox" />
              <span>创建后立即派发 AI 初始化四件套设定（世界观 / 人物谱 / 细纲 / 总账本）</span>
            </label>
            <div class="meta-scale-summary">
              <Sparkles :size="14" class="meta-scale-icon" aria-hidden="true" />
              <div class="meta-scale-copy">
                <strong>{{ scaleGuide.title }}</strong>
                <p>{{ scaleGuide.desc }}</p>
              </div>
            </div>
            <div v-if="form.init_ai_settings" class="meta-field">
              <span class="meta-label">初始化使用引擎</span>
              <ThemeChoice v-model="form.engine" label="初始化引擎" :options="engineOptions" />
            </div>
          </div>

          <!-- 编辑模式：拖拽/点选上传封面 -->
          <div v-if="mode === 'edit'" class="meta-field">
            <span class="meta-label">作品封面（3:4 竖封，支持 PNG / JPG / WEBP，≤ 8MB）</span>
            <p v-if="isApk" class="meta-hint">当前 Android 客户端暂不支持系统相册直选，请在桌面端或手机浏览器更换封面。</p>
            <div
              v-else
              class="cover-dropzone"
              :class="{ dragging: dragOver }"
              @dragover.prevent="dragOver = true"
              @dragleave.prevent="dragOver = false"
              @drop.prevent="onDropFile"
            >
              <div class="cover-preview book-cloth">
                <span class="book-cloth-title font-serif-tang" aria-hidden="true">{{ form.title || "墨枢" }}</span>
                <img v-if="previewSrc" :src="previewSrc" alt="封面预览" @error="(e) => (e.currentTarget.hidden = true)" />
              </div>
              <div class="cover-drop-copy">
                <p>将图片拖拽到此处，或点击选择本地封面文件</p>
                <label class="ms-btn cover-pick-btn">
                  <Upload :size="15" aria-hidden="true" />
                  <span>{{ pendingCoverFile ? pendingCoverFile.name : "选择图片文件" }}</span>
                  <input type="file" accept="image/png,image/jpeg,image/webp" hidden @change="onFileSelected" />
                </label>
              </div>
            </div>
          </div>

          <p v-if="errorMsg" class="meta-error" role="alert">{{ errorMsg }}</p>
        </div>

        <footer class="ms-dialog-foot" :class="{ split: mode === 'edit' }">
          <button
            v-if="mode === 'edit'"
            type="button"
            class="ms-btn ms-btn-danger"
            :disabled="submitting"
            @click="confirmDelete"
          >
            <Trash2 :size="15" aria-hidden="true" />
            <span>移入回收站</span>
          </button>
          <div class="foot-right">
            <button type="button" class="ms-btn" :disabled="submitting" @click="close">取消</button>
            <button type="submit" class="ms-btn ms-btn-primary" :disabled="submitting || !form.title">
              <Save :size="15" aria-hidden="true" />
              <span>{{ submitting ? "保存中…" : mode === "create" ? "创建作品" : "保存资料" }}</span>
            </button>
          </div>
        </footer>
      </form>
    </dialog>
  </Teleport>
</template>

<script setup>
import { Save, Sparkles, Trash2, Upload, X } from "lucide-vue-next";
import { computed, nextTick, reactive, ref, watch } from "vue";
import { IS_APK_WEBVIEW, coverUrl, formatApiError, novelApiFetch } from "../utils/api.js";
import { requestDialog } from "../utils/dialogRequest.js";
import { getBookId, parseTags } from "../utils/novelLibrary.js";
import ThemeChoice from "./ThemeChoice.vue";

const props = defineProps({
  open: { type: Boolean, default: false },
  mode: { type: String, default: "create" }, // 'create' | 'edit'
  book: { type: Object, default: null },
  engines: { type: Array, default: () => [] },
  isCloud: { type: Boolean, default: false },
  initialType: { type: String, default: "million_long" }
});

const emit = defineEmits(["close", "saved", "deleted", "toast"]);

const dialogRef = ref(null);
const submitting = ref(false);
const errorMsg = ref("");
const dragOver = ref(false);
const pendingCoverFile = ref(null);
const previewDataUrl = ref("");
const isApk = IS_APK_WEBVIEW;

const form = reactive({
  title: "",
  author: "作者",
  genre: "奇幻修真",
  novel_type: "million_long",
  status: "serial",
  tagsText: "",
  description: "",
  init_ai_settings: false,
  engine: "deepseek"
});

const typeOptions = [
  { value: "million_long", label: "百万字以上长篇连载", detail: "适配长篇分层记忆与多卷滚动细纲" },
  { value: "mid_short", label: "中短篇精品（5万~30万字）", detail: "单主线紧凑推进，强化起承转合" },
  { value: "short_story", label: "爆款短故事（1万~5万字）", detail: "黄金三秒 Hook + 高频反转，快速完本" }
];

const statusOptions = [
  { value: "serial", label: "连载中" },
  { value: "completed", label: "已完结" },
  { value: "paused", label: "暂停更新" }
];

const scaleGuide = computed(() => {
  if (form.novel_type === "mid_short") {
    return {
      title: "中短篇初始化策略 · 单主线紧凑骨架（2500–3500 字/章）",
      desc: "AI 将重点生成三幕式主线大纲、核心金手指规则、前 15 章高潮卡点与反派冲突表，避免过度铺设多层世界观。"
    };
  }
  if (form.novel_type === "short_story") {
    return {
      title: "短故事初始化策略 · 极速反转骨架（2000–3000 字/章）",
      desc: "AI 将生成人物暗面小传、关键物证链与 3–10 章三重反转细纲，开篇即直切极端矛盾与情绪Hook。"
    };
  }
  return {
    title: "百万长篇初始化策略 · 四件套长线架构（4000–5000 字/章）",
    desc: "AI 将自动生成《世界观与题材规则》《核心人物与阵营》《全书主线与首卷 30 章细纲》及《前情伏笔总账本》。"
  };
});

const engineOptions = computed(() => {
  return props.engines?.length
    ? props.engines.map((e) => ({
        value: e.id,
        label: e.name || e.id,
        detail:
          e.available === false
            ? props.isCloud && e.id !== "deepseek"
              ? "电脑端离线"
              : e.reason || "离线"
            : props.isCloud && e.id !== "deepseek"
              ? "电脑端在线可用"
              : "可用"
      }))
    : [
        { value: "deepseek", label: "DeepSeek" },
        { value: "antigravity", label: "Antigravity" },
        { value: "codex", label: "Codex" }
      ];
});

const previewSrc = computed(() => {
  if (previewDataUrl.value) return previewDataUrl.value;
  if (props.mode === "edit" && props.book) {
    return props.book.cover_url || coverUrl(getBookId(props.book), props.book.cover_version || 0);
  }
  return "";
});

function resetForm() {
  errorMsg.value = "";
  dragOver.value = false;
  pendingCoverFile.value = null;
  previewDataUrl.value = "";
  if (props.mode === "edit" && props.book) {
    form.title = props.book.title || getBookId(props.book);
    form.author = props.book.author || "作者";
    form.genre = props.book.genre || "";
    form.novel_type = props.book.novel_type || props.book.scale_type || "million_long";
    form.status = props.book.status || "serial";
    form.tagsText = parseTags(props.book.genre, props.book.tags).join("，");
    form.description = props.book.description || "";
    form.init_ai_settings = false;
  } else {
    form.title = "";
    form.author = "作者";
    form.genre = "奇幻修真";
    form.novel_type = ["million_long", "mid_short", "short_story"].includes(props.initialType)
      ? props.initialType
      : "million_long";
    form.status = "serial";
    form.tagsText = "";
    form.description = "";
    form.init_ai_settings = false;
    const avail = props.engines.find((e) => e.available !== false);
    const cloudDs = props.isCloud ? props.engines.find((e) => e.id === "deepseek") : null;
    form.engine = avail?.id || cloudDs?.id || engineOptions.value[0]?.value || "deepseek";
  }
}

watch(
  () => [props.open, props.mode, props.book, props.initialType],
  async ([isOpen]) => {
    if (isOpen) {
      resetForm();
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

function close() {
  if (submitting.value) return;
  if (dialogRef.value?.open) dialogRef.value.close();
  emit("close");
}

function handleCoverFile(file) {
  if (!file) return;
  if (file.size > 8 * 1024 * 1024) {
    errorMsg.value = "封面文件不能超过 8MB";
    return;
  }
  errorMsg.value = "";
  pendingCoverFile.value = file;
  const reader = new FileReader();
  reader.onload = () => {
    previewDataUrl.value = String(reader.result || "");
  };
  reader.readAsDataURL(file);
}

function onFileSelected(ev) {
  handleCoverFile(ev.target?.files?.[0] || null);
}

function onDropFile(ev) {
  dragOver.value = false;
  handleCoverFile(ev.dataTransfer?.files?.[0] || null);
}

async function submit() {
  if (submitting.value || !form.title.trim()) return;
  submitting.value = true;
  errorMsg.value = "";
  const tags = parseTags(form.tagsText);
  try {
    if (props.mode === "create") {
      const res = await novelApiFetch("/books", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: form.title.trim(),
          author: form.author.trim() || "作者",
          genre: form.genre.trim(),
          novel_type: form.novel_type,
          status: form.status,
          tags,
          description: form.description.trim(),
          init_ai_settings: form.init_ai_settings,
          engine: form.init_ai_settings ? form.engine : undefined
        })
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || data?.ok === false) {
        errorMsg.value = formatApiError(res, data, "创建作品失败");
        return;
      }
      if (dialogRef.value?.open) dialogRef.value.close();
      emit("saved", { mode: "create", bookId: data.book_id || form.title.trim(), data });
      emit("toast", data.init_task_id ? `《${form.title.trim()}》已创建，AI 初始化设定已入列` : `《${form.title.trim()}》创建成功`);
      return;
    }

    const bookId = getBookId(props.book);
    const res = await novelApiFetch(`/books/${encodeURIComponent(bookId)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        title: form.title.trim(),
        author: form.author.trim() || "作者",
        genre: form.genre.trim(),
        novel_type: form.novel_type,
        status: form.status,
        tags,
        description: form.description.trim()
      })
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data?.ok === false) {
      errorMsg.value = formatApiError(res, data, "更新作品资料失败");
      return;
    }

    const finalBookId = data.book_id || bookId;
    if (pendingCoverFile.value) {
      const fd = new FormData();
      fd.append("file", pendingCoverFile.value);
      const coverRes = await novelApiFetch(`/books/${encodeURIComponent(finalBookId)}/cover`, {
        method: "POST",
        body: fd
      });
      const coverData = await coverRes.json().catch(() => ({}));
      if (!coverRes.ok || coverData?.ok === false) {
        errorMsg.value = formatApiError(coverRes, coverData, "资料已更新，但封面上传失败");
        return;
      }
    }

    if (dialogRef.value?.open) dialogRef.value.close();
    emit("saved", { mode: "edit", bookId: finalBookId, data });
    emit("toast", "作品资料已更新");
  } catch {
    errorMsg.value = "网络连接异常，请稍后重试";
  } finally {
    submitting.value = false;
  }
}

async function confirmDelete() {
  if (submitting.value || !props.book) return;
  const bookId = getBookId(props.book);
  const title = props.book.title || bookId;
  const input = await requestDialog({
    title: "移入回收站",
    message: `请输入完整书名「${title}」确认移入 .trash 回收站（可在全局设置随时还原）。`,
    input: "完整书名",
    action: "确认移入回收站",
    danger: true
  });
  if (!input) return;
  if (input.trim() !== title.trim()) {
    errorMsg.value = "输入的书名与当前作品不一致，已取消操作";
    return;
  }
  submitting.value = true;
  errorMsg.value = "";
  try {
    const res = await novelApiFetch(
      `/books/${encodeURIComponent(bookId)}?confirm_title=${encodeURIComponent(input.trim())}`,
      {
        method: "DELETE",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ confirm_title: input.trim() })
      }
    );
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data?.ok === false) {
      errorMsg.value = formatApiError(res, data, "移入回收站失败");
      return;
    }
    if (dialogRef.value?.open) dialogRef.value.close();
    emit("deleted", { bookId, trashId: data.trash_id });
    emit("toast", data.message || `《${title}》已移入回收站`);
  } catch {
    errorMsg.value = "网络连接异常，未能完成删除";
  } finally {
    submitting.value = false;
  }
}
</script>

<style scoped>
.meta-field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}
.meta-label {
  font-size: 13px;
  color: var(--text-secondary);
  font-weight: 500;
}
.meta-row-2 {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
.meta-ai-init {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 12px 14px;
  border-radius: 10px;
  border: 1px solid var(--ink-border);
  background: var(--bg-panel);
}
.meta-switch {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  font-size: 13.5px;
  font-weight: 500;
  line-height: 1.5;
  color: var(--text-main);
  cursor: pointer;
}
.meta-switch input {
  margin-top: 3px;
  accent-color: var(--accent);
}
.meta-scale-summary {
  display: flex;
  align-items: flex-start;
  gap: 8px;
  padding: 10px 12px;
  border-radius: 8px;
  background: var(--gold-soft);
  border: 1px solid rgba(184, 134, 45, 0.24);
}
.meta-scale-icon {
  color: var(--gold-bright);
  flex-shrink: 0;
  margin-top: 2px;
}
.meta-scale-copy {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.meta-scale-copy strong {
  font-size: 12.5px;
  color: var(--gold-bright);
}
.meta-scale-copy p {
  font-size: 12px;
  line-height: 1.55;
  color: var(--text-secondary);
}
.meta-hint {
  font-size: 12.5px;
  color: var(--text-muted);
  line-height: 1.5;
}
.cover-dropzone {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 12px;
  border: 1px dashed var(--dialog-border);
  border-radius: 10px;
  background: var(--dialog-field);
  transition: border-color 150ms ease, background-color 150ms ease;
}
.cover-dropzone.dragging {
  border-color: var(--accent);
  background: var(--accent-soft);
}
.cover-preview {
  width: 66px;
  aspect-ratio: 3 / 4;
  flex-shrink: 0;
}
.cover-preview .book-cloth-title {
  font-size: 12px;
  padding: 4px 2px;
}
.cover-drop-copy {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 8px;
  min-width: 0;
}
.cover-drop-copy p {
  font-size: 12.5px;
  color: var(--text-muted);
  line-height: 1.5;
}
.cover-pick-btn {
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
}
.meta-error {
  padding: 8px 12px;
  border-radius: 8px;
  background: var(--status-danger-bg);
  color: var(--status-danger);
  font-size: 13px;
}
.ms-dialog-foot.split {
  justify-content: space-between;
}
.foot-right {
  display: flex;
  gap: 8px;
  margin-left: auto;
}
@media (max-width: 600px) {
  .meta-row-2 {
    grid-template-columns: 1fr;
  }
}
</style>
