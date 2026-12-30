import test from "node:test";
import assert from "node:assert/strict";
import { AGENT_PREFS_KEY } from "../src/utils/storageMigration.js";
import { useNovelHubStore } from "../src/utils/useNovelHubStore.js";
import { compileComponent, flushPromises, installTestStorages, mountComponent } from "./_testHelpers.js";

const { localStorage: ls } = installTestStorages();

const AiCreationPanel = await compileComponent("components/AiCreationPanel.vue");
const GlobalSettingsDialog = await compileComponent("components/GlobalSettingsDialog.vue");
const BookMetaDialog = await compileComponent("components/BookMetaDialog.vue");
const TaskHubView = await compileComponent("components/TaskHubView.vue");
const NovelWorkspaceView = await compileComponent("components/NovelWorkspaceView.vue");

function makeCloudOnlineEngines() {
  return [
    {
      id: "deepseek",
      name: "DeepSeek (官方直连 API)",
      available: true,
      default_model: "deepseek-flash",
      models: [{ id: "deepseek-flash", label: "DeepSeek-V4.1-Flash", efforts: [{ id: "high", name: "高" }] }]
    },
    {
      id: "antigravity",
      name: "Antigravity",
      available: true,
      remote_desktop: true,
      bridge_online: true,
      desktop_only: false,
      default_model: "gemini-3.8-flash-high",
      models: [
        {
          id: "gemini-3.8-flash-high",
          label: "Gemini 3.8 Flash (High)",
          efforts: [
            { id: "medium", name: "均衡" },
            { id: "high", name: "深度思考" }
          ]
        }
      ]
    },
    {
      id: "codex",
      name: "ChatGPT (Codex)",
      available: true,
      remote_desktop: true,
      bridge_online: true,
      desktop_only: false,
      default_model: "gpt-5.4-codex",
      models: [
        {
          id: "gpt-5.4-codex",
          label: "GPT-5.4 Codex",
          efforts: [
            { id: "low", name: "快速" },
            { id: "high", name: "深度" }
          ]
        }
      ]
    }
  ];
}

function makeCloudOfflineEngines() {
  return [
    {
      id: "deepseek",
      name: "DeepSeek (官方直连 API)",
      available: true,
      default_model: "deepseek-flash",
      models: [{ id: "deepseek-flash", label: "DeepSeek-V4.1-Flash" }]
    },
    {
      id: "antigravity",
      name: "Antigravity",
      available: false,
      desktop_only: false,
      bridge_online: false,
      models: [],
      reason: "Windows 电脑桌面端当前离线，请打开电脑上的「墨枢书阁」并保持云端桥接在线。"
    },
    {
      id: "codex",
      name: "ChatGPT (Codex)",
      available: false,
      desktop_only: false,
      bridge_online: false,
      models: [],
      reason: "Windows 电脑桌面端当前离线，请打开电脑上的「墨枢书阁」并保持云端桥接在线。"
    }
  ];
}

function isDescendant(node, ancestor) {
  for (let cur = node; cur; cur = cur.parent) {
    if (cur === ancestor) return true;
  }
  return false;
}

async function selectThemeChoiceOption(mounted, dialogLabel, optionText) {
  for (const d of mounted.nodes("dialog")) {
    if (typeof d.querySelector !== "function") d.querySelector = () => null;
  }
  await mounted.click((b) => String(b.props["aria-label"] || "").startsWith(`${dialogLabel}：`));
  const dialog = mounted.nodes("dialog").find((d) => d.props["aria-label"] === dialogLabel);
  assert.ok(dialog, `missing ThemeChoice dialog: ${dialogLabel}`);
  await mounted.click(
    (b) =>
      isDescendant(b, dialog) &&
      String(b.props.class || "").split(/\s+/).includes("tm-choice-option") &&
      mounted.textOf(b).includes(optionText)
  );
}

