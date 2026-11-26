<template>
  <button ref="trigger" type="button" class="tm-choice-trigger" :disabled="disabled || !options.length"
    :aria-label="label + '：' + selectedLabel" aria-haspopup="dialog" :aria-expanded="open" @click="show">
    <span>{{ selectedLabel }}</span>
    <ChevronDown :size="16" aria-hidden="true" />
  </button>
  <Teleport to="body">
    <dialog ref="dialog" class="tm-dialog tm-choice-dialog" :aria-label="label"
      @click.self="close" @cancel.prevent="close" @close="onClose">
      <div class="tm-dialog-content">
        <header class="tm-dialog-header">
          <h2>{{ label }}</h2>
          <button type="button" class="tm-dialog-close" aria-label="关闭" @click="close"><X :size="19" /></button>
        </header>
        <input v-if="options.length > 8" v-model.trim="query" class="tm-dialog-input"
          type="search" placeholder="搜索选项" aria-label="搜索选项" />
        <div class="tm-choice-list">
          <button v-for="option in filtered" :key="option.value" type="button" class="tm-choice-option"
            :aria-pressed="option.value === modelValue" :disabled="option.disabled"
            @click="choose(option.value)">
            <span>
              <strong>{{ option.label }}</strong>
              <small v-if="option.detail">{{ option.detail }}</small>
            </span>
            <Check v-if="option.value === modelValue" :size="19" aria-hidden="true" />
          </button>
          <p v-if="!filtered.length" class="tm-choice-empty">没有匹配的选项</p>
        </div>
      </div>
    </dialog>
  </Teleport>
</template>

<script setup>
import { computed, nextTick, ref } from "vue";
import { Check, ChevronDown, X } from "lucide-vue-next";

const props = defineProps({
  modelValue: [String, Number],
  options: { type: Array, required: true },
  label: { type: String, required: true },
  placeholder: { type: String, default: "请选择" },
  disabled: Boolean
});
const emit = defineEmits(["update:modelValue", "change"]);
const trigger = ref(null);
const dialog = ref(null);
const query = ref("");
const open = ref(false);
const selectedLabel = computed(() => props.options.find(o => o.value === props.modelValue)?.label || props.placeholder);
const filtered = computed(() => props.options.filter(o =>
  !query.value || (o.label + " " + (o.detail || "")).toLowerCase().includes(query.value.toLowerCase())
));

async function show() {
  if (dialog.value.open) return;
  query.value = "";
  dialog.value.showModal();
  open.value = true;
  await nextTick();
  dialog.value?.querySelector('[aria-pressed="true"]')?.scrollIntoView({ block: "nearest" });
}

function close() {
  dialog.value?.close();
}

function onClose() {
  open.value = false;
  trigger.value?.focus({ preventScroll: true });
}

function choose(value) {
  close();
  if (value === props.modelValue) return;
  emit("update:modelValue", value);
  emit("change", value);
}
</script>
