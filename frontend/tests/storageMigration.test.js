import test from "node:test";
import assert from "node:assert/strict";
import { createMemoryStorage } from "./_testHelpers.js";
import {
  ACTIVE_BOOK_KEY,
  AGENT_PREFS_KEY,
  LIBRARY_PREFS_KEY,
  READER_PREFS_KEY,
  loadLibraryPrefs,
  migrateAndCleanStorage,
  saveLibraryPrefs
} from "../src/utils/storageMigration.js";
import {
  computeBasePrefix,
  computeIsApkWebview,
  computeIsCloudWeb,
  fanqieScriptUrl,
  isLocalOrPrivateHost,
  novelApiUrl,
  openTasksStream,
  tasksStreamUrl,
  tomatoZipUrl
} from "../src/utils/api.js";

test("storageMigration: 幂等保留既有个人偏好与草稿，彻底清退登录/测试账号/漫画键与旧 Cookie", () => {
  const local = createMemoryStorage();
  const session = createMemoryStorage();
  const cookieWrites = [];
  const fakeDoc = {
    set cookie(v) {
      cookieWrites.push(String(v));
    }
  };

  // 既有必须保留的数据
  const existingPrefs = JSON.stringify({ pageMode: "slide", theme: "jade", fontSize: 22 });
  local.setItem(READER_PREFS_KEY, existingPrefs);
  local.setItem(ACTIVE_BOOK_KEY, "雪中狐缘");
  local.setItem(AGENT_PREFS_KEY, JSON.stringify({ _engine: "codex", codex: { model: "gpt-5" } }));
  local.setItem("tmg_draft:雪中狐缘:第一卷/第001章.md", "未保存的正文草稿");
  local.setItem("tmg_wf_draft:雪中狐缘:serial", "续写指令草稿");
  local.setItem(LIBRARY_PREFS_KEY, JSON.stringify({ filter: "shelf", sort: "words", expandedVols: {} }));
  session.setItem("tmg_draft:雪中狐缘:第001章.md", "阅读器快编暂存");

  // 应被清理的登录、多账号、漫画与杂项垃圾键
  for (const key of [
    "novel_token",
    "novel_username",
    "novel_token_expires_at",
    "tmg_session_marker",
    "tmg_sid",
    "tmg_logged_out",
    "u_guest_prefs",
    "u_test_reader_theme",
    "u_tmgqa_book",
    "u_admin_novel_reader_theme",
    "comic_last_series",
    "series_changan_fox",
    "studio_draft_1",
    "novel_submission_retry",
    "novel_extras_tasks",
    "novel_main_vol_page"
  ]) {
    local.setItem(key, "legacy_value");
  }
  session.setItem("tmg_dismissed_ver_2.5.1", "1");
  session.setItem("comic_view_state", "1");
  session.setItem("novel_token", "abc");

  const first = migrateAndCleanStorage({ storage: local, session, cookieTarget: fakeDoc });

  // 校验保留项原封不动
  assert.equal(local.getItem(READER_PREFS_KEY), existingPrefs);
  assert.equal(local.getItem(ACTIVE_BOOK_KEY), "雪中狐缘");
  assert.equal(JSON.parse(local.getItem(AGENT_PREFS_KEY))._engine, "codex");
  assert.equal(local.getItem("tmg_draft:雪中狐缘:第一卷/第001章.md"), "未保存的正文草稿");
  assert.equal(local.getItem("tmg_wf_draft:雪中狐缘:serial"), "续写指令草稿");
  assert.equal(session.getItem("tmg_draft:雪中狐缘:第001章.md"), "阅读器快编暂存");
  assert.deepEqual(loadLibraryPrefs(local), { filter: "shelf", sort: "words", expandedVols: {} });

  // 校验垃圾键全清空
  for (const gone of [
    "novel_token",
    "novel_username",
    "tmg_sid",
    "tmg_logged_out",
    "u_guest_prefs",
    "u_admin_novel_reader_theme",
    "comic_last_series",
    "series_changan_fox",
    "studio_draft_1",
    "novel_submission_retry"
  ]) {
    assert.equal(local.getItem(gone), null, `${gone} should be removed`);
  }
  assert.equal(session.getItem("tmg_dismissed_ver_2.5.1"), null);
  assert.equal(session.getItem("comic_view_state"), null);
  assert.equal(session.getItem("novel_token"), null);

  // 校验 Cookie 清理覆盖 /、/novel/、/comic/ 且不涉及云端设备通行证
  assert.equal(first.expiredCookies, 9);
  assert.ok(cookieWrites.some((c) => c.startsWith("novel_token=;") && c.includes("path=/novel/")));
  assert.ok(cookieWrites.some((c) => c.startsWith("tmg_sid=;") && c.includes("path=/comic/")));
  assert.ok(cookieWrites.every((c) => !c.includes("device_pass")));

  // 幂等校验：二次运行不覆盖也不报错
  const second = migrateAndCleanStorage({ storage: local, session, cookieTarget: fakeDoc });
  assert.equal(second.absorbedReaderPrefs, false);
  assert.equal(second.removedLocalKeys.length, 0);
  assert.equal(local.getItem(READER_PREFS_KEY), existingPrefs);
});