function toggleCheckbox(cb, checked) {
  cb.checked = checked;
  cb.props["onUpdate:modelValue"]?.(checked);
  cb.props.onChange?.({ target: cb, currentTarget: cb });
  cb.dispatchEvent(new Event("change"));
}

test("AiCreationPanel (云端+桌面在线): 解除仅限桌面端拦截，可选 Antigravity/Codex、查看模型与思考等级、执行唤醒测试并派发任务", async (t) => {
  ls.clear();
  const wakeCalls = [];
  const taskPayloads = [];

  const panel = mountComponent(
    t,
    AiCreationPanel,
    {
      bookId: "fox",
      bookTitle: "长安狐缘",
      chapters: [{ rel_path: "第一卷/第001章.md", filename: "第001章.md", title: "第001章" }],
      engines: makeCloudOnlineEngines(),
      tasks: [],
      isCloud: true,
      sseConnected: true
    },
    {
      fetchRoute: async (path, opts) => {
        if (path.includes("/writing_memory?")) {
          return { ok: true, characters: [], open_threads: [], review_history: [], last_hook: "" };
        }
        if (path.includes("/outline_check?")) {
          return { ok: true, check: { ready: true, start_chapter: 2, target_count: 1 } };
        }
        if (path.endsWith("/engines/wake") && opts.method === "POST") {
          const body = JSON.parse(opts.body);
          wakeCalls.push(body);
          return { ok: true, engine: body.engine, remote_desktop: true, message: "电脑端远程引擎连通正常" };
        }
        if (path.endsWith("/tasks") && opts.method === "POST") {
          const body = JSON.parse(opts.body);
          taskPayloads.push(body);
          return { ok: true, task_id: "remote-task-1" };
        }
        return { ok: true };
      }
    }
  );
  await flushPromises();

  const visibleText = panel.textOf(panel.root);
  assert.doesNotMatch(visibleText, /仅限桌面端/);
  assert.equal(panel.byClass("ai-engine-alert").length, 0);

  // 选择 Antigravity：展示模型与思考等级，不提示离线，可唤醒并派发
  await selectThemeChoiceOption(panel, "执行引擎", "Antigravity");
  assert.equal(panel.compRef.value.form.engine, "antigravity");
  assert.equal(panel.compRef.value.form.model, "gemini-3.8-flash-high");
  assert.equal(panel.compRef.value.form.effort, "high");
  assert.match(panel.textOf(panel.byClass("ai-eng-pill")[0]), /电脑在线可用/);
  assert.equal(panel.byClass("ai-engine-alert").length, 0);

  await panel.click("觉醒/连通测试");
  assert.equal(wakeCalls.length, 1);
  assert.equal(wakeCalls[0].engine, "antigravity");
  assert.match(panel.textOf(panel.root), /电脑端远程引擎连通正常/);

  // 切换 Codex：模型与思考等级正确切换，可选择思考等级并提交任务命中 codex
  await selectThemeChoiceOption(panel, "执行引擎", "ChatGPT (Codex)");
  assert.equal(panel.compRef.value.form.engine, "codex");
  assert.equal(panel.compRef.value.form.model, "gpt-5.4-codex");
  assert.equal(panel.compRef.value.form.effort, "low");
  await selectThemeChoiceOption(panel, "思考等级", "高 (深度推演)");
  assert.equal(panel.compRef.value.form.effort, "high");

  await panel.click("立即派发创作任务");
  assert.equal(taskPayloads.length, 1);
  assert.equal(taskPayloads[0].engine, "codex");
  assert.equal(taskPayloads[0].model, "gpt-5.4-codex");
  assert.equal(taskPayloads[0].effort, "high");
  assert.equal(taskPayloads[0].book_id, "fox");
});

