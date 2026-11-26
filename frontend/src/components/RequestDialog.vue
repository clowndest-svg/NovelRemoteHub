<template>
  <Teleport to="body">
    <dialog ref="dialog" class="tm-dialog" :aria-label="dialogRequest?.title || '确认'"
      @cancel.prevent="finish(null)" @click.self="finish(null)">
      <form v-if="dialogRequest" class="tm-dialog-content" @submit.prevent="finish(dialogRequest.input ? value.trim() : true)">
        <header class="tm-dialog-header">
          <h2>{{ dialogRequest.title }}</h2>
          <button type="button" class="tm-dialog-close" aria-label="关闭" @click="finish(null)"><X :size="19" /></button>
        </header>
        <p class="tm-dialog-message">{{ dialogRequest.message }}</p>
        <input v-if="dialogRequest.input" v-model="value" class="tm-dialog-input" type="text"
          :aria-label="dialogRequest.input" :placeholder="dialogRequest.input" autocomplete="off" required />
        <div class="tm-dialog-actions">
          <button type="button" class="tm-action secondary" @click="finish(null)">取消</button>
          <button type="submit" class="tm-action" :class="{ danger: dialogRequest.danger }"
            :disabled="dialogRequest.input && !value.trim()">{{ dialogRequest.action || "确认" }}</button>
        </div>
      </form>
    </dialog>
  </Teleport>
</template>

<script setup>
import { nextTick, ref, watch } from "vue";
import { X } from "lucide-vue-next";
import { dialogRequest, resolveDialog } from "../utils/dialogRequest";

const dialog = ref(null);
const value = ref("");
watch(dialogRequest, async (request) => {
  if (!request) return;
  value.value = request.initial || "";
  await nextTick();
  if (dialogRequest.value === request && !dialog.value?.open) dialog.value?.showModal();
});

function finish(result) {
  dialog.value?.close();
  resolveDialog(result);
}
</script>
