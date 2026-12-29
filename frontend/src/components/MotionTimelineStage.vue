<template>
  <div
    class="timeline-stage"
    :class="[
      `is-${mode}`,
      { 'is-static': !showLayers, 'is-gated': showInteractionPrompt }
    ]"
  >
    <template v-if="compositeSrc">
      <!-- Fallback / base 3:4 composite artwork (also visible during reduced-motion or layer failure) -->
      <img
        :key="compositeSrc"
        :src="compositeSrc"
        :alt="altLabel"
        class="composite-artwork"
        :class="{ 'is-hidden': showLayers }"
        @load="emit('composite-load')"
        @error="emit('composite-error')"
      />

      <!-- Layered timeline stage -->
      <div
        v-if="canAttemptLayers"
        class="timeline-mask-viewport"
        :class="{ 'is-ready': showLayers }"
        :style="panelMaskStyle"
      >
        <div class="timeline-camera" :style="cameraStyle">
          <div
            v-for="layer in renderedLayers"
            :key="`${layer.id}:${layer.url}`"
            class="timeline-layer-box"
            :data-layer-id="layer.id"
            :style="layer.style"
          >
            <img
              class="timeline-layer-img"
              :src="layer.url"
              alt=""
              aria-hidden="true"
              @load="onLayerLoad(layer.id)"
              @error="onLayerError(layer.id)"
            />
          </div>
        </div>
      </div>

      <!-- Dialogue speech bubbles -->
      <div v-if="showBubbles && bubbles.length > 0" class="bubbles-layer">
        <div
          v-for="(b, idx) in bubbles"
          :key="`${page?.page_number ?? 'p'}-tb-${idx}`"
          class="manga-bubble"
          :class="[`style-${b.style || 'speech'}`, `tail-${b.tail || 'bottom'}`]"
          :style="bubbleStyle(b)"
        >
          <span v-if="b.speaker" class="bubble-speaker">{{ b.speaker }}</span>
          <span class="bubble-text">{{ b.text }}</span>
        </div>
      </div>

      <!-- Narrative interaction gate (kept outside clip-path mask so controls remain clickable) -->
      <div v-if="showInteractionPrompt" class="timeline-interaction-gate" role="group" :aria-label="timeline.interaction.label">
        <div class="timeline-interaction-card">
          <button
            v-if="timeline.interaction.trigger === 'click'"
            type="button"
            class="timeline-action-btn"
            @click="completeInteraction(false)"
          >
            {{ timeline.interaction.label }}
          </button>
          <button
            v-else
            type="button"
            class="timeline-action-btn is-hold"
            :class="{ 'is-holding': holding }"
            @pointerdown.prevent="startHold($event)"
            @pointerup="cancelHold"
            @pointercancel="cancelHold"
            @lostpointercapture="cancelHold"
            @contextmenu.prevent
            @keydown="onHoldKeyDown"
            @keyup="onHoldKeyUp"
            @blur="cancelHold"
          >
            <span class="hold-fill" :style="{ width: `${Math.round(holdProgress * 100)}%` }"></span>
            <span class="hold-label">{{ timeline.interaction.label }}（长按 {{ holdSecondsLabel }}s）</span>
          </button>
          <button
            type="button"
            class="timeline-skip-btn"
            @click="completeInteraction(true)"
          >
            跳过
          </button>
        </div>
      </div>
    </template>

    <div v-else class="pending-art-card">
      <div class="pending-badge">第 {{ page?.page_number }} 幕 · 待绘制多格分镜</div>
      <h3 class="font-serif-tang pending-title">{{ page?.title }}</h3>
      <p class="pending-prompt">{{ page?.prompt || "本幕分镜正在制作校样中，发布后即可观看完整画页。" }}</p>
      <div class="pending-hint">画页尚未发布，可先查看分镜文字。</div>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import {
  clamp01,
  createAudioCueController,
  evaluateTimelineFrame,
  formatCameraStyle,
  formatLayerStyle,
  formatPanelMaskStyle,
  parseMotionTimeline,
  resolveTimelineAssetUrl
} from "../utils/motionTimeline.js";
import { assetUrl } from "../utils/urlBase.js";

