import test from "node:test";
import assert from "node:assert/strict";
import { formatApiError } from "../src/utils/api.js";
import { formatPlatformPublish } from "../src/utils/novelLibrary.js";
import { compileComponent, flushPromises, installTestStorages, mountComponent } from "./_testHelpers.js";

const { localStorage: ls } = installTestStorages();
const PublishAuditPanel = await compileComponent("components/PublishAuditPanel.vue");
const AiCreationPanel = await compileComponent("components/AiCreationPanel.vue");

test("三平台格式化与七猫 20 字纯标题严格校验", () => {
  const ok = formatPlatformPublish("qimao", "第015章 夜探长安城", "正文第一段");
  assert.equal(ok.title, "夜探长安城");
  assert.equal(ok.titleValid, true);
  assert.equal(ok.pureTitleLength, 5);

  const tooLong = formatPlatformPublish("qimao", "第016章 这是一个明显超过二十个汉字长度限制的七猫测试纯标题文字", "正文");
  assert.equal(tooLong.titleValid, false);
  assert.ok(tooLong.pureTitleLength > 20);
  assert.ok(tooLong.warnings.some((w) => w.includes("20 字")));
});

test("PublishAuditPanel: 番茄/七猫/书旗切换、<mark> 高亮修复、插图互动与真实 HTTP ZIP 导出", async (t) => {
  const autofixPayloads = [];
  const notePayloads = [];
  const chapters = [
    { rel_path: "第一卷/第001章_夜探长安.md", filename: "第001章_夜探长安.md", title: "第001章 夜探长安", volume: "第一卷" }
  ];

  const panel = mountComponent(
    t,
    PublishAuditPanel,
    { bookId: "fox", bookTitle: "长安狐缘", chapters },
    {
      fetchRoute: async (path, opts) => {
        if (path.includes("/tomato_clean?")) {
          const isQimao = path.includes("platform=qimao");
          return {
            ok: true,
            platform: isQimao ? "qimao" : "tomato",
            title: isQimao ? "第001章 超长测试纯标题用来验证七猫二十字上限告警是否准确触发" : "第001章 夜探长安",
            pure_title: isQimao ? "超长测试纯标题用来验证七猫二十字上限告警是否准确触发" : "夜探长安",
            qimao_title_ok: !isQimao,
            qimao_title_len: isQimao ? 25 : 4,
            content: "　　既使前路凶险，他亦不退。",
            word_count: 13,
            paragraph_count: 1,
            dialogue_ratio: 0,
            read_minutes: 0.5,
            audit: { score: 88 },
            issues: [{ type: "typo", severity: "warn", word: "既使", wrong: "既使", correct: "即使", start: 2, end: 4, suggestion: "即使" }]
          };
        }
        if (path.includes("/chapter_extras?")) {
          return {
            ok: true,
            meta: {
              author_note: "求追读",
              chapter_comments: ["第一条章评"],
              illustrations: [{ filename: "illu_1.png", thumbnail_filename: "illu_1_thumb.jpg" }]
            }
          };
        }
        if (path.endsWith("/tomato_autofix") && opts.method === "POST") {
          autofixPayloads.push(JSON.parse(opts.body));
          return { ok: true, replaced_count: 1, content: "　　即使前路凶险，他亦不退。", audit: { score: 100 }, issues: [] };
        }
        if (path.endsWith("/save_chapter_notes") && opts.method === "POST") {
          notePayloads.push(JSON.parse(opts.body));
          return { ok: true };
        }
        return { ok: true };
      }
    }
  );
  await flushPromises();

  // 1. 导出 ZIP 与油猴脚本均使用真实 HTTP GET URL（严禁 blob:）
  const links = panel.nodes("a");
  const zipLink = links.find((a) => panel.textOf(a).includes("导出全本 ZIP"));
  const scriptLink = links.find((a) => panel.textOf(a).includes("油猴发书脚本"));
  assert.ok(zipLink.props.href.includes("/api/novel/export_tomato_zip?book=fox"));
  assert.equal(zipLink.props.href.startsWith("blob:"), false);
  assert.ok(scriptLink.props.href.includes("/api/novel/fanqie_publisher.user.js"));

  // 2. <mark> 缺陷高亮渲染 & 一键修复并保存
  assert.equal(panel.nodes("mark").length, 1);
  assert.equal(panel.textOf(panel.nodes("mark")[0]), "既使");
  await panel.click("一键修复并保存");
  assert.equal(autofixPayloads.length, 1);
  assert.equal(autofixPayloads[0].save, true);

  // 3. 切换七猫触发 20 字纯标题超限提示
  await panel.click("七猫小说");
  assert.match(panel.fullText(), /25 \/ 20 字（超限或为空）/);

  // 4. 保存作者有话说与章评
  await panel.click("保存互动文案");
  assert.equal(notePayloads.length, 1);
  assert.equal(notePayloads[0].author_note, "求追读");
});

