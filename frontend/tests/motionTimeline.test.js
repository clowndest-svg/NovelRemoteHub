import assert from 'node:assert/strict';
import test from 'node:test';
import {
  DEFAULT_RUNWAY_VH,
  MOTION_TIMELINE_SCHEMA,
  collectTimelineAssetFiles,
  computeRunwayProgress,
  createAudioCueController,
  evaluateTimelineFrame,
  formatCameraStyle,
  formatLayerStyle,
  formatPanelMaskStyle,
  isMotionTimeline,
  isSafeTimelineAudioAsset,
  isSafeTimelineImageAsset,
  parseMotionTimeline,
  resolveEffectiveProgress,
  resolveTimelineAssetUrl,
  sampleWindowIndices,
  volumeHasMotionTimeline
} from '../src/utils/motionTimeline.js';

function makeTimeline(overrides = {}) {
  return {
    schema_version: MOTION_TIMELINE_SCHEMA,
    runway_vh: 180,
    camera_track: [
      { t: 0, x: 0, y: 0, scale: 1, rotate: 0 },
      { t: 1, x: -4, y: 2, scale: 1.2, rotate: 6 }
    ],
    layers: [
      {
        id: 'bg',
        src: 'motion_01_bg.webp',
        rect: [0, 0, 1, 1],
        keyframes: [
          { t: 0, x: 0, y: 0, scale: 1, rotate: 0, opacity: 1 },
          { t: 1, x: -6, y: 0, scale: 1.05, rotate: 0, opacity: 1 }
        ]
      },
      {
        id: 'hero',
        src: 'motion_01_hero.png',
        rect: [0.2, 0.25, 0.5, 0.6],
        keyframes: [
          { t: 0, x: -10, y: 8, scale: 0.9, rotate: -4, opacity: 0.4 },
          { t: 1, x: 10, y: -4, scale: 1.1, rotate: 4, opacity: 1 }
        ]
      }
    ],
    panel_mask: [
      { t: 0, inset: [12, 16, 12, 16] },
      { t: 1, inset: [0, 0, 0, 0] }
    ],
    ...overrides
  };
}

test('parseMotionTimeline validates contract defaults and rejects invalid shapes or unsafe assets', () => {
  const minimal = makeTimeline();
  delete minimal.runway_vh;
  minimal.camera_track = [{ t: 0 }, { t: 1 }];
  minimal.layers[0].keyframes = [{ t: 0 }, { t: 1 }];
  const parsed = parseMotionTimeline(minimal);
  assert.ok(parsed);
  assert.equal(parsed.runway_vh, DEFAULT_RUNWAY_VH);
  assert.deepEqual(parsed.camera_track[0], { t: 0, x: 0, y: 0, scale: 1, rotate: 0 });
  assert.deepEqual(parsed.layers[0].keyframes[0], { t: 0, x: 0, y: 0, scale: 1, rotate: 0, opacity: 1 });

  // Invalid cases
  assert.equal(parseMotionTimeline(null), null);
  assert.equal(parseMotionTimeline({ camera: 'still' }), null);
  assert.equal(parseMotionTimeline(makeTimeline({ runway_vh: 79 })), null);
  assert.equal(parseMotionTimeline(makeTimeline({ runway_vh: 241 })), null);
  assert.equal(parseMotionTimeline(makeTimeline({ camera_track: [{ t: 0.1 }, { t: 1 }] })), null);
  assert.equal(parseMotionTimeline(makeTimeline({ camera_track: [{ t: 0 }, { t: 0.5 }, { t: 0.5 }, { t: 1 }] })), null);
  assert.equal(parseMotionTimeline(makeTimeline({ camera_track: [{ t: 0, scale: 5 }, { t: 1 }] })), null);
  assert.equal(parseMotionTimeline(makeTimeline({ panel_mask: [{ t: 0, inset: [50, 0, 0, 0] }, { t: 1, inset: [0, 0, 0, 0] }] })), null);

  // Layers: duplicate src or <2 distinct images or unsafe path
  const sameSrc = makeTimeline();
  sameSrc.layers[1].src = sameSrc.layers[0].src;
  assert.equal(parseMotionTimeline(sameSrc), null);

  const dupId = makeTimeline();
  dupId.layers[1].id = dupId.layers[0].id;
  assert.equal(parseMotionTimeline(dupId), null);

  const badUrl = makeTimeline();
  badUrl.layers[0].src = 'https://evil.example/motion_01_bg.webp';
  assert.equal(parseMotionTimeline(badUrl), null);

  const traversal = makeTimeline();
  traversal.layers[0].src = '../motion_01_bg.webp';
  assert.equal(parseMotionTimeline(traversal), null);

  // Interaction & audio validation
  assert.equal(parseMotionTimeline(makeTimeline({ interaction: { trigger: 'hold', label: '蓄力', at_t: 0.5, hold_ms: 200 } })), null);
  assert.equal(parseMotionTimeline(makeTimeline({ interaction: { trigger: 'click', label: ' ', at_t: 0.5 } })), null);
  assert.equal(parseMotionTimeline(makeTimeline({ interaction: { trigger: 'click', label: '触发', at_t: 0.95 } })), null);
  assert.ok(parseMotionTimeline(makeTimeline({ interaction: { trigger: 'hold', label: '长按聚气', at_t: 0.6, hold_ms: 600 } })));
  assert.equal(parseMotionTimeline(makeTimeline({ audio: { src: 'motion_01_sfx.wav', at_t: 0.4, gain: 0.8 } })), null);
  assert.equal(parseMotionTimeline(makeTimeline({ audio: { src: 'motion_01_sfx.mp3', at_t: 0.4, gain: 1.5 } })), null);
  assert.ok(parseMotionTimeline(makeTimeline({ audio: { src: 'motion_01_sfx.ogg', at_t: 0.4, gain: 0.7 } })));
});

