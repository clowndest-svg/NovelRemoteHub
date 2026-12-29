import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { createSSRApp } from 'vue';
import { renderToString } from 'vue/server-renderer';
import { parse, compileScript } from 'vue/compiler-sfc';
import { requestChapter } from '../src/utils/chapterContent.js';
import { compileComponent, createMemoryStorage, flushPromises, mountComponent } from './_testHelpers.js';

// Exercise the actual reader's setup and event handlers without a browser, network,
// mounted prefetches, or persistent storage. Only page measurements are synthetic.
const readerUrl = new URL('../src/components/TomatoNovelReader.vue', import.meta.url);
const { descriptor } = parse(await readFile(readerUrl, 'utf8'));
const { content } = compileScript(descriptor, { id: 'chapter-navigation-test' });
const moduleSource = content.replace(/from (["'])([^"']+)\1/g, (_, q, id) =>
  `from ${JSON.stringify(id.startsWith('.') ? new URL(id, readerUrl).href : import.meta.resolve(id))}`);
const Reader = (await import(`data:text/javascript;base64,${Buffer.from(moduleSource).toString('base64')}`)).default;

async function setupReader(t, request) {
  const chapters = [{ filename: 'a.md' }, { filename: 'b.md' }];
  const events = [];
  const document = { createElement: () => ({}), querySelector: () => null };
  const original = globalThis.document;
  globalThis.document = document;
  t.after(() => { if (original === undefined) delete globalThis.document; else globalThis.document = original; });
  let reader;
  let exposed = {};
  await renderToString(createSSRApp({ setup() {
    reader = Reader.setup({ bookId: 'test', chapters, currentChapter: chapters[0], initialContent: 'first', chapterProgress: {},
      fetchChapterContent: (ch) => requestChapter(request, 'test', ch.filename),
      saveChapterContent: request.saveChapterContent || null },
      { emit: (...args) => events.push(args), expose(api) { exposed = api || {}; } });
    return () => null;
  } }));
  reader.measureBoxRef.value = { scrollHeight: 12, appendChild() {} };
  reader.stageSize.height = 320;
  reader.paginateChapter(chapters[0]);
  return { reader, exposed, chapters, events };
}

const ok = content => ({ ok: true, json: async () => ({ content }) });
const failed = status => ({ ok: false, status });

for (const [name, response, message] of [
  ['网络中断', () => { throw new TypeError('offline'); }, /网络/],
  ['HTTP 404', () => failed(404), /404/],
  ['HTTP 503', () => failed(503), /503/],
  ['无正文数据', () => ok(null), /数据异常/],
  ['非法 JSON', () => ({ ok: true, json: () => JSON.parse('{') }), /数据异常/],
]) {
  test(`目录切章：${name}保留原章、目录与进度，允许再次选择`, async t => {
    let attempts = 0;
    const { reader, chapters, events } = await setupReader(t, async () => ++attempts === 1 ? response() : ok('second'));
    reader.activeDrawer.value = 'toc';
    await reader.selectChapterFromToc(chapters[1]);
    assert.equal(reader.activeChapter.value.filename, 'a.md');
    assert.equal(reader.currentPages.value[0].chunks[0].text, 'first');
    assert.equal(reader.activeDrawer.value, 'toc');
    assert.equal(reader.loadingChapter.value, false);
    assert.deepEqual(events.map(e => e[0]), ['toast']);
    assert.match(events[0][1], message);
    await reader.selectChapterFromToc(chapters[1]);
    assert.equal(reader.activeChapter.value.filename, 'b.md');
    assert.equal(reader.currentPages.value[0].chunks[0].text, 'second');
    assert.equal(reader.activeDrawer.value, '');
    assert.equal(attempts, 2);
  });
}

test('翻页：真实书首无需请求；相邻章节请求失败不是书末', async t => {
  let attempts = 0;
  const { reader, events } = await setupReader(t, async () => { attempts++; return failed(500); });
  await reader.animateTurn('prev');
  assert.equal(attempts, 0);
  assert.match(events.pop()[1], /第一章首页/);
  await reader.animateTurn('next');
  assert.equal(reader.loadingChapter.value, false);
  assert.equal(reader.currentPageIdx.value, 0);
  assert.match(events.pop()[1], /HTTP 500/);
  await reader.animateTurn('next');
  assert.equal(attempts, 2);
  assert.equal(reader.activeChapter.value.filename, 'a.md');
});

test('读到真实书末不再发起请求', async t => {
  let attempts = 0;
  const { reader, chapters, events } = await setupReader(t, async () => { attempts++; return ok('last'); });
  await reader.selectChapterFromToc(chapters[1]);
  assert.equal(attempts, 1);
  await reader.animateTurn('next');
  assert.match(events.at(-1)[1], /最新章末页/);
  assert.equal(attempts, 1);
});

test('目录切章超时会取消请求、解锁并保留原章', async t => {
  const { reader, chapters, events } = await setupReader(t, (_path, { signal }) => new Promise((_, reject) => {
    signal.addEventListener('abort', () => reject(signal.reason), { once: true });
  }));
  let fireTimeout;
  t.mock.method(globalThis, 'setTimeout', callback => { fireTimeout = callback; return 0; });
  const opening = reader.selectChapterFromToc(chapters[1]);
  assert.equal(reader.loadingChapter.value, true);
  fireTimeout();
  await opening;
  assert.equal(reader.loadingChapter.value, false);
  assert.equal(reader.activeChapter.value.filename, 'a.md');
  assert.match(events.at(-1)[1], /超时，请重试/);
});

test('慢请求滑动：手指松开不误报书末，网络错误只提示一次', async t => {
  let finish;
  const { reader, events } = await setupReader(t, () => new Promise(resolve => { finish = resolve; }));
  const point = x => ({ pointerId: 1, button: 0, clientX: x, clientY: 1 });
  await reader.onPagedPointerDown(point(280));
  await reader.onPagedPointerMove(point(30));
  const released = reader.onPagedPointerUp(point(30));
  assert.equal(reader.loadingChapter.value, true);
  assert.deepEqual(events, []);
  finish(failed(503));
  await released;
  assert.match(events[0][1], /503/);
  assert.equal(events.length, 1);
  assert.equal(reader.loadingChapter.value, false);
  assert.equal(reader.transitionDir.value, '');
});

test('连读：失败不追加章节，重试接受有效空正文，只有追加成功才到书末', async t => {
  let attempts = 0;
  const { reader, chapters } = await setupReader(t, async () => ++attempts === 1 ? failed(500) : ok(''));
  reader.prefs.pageMode = 'scroll';
  await reader.initScrollStream(chapters[0]);
  assert.equal(await reader.appendNextChapterToStream(), false);
  assert.equal(reader.streamChapters.value.length, 1);
  assert.equal(reader.hasNextStreamChapter.value, true);
  assert.equal(reader.nextStreamFailed.value, true);
  assert.equal(reader.loadingNextStream.value, false);
  assert.equal(await reader.appendNextChapterToStream(), true);
  assert.deepEqual(reader.streamChapters.value[1].paragraphs, []);
  assert.equal(reader.hasNextStreamChapter.value, false);
  assert.equal(reader.nextStreamFailed.value, false);
});

test('Escape：每次按下只关一层，长按、已处理的事件及原生对话框不穿透', async t => {
  const { reader, events } = await setupReader(t, async () => failed(500));
  const esc = extra => ({ key: 'Escape', preventDefault() { this.defaultPrevented = true; }, ...extra });
  reader.openSheet('listen');
  const first = esc();
  reader.onRootKeyDown(first);
  reader.onRootKeyDown(first);
  reader.onRootKeyDown(esc({ repeat: true }));
  assert.equal(reader.activeDrawer.value, '');
  assert.equal(reader.showHud.value, true);
  globalThis.document.querySelector = () => ({});
  reader.onRootKeyDown(esc());
  assert.equal(reader.showHud.value, true);
  globalThis.document.querySelector = () => null;
  reader.onRootKeyDown(esc());
  assert.equal(reader.showHud.value, false);
  assert.deepEqual(events, []);
  reader.onRootKeyDown(esc());
  assert.deepEqual(events, [['close']]);
});

test('编辑保存：失败时留在编辑态保住草稿；成功后先退编辑待舞台挂载再重分页并清暂存', async t => {
  let shouldSucceed = false;
  const req = async () => ok('first');
  req.saveChapterContent = async ({ content }) => {
    if (!shouldSucceed) return { ok: false };
    return { ok: true, audit: { score: 98 }, saved: content };
  };
  const { reader } = await setupReader(t, req);
  await reader.enterEditMode();
  assert.equal(reader.editingChapter.value, true);
  // Simulate v-if="editingChapter" unmounting the reading stage DOM
  reader.measureBoxRef.value = null;
  reader.draftContent.value = 'edited body content';

  // Failed save must NOT exit edit mode or lose draft
  await reader.handleSaveEdit();
  assert.equal(reader.editingChapter.value, true);
  assert.equal(reader.draftContent.value, 'edited body content');
  assert.equal(reader.currentPages.value[0].chunks[0].text, 'first');

  // Re-attach stage box when editingChapter flips back to false (simulating v-else mount on nextTick)
  shouldSucceed = true;
  const saving = reader.handleSaveEdit();
  reader.measureBoxRef.value = { scrollHeight: 12, appendChild() {} };
  await saving;
  assert.equal(reader.editingChapter.value, false);
  assert.equal(reader.currentPages.value[0].chunks[0].text, 'edited body content');
});

test('applyChapterContent：异步智审返回按精确文件名更新，绝不串写已翻到的其他章节', async t => {
  const { reader, exposed, chapters } = await setupReader(t, async () => ok('second chapter text'));
  await reader.selectChapterFromToc(chapters[1]);
  assert.equal(reader.activeChapter.value.filename, 'b.md');
  assert.equal(reader.currentPages.value[0].chunks[0].text, 'second chapter text');

  // Late autofix result for chapter a.md arrives while user is reading b.md
  exposed.applyChapterContent('a.md', 'autofixed first chapter', { score: 96 });
  assert.equal(reader.activeChapter.value.filename, 'b.md');
  assert.equal(reader.currentPages.value[0].chunks[0].text, 'second chapter text');

  // Current chapter autofix updates b.md in place
  exposed.applyChapterContent('b.md', 'autofixed second chapter', { score: 99 });
  assert.equal(reader.currentPages.value[0].chunks[0].text, 'autofixed second chapter');

  // Switching back to a.md renders the autofixed content for a.md
  await reader.selectChapterFromToc(chapters[0]);
  assert.equal(reader.currentPages.value[0].chunks[0].text, 'autofixed first chapter');
});

test('翻页定时器与 ResizeObserver：切章/卸载取消未完成翻页定时器；舞台重建自动重绑观察器', async t => {
  const observed = [], unobserved = [];
  const prevRO = globalThis.ResizeObserver;
  globalThis.ResizeObserver = class {
    observe(el) { observed.push(el); }
    unobserve(el) { unobserved.push(el); }
    disconnect() {}
  };
  t.after(() => { if (prevRO === undefined) delete globalThis.ResizeObserver; else globalThis.ResizeObserver = prevRO; });

  const { reader, chapters } = await setupReader(t, async () => ok('chapter two'));
  const stage1 = { getBoundingClientRect: () => ({ width: 400, height: 640 }) };
  const stage2 = { getBoundingClientRect: () => ({ width: 420, height: 640 }) };
  reader.pagedStageRef.value = stage1;
  reader.bindPagedStageObserver(stage1, null);
  assert.equal(observed.at(-1), stage1);

  reader.pagedStageRef.value = null;
  reader.bindPagedStageObserver(null, stage1);
  assert.equal(unobserved.at(-1), stage1);

  reader.pagedStageRef.value = stage2;
  reader.bindPagedStageObserver(stage2, null);
  assert.equal(observed.at(-1), stage2);

  // Cancel in-flight turn animation before its 240ms timer fires
  let turnCallback = null;
  const realSetTimeout = globalThis.setTimeout;
  globalThis.setTimeout = (fn, ms) => {
    if (ms === 240) { turnCallback = fn; return 999; }
    return realSetTimeout(fn, ms);
  };
  t.after(() => { globalThis.setTimeout = realSetTimeout; });

  await reader.animateTurn('next');
  assert.equal(typeof turnCallback, 'function');
  reader.cancelTurnAnimation();
  turnCallback();
  // Cancelled turn timer must NOT flip activeChapter to b.md
  assert.equal(reader.activeChapter.value.filename, 'a.md');
  assert.equal(chapters[1].filename, 'b.md');
});

test('TTS 状态机：cancel 触发旧 utterance onerror(interrupted) 或 onend 不中断新段朗读', async t => {
  const spoken = [];
  let activeUtter = null;
  const prevSynth = globalThis.speechSynthesis;
  const prevUtter = globalThis.SpeechSynthesisUtterance;
  globalThis.SpeechSynthesisUtterance = class {
    constructor(text) { this.text = text; this.rate = 1; this.lang = 'zh-CN'; }
  };
  globalThis.speechSynthesis = {
    cancel() {
      const stale = activeUtter;
      activeUtter = null;
      if (stale) {
        stale.onerror?.({ error: 'interrupted' });
        stale.onend?.();
      }
    },
    speak(u) {
      activeUtter = u;
      spoken.push(u);
    }
  };
  t.after(() => {
    if (prevSynth === undefined) delete globalThis.speechSynthesis; else globalThis.speechSynthesis = prevSynth;
    if (prevUtter === undefined) delete globalThis.SpeechSynthesisUtterance; else globalThis.SpeechSynthesisUtterance = prevUtter;
  });

  const { reader, exposed } = await setupReader(t, async () => ok('p1\n\np2\n\np3'));
  exposed.applyChapterContent('a.md', '第一段正文\n\n第二段正文\n\n第三段正文');
  reader.toggleTts();
  assert.equal(reader.ttsPlaying.value, true);
  assert.equal(spoken.at(-1).text, '第一段正文');

  // Changing TTS rate cancels the first utterance (firing interrupted + stale onend) and restarts paragraph 0
  reader.setTtsRate(1.5);
  assert.equal(reader.ttsPlaying.value, true);
  assert.equal(reader.ttsState.paraIdx, 0);
  assert.equal(spoken.at(-1).rate, 1.5);

  // Finishing current utterance advances cleanly to paragraph 1
  spoken.at(-1).onend();
  assert.equal(reader.ttsPlaying.value, true);
  assert.equal(reader.ttsState.paraIdx, 1);
  assert.equal(spoken.at(-1).text, '第二段正文');

  // Real non-cancel synthesis failure stops TTS
  spoken.at(-1).onerror({ error: 'audio-hardware' });
  assert.equal(reader.ttsPlaying.value, false);
});

test('Pointer capture 与翻页 rAF 竞态防护：pointerup 后自动派发的 lostpointercapture 不打断翻页亦不锁死状态机', async t => {
  const { reader } = await setupReader(t, async () => ok('second chapter body'));
  reader.pagedStageRef.value = { getBoundingClientRect: () => ({ left: 0, top: 0, width: 400, height: 640 }) };

  const rafQueue = [];
  const timerQueue = [];
  const prevRaf = globalThis.requestAnimationFrame;
  const prevCancelRaf = globalThis.cancelAnimationFrame;
  const realSetTimeout = globalThis.setTimeout;
  globalThis.requestAnimationFrame = (cb) => { rafQueue.push(cb); return rafQueue.length; };
  globalThis.cancelAnimationFrame = (id) => { if (rafQueue[id - 1]) rafQueue[id - 1] = null; };
  globalThis.setTimeout = (fn, ms) => {
    if (ms === 240 || ms === 220 || ms === 200) { timerQueue.push(fn); return timerQueue.length + 100; }
    return realSetTimeout(fn, ms);
  };
  t.after(() => {
    if (prevRaf === undefined) delete globalThis.requestAnimationFrame; else globalThis.requestAnimationFrame = prevRaf;
    if (prevCancelRaf === undefined) delete globalThis.cancelAnimationFrame; else globalThis.cancelAnimationFrame = prevCancelRaf;
    globalThis.setTimeout = realSetTimeout;
  });

  // 1. Tap right 30% zone: pointerdown (captures pointer) -> pointerup (starts animateTurn) -> browser fires lostpointercapture
  let capturedId = null;
  const target = { setPointerCapture(id) { capturedId = id; } };
  await reader.onPagedPointerDown({ pointerId: 7, button: 0, clientX: 360, clientY: 200, currentTarget: target });
  assert.equal(capturedId, 7);
  await reader.onPagedPointerUp({ pointerId: 7, button: 0, clientX: 360, clientY: 200, currentTarget: target });
  reader.onPagedLostPointerCapture();

  // Wait microtasks for async animateTurn (ensureChapterLoaded + nextTick)
  await new Promise((r) => setImmediate(r));
  for (const cb of rafQueue.splice(0)) cb?.();
  assert.equal(reader.isTransitionAnimating.value, true);
  assert.equal(timerQueue.length, 1);

  // 240ms completion timer commits turn to b.md and unlocks isTransitionAnimating!
  timerQueue.shift()();
  assert.equal(reader.activeChapter.value.filename, 'b.md');
  assert.equal(reader.isTransitionAnimating.value, false);
  assert.equal(reader.transitionDir.value, '');

  // 2. Active drag interrupted by system lostpointercapture resets dragState without starting turn
  await reader.onPagedPointerDown({ pointerId: 9, button: 0, clientX: 320, clientY: 200, currentTarget: target });
  reader.onPagedPointerMove({ pointerId: 9, clientX: 250, clientY: 202 });
  assert.equal(reader.dragState.active, true);
  reader.onPagedLostPointerCapture();
  assert.equal(reader.dragState.active, false);
  assert.equal(reader.isTransitionAnimating.value, false);

  // 3. If cancelTurnAnimation() runs before queued rAF fires, stale rAF must NOT lock isTransitionAnimating to true
  const turningBack = reader.animateTurn('prev');
  await turningBack;
  reader.cancelTurnAnimation();
  for (const cb of rafQueue.splice(0)) cb?.();
  assert.equal(reader.isTransitionAnimating.value, false);
  assert.equal(reader.transitionDir.value, '');

  // 4. Center tap after turn cleanly opens HUD
  await reader.onPagedPointerDown({ pointerId: 8, button: 0, clientX: 200, clientY: 200, currentTarget: target });
  await reader.onPagedPointerUp({ pointerId: 8, button: 0, clientX: 200, clientY: 200, currentTarget: target });
  reader.onPagedLostPointerCapture();
  assert.equal(reader.showHud.value, true);
});

test('纯净阅读器：支持从阅读器直达双栏写作台（open-editor）且不依赖 isAdmin/漫改', async t => {
  const { reader, events } = await setupReader(t, async () => ok('body text'));
  reader.openInDualEditor();
  assert.equal(events.at(-1)[0], 'open-editor');
  assert.equal(events.at(-1)[1].filename, 'a.md');
});

test('阅读器默认浅色主题 ivory（无损保留已保存旧偏好）与跨卷目录 progressEntryFor(c)', async t => {
  const ls = createMemoryStorage();
  const prevLS = Object.getOwnPropertyDescriptor(globalThis, 'localStorage');
  const prevWin = globalThis.window;
  const prevDoc = globalThis.document;
  Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: ls });
  globalThis.window = { addEventListener() {}, removeEventListener() {} };
  globalThis.document = {
    querySelector: () => null,
    createElement: () => ({ className: '', textContent: '' })
  };
  const hadETQS = Object.prototype.hasOwnProperty.call(EventTarget.prototype, 'querySelector');
  const prevETQS = EventTarget.prototype.querySelector;
  if (!hadETQS) EventTarget.prototype.querySelector = () => null;
  const FullReader = await compileComponent('components/TomatoNovelReader.vue');
  const chapters = [
    { rel_path: '第一卷/01.md', filename: '01.md', title: '第一卷 第一章', volume: '第一卷' },
    { rel_path: '第二卷/01.md', filename: '01.md', title: '第二卷 第一章', volume: '第二卷' }
  ];

  // 1. 首次无本地存储偏好默认主题为 ivory，且目录抽屉通过 progressEntryFor(c) 精确匹配跨卷 rel_path 进度
  const view1 = mountComponent(t, FullReader, {
    bookId: 'cross_vol',
    bookTitle: '跨卷长篇',
    chapters,
    currentChapter: chapters[0],
    initialContent: '正文内容',
    chapterProgress: {
      '第二卷/01.md': { read_percent: 66, char_offset: 120 }
    },
    fetchChapterContent: async () => ({ content: '正文内容' })
  });
  await flushPromises();

  const rootDiv = view1.byClass('tnr-root')[0];
  assert.ok(String(rootDiv.props.class || '').includes('theme-ivory'));
  await view1.click('目录');
  assert.match(view1.fullText(), /已读 66%/);

  // 2. 若本地已保存旧偏好（如 obsidian），必须无损保留
  ls.setItem('tangmange_novel_reader_prefs_v1', JSON.stringify({ theme: 'obsidian' }));
  const view2 = mountComponent(t, FullReader, {
    bookId: 'cross_vol',
    bookTitle: '跨卷长篇',
    chapters,
    currentChapter: chapters[0],
    initialContent: '正文内容',
    chapterProgress: {},
    fetchChapterContent: async () => ({ content: '正文内容' })
  });
  await flushPromises();
  const rootDiv2 = view2.byClass('tnr-root')[0];
  assert.ok(String(rootDiv2.props.class || '').includes('theme-obsidian'));

  t.after(() => {
    if (prevLS) Object.defineProperty(globalThis, 'localStorage', prevLS);
    else delete globalThis.localStorage;
    if (prevWin === undefined) delete globalThis.window;
    else globalThis.window = prevWin;
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
    if (!hadETQS) delete EventTarget.prototype.querySelector;
    else EventTarget.prototype.querySelector = prevETQS;
  });
});

