import test from "node:test";
import assert from "node:assert/strict";
import { compileComponent, flushPromises, installTestStorages, mountComponent } from "./_testHelpers.js";

installTestStorages();

const App = await compileComponent("App.vue");
const NovelLibraryView = await compileComponent("components/NovelLibraryView.vue");
const NovelWorkspaceView = await compileComponent("components/NovelWorkspaceView.vue");

test("番茄小说 App 4-Tab 原生壳层：书架 / 创作 / 任务 / 我的切换与原生返回栈回归书架", async (t) => {
  const prevWin = globalThis.window;
  const prevDoc = globalThis.document;
  const winStub = {
    addEventListener() {},
    removeEventListener() {},
    location: { pathname: "/", hostname: "127.0.0.1" },
    navigator: { userAgent: "test" }
  };
  globalThis.window = winStub;
  globalThis.document = {
    hidden: false,
    querySelector: () => null,
    querySelectorAll: () => [],
    createElement: () => ({ style: {}, appendChild() {}, removeChild() {} })
  };

  const app = mountComponent(
    t,
    App,
    {},
    {
      fetchRoute: async (path) => {
        if (path.endsWith("/api/health")) return { ok: true, is_cloud: true, local_db_healthy: true };
        if (path.includes("/books")) {
          return {
            ok: true,
            books: [
              {
                book_id: "fq_1",
                title: "大秦物理神道",
                author: "小田",
                chapter_count: 80,
                word_count: 482000,
                in_bookshelf: true,
                is_pinned: true,
                latest_chapter_title: "第080章 格物致知"
              }
            ]
          };
        }
        if (path.includes("/engines")) {
          return {
            ok: true,
            engines: [{ id: "deepseek", name: "DeepSeek", available: true, models: [{ id: "deepseek-flash", label: "Flash" }] }]
          };
        }
        if (path.includes("/tasks")) {
          return {
            ok: true,
            tasks: [{ task_id: "t-live", book_id: "fq_1", workflow: "serial", status: "running", stage: "写作中", progress: 42, logs: ["[stage] 连载中"] }]
          };
        }
        if (path.includes("/chapters?")) {
          return {
            ok: true,
            chapters: [{ rel_path: "第一卷/080.md", filename: "080.md", title: "第080章 格物致知", volume: "第一卷" }],
            volumes: [{ volume: "第一卷", chapters: [{ rel_path: "第一卷/080.md", filename: "080.md", title: "第080章 格物致知", volume: "第一卷" }] }]
          };
        }
        return { ok: true };
      }
    }
  );
  await flushPromises();

  // 1. 默认停留在书架 Tab（含 3 列书墙宫格与底部 4-Tab 导航栏）
  assert.equal(app.byClass("app-tabbar").length, 1);
  assert.match(app.fullText(), /大秦物理神道/);

  // 2. 切换至「创作」Tab（番茄作家助手风格创作中心）
  const studioBtn = app.nodes("button").find((b) => String(b.props.class || "").includes("tabbar-item") && app.textOf(b).includes("创作"));
  assert.ok(studioBtn);
  await studioBtn.props.onClick();
  await flushPromises();
  assert.match(app.fullText(), /创作中心/);
  assert.match(app.fullText(), /墨枢作家助手/);

  // 3. 切换至「任务」Tab（实时流水线页）
  const tasksBtn = app.nodes("button").find((b) => String(b.props.class || "").includes("tabbar-item") && app.textOf(b).includes("任务"));
  await tasksBtn.props.onClick();
  await flushPromises();
  assert.match(app.fullText(), /AI 任务/);
  assert.match(app.fullText(), /连载中/);

  // 4. 切换至「我的」Tab（个人中心）
  const mineBtn = app.nodes("button").find((b) => String(b.props.class || "").includes("tabbar-item") && app.textOf(b).includes("我的"));
  await mineBtn.props.onClick();
  await flushPromises();
  assert.match(app.fullText(), /DeepSeek 官方直连 API/);
  assert.match(app.fullText(), /软件版本与在线更新/);

  // 5. Android 物理返回键在非书架 Tab 自动返回书架；回到书架根节点后再按返回 false 交由原生双击退出
  assert.equal(winStub.__handleNativeBack(), true);
  await flushPromises();
  assert.match(app.fullText(), /书阁总目/);
  assert.equal(winStub.__handleNativeBack(), false);

  // 6. 进入单书工作台时自动隐藏底部原生 TabBar
  await app.click("大秦物理神道");
  assert.equal(app.byClass("ws-subtabs").length, 1);
  assert.equal(app.byClass("app-tabbar").length, 0);

  t.after(() => {
    if (prevWin === undefined) delete globalThis.window;
    else globalThis.window = prevWin;
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
  });
});

