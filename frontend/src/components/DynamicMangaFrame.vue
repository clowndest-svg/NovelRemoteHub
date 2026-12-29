<template>
  <div
    ref="stageRef"
    class="motion-stage"
    :class="{ 'is-cinema': mode === 'cinema', 'is-webtoon': mode === 'webtoon' }"
    @mousemove="onMouseMove"
    @mouseleave="onMouseLeave"
  >
    <template v-if="page.has_image && page.image_rel_path">
      <!-- Layer 1: Full Uncropped Artwork (No head clipping!) -->
      <div class="artwork-wrap" :style="parallaxStyle">
        <img
          :key="`${page.page_number}-${animTick}-${motion.camera}`"
          :src="assetUrl(page.image_rel_path)"
          :alt="page.title"
          class="comic-artwork"
          :style="cameraStyle"
        />
      </div>

      <!-- Layer 2: Localized Dynamic Lighting Pools -->
      <div class="lighting-layer" :class="`light-${motion.light_effect || 'lantern_flicker'}`"></div>

      <!-- Layer 3: Real-time Scene-Aware Canvas (Shared rAF + Offscreen Glow Sprites) -->
      <canvas ref="canvasRef" class="particle-canvas"></canvas>

      <!-- Layer 4: Animated Manga Dialogue Speech Bubbles -->
      <div v-if="showBubbles && bubbles.length > 0" class="bubbles-layer">
        <div
          v-for="(b, idx) in bubbles"
          :key="`${page.page_number}-b-${idx}-${animTick}`"
          class="manga-bubble"
          :class="[`style-${b.style || 'speech'}`, `tail-${b.tail || 'bottom'}`]"
          :style="bubbleStyle(b, idx)"
        >
          <span v-if="b.speaker" class="bubble-speaker">{{ b.speaker }}</span>
          <span class="bubble-text">{{ b.text }}</span>
        </div>
      </div>
    </template>

    <!-- Fallback Card when page is still queued for drawing -->
    <div v-else class="pending-art-card">
      <div class="pending-badge">第 {{ page.page_number }} 幕 · 待绘制多格分镜</div>
      <h3 class="font-serif-tang pending-title">{{ page.title }}</h3>
      <p class="pending-prompt">{{ page.prompt || "本幕分镜正在制作校样中，发布后即可观看完整画页。" }}</p>
      <div class="pending-hint">画页尚未发布，可先查看分镜文字。</div>
    </div>
  </div>
</template>

<script>
// Shared single-rAF scheduler & cached offscreen radial glow sprites across all webtoon frames
const activeFrameCallbacks = new Set();
let sharedRafId = null;
let lastSharedNow = 0;
const glowSpriteCache = new Map();

function tickSharedFrames(now) {
  sharedRafId = null;
  if (activeFrameCallbacks.size === 0 || (typeof document !== "undefined" && document.hidden)) {
    lastSharedNow = 0;
    return;
  }
  const dt = lastSharedNow > 0 ? Math.min(0.05, Math.max(0.004, (now - lastSharedNow) / 1000)) : 0.016;
  lastSharedNow = now;
  for (const cb of activeFrameCallbacks) {
    cb(dt);
  }
  if (activeFrameCallbacks.size > 0 && typeof requestAnimationFrame === "function") {
    sharedRafId = requestAnimationFrame(tickSharedFrames);
  }
}

function registerSharedFrame(cb) {
  activeFrameCallbacks.add(cb);
  if (sharedRafId === null && typeof requestAnimationFrame === "function") {
    lastSharedNow = 0;
    sharedRafId = requestAnimationFrame(tickSharedFrames);
  }
}

function unregisterSharedFrame(cb) {
  activeFrameCallbacks.delete(cb);
  if (activeFrameCallbacks.size === 0 && sharedRafId !== null && typeof cancelAnimationFrame === "function") {
    cancelAnimationFrame(sharedRafId);
    sharedRafId = null;
    lastSharedNow = 0;
  }
}