test('章末「作者有话说与互动话题」：解析正文分隔、过滤过期 notes_stale 且不增加 fetchChapterContent 调用次数', async t => {
  const prevWin = globalThis.window;
  const prevDoc = globalThis.document;
  globalThis.window = { addEventListener() {}, removeEventListener() {} };
  globalThis.document = {
    querySelector: () => null,
    createElement: () => ({ className: '', textContent: '' })
  };
  const hadETQS = Object.prototype.hasOwnProperty.call(EventTarget.prototype, 'querySelector');
  const prevETQS = EventTarget.prototype.querySelector;
  if (!hadETQS) EventTarget.prototype.querySelector = () => null;

  const FullReader = await compileComponent('components/TomatoNovelReader.vue');
  let contentFetches = 0;
  let extrasFetches = 0;
  const chapters = [
    { rel_path: '第一卷/01.md', filename: '01.md', title: '第一章', volume: '第一卷' },
    { rel_path: '第一卷/02.md', filename: '02.md', title: '第二章', volume: '第一卷' }
  ];

  // 仅预加载相邻章一次，不因 extras 额外调用 fetchChapterContent
  const view = mountComponent(t, FullReader, {
    bookId: 'fox',
    bookTitle: '长安狐缘',
    chapters,
    currentChapter: chapters[0],
    initialContent: '第一段正文。\n\n【作者有话说】\n感谢诸位道友追读！',
    chapterProgress: {},
    fetchChapterContent: async (ch) => {
      contentFetches++;
      return { content: ch.filename === '02.md' ? '第二章正文。' : '第一段正文。\n\n【作者有话说】\n感谢诸位道友追读！' };
    },
    fetchChapterExtras: async (ch) => {
      extrasFetches++;
      if (ch.filename === '01.md') {
        // 过期 notes_stale 必须被过滤，回退展示正文解析的作者有话说
        return { author_note: '过期旧感言不应展示', chapter_comments: ['过期章评'], notes_stale: true };
      }
      return { author_note: '第二章新鲜感言', chapter_comments: ['你最看好哪位角色？'], notes_stale: false };
    }
  });
  await flushPromises();

  // 第 1 章：正文模式（连滚）或分页末页均展示解析出的作者有话说，绝不展示过期 notes_stale 文案
  await view.click('设置');
  await view.click('上下平滑');
  await flushPromises();
  const text1 = view.fullText();
  assert.match(text1, /作者有话说与互动话题/);
  assert.match(text1, /感谢诸位道友追读/);
  assert.doesNotMatch(text1, /过期旧感言不应展示/);
  assert.equal(contentFetches, 1, 'preload only once for chapter 02, extras must not trigger extra content fetches');
  assert.ok(extrasFetches >= 1);

  // 切换到第 2 章：非过期 extras 正常展示作者有话说与互动话题
  await view.click('目录');
  await view.click('第二章');
  await flushPromises();
  const text2 = view.fullText();
  assert.match(text2, /第二章新鲜感言/);
  assert.match(text2, /你最看好哪位角色/);
  assert.equal(contentFetches, 1, 'chapter 02 was already preloaded; switching to it must not re-fetch');

  t.after(() => {
    if (prevWin === undefined) delete globalThis.window;
    else globalThis.window = prevWin;
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
    if (!hadETQS) delete EventTarget.prototype.querySelector;
    else EventTarget.prototype.querySelector = prevETQS;
  });
});