const props = defineProps({
  page: { type: Object, required: true },
  mode: { type: String, default: "webtoon" },
  progress: { type: Number, default: 0 },
  active: { type: Boolean, default: true },
  showBubbles: { type: Boolean, default: true },
  soundEnabled: { type: Boolean, default: false },
  interactionCompleted: { type: Boolean, default: false },
  forceStatic: { type: Boolean, default: false },
  fallbackSrc: { type: String, default: "" },
  assetUrls: { type: Object, default: null },
  altText: { type: String, default: "" }
});

const emit = defineEmits(["interaction-complete", "composite-load", "composite-error"]);

const reducedQuery = typeof window !== "undefined" && typeof window.matchMedia === "function"
  ? window.matchMedia("(prefers-reduced-motion: reduce)")
  : null;
const prefersReducedMotion = ref(Boolean(reducedQuery?.matches));

function onReducedMotionChange(event) {
  prefersReducedMotion.value = Boolean(event?.matches);
}

const timeline = computed(() => parseMotionTimeline(props.page?.motion_config));
const bubbles = computed(() => props.page?.bubbles || []);

const compositeSrc = computed(() => {
  if (props.fallbackSrc) return props.fallbackSrc;
  if (props.page?.has_image !== false && props.page?.image_rel_path) {
    return assetUrl(props.page.image_rel_path);
  }
  return "";
});

const altLabel = computed(() => props.altText || props.page?.title || `第 ${props.page?.page_number ?? ""} 幕`);

const resolvedLayers = computed(() => {
  if (!timeline.value) return [];
  return timeline.value.layers.map((layer) => {
    const url = props.assetUrls !== null
      ? (props.assetUrls[layer.src] || "")
      : resolveTimelineAssetUrl(props.page?.image_rel_path, layer.src, "image", assetUrl);
    return { ...layer, url };
  });
});

const loadedLayerIds = ref(new Set());
const failedLayerIds = ref(new Set());

function resetLayerStatus() {
  loadedLayerIds.value = new Set();
  failedLayerIds.value = new Set();
}

function onLayerLoad(layerId) {
  if (loadedLayerIds.value.has(layerId)) return;
  const next = new Set(loadedLayerIds.value);
  next.add(layerId);
  loadedLayerIds.value = next;
}

function onLayerError(layerId) {
  if (failedLayerIds.value.has(layerId)) return;
  const next = new Set(failedLayerIds.value);
  next.add(layerId);
  failedLayerIds.value = next;
}

const canAttemptLayers = computed(() => {
  if (!timeline.value || props.forceStatic || prefersReducedMotion.value) return false;
  if (failedLayerIds.value.size > 0) return false;
  if (resolvedLayers.value.length < 2) return false;
  return resolvedLayers.value.every((layer) => Boolean(layer.url));
});

const showLayers = computed(() => {
  if (!canAttemptLayers.value) return false;
  return resolvedLayers.value.every((layer) => loadedLayerIds.value.has(layer.id));
});

const frameState = computed(() => {
  if (!timeline.value) return null;
  return evaluateTimelineFrame(timeline.value, props.progress, {
    interactionCompleted: props.interactionCompleted
  });
});

const cameraStyle = computed(() => {
  if (!frameState.value) return {};
  return formatCameraStyle(frameState.value.camera);
});

const panelMaskStyle = computed(() => {
  if (!frameState.value) return {};
  return formatPanelMaskStyle(frameState.value.panelInset);
});

const renderedLayers = computed(() => {
  if (!frameState.value) return [];
  const urlById = new Map(resolvedLayers.value.map((layer) => [layer.id, layer.url]));
  return frameState.value.layers.map((layer) => ({
    ...layer,
    url: urlById.get(layer.id) || "",
    style: formatLayerStyle(layer)
  }));
});

const showInteractionPrompt = computed(() => {
  return Boolean(
    showLayers.value &&
    timeline.value?.interaction &&
    frameState.value?.gated &&
    !props.interactionCompleted
  );
});

