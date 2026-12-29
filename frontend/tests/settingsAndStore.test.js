import test from "node:test";
import assert from "node:assert/strict";
import { useNovelHubStore } from "../src/utils/useNovelHubStore.js";
import { compileComponent, flushPromises, installTestStorages, mountComponent } from "./_testHelpers.js";

installTestStorages();

const GlobalSettingsDialog = await compileComponent("components/GlobalSettingsDialog.vue");
const WorkflowGuideDialog = await compileComponent("components/WorkflowGuideDialog.vue");

test("useNovelHubStore: SSE task_log 正确解包 line / stage / progress，杜绝 [object Object]", async (t) => {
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

  t.mock.method(globalThis, "fetch", async (path) => {
    if (String(path).endsWith("/api/health")) return Response.json({ ok: true, is_cloud: false, local_db_healthy: true });
    if (String(path).includes("/books")) return Response.json({ ok: true, books: [] });
    if (String(path).includes("/engines")) return Response.json({ ok: true, engines: [] });
    if (String(path).includes("/tasks")) {
      return Response.json({
        ok: true,
        tasks: [{ task_id: "t-1", book_id: "fox", status: "running", stage: "初始化", progress: 10, logs: [] }]
      });
    }
    return Response.json({ ok: true });
  });

  const store = useNovelHubStore({ showToast() {} });
  await store.boot();

  // 推送结构化 task_log 事件
  const onTaskLog = listeners.get("task_log");
  assert.equal(typeof onTaskLog, "function");
  onTaskLog({
    data: JSON.stringify({
      task_id: "t-1",
      line: "[writer] 第 12 章草稿生成完毕",
      stage: "双审校验中",
      progress: 78
    })
  });

  const task = store.tasks.value.find((x) => x.task_id === "t-1");
  assert.ok(task);
  assert.equal(task.stage, "双审校验中");
  assert.equal(task.progress, 78);
  assert.equal(task.logs.at(-1), "[writer] 第 12 章草稿生成完毕");
  assert.equal(task.logs.some((l) => String(l).includes("[object Object]")), false);

  store.dispose();
});

test("GlobalSettingsDialog: DeepSeek 模型对齐 deepseek-flash/v4-pro，展示三引擎探针矩阵与分书连更诊断", async (t) => {
  const dlg = mountComponent(
    t,
    GlobalSettingsDialog,
    { open: true, initialTab: "settings" },
    {
      fetchRoute: async (path) => {
        if (path.includes("/app_settings")) {
          return {
            ok: true,
            settings: {
              default_engine: "deepseek",
              deepseek_default_model: "deepseek-chat", // 模拟旧配置迁移归一化
              theme_mode: "dark-gold",
              auto_write_enabled: true,
              auto_write_time: "06:30",
              auto_write_chapters: 5,
              auto_write_engine_order: ["antigravity", "codex", "deepseek"]
            }
          };
        }
        if (path.includes("/auto_write/status")) {
          return {
            ok: true,
            enabled: true,
            status: "dispatched",
            active_engine: "deepseek",
            message: "今日已自动派发 1 本作品连更",
            last_run_date: "2026-12-29",
            last_run_time: 1700000000,
            settings: { auto_write_time: "06:30", auto_write_chapters: 5 },
            probe_reports: {
              antigravity: { ok: false, message: "桌面端未启动" },
              codex: { ok: true, message: "Codex 工作区在线" },
              deepseek: { ok: true, message: "DeepSeek API 连通正常" }
            },
            novel_reports: {
              长安狐缘: {
                step: "writing_dispatched",
                chapter_range: "第 13–17 章",
                target_count: 5,
                completed_chapters: 2,
                task_status: "running",
                latest_log: "正在生成第 15 章"
              }
            }
          };
        }
        return { ok: true };
      }
    }
  );
  await flushPromises();

  const text = dlg.fullText();
  // 1. 模型已对齐为 deepseek-flash（旧 deepseek-chat 自动归一化）
  assert.match(text, /deepseek-flash/);
  assert.doesNotMatch(text, /deepseek-chat/);

  // 2. 计划时间与三引擎健康探针矩阵完整展示
  assert.match(text, /计划时间：06:30/);
  assert.match(text, /三引擎健康探针矩阵/);
  assert.match(text, /桌面端未启动/);
  assert.match(text, /Codex 工作区在线/);
  assert.match(text, /DeepSeek API 连通正常/);

  // 3. 分书连更与大纲完备诊断展示
  assert.match(text, /《长安狐缘》/);
  assert.match(text, /第 13–17 章/);
  assert.match(text, /2\/5 章/);
  assert.match(text, /正在生成第 15 章/);
});