test("AiCreationPanel (云端+桌面离线): 显式提示电脑端离线与操作引导，支持切换 DeepSeek 与跳转配置电脑桥接", async (t) => {
  ls.clear();
  const openedSettings = [];
  const taskPayloads = [];

  const panel = mountComponent(
    t,
    AiCreationPanel,
    {
      bookId: "fox",
      bookTitle: "长安狐缘",
      chapters: [{ rel_path: "第一卷/第001章.md", filename: "第001章.md", title: "第001章" }],
      engines: makeCloudOfflineEngines(),
      tasks: [],
      isCloud: true,
      onOpenSettings: (sec) => openedSettings.push(sec)
    },
    {
      fetchRoute: async (path, opts) => {
        if (path.includes("/writing_memory?")) return { ok: true, characters: [], open_threads: [], review_history: [], last_hook: "" };
        if (path.includes("/outline_check?")) return { ok: true, check: { ready: true, start_chapter: 2, target_count: 1 } };
        if (path.endsWith("/tasks") && opts.method === "POST") {
          taskPayloads.push(JSON.parse(opts.body));
          return { ok: true };
        }
        return { ok: true };
      }
    }
  );
  await flushPromises();

  // 手动切换为离线状态的 Antigravity，必须显示明确离线徽章与引导横幅（不得出现“仅限桌面端”）
  await selectThemeChoiceOption(panel, "执行引擎", "Antigravity");
  const rootText = panel.textOf(panel.root);
  assert.doesNotMatch(rootText, /仅限桌面端/);
  assert.match(panel.textOf(panel.byClass("ai-eng-pill")[0]), /电脑端离线/);
  const alertEl = panel.byClass("ai-engine-alert")[0];
  assert.ok(alertEl);
  assert.match(panel.textOf(alertEl), /电脑端离线，暂无法使用远程本地引擎/);

  // 离线时尝试派发不得静默下单
  await panel.click("立即派发创作任务");
  assert.equal(taskPayloads.length, 0);

  // 点击「配置电脑桥接」触发 open-settings('bridge')
  await panel.click("配置电脑桥接");
  assert.deepEqual(openedSettings, ["bridge"]);

  // 点击「切换至 DeepSeek」切回 DeepSeek
  await panel.click("切换至 DeepSeek");
  assert.equal(panel.compRef.value.form.engine, "deepseek");
});

test("AiCreationPanel: 远程任务发生双端并发冲突时渲染 .ai-conflict-banner (role=alert) 展示冲突文件与不覆盖声明", async (t) => {
  ls.clear();
  const panel = mountComponent(
    t,
    AiCreationPanel,
    {
      bookId: "fox",
      bookTitle: "长安狐缘",
      chapters: [{ rel_path: "第一卷/第002章.md", filename: "第002章.md", title: "第002章" }],
      engines: makeCloudOnlineEngines(),
      isCloud: true,
      tasks: [
        {
          task_id: "remote-conflict-1",
          book_id: "fox",
          workflow: "serial",
          engine: "antigravity",
          execution_mode: "remote_desktop",
          status: "failed",
          error: "检测到云端与桌面端并发修改冲突，已保留双端原稿",
          result: {
            conflict: true,
            conflicts: [
              { kind: "chapters", file: "第一卷/第002章.md" },
              { kind: "settings", file: "03_细纲.md" }
            ]
          }
        }
      ]
    },
    {
      fetchRoute: async (path) => {
        if (path.includes("/writing_memory?")) return { ok: true, characters: [], open_threads: [], review_history: [], last_hook: "" };
        if (path.includes("/outline_check?")) return { ok: true, check: { ready: true, start_chapter: 3, target_count: 1 } };
        return { ok: true };
      }
    }
  );
  await flushPromises();

  const banners = panel.byClass("ai-conflict-banner");
  assert.equal(banners.length, 1);
  assert.equal(banners[0].props.role, "alert");
  const bannerText = panel.textOf(banners[0]);
  assert.match(bannerText, /章节：第一卷\/第002章\.md/);
  assert.match(bannerText, /设定：03_细纲\.md/);
  assert.match(bannerText, /已保留电脑端与云端双端原稿（未静默覆盖）/);
});

