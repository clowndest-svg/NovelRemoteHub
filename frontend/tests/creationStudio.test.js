import test from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import { build } from 'vite';
import vue from '@vitejs/plugin-vue';
import { createRenderer, h, nextTick, reactive, ref } from 'vue';

// Exercise the actual compiled view with an in-memory renderer and mocked HTTP.
// No dev server, workspace, model, native desktop or publishing endpoint is used.
const bundle = await build({
  root: fileURLToPath(new URL('../', import.meta.url)), configFile: false, publicDir: false, logLevel: 'silent',
  plugins: [vue()], build: { write: false, minify: false,
    lib: { entry: fileURLToPath(new URL('../src/components/CreationStudioView.vue', import.meta.url)), formats: ['es'] },
    rollupOptions: { external: ['vue', 'lucide-vue-next'], output: { paths: id => import.meta.resolve(id) } }
  }
});
const js = bundle[0].output.find(chunk => chunk.isEntry).code;
const View = (await import(`data:text/javascript;base64,${Buffer.from(js).toString('base64')}`)).default;
function el(tag, text = '') {
  return { tag, text, children: [], props: {}, focus() {}, showModal() { this.open = true; }, close() { this.open = false; } };
}
function remove(n) { if (n.parent) n.parent.children.splice(n.parent.children.indexOf(n), 1); n.parent = null; }
function insert(n, parent, anchor) {
  remove(n);
  const i = parent.children.indexOf(anchor);
  parent.children.splice(i < 0 ? parent.children.length : i, 0, n); n.parent = parent;
}
const flush = async () => { await new Promise(resolve => setImmediate(resolve)); await nextTick(); };
function deferred() { let resolve; const promise = new Promise(r => { resolve = r; }); return { promise, resolve }; }
const series = { series_id: 'river', title: '江行' };
const vol = (n, status = 'pending') => ({ volume_number: n, title: `第${n}卷：江行${n}`, planned_pages: 2, completed_pages: status === 'completed' ? 2 : 0, status });
const baseState = () => ({ series_id: 'river', desktop_dispatch: true, volumes: [vol(1, 'completed'), vol(2)], next_volume: vol(2) });
function mount(t, route, props = { seriesList: [series] }) {
  const body = el('body'), root = el('root'), view = ref(null), data = reactive(props), calls = [];
  t.mock.method(globalThis, 'fetch', async (path, opts) => {
    calls.push([path, opts]);
    const result = await route(path, opts);
    return result instanceof Response ? result : Response.json(result);
  });
  const renderer = createRenderer({ insert, remove, createElement: t => el(t), createText: t => el('#text', t), createComment: () => el('#comment'),
    setText(n, s) { n.text = s; }, setElementText(n, s) { n.text = s; n.children = []; }, patchProp(n, k, _, v) { n.props[k] = v; },
    parentNode: n => n.parent, nextSibling: n => n.parent?.children[n.parent.children.indexOf(n) + 1], querySelector: () => body,
    insertStaticContent(s, p, a) { const n = el('#static', s); insert(n, p, a); return [n, n]; }
  });
  const app = renderer.createApp({ render: () => h(View, { ...data, ref: view }) });
  app.mount(root); t.after(() => app.unmount());
  const all = n => [n, ...n.children.flatMap(all)];
  const text = (n = root) => all(n).map(x => x.text).join('');
  const nodes = tag => all(root).filter(n => n.tag === tag);
  const button = label => nodes('button').find(n => text(n).includes(label));
  const click = async label => { const b = button(label); assert.ok(b, `missing button: ${label}`); assert.notEqual(b.props.disabled, true); await b.props.onClick(); await flush(); };
  return { text, nodes, button, click, calls, view, data };
}

test('start goes directly to the selected Codex volume; a handoff receipt is not generated art', async t => {
  const state = baseState(), started = deferred();
  const s = mount(t, (path, opts) => {
    if (path.startsWith('/api/creation/state?')) return state;
    assert.equal(path, '/api/creation/start');
    assert.equal(opts.method, 'POST');
    const payload = JSON.parse(opts.body);
    assert.deepEqual(payload, { series_id: series.series_id, volume_number: 2 });
    return started.promise;
  });
  await flush();
  const start = s.button('交给 Codex');
  assert.ok(start);
  const first = start.props.onClick(); await start.props.onClick();
  started.resolve({ volume_number: 2, dispatch_status: 'awaiting_user', requires_user_submit: true, message: '任务已准备好，请核对后发送。' });
  await first; await flush();
  assert.match(s.text(), /核对预填的创作指令后点「发送」/);
  assert.ok(!s.button('交给 Codex') && !s.button('查看候选原图') && !s.button('发布整卷'));
  assert.equal(s.calls.filter(([p]) => p === '/api/creation/start').length, 1);
  assert.ok(s.calls.every(([p]) => !p.includes('/models') && !p.includes('/thread')));
});

