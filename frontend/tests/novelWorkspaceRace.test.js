import test from "node:test";
import assert from "node:assert/strict";
import { realpathSync } from "node:fs";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { createLatestRequest, createNovelProgressQueue } from "../src/utils/latestRequest.js";
import { compileComponent, deferred, flushPromises, installTestStorages, mountComponent } from "./_testHelpers.js";

installTestStorages();

const WorldSettingsPanel = await compileComponent("components/WorldSettingsPanel.vue");
const NovelWorkspaceView = await compileComponent("components/NovelWorkspaceView.vue");
const App = await compileComponent("App.vue");

test("createLatestRequest 与 createNovelProgressQueue: 取消过期请求 & 去抖合并上报 rel_path 进度", async () => {
  const latest = createLatestRequest();
  const c1 = latest.start();
  const c2 = latest.start();
  assert.equal(c1.isCurrent(), false);
  assert.equal(c1.signal.aborted, true);
  assert.equal(c2.isCurrent(), true);
  latest.invalidate();
  assert.equal(c2.isCurrent(), false);

  const requests = [];
  const statuses = [];
  let shouldOk = true;
  const queue = createNovelProgressQueue({
    debounceMs: 25,
    endpoint: "/progress",
    onStatus: (s) => statuses.push(s),
    request: async (url, opts) => {
      requests.push([url, JSON.parse(opts.body), opts.keepalive]);
      return { ok: shouldOk, status: shouldOk ? 200 : 503 };
    }
  });

  queue.enqueue({ book_id: "b1", rel_path: "v1/01.md", read_percent: 20, char_offset: 120 });
  queue.enqueue({ book_id: "b1", rel_path: "v1/01.md", read_percent: 58, char_offset: 480 });
  assert.equal(await queue.flush(), true);
  assert.equal(requests.length, 1);
  assert.equal(requests[0][0], "/progress");
  assert.equal(requests[0][1].rel_path, "v1/01.md");
  assert.equal(requests[0][1].read_percent, 58);
  assert.equal(statuses.at(-1), "synced");

  shouldOk = false;
  queue.enqueue({ book_id: "b1", rel_path: "v1/02.md", read_percent: 90, char_offset: 800 });
  assert.equal(await queue.flush(), false);
  assert.equal(statuses.at(-1), "unsynced");

  shouldOk = true;
  assert.equal(await queue.flush(), true);
  assert.equal(requests.at(-1)[1].rel_path, "v1/02.md");
});

test("WorldSettingsPanel: 快速切换设定文档慢响应不覆写新文档，加载期禁用保存", async (t) => {
  const slowDoc = deferred();
  const savedPayloads = [];

  const panel = mountComponent(
    t,
    WorldSettingsPanel,
    { bookId: "fox", bookTitle: "长安狐缘" },
    {
      fetchRoute: async (path, opts) => {
        if (path.includes("/settings?")) {
          return {
            ok: true,
            settings: [
              { filename: "01_世界观.md", title: "世界观", category: "world" },
              { filename: "02_人物谱.md", title: "人物谱", category: "characters" }
            ]
          };
        }
        if (path.includes("file=01_%E4%B8%96%E7%95%8C%E8%A7%82.md")) return slowDoc.promise;
        if (path.includes("file=02_%E4%BA%BA%E7%89%A9%E8%B0%B1.md")) return { ok: true, content: "人物谱权威内容B" };
        if (path.endsWith("/setting") && opts.method === "POST") {
          savedPayloads.push(JSON.parse(opts.body));
          return { ok: true };
        }
        return { ok: true };
      }
    }
  );
  await flushPromises();

  // 初始打开 01_世界观.md（慢请求挂起），保存按钮必须禁用
  const saveBtn = () => panel.button((b) => panel.textOf(b).includes("保存设定") || panel.textOf(b).includes("读取中"));
  assert.equal(saveBtn().props.disabled, true);

  // 立即切换至 02_人物谱.md（秒返回）
  await panel.click("人物谱");
  assert.equal(saveBtn().props.disabled, false);

  // 此时 01_世界观.md 过期慢响应到达，必须丢弃
  slowDoc.resolve({ ok: true, content: "旧世界观过期内容A" });
  await flushPromises();

  // 保存时提交的必须是 02_人物谱.md 的权威内容
  await panel.click("保存设定");
  assert.equal(savedPayloads.length, 1);
  assert.deepEqual(savedPayloads[0], {
    book: "fox",
    file: "02_人物谱.md",
    content: "人物谱权威内容B"
  });
});