function getGlowSprite(rgb) {
  if (typeof document === "undefined") return null;
  let sprite = glowSpriteCache.get(rgb);
  if (sprite) return sprite;
  const size = 32;
  const half = size / 2;
  const c = document.createElement("canvas");
  c.width = size;
  c.height = size;
  const gCtx = c.getContext("2d");
  if (!gCtx) return null;
  const grad = gCtx.createRadialGradient(half, half, 1, half, half, half);
  grad.addColorStop(0, `rgba(${rgb}, 1)`);
  grad.addColorStop(0.35, `rgba(${rgb}, 0.55)`);
  grad.addColorStop(1, `rgba(${rgb}, 0)`);
  gCtx.fillStyle = grad;
  gCtx.beginPath();
  gCtx.arc(half, half, half, 0, Math.PI * 2);
  gCtx.fill();
  if (glowSpriteCache.size > 16) glowSpriteCache.clear();
  glowSpriteCache.set(rgb, c);
  return c;
}
</script>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { assetUrl } from "../utils/urlBase";

const props = defineProps({
  page: { type: Object, required: true },
  mode: { type: String, default: "cinema" },
  active: { type: Boolean, default: true },
  showSubtitles: { type: Boolean, default: true },
  showBubbles: { type: Boolean, default: true },
  speedMultiplier: { type: Number, default: 1.0 },
  animTick: { type: Number, default: 0 }
});

const reducedMotion =
  typeof window !== "undefined" && typeof window.matchMedia === "function"
    ? window.matchMedia("(prefers-reduced-motion: reduce)")
    : null;
const stageRef = ref(null);
const canvasRef = ref(null);
const tilt = ref({ x: 0, y: 0 });
const inViewport = ref(true);

let particles = [];
let localizedSparks = [];
let mistPuffs = [];
let tClock = 0;
let logicalW = 640;
let logicalH = 850;
let resizeObserver = null;
let intersectionObserver = null;

const motion = computed(() => ({
  camera: "still",
  duration_ms: 6200,
  particle_type: "snow",
  particle_density: 32,
  light_effect: "lantern_flicker",
  parallax_depth: 6,
  effect_zones: [],
  ...(props.page.motion_config || {})
}));

const bubbles = computed(() => props.page.bubbles || []);
const shouldAnimate = computed(() => Boolean(props.active && (props.mode !== "webtoon" || inViewport.value)));

const parallaxStyle = computed(() => {
  const depth = Math.min(8, Number(motion.value.parallax_depth || 6));
  return {
    transform: `perspective(1400px) rotateX(${tilt.value.y * -0.15}deg) rotateY(${tilt.value.x * 0.15}deg) translate3d(${tilt.value.x * depth}px, ${tilt.value.y * depth}px, 0)`
  };
});

const cameraStyle = computed(() => {
  const cam = motion.value.camera || "still";
  if (cam === "still") {
    return { animationName: "none", transform: "scale(1)" };
  }
  const camMap = {
    slow_zoom_in: "cam-slow-zoom-in",
    slow_zoom_out: "cam-slow-zoom-out",
    pan_right: "cam-pan-right",
    pan_left: "cam-pan-left",
    pan_up: "cam-pan-up",
    pan_down: "cam-pan-down",
    gentle_sway: "cam-gentle-sway",
    impact_shake: "cam-impact-shake",
    bounce_zoom: "cam-bounce-zoom"
  };
  const animName = camMap[cam] || "none";
  const dur = Math.max(3000, (motion.value.duration_ms || 6000) / Math.max(0.4, props.speedMultiplier));
  return {
    animationName: shouldAnimate.value ? animName : "none",
    animationDuration: `${dur}ms`,
    animationTimingFunction: "ease-in-out",
    animationIterationCount: "infinite",
    animationDirection: cam === "impact_shake" ? "normal" : "alternate"
  };
});

