import test from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import { build } from 'vite';
import vue from '@vitejs/plugin-vue';
import { createRenderer, h, nextTick, reactive, ref } from 'vue';
import { createLatestRequest, createNovelProgressQueue } from '../src/utils/latestRequest.js';
import {
  buildAuthHeaders,
  computeBasePrefix,
  computeIsApkWebview,
  computeIsCloudWeb,
  isLocalOrPrivateHost,
  safeStorage
} from '../src/utils/urlBase.js';

// Provide deterministic DOM & Web Storage stubs for Vue's v-show directive and storage sync in Node
if (typeof globalThis.Document === 'undefined') {
  globalThis.Document = class Document {};
}
if (typeof globalThis.ShadowRoot === 'undefined') {
  globalThis.ShadowRoot = class ShadowRoot {};
}
const sharedStore = new Map();
Object.defineProperty(globalThis, 'localStorage', {
  configurable: true,
  value: {
    getItem: (k) => (sharedStore.has(String(k)) ? sharedStore.get(String(k)) : null),
    setItem: (k, v) => { sharedStore.set(String(k), String(v)); },
    removeItem: (k) => { sharedStore.delete(String(k)); }
  }
});

function deferred() {
  let resolve, reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

const flush = async () => {
  await new Promise((r) => setImmediate(r));
  await nextTick();
};

const bundle = await build({
  root: fileURLToPath(new URL('../', import.meta.url)),
  configFile: false,
  publicDir: false,
  logLevel: 'silent',
  plugins: [vue()],
  build: {
    write: false,
    minify: false,
    lib: { entry: fileURLToPath(new URL('../src/components/NovelHubView.vue', import.meta.url)), formats: ['es'] },
    rollupOptions: {
      external: ['vue', 'lucide-vue-next'],
      output: { paths: (id) => import.meta.resolve(id) }
    }
  }
});
const js = bundle[0].output.find((chunk) => chunk.isEntry).code;
const NovelHubView = (await import(`data:text/javascript;base64,${Buffer.from(js).toString('base64')}`)).default;

function el(tag, text = '') {
  return Object.assign(new EventTarget(), {
    tag,
    text,
    children: [],
    props: {},
    style: {},
    hidden: false,
    focus() {},
    showModal() { this.open = true; },
    close() { this.open = false; },
    getRootNode() { return this.parent ? this.parent.getRootNode() : this; }
  });
}
function remove(n) {
  if (n.parent) n.parent.children.splice(n.parent.children.indexOf(n), 1);
  n.parent = null;
}
function insert(n, parent, anchor) {
  remove(n);
  const i = parent.children.indexOf(anchor);
  parent.children.splice(i < 0 ? parent.children.length : i, 0, n);
  n.parent = parent;
}

function mountHub(t, route, initialProps = {}) {
  const body = el('body');
  const root = el('root');
  const hubRef = ref(null);
  const calls = [];
  const emitted = [];
  t.mock.method(globalThis, 'fetch', async (path, opts = {}) => {
    calls.push([path, opts]);
    const res = await route(path, opts);
    return res instanceof Response ? res : Response.json(res);
  });
  const renderer = createRenderer({
    insert,
    remove,
    createElement: (tag) => el(tag),
    createText: (s) => el('#text', s),
    createComment: () => el('#comment'),
    setText(n, s) { n.text = s; },
    setElementText(n, s) { n.text = s; n.children = []; },
    patchProp(n, k, _, v) { n.props[k] = v; },
    parentNode: (n) => n.parent,
    nextSibling: (n) => n.parent?.children[n.parent.children.indexOf(n) + 1],
    querySelector: () => body,
    insertStaticContent(s, p, a) { const n = el('#static', s); insert(n, p, a); return [n, n]; }
  });
  const state = reactive({
    isAdmin: true,
    novelsCatalog: [],
    onToast: (m) => emitted.push(['toast', m]),
    onAuthRequired: () => emitted.push(['auth-required']),
    onNovelProgressSaved: (p) => emitted.push(['progress', p]),
    ...initialProps
  });
  const app = renderer.createApp({ render: () => h(NovelHubView, { ...state, ref: hubRef }) });
  app.mount(root);
  t.after(() => app.unmount());

  const all = (n) => [n, ...n.children.flatMap(all)];
  const text = (n = root) => all(n).map((x) => x.text).join('');
  const nodes = (tag) => all(root).filter((n) => n.tag === tag);
  const button = (label) => nodes('button').find((n) => text(n).includes(label));
  const click = async (label) => {
    const b = button(label);
    assert.ok(b, `missing button: ${label}`);
    assert.notEqual(b.props.disabled, true, `disabled button: ${label}`);
    await b.props.onClick();
    await flush();
  };
  return { root, hubRef, calls, emitted, text, nodes, button, click };
}

test('urlBase: 同步环境判定、/comic 前缀精确匹配与全端 X-Logged-Out 头', () => {
  assert.equal(computeBasePrefix('/comic'), '/comic');
  assert.equal(computeBasePrefix('/comic/index.html'), '/comic');
  assert.equal(computeBasePrefix('/comics/changan_fox/cover.png'), '');
  assert.equal(computeBasePrefix('/'), '');

  assert.equal(isLocalOrPrivateHost('127.0.0.1'), true);
  assert.equal(isLocalOrPrivateHost('[::1]'), true);
  assert.equal(isLocalOrPrivateHost('localhost'), true);
  assert.equal(isLocalOrPrivateHost('192.168.1.25'), true);
  assert.equal(isLocalOrPrivateHost('10.0.0.8'), true);
  assert.equal(isLocalOrPrivateHost('172.20.1.3'), true);
  assert.equal(isLocalOrPrivateHost('scientificexploration.art'), false);

  assert.equal(computeIsApkWebview('Mozilla/5.0 NovelRemoteHubApp/2.5.1'), true);
  assert.equal(computeIsCloudWeb({ pathname: '/', hostname: '127.0.0.1' }), false);
  assert.equal(computeIsCloudWeb({ pathname: '/', hostname: '[::1]' }), false);
  assert.equal(computeIsCloudWeb({ pathname: '/', hostname: '192.168.1.12' }), false);
  assert.equal(computeIsCloudWeb({ pathname: '/comic/', hostname: '192.168.1.200' }), true);
  assert.equal(computeIsCloudWeb({ pathname: '/', hostname: 'scientificexploration.art' }), true);
  assert.equal(computeIsCloudWeb({ pathname: '/', hostname: '127.0.0.1', userAgent: 'NovelRemoteHubApp/2.5.1' }), true);

  safeStorage.remove('novel_token');
  safeStorage.set('tmg_logged_out', '1');
  const hdrs = buildAuthHeaders();
  assert.equal(hdrs['X-Logged-Out'], '1');
  safeStorage.remove('tmg_logged_out');
});

test('createNovelProgressQueue: 纯 Cookie 会话无 localStorage token 正常去抖合并上报，flush 返回精确布尔值', async () => {
  const requests = [];
  const statuses = [];
  let authCount = 0;
  let shouldStatus = 200;

  const queue = createNovelProgressQueue({
    debounceMs: 25,
    onStatus: (st) => statuses.push(st),
    onAuthRequired: () => { authCount++; },
    request: async (url, opts) => {
      requests.push([url, JSON.parse(opts.body), opts.keepalive]);
      return { ok: shouldStatus === 200, status: shouldStatus };
    }
  });

  // Coalesce multiple rapid page turns in the same chapter into one POST
  queue.enqueue({ book_id: 'fox', chapter_file: '01.md', read_percent: 15, char_offset: 100 });
  queue.enqueue({ book_id: 'fox', chapter_file: '01.md', read_percent: 45, char_offset: 320 });
  assert.equal(await queue.flush(), true);
  assert.equal(requests.length, 1);
  assert.equal(requests[0][0], '/api/novels/progress');
  assert.equal(requests[0][1].read_percent, 45);
  assert.equal(requests[0][2], true);
  assert.equal(statuses.at(-1), 'synced');

  // 401 failure returns false, keeps buffered item and signals authRequired
  shouldStatus = 401;
  queue.enqueue({ book_id: 'fox', chapter_file: '02.md', read_percent: 80, char_offset: 600 });
  assert.equal(await queue.flush(), false);
  assert.equal(authCount, 1);

  // Subsequent retry after re-login flushes the retained bookmark
  shouldStatus = 200;
  assert.equal(await queue.flush(), true);
  assert.equal(requests.at(-1)[1].chapter_file, '02.md');
});

test('NovelHubView: 设定文档快速切换慢响应不覆写新文档，加载期禁用保存，且封面 URL 不泄露 token', async (t) => {
  safeStorage.set('novel_token', 'secret_token_should_never_be_in_url');
  t.after(() => safeStorage.remove('novel_token'));

  const docAGate = deferred();
  const savedWrites = [];

  const hub = mountHub(t, async (path, opts) => {
    if (path.includes('/books')) return { books: [{ id: 'fox', title: '长安狐缘', chapter_count: 2 }] };
    if (path.includes('/chapters?')) return { chapters: [{ filename: '01.md', title: '第一章' }], volumes: [{ volume: '第一卷', chapters: [{ filename: '01.md', title: '第一章' }] }] };
    if (path.includes('/settings?')) return { settings: ['01_世界观.md', '02_人物谱.md'] };
    if (path.includes('file=01_%E4%B8%96%E7%95%8C%E8%A7%82.md')) return docAGate.promise;
    if (path.includes('file=02_%E4%BA%BA%E7%89%A9%E8%B0%B1.md')) return { content: '人物谱权威内容B' };
    if (path.endsWith('/save_setting')) {
      savedWrites.push(JSON.parse(opts.body));
      return { ok: true };
    }
    return { ok: true };
  });

  await flush();

  // Cover image URL must never leak token in query string, and @error hides broken img cleanly without re-assigning src
  const coverImg = hub.nodes('img')[0];
  assert.ok(coverImg, 'missing hero cover img');
  assert.equal(coverImg.props.src.includes('token='), false);
  const originalSrc = coverImg.props.src;
  coverImg.props.onError({ currentTarget: coverImg, target: coverImg });
  assert.equal(coverImg.hidden, true);
  assert.equal(coverImg.props.src, originalSrc);

  // Switch to Settings Docs panel: 01_世界观.md starts loading (slow)
  await hub.click('设定大典');
  const saveBtn = () => hub.nodes('button').find((b) => hub.text(b).includes('保存设定') || hub.text(b).includes('读取中'));
  assert.equal(saveBtn().props.disabled, true, 'save button must be disabled while doc is loading');

  // Immediately switch to 02_人物谱.md (fast) before 01 finishes
  await hub.click('02_人物谱.md');
  await flush();
  assert.equal(saveBtn().props.disabled, false);

  // Late response for 01_世界观.md resolves now — must be discarded!
  docAGate.resolve({ content: '旧世界观过期内容A' });
  await flush();

  await hub.click('保存设定');
  assert.equal(savedWrites.length, 1);
  assert.deepEqual(savedWrites[0], {
    book: 'fox',
    file: '02_人物谱.md',
    content: '人物谱权威内容B'
  });
});

test('NovelHubView: 删空最后一本小说后彻底清空章节列表、子面板与本地残留记忆', async (t) => {
  let deleted = false;
  safeStorage.set('nrh_active_book', 'only_book');

  const hub = mountHub(t, async (path) => {
    if (path.includes('/books')) {
      return { books: deleted ? [] : [{ id: 'only_book', title: '孤本', chapter_count: 1 }] };
    }
    if (path.includes('/chapters?')) {
      return {
        chapters: [{ filename: '01_孤章.md', title: '第一章 孤章' }],
        volumes: [{ volume: '第一卷', chapters: [{ filename: '01_孤章.md', title: '第一章 孤章' }] }]
      };
    }
    return { ok: true };
  });

  await flush();
  assert.match(hub.text(), /第一章 孤章/);

  // Simulate book deletion followed by catalog refresh returning empty list
  deleted = true;
  await hub.click('立即双向同步');
  assert.doesNotMatch(hub.text(), /第一章 孤章/);
  assert.equal(safeStorage.get('nrh_active_book'), null);

  // Also verify createLatestRequest standalone cancellation semantics
  const latest = createLatestRequest();
  const c1 = latest.start();
  const c2 = latest.start();
  assert.equal(c1.isCurrent(), false);
  assert.equal(c1.signal.aborted, true);
  assert.equal(c2.isCurrent(), true);
  latest.invalidate();
  assert.equal(c2.isCurrent(), false);
});