test("NovelLibraryView: 3 列书墙宫格与列表视图双模切换 + 单书底部 Action Sheet 操作", async (t) => {
  const pinned = [];
  const view = mountComponent(t, NovelLibraryView, {
    books: [
      {
        book_id: "b_grid",
        title: "长安书院录",
        author: "青衫",
        chapter_count: 12,
        word_count: 42000,
        in_bookshelf: true,
        is_pinned: false
      }
    ],
    onTogglePin: (b) => pinned.push(b.book_id)
  });

  // 默认书墙宫格模式
  assert.equal(view.byClass("fq-grid").length, 1);
  assert.equal(view.byClass("fq-list").length, 0);

  // 一键切换列表视图
  const toggleBtn = view.nodes("button").find((b) => b.props["aria-label"] === "切换列表视图");
  assert.ok(toggleBtn);
  await toggleBtn.props.onClick();
  await flushPromises();
  assert.equal(view.byClass("fq-list").length, 1);

  // 打开底部 Action Sheet 并执行置顶
  const moreBtn = view.nodes("button").find((b) => String(b.props["aria-label"] || "").includes("更多操作"));
  assert.ok(moreBtn);
  await moreBtn.props.onClick({ stopPropagation() {} });
  await flushPromises();
  assert.match(view.fullText(), /置顶到书架最前/);
  await view.click("置顶到书架最前");
  assert.deepEqual(pinned, ["b_grid"]);
});

test("NovelWorkspaceView: 顶部「继续阅读」按钮打开上次读到章节而非误回第一章", async (t) => {
  const prevWin = globalThis.window;
  const prevDoc = globalThis.document;
  globalThis.window = {
    addEventListener() {},
    removeEventListener() {},
    location: { pathname: "/", hostname: "127.0.0.1" },
    navigator: { userAgent: "test" }
  };
  globalThis.document = {
    hidden: false,
    querySelector: () => null,
    querySelectorAll: () => [],
    createElement: () => ({ style: {}, appendChild() {}, removeChild() {} })
  };

  const openedChapters = [];
  const ws = mountComponent(
    t,
    NovelWorkspaceView,
    { book: { book_id: "resume_book", title: "续读验证录", chapter_count: 2 } },
    {
      fetchRoute: async (path) => {
        if (path.includes("/chapters?")) {
          return {
            ok: true,
            last_read_rel_path: "第一卷/002.md",
            chapter_progress_map: { "第一卷/002.md": { read_percent: 65 } },
            chapters: [
              { rel_path: "第一卷/001.md", filename: "001.md", title: "第001章 开篇", volume: "第一卷" },
              { rel_path: "第一卷/002.md", filename: "002.md", title: "第002章 承接", volume: "第一卷" }
            ],
            volumes: [
              {
                volume: "第一卷",
                chapters: [
                  { rel_path: "第一卷/001.md", filename: "001.md", title: "第001章 开篇", volume: "第一卷" },
                  { rel_path: "第一卷/002.md", filename: "002.md", title: "第002章 承接", volume: "第一卷" }
                ]
              }
            ]
          };
        }
        if (path.includes("/chapter?")) {
          openedChapters.push(path);
          return { ok: true, content: "第二章正文", audit: null };
        }
        return { ok: true };
      }
    }
  );
  await flushPromises();

  await ws.click("继续阅读");
  assert.ok(openedChapters.length >= 1);
  assert.match(openedChapters[0], /002\.md/);
  assert.equal(ws.compRef.value.handleBack(), true);
  await flushPromises();

  t.after(() => {
    if (prevWin === undefined) delete globalThis.window;
    else globalThis.window = prevWin;
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
  });
});
