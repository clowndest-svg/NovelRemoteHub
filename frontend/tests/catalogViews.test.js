import test from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import { build } from 'vite';
import vuePlugin from '@vitejs/plugin-vue';
import { createRenderer, h, nextTick, reactive } from 'vue';

// Compile just these views in memory. Vue's custom renderer exercises actual
// templates, prop updates and emitted events without a browser, server or DB.
async function compile(name) {
  const result = await build({
    root: fileURLToPath(new URL('../', import.meta.url)), configFile: false, publicDir: false, logLevel: 'silent',
    plugins: [vuePlugin()], build: {
      write: false, minify: false,
      lib: { entry: fileURLToPath(new URL(`../src/components/${name}.vue`, import.meta.url)), formats: ['es'] },
      rollupOptions: { external: ['vue', 'lucide-vue-next'], output: { paths: (id) => import.meta.resolve(id) } }
    }
  });
  const { output } = Array.isArray(result) ? result[0] : result;
  const js = output.find((chunk) => chunk.isEntry).code;
  return (await import(`data:text/javascript;base64,${Buffer.from(js).toString('base64')}`)).default;
}
function node(tag, text = '') {
  const el = Object.assign(new EventTarget(), { tag, text, props: {}, children: [], focus() {} });
  if (tag === 'dialog') Object.assign(el, { open: false, showModal() { this.open = true; }, close() { this.open = false; } });
  return el;
}
function remove(el) {
  if (el.parent) el.parent.children.splice(el.parent.children.indexOf(el), 1);
  el.parent = null;
}
function insert(el, parent, anchor = null) {
  remove(el);
  const i = parent.children.indexOf(anchor);
  parent.children.splice(i < 0 ? parent.children.length : i, 0, el);
  el.parent = parent;
}
const renderer = createRenderer({
  insert, remove, createElement: (tag) => node(tag), createText: (s) => node('#text', s), createComment: () => node('#comment'),
  setText: (el, s) => { el.text = s; }, setElementText: (el, s) => { el.text = s; el.children = []; },
  patchProp: (el, key, _prev, val) => { el.props[key] = val; }, parentNode: (el) => el.parent,
  nextSibling: (el) => el.parent?.children[el.parent.children.indexOf(el) + 1],
  insertStaticContent(html, parent, anchor) { const el = node('#static', html); insert(el, parent, anchor); return [el, el]; }
});
function mount(view, props, t) {
  const root = node('root');
  const state = reactive(props);
  const app = renderer.createApp({ render: () => h(view, { ...state }) });
  app.mount(root);
  t.after(() => app.unmount());
  const all = (el) => [el, ...el.children.flatMap(all)];
  const text = (el = root) => all(el).map((n) => n.text).join('');
  const nodes = (tag) => all(root).filter((el) => el.tag === tag);
  const click = async (predicate) => {
    const btn = nodes('button').find((el) => typeof predicate === 'string' ? text(el).includes(predicate) : predicate(el));
    assert.ok(btn, `missing button: ${predicate}`);
    assert.notEqual(btn.props.disabled, true);
    await btn.props.onClick();
    await nextTick();
  };
  return { state, nodes, text, click };
}