test("PublishAuditPanel: 单条替换、5类筛选、保存微调正文、驳回重构、建档档案/JSON包复制与 notes_only", async (t) => {
  const autofixPayloads = [];
  const saveChapterPayloads = [];
  const taskPayloads = [];
  const copiedTexts = [];
  const prevClipboardDesc = Object.getOwnPropertyDescriptor(globalThis.navigator, "clipboard");
  Object.defineProperty(globalThis.navigator, "clipboard", {
    configurable: true,
    value: {
      async writeText(txt) {
        copiedTexts.push(String(txt));
      }
    }
  });
  t.after(() => {
    if (prevClipboardDesc) Object.defineProperty(globalThis.navigator, "clipboard", prevClipboardDesc);
    else delete globalThis.navigator.clipboard;
  });

  const chapters = [
    { rel_path: "第一卷/第003章_风波.md", filename: "第003章_风波.md", title: "第003章 风波", volume: "第一卷" }
  ];

  const panel = mountComponent(
    t,
    PublishAuditPanel,
    { bookId: "fox", bookTitle: "长安狐缘", chapters },
    {
      fetchRoute: async (path, opts) => {
        if (path.includes("/tomato_clean?")) {
          return {
            ok: true,
            platform: "tomato",
            title: "第003章 风波",
            pure_title: "风波",
            content: "　　既使面对高危违禁词，他也不改初心。",
            word_count: 19,
            paragraph_count: 1,
            dialogue_ratio: 0,
            read_minutes: 0.5,
            audit: { score: 75 },
            issues: [
              { type: "typo", category: "typo", severity: "warn", word: "既使", wrong: "既使", correct: "即使", start: 2, end: 4, msg: "建议替换为「即使」" },
              { type: "sensitive", category: "danger", severity: "danger", word: "违禁词", wrong: "违禁词", correct: "", start: 8, end: 11, msg: "涉嫌风控" }
            ]
          };
        }
        if (path.includes("/chapter_extras?")) {
          return { ok: true, meta: { author_note: "求月票", chapter_comments: ["互动一"], illustrations: [] } };
        }
        if (path.endsWith("/tomato_autofix") && opts.method === "POST") {
          autofixPayloads.push(JSON.parse(opts.body));
          return {
            ok: true,
            replaced_count: 1,
            content: "　　即使面对高危违禁词，他也不改初心。",
            audit: { score: 86 },
            issues: [{ type: "sensitive", category: "danger", severity: "danger", word: "违禁词", wrong: "违禁词", correct: "", start: 7, end: 10, msg: "涉嫌风控" }]
          };
        }
        if (path.endsWith("/save_chapter") && opts.method === "POST") {
          saveChapterPayloads.push(JSON.parse(opts.body));
          return { ok: true, word_count: 19 };
        }
        if (path.endsWith("/tasks") && opts.method === "POST") {
          taskPayloads.push(JSON.parse(opts.body));
          return { ok: true, task_id: "t-repair-1" };
        }
        if (path.includes("/novel_synopsis?")) {
          return {
            ok: true,
            title: "长安狐缘",
            short_title: "长安狐缘",
            target_reader: "男频",
            category: "仙侠",
            status: "连载中",
            contest: "无",
            tags: ["狐妖", "悬疑"],
            roles: ["林安", "阿狸"],
            synopsis_condensed: "精炼作品简介内容"
          };
        }
        if (path.includes("/fanqie_publish_package?")) {
          return { ok: true, book_id: "fox", title: "风波", content: "正文包" };
        }
        return { ok: true };
      }
    }
  );
  await flushPromises();

  // 1. 5 类机审缺陷筛选胶囊切换
  assert.equal(panel.nodes("mark").length, 2);
  await panel.click("高危风控");
  assert.equal(panel.nodes("mark").length, 1);
  assert.equal(panel.textOf(panel.nodes("mark")[0]), "违禁词");
  await panel.click("错别字");
  assert.equal(panel.nodes("mark").length, 1);
  assert.equal(panel.textOf(panel.nodes("mark")[0]), "既使");

  // 2. 单条「替换为「即使」」精准传 wrong_word / correct_word
  await panel.click((b) => String(b.props.class || "").includes("pub-fix-one") && panel.textOf(b).includes("替换为「即使」"));
  assert.equal(autofixPayloads.length, 1);
  assert.equal(autofixPayloads[0].wrong_word, "既使");
  assert.equal(autofixPayloads[0].correct_word, "即使");

  // 3. 手动微调正文并保存（save_chapter）
  const bodyArea = panel.nodes("textarea").find((el) => el.props["aria-label"] === "发布正文预览与微调");
  await panel.type(bodyArea, "　　即使面对考验，他也不改初心。");
  await panel.click("保存微调正文");
  assert.equal(saveChapterPayloads.length, 1);
  assert.equal(saveChapterPayloads[0].source, "publish_edit");
  assert.match(saveChapterPayloads[0].content, /考验/);

  // 4. 驳回重构修复弹窗（模式切换 + 带入检出词 + 派发 repair_chapter）
  await panel.click("驳回重构修复");
  await panel.click("深度剧情重构");
  await panel.click("一键带入机审检出词");
  await panel.click("派发重构修复任务");
  const repairTask = taskPayloads.find((t) => t.workflow === "repair_chapter");
  assert.ok(repairTask, "should dispatch repair_chapter task");
  assert.equal(repairTask.params.repair_mode, "remake");
  assert.equal(repairTask.target_rel_path, "第一卷/第003章_风波.md");

  // 5. 复制新书建档档案 & 复制发布 JSON 包
  await panel.click("复制新书建档档案");
  await panel.click("复制发布 JSON 包");
  assert.ok(copiedTexts.some((t) => t.includes("【作品全名】：长安狐缘") && t.includes("精炼作品简介内容")));
  assert.ok(copiedTexts.some((t) => t.includes('"book_id": "fox"')));

  // 6. AI 生成互动文案（notes_only: true）
  await panel.click("AI 生成互动文案");
  const notesTask = taskPayloads.find((t) => t.workflow === "extras" && t.params?.notes_only === true);
  assert.ok(notesTask, "should dispatch notes_only extras task");
});