test("GlobalSettingsDialog (云端模式): 渲染 #gs-bridge-section、在离线状态、生成 8 位配对码倒计时、断开配对及动态引擎文案", async (t) => {
  const calls = [];
  const dlg = mountComponent(
    t,
    GlobalSettingsDialog,
    {
      open: true,
      initialTab: "settings",
      isCloud: true,
      bridge: {
        online: false,
        paired: false,
        desktop_name: "",
        last_seen_at: 0
      }
    },
    {
      fetchRoute: async (path, opts) => {
        calls.push([path, opts?.method || "GET"]);
        if (path.includes("/app_settings")) {
          return { ok: true, settings: { default_engine: "deepseek", deepseek_default_model: "deepseek-flash" } };
        }
        if (path.includes("/auto_write/status")) return { ok: true, enabled: false };
        if (path.includes("/trash")) return { ok: true, items: [] };
        if (path.includes("/bridge/status")) {
          return {
            ok: true,
            is_cloud: true,
            online: false,
            paired: true,
            desktop_name: "STUDIO-PC",
            last_seen_at: Math.floor(Date.now() / 1000) - 90
          };
        }
        if (path.includes("/bridge/pair_code") && opts?.method === "POST") {
          return { ok: true, code: "K7M9P2QR", ttl_seconds: 300 };
        }
        if (path.includes("/bridge/disconnect") && opts?.method === "POST") {
          return { ok: true, paired: false, online: false };
        }
        return { ok: true };
      }
    }
  );
  await flushPromises();

  const bridgeSec = dlg.nodes("section").find((s) => s.props.id === "gs-bridge-section");
  assert.ok(bridgeSec, "should render #gs-bridge-section");
  assert.match(dlg.textOf(bridgeSec), /电脑端离线/);
  assert.match(dlg.textOf(bridgeSec), /STUDIO-PC/);

  // 引擎下拉选项反映实时 bridge.online（离线 -> 电脑端离线，且无旧“仅桌面端”字样）
  assert.match(dlg.fullText(), /Antigravity（电脑端离线）/);
  assert.match(dlg.fullText(), /Codex（电脑端离线）/);
  assert.doesNotMatch(dlg.fullText(), /（仅桌面端）/);

  // 外部同步 bridge.online = true 时，引擎选项文案即时切换为「电脑端在线」
  dlg.state.bridge = {
    online: true,
    paired: true,
    desktop_name: "STUDIO-PC",
    last_seen_at: Math.floor(Date.now() / 1000)
  };
  await flushPromises();
  assert.match(dlg.textOf(bridgeSec), /电脑端已在线/);
  assert.match(dlg.fullText(), /Antigravity（电脑端在线）/);
  assert.match(dlg.fullText(), /Codex（电脑端在线）/);

  // 生成 8 位配对码并展示倒计时
  await dlg.click("生成电脑配对码");
  assert.match(dlg.textOf(bridgeSec), /K7M9P2QR/);
  assert.match(dlg.textOf(bridgeSec), /内有效/);

  // 断开当前电脑配对
  await dlg.click("断开当前电脑配对");
  assert.ok(calls.some(([p, m]) => p.includes("/bridge/disconnect") && m === "POST"));
  assert.match(dlg.textOf(bridgeSec), /未配对电脑/);
});