test('HomeView: browse 80 works, search past the page, open by ID and return to the same results', async (t) => {
  const opened = [], saved = [];
  const home = mount(await compile('HomeView'), {
    seriesList: [], onOpenReader: (target) => opened.push(target), onToggleBookshelf: (id) => saved.push(id)
  }, t);
  const cards = () => home.nodes('button').filter((b) => b.props['aria-haspopup'] === 'dialog');
  const type = async (input, value) => {
    input.value = value;
    input.dispatchEvent(new Event('input'));
    await nextTick();
  };
  assert.equal(home.nodes('button').length, 0);
  home.state.seriesList = Array.from({ length: 80 }, (_, i) => ({
    series_id: `s${i}`, title: i === 25 || i === 26 ? '同名' : `画集${i}`, author: `画师${i}`, tags: ['水墨'],
    volumes: [{ volume_number: 3, title: '晚渡', completed_pages: 0 }, { volume_number: 4, title: '返舟', completed_pages: 9 }],
    ...(i === 0 ? { cover_image: '/comics/s0/cover.png' } : {}),
    ...(i === 26 ? { last_read_at: 100, last_read_volume: 4, last_read_page: 5 } : {})
  }));
  await nextTick();
  assert.equal(cards().length, 24);
  assert.equal(home.nodes('img').length, 1);
  assert.equal(home.nodes('dialog')[0].open, false);
  const workSearch = home.nodes('input')[0];
  await type(workSearch, '画师79');
  assert.deepEqual(cards().map((b) => b.props['data-series-id']), ['s79']);
  await type(workSearch, '水墨');
  await home.click('下一页');
  assert.equal(cards()[0].props['data-series-id'], 's24');
  await home.click((b) => b.props['data-series-id'] === 's26');
  const dialog = home.nodes('dialog')[0];
  assert.equal(dialog.open, true);
  assert.match(home.text(dialog), /画师26/);
  assert.match(home.text(dialog), /共 2 卷/);
  assert.match(home.text(dialog), /第 4 卷 · 第 5 幕/);
  assert.equal(home.nodes('button').find((b) => b.props['aria-label']?.endsWith('第 3 卷：晚渡')).props.disabled, true);
  await home.click('继续阅读');
  await home.click((b) => b.props['aria-label'] === '阅读第 4 卷：返舟');
  assert.deepEqual(opened, [{ seriesId: 's26', volumeNumber: 4, pageNumber: 5 }, { seriesId: 's26', volumeNumber: 4, pageNumber: 1 }]);
  await home.click('加入书架');
  assert.deepEqual(saved, ['s26']);
  await type(home.nodes('input')[1], '水墨');
  assert.match(home.text(dialog), /没有匹配的卷目/);
  await home.click('返回图录');
  assert.equal(dialog.open, false);
  assert.equal(workSearch.value, '水墨');
  assert.equal(cards()[0].props['data-series-id'], 's24');
  await home.click((b) => b.props['data-series-id'] === 's25');
  assert.match(home.text(dialog), /画师25/);
  assert.doesNotMatch(home.text(dialog), /继续阅读|没有匹配的卷目/);
  await home.click('开始阅读');
  assert.equal(opened.at(-1).seriesId, 's25');
  await home.click('返回图录');
  await home.click('下一页');
  await home.click('下一页');
  assert.equal(cards().length, 8);
  assert.equal(home.nodes('button').find((b) => home.text(b).includes('下一页')).props.disabled, true);
  home.state.seriesList = home.state.seriesList.slice(0, 10);
  await nextTick();
  assert.equal(cards().length, 10, 'clamp an obsolete last page after collection changes');
  await type(workSearch, '不存在的画师');
  assert.equal(cards().length, 0);
  assert.match(home.text(), /没有找到作品/);
});

test('BookshelfView: opens a real bookmark, distinguishes linked formats and emits one removal request', async (t) => {
  const removed = [], opened = [];
  const shelf = mount(await compile('BookshelfView'), {
    seriesList: [{ series_id: 'river', source_book_id: 'boat', title: '江行图', in_bookshelf: true,
      last_read_volume: 1, last_read_page: 1, last_read_at: 0, volumes: [{ volume_number: 1, completed_pages: 3 }] }],
    novelsList: [{ book_id: 'boat', title: '舟记', in_bookshelf: false, chapter_count: 12,
      last_read_chapter: '03_码头.md', last_read_percent: 62 }],
    onRemoveFromShelf: (ids) => removed.push(ids), onOpenNovel: (target) => opened.push(target), onOpenReader: (target) => opened.push(target)
  }, t);
  assert.doesNotMatch(shelf.text(), /继续阅读|\d+%/);
  await shelf.click((b) => b.props['aria-haspopup'] === 'dialog');
  assert.equal(shelf.nodes('dialog')[0].open, true);
  assert.match(shelf.text(), /章内 62%/);
  await shelf.click('续读小说');
  assert.deepEqual(opened[0], { bookId: 'boat', chapterFile: '03_码头.md' });
  assert.equal(shelf.nodes('dialog')[0].open, false);
  await shelf.click((b) => b.props['aria-haspopup'] === 'dialog');
  await shelf.click('移出书架');
  assert.deepEqual(removed, [{ bookId: '', seriesId: 'river' }]);
  Object.assign(shelf.state.seriesList[0], { last_read_at: 10, last_read_page: 2 });
  await nextTick();
  await shelf.click('继续阅读');
  assert.deepEqual(opened[1], { seriesId: 'river', volumeNumber: 1, pageNumber: 2 });
  shelf.state.seriesList = [];
  await nextTick();
  assert.match(shelf.text(), /书架上还没有作品/);
  assert.doesNotMatch(shelf.text(), /继续阅读/);
});