const holdSecondsLabel = computed(() => {
  const ms = timeline.value?.interaction?.hold_ms || 0;
  return (ms / 1000).toFixed(ms % 1000 === 0 ? 0 : 1);
});

const holding = ref(false);
const holdProgress = ref(0);
let holdRaf = null;
let holdTimeout = null;
let holdStartTime = 0;

function nowMs() {
  if (typeof performance !== "undefined" && typeof performance.now === "function") {
    return performance.now();
  }
  return Date.now();
}

function cancelHold() {
  if (holdRaf !== null && typeof cancelAnimationFrame === "function") {
    cancelAnimationFrame(holdRaf);
  }
  if (holdTimeout !== null) {
    clearTimeout(holdTimeout);
  }
  holdRaf = null;
  holdTimeout = null;
  holding.value = false;
  holdProgress.value = 0;
}

function stepHold() {
  if (!holding.value) return;
  const duration = Math.max(350, Number(timeline.value?.interaction?.hold_ms || 800));
  const elapsed = nowMs() - holdStartTime;
  const ratio = clamp01(elapsed / duration);
  holdProgress.value = ratio;
  if (ratio >= 1) {
    cancelHold();
    completeInteraction(false);
    return;
  }
  if (typeof requestAnimationFrame === "function") {
    holdRaf = requestAnimationFrame(stepHold);
  } else {
    holdTimeout = setTimeout(stepHold, 32);
  }
}

function startHold(event) {
  if (holding.value || timeline.value?.interaction?.trigger !== "hold") return;
  cancelHold();
  if (event?.pointerId !== undefined) {
    try { event.currentTarget?.setPointerCapture?.(event.pointerId); } catch {}
  }
  holding.value = true;
  holdProgress.value = 0;
  holdStartTime = nowMs();
  if (typeof requestAnimationFrame === "function") {
    holdRaf = requestAnimationFrame(stepHold);
  } else {
    holdTimeout = setTimeout(stepHold, 32);
  }
}

function onHoldKeyDown(event) {
  if (event.repeat) return;
  if (event.key === " " || event.key === "Enter") {
    event.preventDefault();
    startHold();
  }
}

function onHoldKeyUp(event) {
  if (event.key === " " || event.key === "Enter") {
    event.preventDefault();
    cancelHold();
  }
}

function completeInteraction(skipped) {
  cancelHold();
  emit("interaction-complete", {
    pageNumber: props.page?.page_number,
    skipped: Boolean(skipped)
  });
}

// Narrative audio cue playback
const resolvedAudioUrl = computed(() => {
  const audio = timeline.value?.audio;
  if (!audio?.src) return "";
  if (props.assetUrls !== null) return props.assetUrls[audio.src] || "";
  return resolveTimelineAssetUrl(props.page?.image_rel_path, audio.src, "audio", assetUrl);
});

let audioController = null;
let activeAudioEl = null;

function stopAudioPlayback() {
  if (!activeAudioEl) return;
  try {
    activeAudioEl.pause?.();
    activeAudioEl.currentTime = 0;
  } catch {}
  activeAudioEl = null;
}

function playCueAudio(url, gain) {
  if (!url || typeof Audio !== "function") return;
  stopAudioPlayback();
  try {
    const el = new Audio(url);
    el.volume = clamp01(gain);
    el.onended = () => {
      if (activeAudioEl === el) activeAudioEl = null;
    };
    activeAudioEl = el;
    const maybePromise = el.play?.();
    if (maybePromise && typeof maybePromise.catch === "function") {
      maybePromise.catch(() => {});
    }
  } catch {}
}

watch(
  () => [timeline.value?.audio?.src, timeline.value?.audio?.at_t, props.page?.page_number],
  () => {
    stopAudioPlayback();
    audioController = timeline.value?.audio
      ? createAudioCueController(timeline.value.audio.at_t)
      : null;
  },
  { immediate: true }
);