test("storageMigration: 新偏好缺失时无损吸收旧 u_admin_novel_reader_* / novel_reader_* 与 novel_agent*", () => {
  const local = createMemoryStorage();
  local.setItem("novel_reader_theme", "sepia");
  local.setItem("u_admin_novel_reader_theme", "warm"); // u_admin 优先于通用
  local.setItem("u_admin_novel_reader_fontSize", "24");
  local.setItem("novel_reader_pageMode", "scroll");
  local.setItem("novel_agent_preferences", JSON.stringify({ engine: "deepseek", deepseek: { model: "deepseek-reasoner" } }));
  local.setItem("u_admin_nrh_active_book", "量子大秦");

  const report = migrateAndCleanStorage({ storage: local, session: null, cookieTarget: null });
  assert.equal(report.absorbedReaderPrefs, true);
  assert.equal(report.absorbedAgentPrefs, true);
  assert.equal(report.absorbedActiveBook, true);

  const prefs = JSON.parse(local.getItem(READER_PREFS_KEY));
  assert.equal(prefs.theme, "warm");
  assert.equal(prefs.fontSize, 24);
  assert.equal(prefs.pageMode, "scroll");

  const agent = JSON.parse(local.getItem(AGENT_PREFS_KEY));
  assert.equal(agent._engine, "deepseek");
  assert.equal(local.getItem(ACTIVE_BOOK_KEY), "量子大秦");

  // 吸收后的旧键一并清理
  assert.equal(local.getItem("u_admin_novel_reader_theme"), null);
  assert.equal(local.getItem("novel_reader_pageMode"), null);
  assert.equal(local.getItem("novel_agent_preferences"), null);

  saveLibraryPrefs({ filter: "ongoing", sort: "title", expandedVols: { 第一卷: true } }, local);
  assert.equal(loadLibraryPrefs(local).filter, "ongoing");
});

test("api.js: BASE_PREFIX 判定、零 /cloud 分裂、真实 HTTP ZIP URL 与 SSE 订阅", () => {
  assert.equal(computeBasePrefix("/"), "");
  assert.equal(computeBasePrefix("/novel"), "/novel");
  assert.equal(computeBasePrefix("/novel/index.html"), "/novel");
  assert.equal(computeBasePrefix("/novels"), "");

  assert.equal(isLocalOrPrivateHost("127.0.0.1"), true);
  assert.equal(isLocalOrPrivateHost("localhost"), true);
  assert.equal(isLocalOrPrivateHost("example.com"), false);
  assert.equal(computeIsApkWebview("Mozilla/5.0 NovelRemoteHubApp/2.5.1"), true);
  assert.equal(computeIsCloudWeb({ pathname: "/", hostname: "127.0.0.1" }), false);
  assert.equal(computeIsCloudWeb({ pathname: "/novel/", hostname: "127.0.0.1" }), true);

  // 桌面与云端均统一走 ${BASE_PREFIX}/api/novel/*，无 /cloud/*
  assert.equal(novelApiUrl("/books", ""), "/api/novel/books");
  assert.equal(novelApiUrl("/books", "/novel"), "/novel/api/novel/books");
  assert.equal(tasksStreamUrl(""), "/api/novel/tasks/stream");
  assert.equal(tasksStreamUrl("/novel"), "/novel/api/novel/tasks/stream");

  // 番茄 ZIP 导出与油猴脚本必须保持真实 HTTP GET URL，严禁 blob:
  const zipDesktop = tomatoZipUrl("太虚录", "");
  const zipCloud = tomatoZipUrl("太虚录", "/novel");
  assert.equal(zipDesktop.startsWith("blob:"), false);
  assert.equal(zipDesktop, "/api/novel/export_tomato_zip?book=%E5%A4%AA%E8%99%9A%E5%BD%95");
  assert.equal(zipCloud, "/novel/api/novel/export_tomato_zip?book=%E5%A4%AA%E8%99%9A%E5%BD%95");
  assert.equal(fanqieScriptUrl("/novel"), "/novel/api/novel/fanqie_publisher.user.js");

  // SSE 实时任务流解析事件
  const listeners = new Map();
  let closed = false;
  class FakeEventSource {
    constructor(url, opts) {
      this.url = url;
      this.opts = opts;
    }
    addEventListener(name, fn) {
      listeners.set(name, fn);
    }
    close() {
      closed = true;
    }
  }
  const received = [];
  const handle = openTasksStream({
    basePrefix: "/novel",
    EventSourceCtor: FakeEventSource,
    onEvent: (ev) => received.push(ev)
  });
  assert.equal(handle.supported, true);
  listeners.get("task_update")({ data: JSON.stringify({ task_id: "t1", status: "running", progress: 42 }) });
  listeners.get("chapter_written")({ data: JSON.stringify({ book_id: "b1", rel_path: "v1/c1.md" }) });
  assert.equal(received.length, 2);
  assert.equal(received[0].type, "task_update");
  assert.equal(received[0].data.progress, 42);
  assert.equal(received[1].type, "chapter_written");
  handle.close();
  assert.equal(closed, true);
});