test("NovelWorkspaceView: 快速切书丢弃旧书慢章节响应，零串书污染", async (t) => {
  const bookAChapters = deferred();
  const ws = mountComponent(
    t,
    NovelWorkspaceView,
    { book: { book_id: "book_a", title: "甲书", chapter_count: 1 } },
    {
      fetchRoute: async (path) => {
        if (path.includes("book=book_a")) return bookAChapters.promise;
        if (path.includes("book=book_b")) {
          return {
            ok: true,
            chapters: [{ rel_path: "v1/b01.md", filename: "b01.md", title: "乙书第一章", volume: "第一卷" }],
            volumes: [{ volume: "第一卷", chapters: [{ rel_path: "v1/b01.md", filename: "b01.md", title: "乙书第一章", volume: "第一卷" }] }]
          };
        }
        return { ok: true };
      }
    }
  );
  await flushPromises();

  // 切到乙书
  ws.state.book = { book_id: "book_b", title: "乙书", chapter_count: 1 };
  await flushPromises();
  assert.match(ws.fullText(), /乙书第一章/);

  // 甲书慢响应迟到，必须被废弃
  bookAChapters.resolve({
    ok: true,
    chapters: [{ rel_path: "v1/a01.md", filename: "a01.md", title: "甲书第一章", volume: "第一卷" }],
    volumes: [{ volume: "第一卷", chapters: [{ rel_path: "v1/a01.md", filename: "a01.md", title: "甲书第一章", volume: "第一卷" }] }]
  });
  await flushPromises();

  assert.match(ws.fullText(), /乙书第一章/);
  assert.doesNotMatch(ws.fullText(), /甲书第一章/);
});

test("App + NovelWorkspaceView: 一键续读 → 返回书库 → 进入工作台绝不误弹阅读器且不串带旧书 relPath", async (t) => {
  const prevWin = globalThis.window;
  const prevDoc = globalThis.document;
  const winStub = {
    addEventListener() {},
    removeEventListener() {},
    location: { pathname: "/", hostname: "127.0.0.1" },
    navigator: { userAgent: "test" }
  };
  const docStub = {
    hidden: false,
    querySelector: () => null,
    querySelectorAll: () => [],
    createElement: () => ({ style: {}, appendChild() {}, removeChild() {} })
  };
  globalThis.window = winStub;
  globalThis.document = docStub;

  const chapterRequests = [];
  const app = mountComponent(
    t,
    App,
    {},
    {
      fetchRoute: async (path) => {
        if (path.endsWith("/api/health")) return { ok: true, is_cloud: false, local_db_healthy: true };
        if (path.includes("/books")) {
          return {
            ok: true,
            books: [
              {
                book_id: "book_a",
                title: "甲书",
                chapter_count: 1,
                last_read_rel_path: "第一卷/a01.md",
                last_read_chapter_title: "甲书第一章",
                last_read_percent: 40,
                last_read_at: 1700001000
              },
              {
                book_id: "book_b",
                title: "乙书",
                chapter_count: 1
              }
            ]
          };
        }
        if (path.includes("/engines")) return { ok: true, engines: [] };
        if (path.includes("/tasks")) return { ok: true, tasks: [] };
        if (path.includes("/chapters?book=book_a")) {
          return {
            ok: true,
            chapters: [{ rel_path: "第一卷/a01.md", filename: "a01.md", title: "甲书第一章", volume: "第一卷" }],
            volumes: [{ volume: "第一卷", chapters: [{ rel_path: "第一卷/a01.md", filename: "a01.md", title: "甲书第一章", volume: "第一卷" }] }],
            last_read_rel_path: "第一卷/a01.md",
            chapter_progress_map: {}
          };
        }
        if (path.includes("/chapters?book=book_b")) {
          return {
            ok: true,
            chapters: [{ rel_path: "第一卷/b01.md", filename: "b01.md", title: "乙书第一章", volume: "第一卷" }],
            volumes: [{ volume: "第一卷", chapters: [{ rel_path: "第一卷/b01.md", filename: "b01.md", title: "乙书第一章", volume: "第一卷" }] }],
            last_read_rel_path: "",
            chapter_progress_map: {}
          };
        }
        if (path.includes("/chapter?")) {
          chapterRequests.push(path);
          return { ok: true, content: "测试章节正文", audit: null };
        }
        return { ok: true };
      }
    }
  );
  await flushPromises();

  // 1. 书库首页点「继续阅读」进入全屏阅读器
  await app.click("继续阅读");
  assert.equal(app.byClass("tnr-root").length, 1, "direct read should open fullscreen reader");
  assert.equal(chapterRequests.length, 1);

  // 2. 通过原生返回栈逐层退出阅读器并回到书库
  assert.equal(winStub.__handleNativeBack(), true); // 退出阅读器回到工作台
  await flushPromises();
  assert.equal(app.byClass("tnr-root").length, 0);
  assert.equal(winStub.__handleNativeBack(), true); // 退出工作台回到书库
  await flushPromises();
  assert.match(app.fullText(), /书阁总目/);

  // 3. 再次点击「进入工作台」（甲书），不应误弹全屏阅读器
  await app.click("进入工作台");
  assert.equal(app.byClass("ws-subtabs").length, 1, "workspace tabs must be visible");
  assert.equal(app.byClass("tnr-root").length, 0, "entering workspace must NOT auto-open fullscreen reader");
  assert.equal(chapterRequests.length, 1);

  // 4. 返回书库并点另一本书（乙书）进入工作台，同样不误弹阅读器且不串带旧书 relPath
  await app.click("返回书阁");
  await app.click("乙书");
  assert.equal(app.byClass("ws-subtabs").length, 1);
  assert.equal(app.byClass("tnr-root").length, 0);
  assert.equal(chapterRequests.length, 1);

  t.after(() => {
    if (prevWin === undefined) delete globalThis.window;
    else globalThis.window = prevWin;
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
  });
});