test('asset helpers validate names, resolve sibling directory URLs, and detect timeline volumes', () => {
  assert.equal(isSafeTimelineImageAsset('motion_01_bg-layer.webp'), true);
  assert.equal(isSafeTimelineImageAsset('motion_12_hero.png'), true);
  assert.equal(isSafeTimelineImageAsset('motion_1_short.png'), false);
  assert.equal(isSafeTimelineImageAsset('page_01.png'), false);
  assert.equal(isSafeTimelineAudioAsset('motion_02_drum.mp3'), true);
  assert.equal(isSafeTimelineAudioAsset('motion_02_drum.ogg'), true);
  assert.equal(isSafeTimelineAudioAsset('motion_02_drum.wav'), false);

  const revUrl = resolveTimelineAssetUrl(
    '/comics/qin/vol_02/rev_1234/page_01.png?v=1',
    'motion_01_hero.png',
    'image',
    (p) => `/comic${p}`
  );
  assert.equal(revUrl, '/comic/comics/qin/vol_02/rev_1234/motion_01_hero.png');
  assert.equal(resolveTimelineAssetUrl('/comics/qin/page_01.png', '../evil.png', 'image'), '');
  assert.equal(resolveTimelineAssetUrl('/comics/qin/page_01.png', 'motion_01_sfx.mp3', 'audio'), '/comics/qin/motion_01_sfx.mp3');

  const tl = parseMotionTimeline(makeTimeline({ audio: { src: 'motion_01_sfx.mp3', at_t: 0.5, gain: 0.8 } }));
  assert.deepEqual(collectTimelineAssetFiles(tl), {
    images: ['motion_01_bg.webp', 'motion_01_hero.png'],
    audio: 'motion_01_sfx.mp3'
  });

  assert.equal(isMotionTimeline(tl), true);
  assert.equal(volumeHasMotionTimeline([{ motion_config: { camera: 'still' } }]), false);
  assert.equal(volumeHasMotionTimeline([{ motion_config: { camera: 'still' } }, { motion_config: tl }]), true);
});