test("AiCreationPanel: 三引擎模型选择、.story-memory 账本、细纲预检一键补纲、4工作流+1~100筹码与单书锁", async (t) => {
  ls.clear();
  const dispatched = [];
  const engines = [
    { id: "deepseek", name: "DeepSeek", available: true, default_model: "deepseek-chat", models: [{ id: "deepseek-chat", label: "DeepSeek Chat", efforts: ["low", "high"] }] },
    { id: "antigravity", name: "Antigravity", available: true, models: [{ id: "gemini-high", label: "Gemini High" }] },
    { id: "codex", name: "Codex", available: false, models: [], reason: "未检测到 codex" }
  ];

  const panel = mountComponent(
    t,
    AiCreationPanel,
    {
      bookId: "fox",
      bookTitle: "长安狐缘",
      chapters: [{ rel_path: "第一卷/第001章.md", filename: "第001章.md", title: "第一章" }],
      engines,
      tasks: [],
      sseConnected: true
    },
    {
      fetchRoute: async (path, opts) => {
        if (path.includes("/writing_memory?")) {
          return {
            ok: true,
            characters: [{ name: "阿狸", state: "初入长安，灵力三成" }],
            open_threads: [{ id: "T01", detail: "古玉佩来历未明" }],
            review_history: [{ chapter: "第001章", score: 95, summary: "开篇节奏紧凑" }],
            last_hook: "黑衣人留下一枚刻有星纹的铜钱。"
          };
        }
        if (path.includes("/outline_check?")) {
          return {
            ok: true,
            check: { ready: false, start_chapter: 2, target_count: 10, missing_chapters: [5, 6] }
          };
        }
        if (path.endsWith("/tasks") && opts.method === "POST") {
          dispatched.push(JSON.parse(opts.body));
          return { ok: true, task_id: "task-99" };
        }
        return { ok: true };
      }
    }
  );
  await flushPromises();

  // 1. .story-memory 角色账本、未回收伏笔、审稿溯源与上章钩子均可读
  assert.match(panel.fullText(), /阿狸/);
  await panel.click("未回收伏笔");
  assert.match(panel.fullText(), /古玉佩来历未明/);
  await panel.click("审稿溯源");
  assert.match(panel.fullText(), /开篇节奏紧凑/);
  await panel.click("上章钩子");
  assert.match(panel.fullText(), /星纹的铜钱/);

  // 2. 1~100 批量筹码选择 + 细纲缺失触发「一键补纲」
  await panel.click("50 章");
  assert.equal(panel.compRef.value.form.count, 50);
  await panel.click("一键补纲");
  assert.equal(dispatched.length, 1);
  assert.equal(dispatched[0].workflow, "outline");
  assert.equal(dispatched[0].count, 50);

  // 3. 单书锁生效时，禁止重复派发任务并在 SSE 终端展示实时日志
  panel.state.tasks = [
    {
      task_id: "task-99",
      book_id: "fox",
      workflow: "serial",
      engine: "deepseek",
      model: "deepseek-chat",
      status: "running",
      stage: "正在审稿",
      progress: 70,
      logs: ["[stage] 生成草稿完成", "[stage] 审稿打分 94"]
    }
  ];
  await flushPromises();
  assert.match(panel.fullText(), /单书创作锁生效中/);
  assert.match(panel.fullText(), /审稿打分 94/);
  const submitBtn = panel.button("单书锁占用中");
  assert.equal(submitBtn.props.disabled, true);
});