test("GlobalSettingsDialog (桌面模式): 配对码连接 POST /bridge/connect、云端地址修改、立即重连与断开云端桥接", async (t) => {
  const connectBodies = [];
  const postPaths = [];

  const dlg = mountComponent(
    t,
    GlobalSettingsDialog,
    {
      open: true,
      initialTab: "settings",
      isCloud: false
    },
    {
      fetchRoute: async (path, opts) => {
        if (opts?.method === "POST") postPaths.push(path);
        if (path.includes("/app_settings")) {
          return { ok: true, settings: { default_engine: "antigravity", deepseek_default_model: "deepseek-flash" } };
        }
        if (path.includes("/auto_write/status")) return { ok: true, enabled: false };
        if (path.includes("/trash")) return { ok: true, items: [] };
        if (path.includes("/bridge/status")) {
          return {
            ok: true,
            is_cloud: false,
            enabled: false,
            connected: false,
            paired: false,
            status: "unconfigured",
            cloud_url: "https://scientificexploration.art/novel"
          };
        }
        if (path.includes("/bridge/connect") && opts?.method === "POST") {
          connectBodies.push(JSON.parse(opts.body));
          return {
            ok: true,
            enabled: true,
            connected: true,
            paired: true,
            status: "connected",
            cloud_url: "https://custom.example.com/novel",
            message: "已配对并连接云端桥接"
          };
        }
        if (path.includes("/bridge/reconnect") && opts?.method === "POST") {
          return { ok: true, connected: true, status: "connected", message: "已触发重连" };
        }
        if (path.includes("/bridge/disconnect") && opts?.method === "POST") {
          return { ok: true, connected: false, enabled: false, paired: false, status: "unconfigured" };
        }
        return { ok: true };
      }
    }
  );
  await flushPromises();

  // 展开修改云端地址并填入配对码后提交 connect
  await dlg.click("修改云端服务器地址");
  const urlInput = dlg.nodes("input").find((el) => el.props.id === "gs-bridge-url");
  assert.ok(urlInput);
  await dlg.type(urlInput, "https://custom.example.com/novel");

  const codeInput = dlg.nodes("input").find((el) => el.props.id === "gs-bridge-code");
  assert.ok(codeInput);
  await dlg.type(codeInput, "AB12CD34");

  await dlg.click("配对并连接云端");
  assert.equal(connectBodies.length, 1);
  assert.deepEqual(connectBodies[0], {
    code_or_key: "AB12CD34",
    cloud_url: "https://custom.example.com/novel",
    auth_mode: "auto"
  });

  // 连接成功后显示重连与断开按钮
  await dlg.click("立即重连");
  assert.ok(postPaths.some((p) => p.includes("/bridge/reconnect")));

  await dlg.click("断开云端桥接");
  assert.ok(postPaths.some((p) => p.includes("/bridge/disconnect")));
  assert.match(dlg.textOf(dlg.nodes("section").find((s) => s.props.id === "gs-bridge-section")), /未配置/);
});

test("BookMetaDialog (云端+桌面在线): 建书初始化可选 Antigravity/Codex 且移除「仅限 Windows 桌面端」硬锁定", async (t) => {
  const createdPayloads = [];
  const dlg = mountComponent(
    t,
    BookMetaDialog,
    {
      open: true,
      mode: "create",
      isCloud: true,
      engines: makeCloudOnlineEngines()
    },
    {
      fetchRoute: async (path, opts) => {
        if (path.endsWith("/books") && opts?.method === "POST") {
          createdPayloads.push(JSON.parse(opts.body));
          return { ok: true, book_id: "太虚问道录", init_task_id: "init-1" };
        }
        return { ok: true };
      }
    }
  );
  await flushPromises();

  const titleInput = dlg.nodes("input").find((el) => el.props.id === "book-meta-title");
  await dlg.type(titleInput, "太虚问道录");

  // 勾选 AI 初始化四件套设定
  const initCheckbox = dlg.nodes("input").find((el) => el.props.type === "checkbox");
  assert.ok(initCheckbox);
  toggleCheckbox(initCheckbox, true);
  await flushPromises();

  assert.doesNotMatch(dlg.fullText(), /仅限 Windows 桌面端/);
  assert.match(dlg.fullText(), /电脑端在线可用/);

  await selectThemeChoiceOption(dlg, "初始化引擎", "Antigravity");
  const submitBtn = dlg.button("创建作品");
  assert.equal(Boolean(submitBtn.props.disabled), false);
  const form = dlg.nodes("form")[0];
  await form.props.onSubmit({ preventDefault() {} });
  await flushPromises();

  assert.equal(createdPayloads.length, 1);
  assert.equal(createdPayloads[0].init_ai_settings, true);
  assert.equal(createdPayloads[0].engine, "antigravity");

  // 桌面离线时建书选项展示「电脑端离线」而非旧「仅限 Windows 桌面端」
  dlg.state.open = false;
  await flushPromises();
  dlg.state.engines = makeCloudOfflineEngines();
  dlg.state.open = true;
  await flushPromises();
  const cb2 = dlg.nodes("input").find((el) => el.props.type === "checkbox");
  toggleCheckbox(cb2, true);
  await flushPromises();
  assert.doesNotMatch(dlg.fullText(), /仅限 Windows 桌面端/);
  assert.match(dlg.fullText(), /电脑端离线/);
});