watch(
  () => [
    frameState.value?.effectiveT,
    props.active,
    props.soundEnabled,
    props.forceStatic,
    resolvedAudioUrl.value
  ],
  ([t, isActive, soundOn, isForcedStatic, audioUrl]) => {
    if (!soundOn || !isActive || isForcedStatic) {
      stopAudioPlayback();
    }
    if (!audioController || !timeline.value?.audio || typeof t !== "number") return;
    const shouldPlay = audioController.update(t, {
      active: Boolean(isActive && !isForcedStatic),
      soundEnabled: Boolean(soundOn),
      audioReady: Boolean(audioUrl)
    });
    if (shouldPlay && audioUrl) {
      playCueAudio(audioUrl, timeline.value.audio.gain);
    }
  },
  { immediate: true }
);

watch(
  () => [timeline.value, props.assetUrls, props.page?.image_rel_path, props.page?.page_number],
  () => {
    resetLayerStatus();
    cancelHold();
  }
);

watch(
  () => showInteractionPrompt.value,
  (visible) => {
    if (!visible) cancelHold();
  }
);

function bubbleStyle(b) {
  const rawX = Number(b.x ?? 50);
  const rawY = Number(b.y ?? 20);
  const safeX = Math.max(32, Math.min(68, rawX));
  const style = { left: `${safeX}%` };
  if (rawY < 28) {
    style.top = `${Math.max(4, rawY - 6)}%`;
    style.transform = "translate(-50%, 0)";
  } else if (rawY > 76) {
    style.bottom = `${Math.max(4, 100 - rawY - 6)}%`;
    style.top = "auto";
    style.transform = "translate(-50%, 0)";
  } else {
    style.top = `${rawY}%`;
    style.transform = "translate(-50%, -50%)";
  }
  return style;
}

onMounted(() => {
  reducedQuery?.addEventListener?.("change", onReducedMotionChange);
});

onBeforeUnmount(() => {
  reducedQuery?.removeEventListener?.("change", onReducedMotionChange);
  cancelHold();
  stopAudioPlayback();
});
</script>

<style scoped>
.timeline-stage {
  position: relative;
  overflow: hidden;
  border-radius: 14px;
  border: 1px solid rgba(216, 177, 110, 0.3);
  background: #0d0b09;
  box-shadow: 0 24px 60px rgba(0, 0, 0, 0.72);
  aspect-ratio: 3 / 4;
}

.timeline-stage.is-cinema {
  height: 100%;
  width: auto;
  max-width: 100%;
  margin: 0 auto;
}

@media (max-width: 768px) {
  .timeline-stage.is-cinema {
    width: 100%;
    height: auto;
    max-height: 100%;
  }
}

.timeline-stage.is-webtoon {
  width: min(100%, 680px);
  max-height: 100%;
  margin: 0 auto;
}

@supports (width: 100cqh) {
  .timeline-stage.is-webtoon {
    width: min(100cqw, 680px, calc(100cqh * 0.75));
  }
}

.timeline-stage.is-preview {
  width: 100%;
  max-width: 520px;
  margin: 0 auto;
}

.composite-artwork {
  position: relative;
  z-index: 1;
  width: 100%;
  height: 100%;
  object-fit: contain;
  display: block;
  user-select: none;
  pointer-events: none;
}

.composite-artwork.is-hidden {
  opacity: 0;
  visibility: hidden;
}

.timeline-mask-viewport {
  position: absolute;
  inset: 0;
  z-index: 2;
  overflow: hidden;
  opacity: 0;
  pointer-events: none;
  will-change: clip-path;
}

.timeline-mask-viewport.is-ready {
  opacity: 1;
}

.timeline-camera {
  position: absolute;
  inset: 0;
  transform-origin: center center;
  will-change: transform;
}

.timeline-layer-box {
  position: absolute;
  transform-origin: center center;
  will-change: transform, opacity;
}

.timeline-layer-img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: contain;
  user-select: none;
  pointer-events: none;
}

.bubbles-layer {
  position: absolute;
  inset: 0;
  pointer-events: none;
  z-index: 4;
}

.manga-bubble {
  position: absolute;
  max-width: 48%;
  min-width: 96px;
  padding: 7px 11px;
  border-radius: 14px;
  background: rgba(255, 250, 240, 0.94);
  color: #211810;
  border: 2px solid #2a1f15;
  box-shadow: 0 6px 18px rgba(0, 0, 0, 0.42);
  font-size: 12px;
  line-height: 1.4;
}