test("AiCreationPanel: 离线默认 deepseek-flash、唤醒测试、目标章角标、策略胶囊、上章钩子折叠卡与 {name,detail,source} 账本", async (t) => {
  ls.clear();
  const wakeCalls = [];
  const emittedGuides = [];
  const panel = mountComponent(
    t,
    AiCreationPanel,
    {
      bookId: "fox",
      bookTitle: "长安狐缘",
      novelType: "million_long",
      chapters: [{ rel_path: "第一卷/第001章.md", filename: "第001章.md", title: "第001章 入城" }],
      engines: [],
      tasks: [],
      sseConnected: false,
      onOpenGuide: (tab) => emittedGuides.push(tab)
    },
    {
      fetchRoute: async (path, opts) => {
        if (path.includes("/writing_memory?")) {
          return {
            ok: true,
            characters: [{ name: "阿狸", detail: "白狐化身，潜伏平康坊", source: "第001章" }],
            open_threads: [],
            review_history: [],
            last_hook: "门外铜铃骤响，黑衣使者推门而入。"
          };
        }
        if (path.includes("/outline_check?")) {
          return { ok: true, check: { ready: true, start_chapter: 2, target_count: 1 } };
        }
        if (path.endsWith("/engines/wake") && opts.method === "POST") {
          wakeCalls.push(JSON.parse(opts.body));
          return { ok: true, engine: "deepseek", message: "DeepSeek API 连通正常" };
        }
        return { ok: true };
      }
    }
  );
  await flushPromises();

  // 1. 离线回退默认模型必须为 deepseek-flash（无 deepseek-chat），且显示待写第 002 章
  assert.equal(panel.compRef.value.form.model, "deepseek-flash");
  assert.match(panel.fullText(), /待写第 002 章/);

  // 2. 新结构 { name, detail, source } 角色账本完整渲染
  assert.match(panel.fullText(), /阿狸/);
  assert.match(panel.fullText(), /白狐化身，潜伏平康坊/);
  assert.match(panel.fullText(), /第001章/);

  // 3. 上章末尾悬念钩子可折叠速览卡片：默认收起，点击展开可见 last_hook
  assert.doesNotMatch(panel.fullText(), /门外铜铃骤响/);
  await panel.click("上章末尾悬念钩子速览");
  assert.match(panel.fullText(), /门外铜铃骤响，黑衣使者推门而入/);

  // 4. 工作流策略快捷胶囊点击填充指令框
  await panel.click("爆发长章 (6000-8000字)");
  assert.match(panel.compRef.value.form.prompt, /6000-8000/);

  // 5. 觉醒/连通测试按钮触发 wakeEngine & SOP 指南按钮触发 open-guide
  await panel.click("觉醒/连通测试");
  assert.equal(wakeCalls.length, 1);
  assert.equal(wakeCalls[0].engine, "deepseek");
  await panel.click("SOP 指南");
  assert.deepEqual(emittedGuides, ["million"]);
});