test("TaskHubView: 渲染 remote_desktop 的「电脑端执行」标签与冲突文件明细", async (t) => {
  const view = mountComponent(t, TaskHubView, {
    sseConnected: true,
    books: [{ book_id: "fox", title: "长安狐缘" }],
    tasks: [
      {
        task_id: "t-remote-run",
        book_id: "fox",
        workflow: "serial",
        engine: "antigravity",
        model: "gemini-3.8-flash-high",
        execution_mode: "remote_desktop",
        status: "running",
        stage: "电脑端生成中",
        progress: 45,
        logs: ["[bridge] 已同步云端最新章节"]
      },
      {
        task_id: "t-remote-conflict",
        book_id: "fox",
        workflow: "polish",
        engine: "codex",
        params: { execution_mode: "remote_desktop" },
        status: "failed",
        error: "检测到云端与桌面端并发修改冲突，已保留双端原稿",
        result: {
          conflict: true,
          conflicts: [{ kind: "chapters", file: "第一卷/第005章.md" }]
        }
      }
    ]
  });
  await flushPromises();

  const tags = view.byClass("tc-mode-tag");
  assert.equal(tags.length, 2);
  assert.equal(view.textOf(tags[0]), "电脑端执行");
  assert.equal(view.textOf(tags[1]), "电脑端执行");

  const errors = view.byClass("tc-error");
  assert.equal(errors.length, 1);
  assert.equal(errors[0].props.role, "alert");
  assert.match(view.textOf(errors[0]), /章节：第一卷\/第005章\.md/);
});