test("WorldSettingsPanel: 6大分类分组、安全纯文本预览/Markdown编辑切换（零v-html=）与AI结果一键采纳", async (t) => {
  const wsPath = realpathSync.native(fileURLToPath(new URL("../src/components/WorldSettingsPanel.vue", import.meta.url)));
  const wsSource = await readFile(wsPath, "utf8");
  assert.equal(/\bv-html\s*=/.test(wsSource), false, "WorldSettingsPanel must never use v-html");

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

  const savedPayloads = [];
  const taskPayloads = [];
  let taskDispatched = false;
  let pollCb = null;
  const realSetInterval = globalThis.setInterval;
  globalThis.setInterval = (fn, ms) => {
    if (ms === 2500) {
      pollCb = fn;
      return 888;
    }
    return realSetInterval(fn, ms);
  };

  const app = mountComponent(
    t,
    App,
    {},
    {
      fetchRoute: async (path, opts) => {
        if (path.endsWith("/api/health")) return { ok: true, is_cloud: false, local_db_healthy: true };
        if (path.includes("/books")) {
          return { ok: true, books: [{ book_id: "fox", title: "长安狐缘", chapter_count: 1 }] };
        }
        if (path.includes("/engines")) return { ok: true, engines: [{ id: "deepseek", name: "DeepSeek", available: true, models: [{ id: "deepseek-flash", label: "DeepSeek-V4.1-Flash" }] }] };
        if (path.includes("/chapters?")) {
          return { ok: true, chapters: [{ rel_path: "v1/01.md", filename: "01.md", title: "第一章", volume: "第一卷" }], volumes: [{ volume: "第一卷", chapters: [{ rel_path: "v1/01.md", filename: "01.md", title: "第一章", volume: "第一卷" }] }] };
        }
        if (path.includes("/settings?")) {
          return {
            ok: true,
            settings: [
              { filename: "01_世界观.md", title: "世界观", category: "world" },
              { filename: "02_人物谱.md", title: "人物谱", category: "characters" },
              { filename: "03_主线细纲.md", title: "主线细纲", category: "outline" },
              { filename: "04_伏笔账本.md", title: "伏笔账本", category: "ledger" },
              { filename: "05_作品简介.md", title: "作品简介", category: "synopsis" },
              { filename: "99_参考资料.md", title: "参考资料", category: "other" }
            ]
          };
        }
        if (path.includes("/setting?")) {
          return {
            ok: true,
            content: "# 世界观规则\n\n- **灵力体系**：九品境界\n> 不可越阶强破"
          };
        }
        if (path.endsWith("/tasks") && opts.method === "POST") {
          taskDispatched = true;
          taskPayloads.push(JSON.parse(opts.body));
          return { ok: true, task_id: "t-expand-1", task: { task_id: "t-expand-1", status: "queued" } };
        }
        if (path.includes("/tasks")) {
          return {
            ok: true,
            tasks: taskDispatched
              ? [
                  {
                    task_id: "t-expand-1",
                    book_id: "fox",
                    status: "completed",
                    result: { summary: "已完成扩展", content: "# 扩展后世界观\n\n新增东市暗阁规则" }
                  }
                ]
              : []
          };
        }
        if (path.endsWith("/setting") && opts.method === "POST") {
          savedPayloads.push(JSON.parse(opts.body));
          return { ok: true };
        }
        return { ok: true };
      }
    }
  );
  await flushPromises();

  // 进入工作台并切到「设定大典」
  await app.click("长安狐缘");
  await app.click("设定大典");

  // 1. 验证 6 大分组标题全部渲染
  const text = app.fullText();
  for (const label of ["世界观规则", "人物与阵营", "主线与细纲", "伏笔账本", "作品简介", "其他资料"]) {
    assert.ok(text.includes(label), `missing category group: ${label}`);
  }

  // 2. 默认安全结构化预览无 .ws-textarea，切换至 Markdown 编辑显示 .ws-textarea
  assert.equal(app.byClass("ws-textarea").length, 0);
  assert.match(app.fullText(), /灵力体系：九品境界/);
  await app.click("Markdown 编辑");
  assert.equal(app.byClass("ws-textarea").length, 1);

  // 3. 派发 AI 扩展设定（通过同包 RequestDialog 表单提交确认）并一键采纳写盘
  const pendingAi = app.click("AI 扩展设定");
  await flushPromises();
  const reqForm = app.nodes("form").find((f) => String(f.props.class || "").includes("tm-dialog-content"));
  assert.ok(reqForm, "RequestDialog form should be open");
  await reqForm.props.onSubmit({ preventDefault() {} });
  await flushPromises();
  await pendingAi;
  assert.equal(taskPayloads.length, 1);
  assert.equal(taskPayloads[0].workflow, "settings_expand");
  assert.equal(taskPayloads[0].params.target_doc, "01_世界观.md");
  assert.equal(typeof pollCb, "function");
  await pollCb();
  await flushPromises();

  assert.match(app.fullText(), /新增东市暗阁规则/);
  await app.click("覆盖写入当前文档");
  assert.equal(savedPayloads.length, 1);
  assert.equal(savedPayloads[0].file, "01_世界观.md");
  assert.match(savedPayloads[0].content, /新增东市暗阁规则/);
  await app.click("收起");

  t.after(() => {
    globalThis.setInterval = realSetInterval;
    if (prevWin === undefined) delete globalThis.window;
    else globalThis.window = prevWin;
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
  });
});