test('evaluateTimelineFrame linearly interpolates camera, independent layers, panel_mask, and gates interactions', () => {
  const tl = parseMotionTimeline(makeTimeline({
    interaction: { trigger: 'click', label: '点击破阵', at_t: 0.5 }
  }));

  const quarter = evaluateTimelineFrame(tl, 0.25);
  assert.equal(quarter.effectiveT, 0.25);
  assert.equal(quarter.gated, false);
  assert.equal(quarter.camera.x, -1);
  assert.equal(quarter.camera.scale, 1.05);
  assert.deepEqual(quarter.panelInset, [9, 12, 9, 12]);
  assert.equal(quarter.layers[0].x, -1.5);
  assert.equal(quarter.layers[1].x, -5);
  assert.equal(quarter.layers[1].opacity, 0.55);

  // Gated at at_t = 0.5 until interaction completes or is skipped
  const gated = evaluateTimelineFrame(tl, 0.9, { interactionCompleted: false });
  assert.equal(gated.effectiveT, 0.5);
  assert.equal(gated.gated, true);
  assert.equal(gated.camera.scale, 1.1);
  assert.deepEqual(gated.panelInset, [6, 8, 6, 8]);

  const unlocked = evaluateTimelineFrame(tl, 1, { interactionCompleted: true });
  assert.equal(unlocked.effectiveT, 1);
  assert.equal(unlocked.gated, false);
  assert.deepEqual(unlocked.panelInset, [0, 0, 0, 0]);
  assert.equal(unlocked.layers[1].x, 10);
  assert.equal(unlocked.layers[1].opacity, 1);

  assert.deepEqual(resolveEffectiveProgress(0.8, tl.interaction, false), { effectiveT: 0.5, gated: true });
  assert.deepEqual(resolveEffectiveProgress(0.8, tl.interaction, true), { effectiveT: 0.8, gated: false });

  assert.deepEqual(formatCameraStyle(unlocked.camera), {
    transform: 'translate3d(-4%, 2%, 0) scale(1.2) rotate(6deg)'
  });
  assert.deepEqual(formatPanelMaskStyle(unlocked.panelInset), {
    clipPath: 'inset(0% 0% 0% 0%)'
  });
  assert.deepEqual(formatLayerStyle(unlocked.layers[1]), {
    left: '20%',
    top: '25%',
    width: '50%',
    height: '60%',
    transform: 'translate3d(10%, -4%, 0) scale(1.1) rotate(4deg)',
    opacity: 1
  });
});

test('runway progress, viewport sampling window, and audio cue re-arming behave deterministically', () => {
  const containerRect = { top: 100, height: 600 };
  assert.equal(computeRunwayProgress({ top: 100, height: 1500 }, containerRect), 0);
  assert.equal(computeRunwayProgress({ top: -350, height: 1500 }, containerRect), 0.5);
  assert.equal(computeRunwayProgress({ top: -800, height: 1500 }, containerRect), 1);
  assert.equal(computeRunwayProgress({ top: 100, height: 600 }, containerRect), 0);

  assert.deepEqual(sampleWindowIndices(0, 5, 1), [0, 1]);
  assert.deepEqual(sampleWindowIndices(2, 5, 1), [1, 2, 3]);
  assert.deepEqual(sampleWindowIndices(4, 5, 1), [3, 4]);
  assert.deepEqual(sampleWindowIndices(0, 0, 1), []);

  const cue = createAudioCueController(0.4);
  assert.equal(cue.update(0.2, { active: true, soundEnabled: true }), false);
  // Muted crossing disarms without playing
  assert.equal(cue.update(0.45, { active: true, soundEnabled: false }), false);
  assert.equal(cue.update(0.6, { active: true, soundEnabled: true }), false);
  // Scrolling back before at_t re-arms
  assert.equal(cue.update(0.3, { active: true, soundEnabled: true }), false);
  assert.equal(cue.update(0.45, { active: true, soundEnabled: true }), true);
  // Does not retrigger at same or higher t
  assert.equal(cue.update(0.8, { active: true, soundEnabled: true }), false);

  const zeroCue = createAudioCueController(0);
  assert.equal(zeroCue.update(0, { active: true, soundEnabled: true }), true);
  assert.equal(zeroCue.update(0.01, { active: true, soundEnabled: true }), false);
  assert.equal(zeroCue.update(0.1, { active: true, soundEnabled: true }), false);
  assert.equal(zeroCue.update(0, { active: true, soundEnabled: true }), true);

  // Late audio Blob arrival: crossing threshold while audioReady=false preserves armed state
  const lateCue = createAudioCueController(0.5);
  assert.equal(lateCue.update(0.6, { active: true, soundEnabled: true, audioReady: false }), false);
  assert.equal(lateCue.update(0.6, { active: true, soundEnabled: true, audioReady: true }), true);
  assert.equal(lateCue.update(0.65, { active: true, soundEnabled: true, audioReady: true }), false);

  const lateZeroCue = createAudioCueController(0);
  assert.equal(lateZeroCue.update(0, { active: true, soundEnabled: true, audioReady: false }), false);
  assert.equal(lateZeroCue.update(0, { active: true, soundEnabled: true, audioReady: true }), true);
  assert.equal(lateZeroCue.update(0, { active: true, soundEnabled: true, audioReady: true }), false);
});