test("useNovelHubStore: 监听 SSE bridge_status 事件即时更新 store.bridge 并刷新三引擎列表", async (t) => {
  const listeners = new Map();
  const prevES = globalThis.EventSource;
  globalThis.EventSource = class FakeEventSource {
    constructor() {}
    addEventListener(name, fn) {
      listeners.set(name, fn);
    }
    close() {}
  };
  t.after(() => {
    if (prevES === undefined) delete globalThis.EventSource;
    else globalThis.EventSource = prevES;
  });

  let engineFetchCount = 0;
  t.mock.method(globalThis, "fetch", async (path) => {
    const p = String(path);
    if (p.endsWith("/api/health")) return Response.json({ ok: true, is_cloud: true, local_db_healthy: true });
    if (p.includes("/books")) return Response.json({ ok: true, books: [] });
    if (p.includes("/tasks")) return Response.json({ ok: true, tasks: [] });
    if (p.includes("/bridge/status")) {
      return Response.json({ ok: true, online: false, paired: true, desktop_name: "WORKSTATION-01", last_seen_at: 0 });
    }
    if (p.includes("/engines")) {
      engineFetchCount += 1;
      if (engineFetchCount === 1) {
        return Response.json({
          ok: true,
          engines: makeCloudOfflineEngines(),
          bridge: { online: false, paired: true, desktop_name: "WORKSTATION-01", last_seen_at: 0 }
        });
      }
      return Response.json({
        ok: true,
        engines: makeCloudOnlineEngines(),
        bridge: { online: true, paired: true, desktop_name: "WORKSTATION-01", last_seen_at: 1735500123 }
      });
    }
    return Response.json({ ok: true });
  });

  const store = useNovelHubStore({ showToast() {} });
  await store.boot();

  assert.equal(store.bridge.online, false);
  assert.equal(store.engines.value.find((e) => e.id === "antigravity")?.available, false);

  const onBridgeStatus = listeners.get("bridge_status");
  assert.equal(typeof onBridgeStatus, "function");
  onBridgeStatus({
    data: JSON.stringify({
      bridge: {
        online: true,
        paired: true,
        desktop_name: "WORKSTATION-01",
        last_seen_at: 1735500123
      }
    })
  });
  await flushPromises();

  assert.equal(store.bridge.online, true);
  assert.equal(store.bridge.desktop_name, "WORKSTATION-01");
  assert.equal(store.bridge.last_seen_at, 1735500123);
  assert.equal(engineFetchCount, 2);
  assert.equal(store.engines.value.find((e) => e.id === "antigravity")?.available, true);
  assert.equal(store.engines.value.find((e) => e.id === "codex")?.available, true);

  store.dispose();
});

test("NovelWorkspaceView: defaultEngine 遵循 AGENT_PREFS_KEY 持久化偏好并透传至 PublishAuditPanel", async (t) => {
  ls.clear();
  ls.setItem(AGENT_PREFS_KEY, JSON.stringify({ _engine: "codex" }));
  const dispatchedTasks = [];

  const ws = mountComponent(
    t,
    NovelWorkspaceView,
    {
      book: { book_id: "fox", title: "长安狐缘" },
      initialPanel: "publish",
      engines: makeCloudOnlineEngines(),
      tasks: [],
      isCloud: true,
      sseConnected: true
    },
    {
      fetchRoute: async (path, opts) => {
        if (path.includes("/chapters?")) {
          return {
            ok: true,
            chapters: [{ rel_path: "第一卷/第001章.md", filename: "第001章.md", title: "第001章" }],
            volumes: []
          };
        }
        if (path.includes("/tomato_clean?")) {
          return { ok: true, title: "第001章", content: "　　正文。", word_count: 3, issues: [], audit: { score: 100 } };
        }
        if (path.includes("/chapter_extras?")) {
          return { ok: true, meta: { author_note: "", chapter_comments: [], illustrations: [] } };
        }
        if (path.endsWith("/tasks") && opts?.method === "POST") {
          const body = JSON.parse(opts.body);
          dispatchedTasks.push(body);
          return { ok: true, task_id: `t-${dispatchedTasks.length}` };
        }
        return { ok: true };
      }
    }
  );
  await flushPromises();

  // 1. 保存的偏好为 codex 且在线时，PublishAuditPanel 继承 defaultEngine === "codex"
  await ws.click("AI 生成互动文案");
  assert.equal(dispatchedTasks.length, 1);
  assert.equal(dispatchedTasks[0].workflow, "extras");
  assert.equal(dispatchedTasks[0].engine, "codex");

  // 2. 若偏好引擎 codex 离线而 antigravity 在线（且 deepseek 未配置），NovelWorkspaceView 自动回退至可用的 antigravity
  const onlyAgOnline = makeCloudOnlineEngines().map((e) =>
    e.id === "codex" || e.id === "deepseek" ? { ...e, available: false } : e
  );
  ws.state.engines = onlyAgOnline;
  await flushPromises();
  await ws.click("AI 生成互动文案");
  assert.equal(dispatchedTasks.length, 2);
  assert.equal(dispatchedTasks[1].engine, "antigravity");
});
