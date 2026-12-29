import test from "node:test";
import assert from "node:assert/strict";
import { nextTick } from "vue";
import { compileComponent, flushPromises, installTestStorages, mountComponent } from "./_testHelpers.js";

installTestStorages();

const NovelLibraryView = await compileComponent("components/NovelLibraryView.vue");
const ChapterCatalogPanel = await compileComponent("components/ChapterCatalogPanel.vue");

function makeBook(idx, overrides = {}) {
  return {
    book_id: `book_${idx}`,
    title: `山海记${idx}`,
    author: `作者${idx}`,
    genre: idx % 2 === 0 ? "仙侠 / 群像" : "科幻 / 权谋",
    novel_type: idx % 3 === 0 ? "million_long" : "mid_short",
    status: idx % 5 === 0 ? "completed" : "serial",
    chapter_count: 10 + idx,
    word_count: (idx + 1) * 12000,
    latest_chapter_title: `第${10 + idx}章 风起`,
    updated_at: 1700000000 + idx * 100,
    in_bookshelf: idx < 5,
    is_pinned: false,
    ...overrides
  };
}

test("NovelLibraryView: 一键续读直进阅读器、24本分页、NFKC 检索、筛选与 is_pinned 置顶", async (t) => {
  const openedReaders = [];
  const openedWorkspaces = [];
  const books = Array.from({ length: 60 }, (_, i) =>
    makeBook(i, {
      ...(i === 3 ? { is_pinned: true } : {}),
      ...(i === 7
        ? {
            title: "太虚问道录",
            author: "林青",
            in_bookshelf: true,
            last_read_rel_path: "第一卷/第012章_入山.md",
            last_read_chapter_title: "第012章 入山",
            last_read_percent: 68,
            last_read_at: 1700999999,
            active_task: { task_id: "t-7", workflow: "serial", status: "running", progress: 55, stage: "写作中" }
          }
        : {})
    })
  );

  const view = mountComponent(t, NovelLibraryView, {
    books,
    onOpenReader: (target) => openedReaders.push(target),
    onOpenWorkspace: (bid) => openedWorkspaces.push(bid)
  });

  // 1. 顶部「上次读到 · 一键续读」横幅直进阅读器
  assert.match(view.fullText(), /太虚问道录/);
  assert.match(view.fullText(), /第012章 入山 · 章内 68%/);
  assert.match(view.fullText(), /AI 55%/);
  await view.click("继续阅读");
  assert.deepEqual(openedReaders[0], { bookId: "book_7", relPath: "第一卷/第012章_入山.md" });

  // 2. 首页严格 24 本/页，且 is_pinned 置顶作品排第一
  const cardArticles = () => view.nodes("article");
  assert.equal(cardArticles().length, 24);
  assert.equal(cardArticles()[0].props["data-book-id"], "book_3");

  // 3. 封面裂图 @error 隐藏破损图且不死循环修改 src
  const firstImg = view.nodes("img")[0];
  const origSrc = firstImg.props.src;
  firstImg.props.onError({ currentTarget: firstImg, target: firstImg });
  assert.equal(firstImg.hidden, true);
  assert.equal(firstImg.props.src, origSrc);

  // 4. 翻页至第 3 页（60 - 48 = 12 本）
  await view.click("下一页");
  assert.equal(cardArticles().length, 24);
  await view.click("下一页");
  assert.equal(cardArticles().length, 12);
  assert.equal(view.button("下一页").props.disabled, true);

  // 5. NFKC 全角检索重置页码并跨页命中
  const searchInput = view.nodes("input").find((el) => el.props.type === "search");
  await view.type(searchInput, "　林青　");
  assert.equal(cardArticles().length, 1);
  assert.equal(cardArticles()[0].props["data-book-id"], "book_7");

  // 6. 切换书架筛选 & 清空检索
  await view.type(searchInput, "");
  await view.click("书架");
  // in_bookshelf: 0..4 + 7 = 6 本
  assert.equal(cardArticles().length, 6);

  // 7. 点击书卡标题进入单书工作台
  await view.click("太虚问道录");
  assert.equal(openedWorkspaces[0], "book_7");
});

test("ChapterCatalogPanel: 分卷 v-if 默认折叠仅展续读卷与最新卷，单卷 >120 章自动切 56px 虚拟滚动且 DOM <= 48", async (t) => {
  const volumes = [1, 2, 3, 4].map((v) => {
    const count = v === 4 ? 300 : 10;
    const chaps = Array.from({ length: count }, (_, idx) => ({
      rel_path: `第${v}卷/第${String(idx + 1).padStart(3, "0")}章.md`,
      filename: `第${String(idx + 1).padStart(3, "0")}章.md`,
      title: `第${v}卷 第${idx + 1}章`,
      volume: `第${v}卷`,
      word_count: 4200
    }));
    return { volume: `第${v}卷`, chapter_count: count, chapters: chaps };
  });
  const allChapters = volumes.flatMap((v) => v.chapters);
  const openedReaders = [];
  const openedEditors = [];

  const panel = mountComponent(t, ChapterCatalogPanel, {
    bookId: "big_book",
    bookTitle: "千章演义",
    volumes,
    chapters: allChapters,
    chapterProgress: { "第2卷/第003章.md": { read_percent: 45 } },
    lastReadRelPath: "第2卷/第003章.md",
    onOpenReader: (ch) => openedReaders.push(ch),
    onOpenEditor: (ch) => openedEditors.push(ch)
  });
  await flushPromises();

  // 第 1、3 卷折叠不挂载 DOM（v-if）；仅第 2 卷（续读卷，10 章）和第 4 卷（最新卷，300 章走虚拟滚动）展开
  const rows = () => panel.byClass("cat-row");
  assert.ok(rows().length > 10, "expanded volumes should render rows");
  assert.ok(rows().length <= 48, `virtual window must cap active DOM rows <= 48, got ${rows().length}`);
  assert.doesNotMatch(panel.fullText(), /第1卷 第1章/);
  assert.doesNotMatch(panel.fullText(), /第3卷 第1章/);
  assert.match(panel.fullText(), /第2卷 第3章/);
  assert.match(panel.fullText(), /虚拟窗口/);

  // O(1) 一键直达最新章：第 4 卷第 300 章进入虚拟视口渲染
  await panel.click("最新章");
  assert.match(panel.fullText(), /第4卷 第300章/);
  assert.ok(rows().length <= 48);

  // 搜索触发平铺虚拟窗口并精准命中第 1 卷章节
  const searchInput = panel.nodes("input").find((el) => el.props.type === "search");
  await viewType(panel, searchInput, "第1卷 第5章");
  assert.equal(rows().length, 1);
  assert.match(panel.fullText(), /第1卷 第5章/);

  // 点击章节进入阅读器
  await panel.click("第1卷 第5章");
  assert.equal(openedReaders[0].rel_path, "第1卷/第005章.md");
});

async function viewType(wrapper, input, val) {
  await wrapper.type(input, val);
  await nextTick();
}