test("GlobalSettingsDialog: 旧中文 default_effort 归一化为 high，输入新 DeepSeek Key 自动勾选启用，不回传只读别名并展示内联测试结果", async (t) => {
  const savedBodies = [];
  const dlg = mountComponent(
    t,
    GlobalSettingsDialog,
    { open: true, initialTab: "settings", isCloud: true },
    {
      fetchRoute: async (path, opts) => {
        if (path.includes("/app_settings") && (!opts?.method || opts.method === "GET")) {
          return {
            ok: true,
            settings: {
              default_engine: "antigravity",
              default_effort: "高",
              batch_count: 1,
              default_batch_count: 1,
              strict_tomato_layout: true,
              strict_tomato: true,
              writing_context_mode: "layered",
              context_mode: "layered",
              writing_context_chars: 64000,
              context_budget: 64000,
              deepseek_enabled: false,
              deepseek_api_key: "",
              deepseek_default_model: "deepseek-flash",
              deepseek_model: "deepseek-flash"
            }
          };
        }
        if (path.includes("/test_deepseek") && opts?.method === "POST") {
          return { ok: false, message: "API Key 不能为空" };
        }
        if (path.includes("/app_settings") && opts?.method === "POST") {
          savedBodies.push(JSON.parse(opts.body));
          return { ok: true };
        }
        if (path.includes("/auto_write/status")) return { ok: true, enabled: false };
        return { ok: true };
      }
    }
  );
  await flushPromises();

  assert.match(dlg.fullText(), /高（深度推演）/);
  await dlg.click("测试连通");
  assert.match(dlg.fullText(), /API Key 不能为空/);

  const keyInput = dlg.nodes("input").find((el) => el.props.id === "gs-ds-key");
  assert.ok(keyInput);
  await dlg.type(keyInput, "sk-new-test-key");
  await dlg.click("保存全局设置");
  assert.equal(savedBodies.length, 1);
  assert.equal(savedBodies[0].default_effort, "high");
  assert.equal(savedBodies[0].deepseek_enabled, true);
  assert.equal(savedBodies[0].deepseek_api_key, "sk-new-test-key");
  // 绝不回传旧只读别名键
  for (const aliasKey of ["deepseek_model", "default_batch_count", "context_mode", "context_budget", "strict_tomato"]) {
    assert.equal(Object.prototype.hasOwnProperty.call(savedBodies[0], aliasKey), false, `should not send alias ${aliasKey}`);
  }
});

test("WorkflowGuideDialog: 3 档体量 SOP 指南切换并携带对应 novelType 触发新建", async (t) => {
  const createdTypes = [];
  const dlg = mountComponent(t, WorkflowGuideDialog, {
    open: true,
    initialTab: "million",
    onOpenCreate: (novelType) => createdTypes.push(novelType)
  });
  await flushPromises();

  assert.match(dlg.fullText(), /千章自洽不崩盘四大基石/);

  await dlg.click("中短篇精品 SOP");
  assert.match(dlg.fullText(), /中短篇精品三大黄金法则/);
  await dlg.click("按「中短篇精品」新建作品");
  assert.equal(createdTypes[0], "mid_short");

  dlg.state.open = true;
  await flushPromises();
  await dlg.click("爆款短故事 SOP");
  assert.match(dlg.fullText(), /爆款短故事三核动力/);
  await dlg.click("按「爆款短故事」新建作品");
  assert.equal(createdTypes[1], "short_story");
});