test("NovelWorkspaceView -> AiCreationPanel: 透传 short_story 体量使策略胶囊切换为短故事并触发 open-guide('short')", async (t) => {
  const openedGuides = [];
  const ws = mountComponent(
    t,
    NovelWorkspaceView,
    {
      book: { book_id: "short_1", title: "十日反转录", novel_type: "short_story", chapter_count: 1 },
      engines: [{ id: "deepseek", name: "DeepSeek", available: true, default_model: "deepseek-flash", models: [{ id: "deepseek-flash", label: "DeepSeek-V4.1-Flash" }] }],
      tasks: [],
      sseConnected: false,
      onOpenGuide: (tab) => openedGuides.push(tab)
    },
    {
      fetchRoute: async (path) => {
        if (path.includes("/chapters?")) {
          return {
            ok: true,
            chapters: [{ rel_path: "v1/01.md", filename: "01.md", title: "第001章 开局反转", volume: "第一卷" }],
            volumes: [{ volume: "第一卷", chapters: [{ rel_path: "v1/01.md", filename: "01.md", title: "第001章 开局反转", volume: "第一卷" }] }]
          };
        }
        if (path.includes("/writing_memory?")) {
          return { ok: true, characters: [], open_threads: [], review_history: [], last_hook: "" };
        }
        if (path.includes("/outline_check?")) {
          return { ok: true, check: { ready: true, start_chapter: 2, target_count: 1 } };
        }
        return { ok: true };
      }
    }
  );
  await flushPromises();

  await ws.click("AI 创作");
  const text = ws.fullText();
  assert.match(text, /极速反转 \(2000-3000字\)/);
  assert.match(text, /黄金三秒开篇冲突/);
  assert.match(text, /终局绝地反杀/);
  assert.doesNotMatch(text, /标准篇幅 \(4000-5000字\)/);

  await ws.click("SOP 指南");
  assert.deepEqual(openedGuides, ["short"]);
});
