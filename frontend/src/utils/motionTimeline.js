export const MOTION_TIMELINE_SCHEMA = 'motion-timeline/v1';
export const DEFAULT_RUNWAY_VH = 160;
export const TIMELINE_IMAGE_ASSET_RE = /^motion_\d{2,}_[a-z0-9-]+\.(?:webp|png)$/;
export const TIMELINE_AUDIO_ASSET_RE = /^motion_\d{2,}_[a-z0-9-]+\.(?:mp3|ogg)$/;

export function clamp(value, min, max) {
  const num = Number(value);
  if (!Number.isFinite(num)) return min;
  return Math.min(max, Math.max(min, num));
}

export function clamp01(value) {
  return clamp(value, 0, 1);
}

function isPlainObject(value) {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
}

function inRange(value, min, max) {
  return typeof value === 'number' && Number.isFinite(value) && value >= min && value <= max;
}

function optionalInRange(value, fallback, min, max) {
  if (value === undefined) return fallback;
  return inRange(value, min, max) ? value : null;
}

export function isSafeTimelineImageAsset(filename) {
  return typeof filename === 'string' && TIMELINE_IMAGE_ASSET_RE.test(filename);
}

export function isSafeTimelineAudioAsset(filename) {
  return typeof filename === 'string' && TIMELINE_AUDIO_ASSET_RE.test(filename);
}

export function hasMotionTimelineSchema(config) {
  return isPlainObject(config) && config.schema_version === MOTION_TIMELINE_SCHEMA;
}

function parseOrderedTrack(rawFrames, parseItem) {
  if (!Array.isArray(rawFrames) || rawFrames.length < 2 || rawFrames.length > 12) return null;
  const parsed = [];
  let prevT = -Infinity;
  for (let i = 0; i < rawFrames.length; i++) {
    const raw = rawFrames[i];
    if (!isPlainObject(raw) || !inRange(raw.t, 0, 1)) return null;
    if (i === 0 && raw.t !== 0) return null;
    if (i === rawFrames.length - 1 && raw.t !== 1) return null;
    if (raw.t <= prevT) return null;
    prevT = raw.t;
    const item = parseItem(raw);
    if (!item) return null;
    parsed.push(item);
  }
  return parsed;
}

function parseCameraTrack(rawFrames) {
  return parseOrderedTrack(rawFrames, (raw) => {
    const x = optionalInRange(raw.x, 0, -100, 100);
    const y = optionalInRange(raw.y, 0, -100, 100);
    const scale = optionalInRange(raw.scale, 1, 0.2, 4);
    const rotate = optionalInRange(raw.rotate, 0, -180, 180);
    if (x === null || y === null || scale === null || rotate === null) return null;
    return { t: raw.t, x, y, scale, rotate };
  });
}

function parseLayerKeyframes(rawFrames) {
  return parseOrderedTrack(rawFrames, (raw) => {
    const x = optionalInRange(raw.x, 0, -100, 100);
    const y = optionalInRange(raw.y, 0, -100, 100);
    const scale = optionalInRange(raw.scale, 1, 0.2, 4);
    const rotate = optionalInRange(raw.rotate, 0, -180, 180);
    const opacity = optionalInRange(raw.opacity, 1, 0, 1);
    if (x === null || y === null || scale === null || rotate === null || opacity === null) return null;
    return { t: raw.t, x, y, scale, rotate, opacity };
  });
}

function parseLayers(rawLayers) {
  if (!Array.isArray(rawLayers) || rawLayers.length < 2 || rawLayers.length > 10) return null;
  const layers = [];
  const seenIds = new Set();
  const distinctSources = new Set();
  for (const raw of rawLayers) {
    if (!isPlainObject(raw) || typeof raw.id !== 'string') return null;
    const id = raw.id.trim();
    if (!id || seenIds.has(id)) return null;
    seenIds.add(id);
    if (!isSafeTimelineImageAsset(raw.src)) return null;
    distinctSources.add(raw.src);
    if (!Array.isArray(raw.rect) || raw.rect.length !== 4) return null;
    const [left, top, width, height] = raw.rect;
    if (!inRange(left, -1, 2) || !inRange(top, -1, 2) || !inRange(width, 0.01, 3) || !inRange(height, 0.01, 3)) {
      return null;
    }
    const keyframes = parseLayerKeyframes(raw.keyframes);
    if (!keyframes) return null;
    layers.push({ id, src: raw.src, rect: [left, top, width, height], keyframes });
  }
  if (distinctSources.size < 2) return null;
  return layers;
}