test('Android can review existing art, cannot start Codex, and must review every image before publishing', async t => {
  const prev = Object.getOwnPropertyDescriptor(globalThis, 'navigator');
  Object.defineProperty(globalThis, 'navigator', { configurable: true, value: { userAgent: 'Android WebView' } });
  t.after(() => prev ? Object.defineProperty(globalThis, 'navigator', prev) : delete globalThis.navigator);
  const state = baseState();
  const prefix = '/api/creation/draft/river/2';
  const publication = deferred();
  const token = 'e'.repeat(64);
  const s = mount(t, (path, opts) => {
    if (path.includes('/state?')) return state;
    if (path === prefix) return { files: ['page_01.png', 'page_02.png'], cover: 'cover.png', review_token: token, task_id: 'job',
      story: '剧本：夜半行船', pages: [{ image: 'page_01.png', title: '起航', panels: ['江面', '船头'], dialogue: '起风了。' }] };
    if (path.startsWith(prefix + '/')) return new Response(new Uint8Array([1]), { headers: { 'Content-Type': 'image/png' } });
    assert.equal(path, '/api/creation/publish/river/2');
    assert.deepEqual(JSON.parse(opts.body), { review_token: token });
    return publication.promise;
  });
  await flush();
  assert.ok(!s.button('交给 Codex') && !s.button('打开工作区'));
  assert.match(s.text(), /服务提供候选稿时，可就地审核/);
  state.dispatch = { status: 'review_ready', task_id: 'job', volume_number: 2, draft_pages: 2 };
  await s.click('刷新状态'); await s.click('查看候选原图');
  assert.equal(s.button('确认这张原图').props.disabled, true, 'not decoded yet');
  assert.equal(s.button('发布整卷').props.disabled, true);
  assert.match(s.text(), /剧本：夜半行船/);
  for (const name of ['作品封面', 'page_01.png', 'page_02.png']) {
    if (name === 'page_01.png') assert.match(s.text(), /起风了/);
    const img = s.nodes('img').find(n => n.props.alt?.includes(name));
    assert.ok(img?.props.src.startsWith('blob:'), `no ${name}: ${s.text()} (requests: ${s.calls.map(([p]) => p)})`);
    img.props.onLoad(); await flush();
    await s.click('确认这张原图');
  }
  assert.ok(!s.calls.some(([p]) => p.includes('/publish/')), 'checking pages alone cannot publish');
  const publish = s.button('发布整卷');
  assert.equal(publish.props.disabled, false);
  const first = publish.props.onClick(); await publish.props.onClick();
  publication.resolve({ ok: true }); await first; await flush();
  assert.equal(s.calls.filter(([p]) => p.includes('/publish/')).length, 1);
  assert.ok(s.calls.every(([p]) => !p.includes('/start') && !p.includes('open-workspace')));
});

test('partial candidates are viewable but not publishable; a changed draft requires fresh review', async t => {
  const state = { ...baseState(), desktop_dispatch: false, dispatch: { volume_number: 2, draft_pages: 1, status: 'awaiting_user' } };
  const s = mount(t, path => {
    if (path.includes('/state?')) return state;
    if (path.endsWith('/river/2')) return { files: ['page_01.png'] };
    assert.ok(path.endsWith('/page_01.png'));
    return new Response(new Uint8Array([1]));
  });
  await flush(); await s.click('查看候选原图');
  s.nodes('img')[0].props.onLoad(); await flush(); await s.click('确认这张原图');
  assert.ok(!s.button('发布整卷'));
  state.dispatch = { status: 'review_ready', volume_number: 2, draft_pages: 2 };
  await s.view.value.fetchState(); await flush();
  assert.match(s.text(), /候选目录已更新/);
  assert.equal(s.button('发布整卷').props.disabled, true);
  assert.ok(s.button('重新载入本卷'));
});

test('reopening a paused Codex task uses its existing task id, never creates another draft', async t => {
  const state = { ...baseState(), agent_busy: true, dispatch: { engine: 'codex_desktop', volume_number: 2, status: 'paused', task_id: 'held' } };
  const s = mount(t, (path, opts) => {
    if (path.includes('/state?')) return state;
    assert.equal(path, '/api/creation/reopen/river/2');
    assert.deepEqual(JSON.parse(opts.body), { task_id: 'held' });
    state.dispatch.status = 'awaiting_user';
    return { ok: true };
  });
  await flush(); assert.ok(!s.button('交给 Codex'));
  await s.click('重新打开本卷 Codex');
  assert.match(s.text(), /如果已经发送，无需重复操作/);
  assert.ok(!s.calls.some(([p]) => p.includes('/start')));
});

test('late catalog and out-of-order state updates never cross works; legacy pages still open', async t => {
  const opened = [], old = deferred();
  const more = { series_id: 'boat', title: '舟记', volumes: Array.from({ length: 14 }, (_, i) => vol(i + 1, 'completed')) };
  const s = mount(t, path => {
    if (path.endsWith('series_id=river')) return old.promise;
    assert.ok(path.endsWith('series_id=boat'));
    return { series_id: 'boat', desktop_dispatch: false, volumes: more.volumes };
  }, { seriesList: [], onOpenReader: v => opened.push(v) });
  assert.equal(s.calls.length, 0);
  s.data.seriesList = [series, more]; await flush();
  s.view.value.selectSeries('boat'); await flush();
  old.resolve(baseState()); await flush();
  assert.equal(s.nodes('li').length, 12);
  assert.match(s.text(), /共 14 卷/);
  assert.ok(!s.button('交给 Codex'));
  await s.click('下一页'); assert.equal(s.nodes('li').length, 2);
  await s.click('阅读');
  assert.deepEqual(opened, [{ seriesId: 'boat', volumeNumber: 13, pageNumber: 1 }]);
});
