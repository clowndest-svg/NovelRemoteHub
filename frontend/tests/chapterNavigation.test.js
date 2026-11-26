import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { createSSRApp } from 'vue';
import { renderToString } from 'vue/server-renderer';
import { parse, compileScript } from 'vue/compiler-sfc';
import { requestChapter } from '../src/utils/chapterContent.js';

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
  await renderToString(createSSRApp({ setup() {
    reader = Reader.setup({ chapters, currentChapter: chapters[0], initialContent: 'first', chapterProgress: {},
      fetchChapterContent: (ch) => requestChapter(request, 'test', ch.filename) },
      { emit: (...args) => events.push(args), expose() {} });
    return () => null;
  } }));
  reader.measureBoxRef.value = { scrollHeight: 12, appendChild() {} };
  reader.stageSize.height = 320;
  reader.paginateChapter(chapters[0]);
  return { reader, chapters, events };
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