function parsePanelMask(rawFrames) {
  return parseOrderedTrack(rawFrames, (raw) => {
    if (!Array.isArray(raw.inset) || raw.inset.length !== 4) return null;
    const [top, right, bottom, left] = raw.inset;
    if (!inRange(top, 0, 45) || !inRange(right, 0, 45) || !inRange(bottom, 0, 45) || !inRange(left, 0, 45)) {
      return null;
    }
    return { t: raw.t, inset: [top, right, bottom, left] };
  });
}

function parseInteraction(raw) {
  if (raw == null) return null;
  if (!isPlainObject(raw)) return undefined;
  if (raw.trigger !== 'click' && raw.trigger !== 'hold') return undefined;
  if (typeof raw.label !== 'string' || !raw.label.trim()) return undefined;
  if (!inRange(raw.at_t, 0.1, 0.9)) return undefined;
  let holdMs = 0;
  if (raw.trigger === 'hold') {
    if (!inRange(raw.hold_ms, 350, 2500)) return undefined;
    holdMs = raw.hold_ms;
  }
  return {
    trigger: raw.trigger,
    label: raw.label.trim(),
    at_t: raw.at_t,
    hold_ms: holdMs
  };
}

function parseAudio(raw) {
  if (raw == null) return null;
  if (!isPlainObject(raw)) return undefined;
  if (!isSafeTimelineAudioAsset(raw.src)) return undefined;
  if (!inRange(raw.at_t, 0, 1)) return undefined;
  const gain = optionalInRange(raw.gain, 1, 0, 1);
  if (gain === null) return undefined;
  return { src: raw.src, at_t: raw.at_t, gain };
}

export function parseMotionTimeline(config) {
  if (!hasMotionTimelineSchema(config)) return null;
  const runwayVh = optionalInRange(config.runway_vh, DEFAULT_RUNWAY_VH, 80, 240);
  if (runwayVh === null) return null;
  const cameraTrack = parseCameraTrack(config.camera_track);
  const layers = parseLayers(config.layers);
  const panelMask = parsePanelMask(config.panel_mask);
  const interaction = parseInteraction(config.interaction);
  const audio = parseAudio(config.audio);
  if (!cameraTrack || !layers || !panelMask || interaction === undefined || audio === undefined) {
    return null;
  }
  return {
    schema_version: MOTION_TIMELINE_SCHEMA,
    runway_vh: runwayVh,
    camera_track: cameraTrack,
    layers,
    panel_mask: panelMask,
    interaction,
    audio
  };
}

export function isMotionTimeline(config) {
  return parseMotionTimeline(config) !== null;
}

export function volumeHasMotionTimeline(pages) {
  return Array.isArray(pages) && pages.some((p) => isMotionTimeline(p?.motion_config));
}

export function resolveTimelineAssetUrl(imageRelPath, filename, kind = 'image', resolver = (p) => p) {
  const valid = kind === 'audio' ? isSafeTimelineAudioAsset(filename) : isSafeTimelineImageAsset(filename);
  if (!valid || typeof imageRelPath !== 'string' || !imageRelPath.trim()) return '';
  const cleanPath = imageRelPath.split('#')[0].split('?')[0].replace(/\\/g, '/');
  const slashIdx = cleanPath.lastIndexOf('/');
  const parentDir = slashIdx >= 0 ? cleanPath.slice(0, slashIdx) : '';
  const targetPath = parentDir ? `${parentDir}/${filename}` : filename;
  return typeof resolver === 'function' ? resolver(targetPath) : targetPath;
}

export function collectTimelineAssetFiles(timeline) {
  if (!timeline) return { images: [], audio: '' };
  const images = [];
  const seen = new Set();
  for (const layer of timeline.layers || []) {
    if (layer?.src && !seen.has(layer.src)) {
      seen.add(layer.src);
      images.push(layer.src);
    }
  }
  return {
    images,
    audio: timeline.audio?.src || ''
  };
}

export function resolveEffectiveProgress(rawT, interaction, completed) {
  const clamped = clamp01(rawT);
  if (interaction && !completed && clamped >= interaction.at_t) {
    return { effectiveT: interaction.at_t, gated: true };
  }
  return { effectiveT: clamped, gated: false };
}

function lerp(a, b, ratio) {
  return a + (b - a) * ratio;
}

function interpolateTrack(frames, t, blend) {
  if (t <= frames[0].t) return blend(frames[0], frames[0], 0);
  const last = frames[frames.length - 1];
  if (t >= last.t) return blend(last, last, 0);
  for (let i = 0; i < frames.length - 1; i++) {
    const a = frames[i];
    const b = frames[i + 1];
    if (t >= a.t && t <= b.t) {
      const span = b.t - a.t;
      const ratio = span > 0 ? (t - a.t) / span : 0;
      return blend(a, b, ratio);
    }
  }
  return blend(last, last, 0);
}