function bubbleStyle(b, idx) {
  const rawX = Number(b.x ?? 50);
  const rawY = Number(b.y ?? 20);
  const safeX = Math.max(32, Math.min(68, rawX));
  const style = {
    left: `${safeX}%`,
    animationDelay: `${idx * 220}ms`
  };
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

function onMouseMove(e) {
  if (!stageRef.value) return;
  const rect = stageRef.value.getBoundingClientRect();
  if (!rect.width || !rect.height) return;
  const nx = ((e.clientX - rect.left) / rect.width - 0.5) * 2;
  const ny = ((e.clientY - rect.top) / rect.height - 0.5) * 2;
  tilt.value = { x: nx, y: ny };
}

function onMouseLeave() {
  tilt.value = { x: 0, y: 0 };
}

function spawnParticle(w, h, type) {
  const depth = 0.4 + Math.random() * 0.9;
  const p = {
    x: Math.random() * w,
    y: Math.random() * h,
    r: (1.2 + Math.random() * 2.5) * depth,
    vx: (Math.random() - 0.5) * 0.45 * depth,
    vy: (0.45 + Math.random() * 1.1) * depth,
    alpha: 0.25 + Math.random() * 0.55,
    phase: Math.random() * Math.PI * 2,
    depth
  };
  if (type === "embers" || type === "fox_spirit" || type === "fireflies_warm") {
    p.vy = -(0.35 + Math.random() * 0.95);
    p.vx = (Math.random() - 0.5) * 0.6;
  } else if (type === "rain") {
    p.vx = -2.0;
    p.vy = 10 + Math.random() * 5;
    p.r = 10 + Math.random() * 9;
  } else if (type === "petals") {
    p.vx = 0.65 + Math.random() * 0.95;
    p.vy = 0.55 + Math.random() * 0.75;
    p.r = 2.6 + Math.random() * 2.6;
  }
  return p;
}

function drawFlameZone(ctx, cx, cy, rad, colorMode, t) {
  const flicker = 0.86 + 0.14 * Math.sin(t * 7.3 + cx) + 0.08 * Math.cos(t * 13.1);
  const sway = Math.sin(t * 4.5 + cy) * (rad * 0.14);

  ctx.save();
  ctx.globalCompositeOperation = "screen";
  const haloR = rad * 3.4 * flicker;
  const grad = ctx.createRadialGradient(cx, cy, 2, cx, cy, haloR);
  if (colorMode === "torch" || colorMode === "hearth") {
    grad.addColorStop(0, "rgba(255, 200, 100, 0.55)");
    grad.addColorStop(0.35, "rgba(255, 118, 32, 0.24)");
    grad.addColorStop(1, "rgba(255, 80, 10, 0)");
  } else {
    grad.addColorStop(0, "rgba(255, 224, 145, 0.48)");
    grad.addColorStop(0.4, "rgba(255, 165, 65, 0.18)");
    grad.addColorStop(1, "rgba(255, 140, 40, 0)");
  }
  ctx.fillStyle = grad;
  ctx.beginPath();
  ctx.arc(cx, cy, haloR, 0, Math.PI * 2);
  ctx.fill();

  const fh = rad * 1.15 * flicker;
  const fw = rad * 0.42;
  ctx.beginPath();
  ctx.moveTo(cx - fw * 0.5, cy + fh * 0.2);
  ctx.quadraticCurveTo(cx - fw * 0.7, cy - fh * 0.35, cx + sway, cy - fh);
  ctx.quadraticCurveTo(cx + fw * 0.7, cy - fh * 0.35, cx + fw * 0.5, cy + fh * 0.2);
  ctx.closePath();
  const fGrad = ctx.createLinearGradient(cx, cy + fh * 0.2, cx + sway, cy - fh);
  fGrad.addColorStop(0, "rgba(255, 250, 210, 0.72)");
  fGrad.addColorStop(0.5, "rgba(255, 152, 42, 0.48)");
  fGrad.addColorStop(1, "rgba(255, 72, 12, 0)");
  ctx.fillStyle = fGrad;
  ctx.fill();
  ctx.restore();
}

function drawSpiritWisp(ctx, cx, cy, rad, colorMode, t) {
  ctx.save();
  ctx.globalCompositeOperation = "screen";
  const pulse = 0.8 + 0.2 * Math.sin(t * 2.8 + cx * 0.05);
  const rgb =
    colorMode === "blue"
      ? "82, 196, 255"
      : colorMode === "crimson"
      ? "245, 78, 106"
      : "255, 214, 112";

  const grad = ctx.createRadialGradient(cx, cy, 2, cx, cy, rad * 2.2 * pulse);
  grad.addColorStop(0, `rgba(${rgb}, 0.52)`);
  grad.addColorStop(0.45, `rgba(${rgb}, 0.2)`);
  grad.addColorStop(1, `rgba(${rgb}, 0)`);
  ctx.fillStyle = grad;
  ctx.beginPath();
  ctx.arc(cx, cy, rad * 2.2 * pulse, 0, Math.PI * 2);
  ctx.fill();

  ctx.strokeStyle = `rgba(${rgb}, 0.55)`;
  ctx.lineWidth = 2.2;
  ctx.beginPath();
  for (let i = 0; i <= 14; i++) {
    const prog = i / 14;
    const px = cx + Math.sin(t * 3 + prog * 4.2) * (rad * 0.35);
    const py = cy - prog * rad * 1.4;
    if (i === 0) ctx.moveTo(px, py);
    else ctx.lineTo(px, py);
  }
  ctx.stroke();
  ctx.restore();
}

function drawFireworks(ctx, cx, cy, rad, t) {
  ctx.save();
  ctx.globalCompositeOperation = "screen";
  const cycle = (t * 0.7) % 1;
  const rNow = rad * (0.3 + cycle * 1.4);
  const alpha = Math.max(0, 1 - cycle);
  for (let a = 0; a < 12; a++) {
    const ang = (a / 12) * Math.PI * 2 + Math.floor(t * 0.7) * 0.4;
    const sx = cx + Math.cos(ang) * rNow;
    const sy = cy + Math.sin(ang) * rNow;
    ctx.strokeStyle = `rgba(255, ${180 + (a % 3) * 25}, 90, ${alpha * 0.75})`;
    ctx.lineWidth = 1.6;
    ctx.beginPath();
    ctx.moveTo(cx + Math.cos(ang) * (rNow * 0.45), cy + Math.sin(ang) * (rNow * 0.45));
    ctx.lineTo(sx, sy);
    ctx.stroke();
  }
  ctx.restore();
}

function syncCanvasResolution() {
  const stage = stageRef.value;
  const canvas = canvasRef.value;
  if (!stage || !canvas) return null;
  const cssW = Math.max(1, stage.clientWidth || 640);
  const cssH = Math.max(1, stage.clientHeight || 850);
  const dpr = Math.min((typeof window !== "undefined" && window.devicePixelRatio) || 1, 2);
  const targetW = Math.round(cssW * dpr);
  const targetH = Math.round(cssH * dpr);
  const prevW = logicalW;
  const prevH = logicalH;
  logicalW = cssW;
  logicalH = cssH;
  if (canvas.width !== targetW || canvas.height !== targetH) {
    canvas.width = targetW;
    canvas.height = targetH;
    if (prevW > 0 && prevH > 0 && particles.length > 0) {
      const rx = cssW / prevW;
      const ry = cssH / prevH;
      for (const p of particles) {
        p.x *= rx;
        p.y *= ry;
      }
    }
  }
  const ctx = canvas.getContext("2d");
  if (ctx) ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  return ctx;
}

function stepParticlesFrame(dt) {
  if (!shouldAnimate.value || !canvasRef.value) return;
  const ctx = canvasRef.value.getContext("2d");
  if (!ctx) return;

  const speed = Math.max(0.5, props.speedMultiplier);
  const frameScale = (dt / 0.016) * speed;
  tClock += dt * speed;
  const w = logicalW;
  const h = logicalH;
  ctx.clearRect(0, 0, w, h);

  const activeZones = motion.value.effect_zones || [];
  for (const z of activeZones) {
    const cx = (z.x / 100) * w;
    const cy = (z.y / 100) * h;
    const rad = (z.radius || 32) * (w / 720);
    if (z.type === "flame") {
      drawFlameZone(ctx, cx, cy, rad, z.color || "warm", tClock);
    } else if (z.type === "spirit_wisp") {
      drawSpiritWisp(ctx, cx, cy, rad, z.color || "crimson", tClock);
    } else if (z.type === "fireworks") {
      drawFireworks(ctx, cx, cy, rad, tClock);
    }
  }

  for (const sp of localizedSparks) {
    sp.life += 0.012 * frameScale;
    if (sp.life > 1) {
      sp.life = 0;
      sp.ox = (Math.random() - 0.5) * (sp.rad * 0.4);
    }
    const sx = (sp.zx / 100) * w + sp.ox + Math.sin(tClock * 4 + sp.life * 6) * 5;
    const sy = (sp.zy / 100) * h - sp.life * (sp.rad * 2.1);
    const a = Math.sin(sp.life * Math.PI) * 0.85;
    ctx.fillStyle = `rgba(255, 200, 95, ${a})`;
    ctx.beginPath();
    ctx.arc(sx, sy, 1.8, 0, Math.PI * 2);
    ctx.fill();
  }

  for (const mf of mistPuffs) {
    mf.life += 0.0055 * frameScale;
    if (mf.life > 1) {
      mf.life = 0;
      mf.ox = (Math.random() - 0.5) * (mf.rad * 0.45);
    }
    const mx = (mf.zx / 100) * w + mf.ox + Math.sin(tClock * 1.8 + mf.life * 5) * 9;
    const my = (mf.zy / 100) * h - mf.life * (mf.rad * 2.2);
    const mr = mf.rad * 0.45 * (0.6 + mf.life * 0.8);
    const a = Math.sin(mf.life * Math.PI) * 0.24;
    const g = ctx.createRadialGradient(mx, my, 2, mx, my, mr);
    if (mf.color === "crimson") {
      g.addColorStop(0, `rgba(255, 110, 128, ${a})`);
      g.addColorStop(1, "rgba(255, 80, 100, 0)");
    } else if (mf.color === "dark") {
      g.addColorStop(0, `rgba(90, 85, 82, ${a * 1.25})`);
      g.addColorStop(1, "rgba(50, 48, 46, 0)");
    } else {
      g.addColorStop(0, `rgba(240, 245, 255, ${a})`);
      g.addColorStop(1, "rgba(240, 245, 255, 0)");
    }
    ctx.fillStyle = g;
    ctx.beginPath();
    ctx.arc(mx, my, mr, 0, Math.PI * 2);
    ctx.fill();
  }

  const type = motion.value.particle_type || "snow";
  for (let i = 0; i < particles.length; i++) {
    const p = particles[i];
    p.phase += 0.025 * frameScale;
    p.x += (p.vx + (type === "snow" || type === "petals" ? Math.sin(p.phase) * 0.35 : 0)) * frameScale;
    p.y += p.vy * frameScale;

    if (p.y > h + 20) {
      p.y = -15;
      p.x = Math.random() * w;
    } else if (p.y < -20) {
      p.y = h + 15;
      p.x = Math.random() * w;
    }
    if (p.x > w + 20) p.x = -15;
    if (p.x < -20) p.x = w + 15;

    if (type === "snow") {
      ctx.fillStyle = `rgba(248, 251, 255, ${p.alpha * 0.78})`;
      ctx.beginPath();
      ctx.arc(p.x, p.y, p.r, 0, Math.PI * 2);
      ctx.fill();
    } else if (type === "embers" || type === "fireflies_warm" || type === "dust_gold" || type === "fox_spirit") {
      const glow =
        type === "fox_spirit"
          ? motion.value.light_effect === "blue_fox_fire"
            ? "102, 204, 255"
            : "255, 118, 136"
          : type === "dust_gold"
          ? "244, 217, 163"
          : "255, 178, 86";
      const alpha = type === "fox_spirit" ? p.alpha : p.alpha * (0.6 + 0.4 * Math.sin(p.phase));
      const sprite = getGlowSprite(glow);
      if (sprite) {
        const drawR = p.r * (type === "fox_spirit" ? 3.4 : 2.8);
        ctx.save();
        ctx.globalAlpha = Math.max(0, Math.min(1, alpha));
        ctx.drawImage(sprite, p.x - drawR, p.y - drawR, drawR * 2, drawR * 2);
        ctx.restore();
      } else {
        ctx.fillStyle = `rgba(${glow}, ${alpha})`;
        ctx.beginPath();
        ctx.arc(p.x, p.y, p.r, 0, Math.PI * 2);
        ctx.fill();
      }
    } else if (type === "petals") {
      ctx.save();
      ctx.translate(p.x, p.y);
      ctx.rotate(p.phase);
      ctx.fillStyle = `rgba(255, 198, 208, ${p.alpha})`;
      ctx.beginPath();
      ctx.ellipse(0, 0, p.r, p.r * 0.55, 0, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    } else if (type === "rain") {
      ctx.strokeStyle = `rgba(205, 224, 255, ${p.alpha * 0.55})`;
      ctx.lineWidth = 1.2;
      ctx.beginPath();
      ctx.moveTo(p.x, p.y);
      ctx.lineTo(p.x - 3, p.y + p.r);
      ctx.stroke();
    }
  }
}

function seedParticles() {
  const ctx = syncCanvasResolution();
  if (!ctx) return;
  const type = motion.value.particle_type || "snow";
  const count = Math.min(85, Math.max(8, Number(motion.value.particle_density || 32)));
  particles = Array.from({ length: count }, () => spawnParticle(logicalW, logicalH, type));

  const zones = motion.value.effect_zones || [];
  localizedSparks = [];
  mistPuffs = [];
  zones.forEach((z) => {
    if (z.type === "flame") {
      for (let i = 0; i < 10; i++) {
        localizedSparks.push({
          zx: z.x,
          zy: z.y,
          rad: z.radius || 30,
          ox: (Math.random() - 0.5) * 14,
          oy: -Math.random() * 42,
          life: Math.random()
        });
      }
    } else if (z.type === "steam" || z.type === "smoke") {
      for (let i = 0; i < 8; i++) {
        mistPuffs.push({
          zx: z.x,
          zy: z.y,
          rad: z.radius || 44,
          color: z.color || "mist",
          ox: (Math.random() - 0.5) * 18,
          oy: -Math.random() * 55,
          life: Math.random()
        });
      }
    }
  });
}

function syncLoopRegistration() {
  if (
    !shouldAnimate.value ||
    !canvasRef.value ||
    reducedMotion?.matches ||
    (typeof document !== "undefined" && document.hidden)
  ) {
    unregisterSharedFrame(stepParticlesFrame);
    return;
  }
  if (!particles.length) {
    seedParticles();
  } else {
    syncCanvasResolution();
  }
  registerSharedFrame(stepParticlesFrame);
}

function restartParticles() {
  unregisterSharedFrame(stepParticlesFrame);
  particles = [];
  syncLoopRegistration();
}

function stopParticles() {
  unregisterSharedFrame(stepParticlesFrame);
}

function bindObservers() {
  resizeObserver?.disconnect();
  intersectionObserver?.disconnect();
  if (!stageRef.value) return;
  if (typeof ResizeObserver !== "undefined") {
    resizeObserver = new ResizeObserver(() => {
      syncCanvasResolution();
    });
    resizeObserver.observe(stageRef.value);
  }
  if (props.mode === "webtoon" && typeof IntersectionObserver !== "undefined") {
    intersectionObserver = new IntersectionObserver(
      (entries) => {
        const entry = entries[0];
        if (entry) {
          inViewport.value = entry.isIntersecting;
        }
      },
      { rootMargin: "80px 0px", threshold: 0.02 }
    );
    intersectionObserver.observe(stageRef.value);
  } else {
    inViewport.value = true;
  }
}

watch(
  () => [props.page.page_number, props.page.has_image, motion.value.particle_type, motion.value.particle_density, motion.value.effect_zones],
  restartParticles,
  { deep: true, flush: "post" }
);

watch([shouldAnimate, () => props.mode], ([, mode], [, prevMode]) => {
  if (mode !== prevMode) bindObservers();
  syncLoopRegistration();
}, { flush: "post" });

onMounted(() => {
  bindObservers();
  reducedMotion?.addEventListener?.("change", syncLoopRegistration);
  if (typeof document !== "undefined") {
    document.addEventListener("visibilitychange", syncLoopRegistration);
  }
  restartParticles();
});

onBeforeUnmount(() => {
  resizeObserver?.disconnect();
  intersectionObserver?.disconnect();
  reducedMotion?.removeEventListener?.("change", syncLoopRegistration);
  if (typeof document !== "undefined") {
    document.removeEventListener("visibilitychange", syncLoopRegistration);
  }
  stopParticles();
});
</script>

<style scoped>
.motion-stage {
  position: relative;
  overflow: hidden;
  border-radius: 14px;
  border: 1px solid rgba(216, 177, 110, 0.3);
  background: #0d0b09;
  box-shadow: 0 24px 60px rgba(0, 0, 0, 0.72);
}

/* Full uncropped vertical 3:4 fit inside available viewport */
.motion-stage.is-cinema {
  height: 100%;
  width: auto;
  max-width: 100%;
  aspect-ratio: 3 / 4;
  margin: 0 auto;
}

@media (max-width: 768px) {
  .motion-stage.is-cinema {
    width: 100%;
    height: auto;
    max-height: 100%;
    aspect-ratio: 3 / 4;
  }
}

.motion-stage.is-webtoon {
  width: 100%;
  max-width: 680px;
  aspect-ratio: 3 / 4;
  margin: 0 auto 24px;
}

.artwork-wrap {
  position: absolute;
  inset: 0;
  transition: transform 0.25s ease-out;
  will-change: transform;
}

.comic-artwork {
  width: 100%;
  height: 100%;
  object-fit: contain;
  display: block;
  user-select: none;
  pointer-events: none;
}

.lighting-layer {
  position: absolute;
  inset: 0;
  pointer-events: none;
  mix-blend-mode: screen;
}

.light-lantern_flicker,
.light-hearth_glow,
.light-sunset_warmth {
  background: radial-gradient(circle at 68% 45%, rgba(255, 185, 92, 0.16), transparent 55%);
  animation: light-flicker 3.8s ease-in-out infinite;
}

.light-crimson_well_pulse {
  background: radial-gradient(circle at 30% 62%, rgba(232, 74, 95, 0.22), transparent 56%);
  animation: light-pulse 3.4s ease-in-out infinite;
}

.light-torch_pulse {
  background: radial-gradient(circle at 20% 25%, rgba(255, 128, 48, 0.2), transparent 52%);
  animation: light-flicker 2.6s ease-in-out infinite;
}

.light-rune_flash,
.light-firecracker_flash {
  background: radial-gradient(circle at 50% 45%, rgba(255, 224, 130, 0.25), transparent 62%);
  animation: light-flash 4.2s ease-in-out infinite;
}

.light-blue_fox_fire {
  background: radial-gradient(circle at 36% 28%, rgba(72, 184, 255, 0.22), transparent 52%);
  animation: light-pulse 3.2s ease-in-out infinite;
}

.light-moonlight_halo,
.light-cold_contrast {
  background: radial-gradient(circle at 50% 18%, rgba(164, 206, 255, 0.18), transparent 60%);
  animation: light-pulse 5s ease-in-out infinite;
}

.light-sunbeam_shimmer {
  background: linear-gradient(125deg, rgba(255, 228, 174, 0.18) 0%, transparent 55%);
  animation: light-pulse 4.5s ease-in-out infinite;
}

.particle-canvas {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  pointer-events: none;
  z-index: 3;
}

/* Manga Dialogue Speech Bubbles */
.bubbles-layer {
  position: absolute;
  inset: 0;
  pointer-events: none;
  z-index: 4;
}

@keyframes bubble-pop {
  0% { opacity: 0; }
  100% { opacity: 1; }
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
  animation: bubble-pop 0.42s ease-out both;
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

.pending-art-card {
  width: 100%;
  height: 100%;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 36px;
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