@media (max-width: 768px) {
  .manga-bubble {
    max-width: 60%;
    min-width: 84px;
    padding: 5px 8px;
    border-radius: 11px;
    font-size: 11px;
    line-height: 1.35;
    border-width: 1.5px;
  }
}

.manga-bubble.style-thought {
  border-style: dashed;
  border-radius: 20px;
  background: rgba(247, 244, 255, 0.88);
  color: #2f2640;
}

.manga-bubble.style-shout {
  background: rgba(255, 243, 214, 0.95);
  border: 2.5px solid #8c2318;
  font-weight: 700;
}

.manga-bubble::after {
  content: "";
  position: absolute;
  width: 10px;
  height: 10px;
  background: inherit;
  border-right: 2px solid #2a1f15;
  border-bottom: 2px solid #2a1f15;
}

.manga-bubble.tail-bottom::after {
  left: 48%;
  bottom: -7px;
  transform: rotate(45deg);
}
.manga-bubble.tail-top::after {
  left: 48%;
  top: -7px;
  transform: rotate(-135deg);
}
.manga-bubble.tail-left::after {
  left: -7px;
  top: 42%;
  transform: rotate(135deg);
}
.manga-bubble.tail-right::after {
  right: -7px;
  top: 42%;
  transform: rotate(-45deg);
}

.bubble-speaker {
  display: inline-block;
  font-size: 10.5px;
  font-weight: 800;
  color: #8c2b1c;
  margin-right: 5px;
}

.timeline-interaction-gate {
  position: absolute;
  inset: auto 12px 14px;
  z-index: 6;
  display: flex;
  justify-content: center;
  pointer-events: none;
}

.timeline-interaction-card {
  pointer-events: auto;
  display: inline-flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding: 8px 10px;
  border-radius: 999px;
  background: rgba(18, 14, 10, 0.88);
  backdrop-filter: blur(8px);
  border: 1px solid rgba(244, 217, 163, 0.52);
  box-shadow: 0 10px 28px rgba(0, 0, 0, 0.55);
}

.timeline-action-btn,
.timeline-skip-btn {
  position: relative;
  overflow: hidden;
  cursor: pointer;
  min-height: 44px;
  padding: 8px 16px;
  border-radius: 999px;
  font: inherit;
  font-size: 13px;
  touch-action: manipulation;
  user-select: none;
}

.timeline-action-btn {
  border: 1px solid #f4d9a3;
  background: linear-gradient(135deg, #f6dca8, #c79445);
  color: #1f140a;
  font-weight: 700;
}

.timeline-action-btn.is-hold {
  background: #2b2116;
  color: #f6e7cb;
  touch-action: none;
  -webkit-touch-callout: none;
}

.hold-fill {
  position: absolute;
  inset: 0 auto 0 0;
  background: linear-gradient(135deg, rgba(246, 220, 168, 0.48), rgba(199, 148, 69, 0.72));
  pointer-events: none;
}

.hold-label {
  position: relative;
  z-index: 1;
}

.timeline-skip-btn {
  border: 1px solid rgba(216, 177, 110, 0.36);
  background: rgba(255, 255, 255, 0.06);
  color: #e6dac6;
}

.pending-art-card {
  width: 100%;
  height: 100%;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 28px;
  text-align: center;
  background: radial-gradient(circle at center, #26201a 0%, #14110e 100%);
}

.pending-badge {
  font-size: 12px;
  padding: 4px 12px;
  border-radius: 999px;
  background: rgba(216, 177, 110, 0.15);
  border: 1px solid rgba(216, 177, 110, 0.35);
  color: #f4d9a3;
  margin-bottom: 14px;
}

.pending-title {
  font-size: 24px;
  color: #fff3dd;
  margin-bottom: 14px;
}

.pending-prompt {
  font-size: 13px;
  line-height: 1.65;
  color: #a99b87;
  max-width: 520px;
}

.pending-hint {
  margin-top: 20px;
  font-size: 12px;
  color: #d8b16e;
}
</style>