test("formatApiError 与 AiCreationPanel 云端引擎引导：不吞 HTTP 200 ok=false 真实诊断并优先引导 DeepSeek", async (t) => {
  // 1. HTTP 200 + { ok: false, message } 必须透出真实原因，绝不退回通用 fallback
  const msg200 = formatApiError(
    { ok: true, status: 200 },
    { ok: false, message: "Antigravity 仅支持在 Windows 桌面客户端本机运行" },
    "唤醒检测引擎失败"
  );
  assert.equal(msg200, "Antigravity 仅支持在 Windows 桌面客户端本机运行");

  // 2. 云端模式下即使本地缓存曾记住 antigravity，也优先回落 DeepSeek 并提供「配置 DeepSeek API」引导
  ls.clear();
  ls.setItem("tmg_agent_prefs", JSON.stringify({ _engine: "antigravity" }));
  const toasts = [];
  let openedSettingsSec = "";
  const cloudEngines = [
    { id: "deepseek", name: "DeepSeek (官方直连 API)", available: false, models: [], reason: "DeepSeek 官方 API 未启用，请在系统设置中开启并填入 API Key。" },
    { id: "antigravity", name: "Antigravity", available: false, desktop_only: true, models: [], reason: "Antigravity 仅支持在 Windows 桌面客户端本机运行" },
    { id: "codex", name: "ChatGPT（Codex）", available: false, desktop_only: true, models: [], reason: "ChatGPT（Codex）仅支持在 Windows 桌面客户端本机运行" }
  ];

  const panel = mountComponent(
    t,
    AiCreationPanel,
    {
      bookId: "qin",
      bookTitle: "大秦物理录",
      chapters: [{ rel_path: "第一卷/第080章.md", filename: "第080章.md", title: "第080章" }],
      engines: cloudEngines,
      tasks: [],
      isCloud: true,
      onOpenSettings: (sec) => { openedSettingsSec = String(sec || ""); },
      onToast: (m) => toasts.push(String(m))
    },
    {
      fetchRoute: async (path, opts) => {
        if (path.includes("/writing_memory?")) return { ok: true, characters: [], open_threads: [], review_history: [], last_hook: "" };
        if (path.includes("/outline_check?")) return { ok: true, check: { ready: true, start_chapter: 81, target_count: 1 } };
        if (path.endsWith("/engines/wake") && opts.method === "POST") {
          return { ok: false, engine: "deepseek", message: "未启用或未配置 DeepSeek 官方 API Key" };
        }
        return { ok: true };
      }
    }
  );
  await flushPromises();

  assert.equal(panel.compRef.value.form.engine, "deepseek");
  assert.match(panel.fullText(), /需先配置 DeepSeek 官方 API Key/);
  await panel.click("配置 DeepSeek API");
  assert.equal(openedSettingsSec, "deepseek");

  await panel.click("觉醒/连通测试");
  assert.ok(toasts.some((m) => m.includes("未启用或未配置 DeepSeek 官方 API Key")));
  assert.equal(toasts.some((m) => m === "唤醒检测引擎失败"), false);
  assert.match(panel.fullText(), /引擎连通检测未通过/);

  // 3. 保存 DeepSeek API Key 后引擎列表刷新为在线可用时，必须自动清除残留的失败横幅
  panel.state.engines = [
    {
      id: "deepseek",
      name: "DeepSeek (官方直连 API)",
      available: true,
      default_model: "deepseek-flash",
      models: [{ id: "deepseek-flash", label: "deepseek-flash", efforts: [{ id: "high", name: "深度思考" }] }]
    },
    ...cloudEngines.slice(1)
  ];
  await flushPromises();
  assert.doesNotMatch(panel.fullText(), /引擎连通检测未通过/);
  assert.match(panel.fullText(), /在线可用/);
});