export function evaluateTimelineFrame(timeline, rawT, { interactionCompleted = false } = {}) {
  const { effectiveT, gated } = resolveEffectiveProgress(rawT, timeline.interaction, interactionCompleted);
  const camera = interpolateTrack(timeline.camera_track, effectiveT, (a, b, r) => ({
    x: lerp(a.x, b.x, r),
    y: lerp(a.y, b.y, r),
    scale: lerp(a.scale, b.scale, r),
    rotate: lerp(a.rotate, b.rotate, r)
  }));
  const panelInset = interpolateTrack(timeline.panel_mask, effectiveT, (a, b, r) => [
    lerp(a.inset[0], b.inset[0], r),
    lerp(a.inset[1], b.inset[1], r),
    lerp(a.inset[2], b.inset[2], r),
    lerp(a.inset[3], b.inset[3], r)
  ]);
  const layers = timeline.layers.map((layer) => {
    const motion = interpolateTrack(layer.keyframes, effectiveT, (a, b, r) => ({
      x: lerp(a.x, b.x, r),
      y: lerp(a.y, b.y, r),
      scale: lerp(a.scale, b.scale, r),
      rotate: lerp(a.rotate, b.rotate, r),
      opacity: lerp(a.opacity, b.opacity, r)
    }));
    return {
      id: layer.id,
      src: layer.src,
      rect: layer.rect,
      ...motion
    };
  });
  return {
    rawT: clamp01(rawT),
    effectiveT,
    gated,
    camera,
    panelInset,
    layers
  };
}

function fmtNum(n) {
  return Number(n.toFixed(4));
}

export function formatCameraStyle(camera) {
  return {
    transform: `translate3d(${fmtNum(camera.x)}%, ${fmtNum(camera.y)}%, 0) scale(${fmtNum(camera.scale)}) rotate(${fmtNum(camera.rotate)}deg)`
  };
}

export function formatPanelMaskStyle(inset) {
  return {
    clipPath: `inset(${fmtNum(inset[0])}% ${fmtNum(inset[1])}% ${fmtNum(inset[2])}% ${fmtNum(inset[3])}%)`
  };
}

export function formatLayerStyle(layer) {
  return {
    left: `${fmtNum(layer.rect[0] * 100)}%`,
    top: `${fmtNum(layer.rect[1] * 100)}%`,
    width: `${fmtNum(layer.rect[2] * 100)}%`,
    height: `${fmtNum(layer.rect[3] * 100)}%`,
    transform: `translate3d(${fmtNum(layer.x)}%, ${fmtNum(layer.y)}%, 0) scale(${fmtNum(layer.scale)}) rotate(${fmtNum(layer.rotate)}deg)`,
    opacity: fmtNum(layer.opacity)
  };
}

export function computeRunwayProgress(itemRect, containerRect) {
  if (!itemRect || !containerRect) return 0;
  const travel = itemRect.height - containerRect.height;
  if (!(travel > 1)) return 0;
  return clamp01((containerRect.top - itemRect.top) / travel);
}

export function sampleWindowIndices(centerIdx, totalCount, radius = 1) {
  if (!Number.isFinite(totalCount) || totalCount <= 0) return [];
  const center = clamp(Math.trunc(centerIdx), 0, totalCount - 1);
  const r = Math.max(0, Math.trunc(radius));
  const start = Math.max(0, center - r);
  const end = Math.min(totalCount - 1, center + r);
  const indices = [];
  for (let i = start; i <= end; i++) {
    indices.push(i);
  }
  return indices;
}

export function createAudioCueController(atT) {
  const threshold = clamp01(atT);
  let armed = true;
  let movedAway = false;

  return {
    update(t, { active = true, soundEnabled = false, audioReady = true } = {}) {
      const pos = clamp01(t);
      if (threshold > 0) {
        if (pos < threshold) {
          armed = true;
          return false;
        }
        if (active && armed && pos >= threshold) {
          if (soundEnabled && !audioReady) {
            return false;
          }
          armed = false;
          return Boolean(soundEnabled);
        }
        return false;
      }
      if (pos > 0.02) {
        movedAway = true;
        return false;
      }
      if (movedAway && pos <= 0.005) {
        armed = true;
        movedAway = false;
      }
      if (active && soundEnabled && armed && pos <= 0.02) {
        if (!audioReady) {
          return false;
        }
        armed = false;
        return true;
      }
      return false;
    },
    reset() {
      armed = true;
      movedAway = false;
    }
  };
}
