<template>
  <Teleport to="body">
    <dialog
      ref="dialogRef"
      class="ms-dialog"
      aria-label="全局 AI 创作任务队列"
      @cancel.prevent="close"
      @click.self="close"
    >
      <div class="ms-dialog-shell">
        <header class="ms-dialog-head">
          <h2 class="font-serif-tang">全局 AI 创作队列（{{ activeCount }} 进行中）</h2>
          <button type="button" class="tm-dialog-close" aria-label="关闭" @click="close">
            <X :size="18" aria-hidden="true" />
          </button>
        </header>

        <div class="ms-dialog-body">
          <p v-if="!tasks.length" class="tq-empty">当前暂无 AI 创作任务记录。</p>
          <div v-for="t in tasks.slice(0, 15)" :key="t.task_id" class="tq-item">
            <div class="tq-top">
              <strong class="tq-title">《{{ t.book_id || "未指定作品" }}》· {{ workflowName(t.workflow) }}</strong>
              <span class="tq-status" :class="t.status">{{ statusName(t.status) }}</span>
            </div>
            <div class="tq-sub tabular-nums">
              <span>{{ t.engine || "—" }}</span>
              <span>· {{ t.stage || t.error || "队列等待中" }}</span>
              <span v-if="t.progress != null">· {{ Math.round(t.progress) }}%</span>
            </div>
            <div class="tq-ops">
              <button v-if="t.book_id" type="button" class="ms-btn" @click="openBook(t.book_id)">进入工作台</button>
              <button
                v-if="t.status === 'queued' || t.status === 'running'"
                type="button"
                class="ms-btn ms-btn-danger"
                @click="emit('cancel', t.task_id)"
              >
                终止任务
              </button>
            </div>
          </div>
        </div>

        <footer class="ms-dialog-foot">
          <button type="button" class="ms-btn ms-btn-primary" @click="close">关闭</button>
        </footer>
      </div>
    </dialog>
  </Teleport>
</template>

<script setup>
import { X } from "lucide-vue-next";
import { computed, nextTick, ref, watch } from "vue";

const props = defineProps({
  open: { type: Boolean, default: false },
  tasks: { type: Array, default: () => [] }
});

const emit = defineEmits(["close", "open-book", "cancel"]);
const dialogRef = ref(null);

const activeCount = computed(
  () => (props.tasks || []).filter((t) => t.status === "queued" || t.status === "running").length
);

function workflowName(wf) {
  return (
    {
      serial: "连载续写",
      polish: "章节精修",
      repair_chapter: "驳回重构",
      outline: "推演补纲",
      freeform: "自由指令",
      create_new_novel: "AI 建书初始化",
      settings_expand: "设定扩展",
      conflict_check: "冲突排查",
      extras: "插图互动"
    }[wf] || wf || "创作任务"
  );
}

function statusName(st) {
  return { queued: "排队中", running: "执行中", completed: "已完成", failed: "失败", cancelled: "已取消" }[st] || st;
}

function close() {
  if (dialogRef.value?.open) dialogRef.value.close();
  emit("close");
}

function openBook(bookId) {
  close();
  emit("open-book", bookId);
}

watch(
  () => props.open,
  async (isOpen) => {
    if (isOpen) {
      await nextTick();
      if (dialogRef.value && !dialogRef.value.open) dialogRef.value.showModal();
    } else if (dialogRef.value?.open) {
      dialogRef.value.close();
    }
  }
);
</script>

<style scoped>
.tq-empty {
  text-align: center;
  color: var(--text-muted);
  padding: 24px 0;
  font-size: 13.5px;
}
.tq-item {
  padding: 12px 14px;
  border-radius: 10px;
  border: 1px solid var(--ink-border);
  background: var(--bg-panel);
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.tq-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  min-width: 0;
}
.tq-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--text-main);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  min-width: 0;
}
.tq-status {
  flex-shrink: 0;
  font-size: 11.5px;
  font-weight: 600;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--bg-elevated);
  color: var(--text-muted);
}
.tq-status.running,
.tq-status.queued {
  color: var(--status-warn);
  background: var(--status-warn-bg);
}
.tq-status.completed {
  color: var(--status-ok);
  background: var(--status-ok-bg);
}
.tq-status.failed {
  color: var(--status-danger);
  background: var(--status-danger-bg);
}
.tq-sub {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  font-size: 12.5px;
  color: var(--text-muted);
}
.tq-ops {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
</style>
