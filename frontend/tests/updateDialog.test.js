import test from "node:test";
import assert from "node:assert/strict";
import { updateDownloadUrl } from "../src/utils/api.js";
import { compileComponent, flushPromises, installTestStorages, mountComponent } from "./_testHelpers.js";

installTestStorages();

const UpdateDialog = await compileComponent("components/UpdateDialog.vue");
const GlobalSettingsDialog = await compileComponent("components/GlobalSettingsDialog.vue");

test("updateDownloadUrl: 保持真实 HTTP GET URL 严禁 blob:", () => {
  const rel = updateDownloadUrl({
    platform: "windows",
    filename: "墨枢书阁-v3.2.0-win64.exe",
    download_path: "/novel/api/updates/download/windows/%E5%A2%A8%E6%9E%A2%E4%B9%A6%E9%98%81-v3.2.0-win64.exe"
  });
  assert.equal(rel, "/novel/api/updates/download/windows/%E5%A2%A8%E6%9E%A2%E4%B9%A6%E9%98%81-v3.2.0-win64.exe");
  assert.equal(rel.startsWith("blob:"), false);

  const abs = updateDownloadUrl({
    platform: "windows",
    filename: "墨枢书阁-v3.2.0-win64.exe",
    download_url: "https://scientificexploration.art/novel/api/updates/download/windows/app.exe"
  });
  assert.equal(abs, "https://scientificexploration.art/novel/api/updates/download/windows/app.exe");
});

test("UpdateDialog: 展示自动解析安装包元数据、唯一 Primary 按钮、浏览器直链与下载/重启事件", async (t) => {
  const events = [];
  const samplePkg = {
    platform: "windows",
    filename: "墨枢书阁-v3.2.0-win64.exe",
    version: "3.2.0",
    version_code: 30200,
    size: 27350774,
    sha256: "1b0e647bb4a3eb1da1aba82680aaeda3ede9fa4f7da5542a127ae2400232bdad",
    notes: "v3.2.0 支持自动解析服务器安装包并一键下载更新",
    parse_source: "pyinstaller+pe_version",
    download_url: "https://scientificexploration.art/novel/api/updates/download/windows/moshu.exe"
  };

  // 1. 发现新版态
  const dlg = mountComponent(t, UpdateDialog, {
    open: true,
    busy: false,
    state: {
      status: "available",
      current_version: "3.1.0",
      auto_check: true,
      progress: 0,
      downloaded_bytes: 0,
      total_bytes: samplePkg.size,
      message: "发现新版本 v3.2.0（26.1 MB）",
      update: samplePkg,
      server_package: samplePkg,
      can_self_replace: true,
      is_cloud: false
    },
    onDownload: () => events.push("download"),
    onApply: () => events.push("apply")
  });
  await flushPromises();

  assert.match(dlg.fullText(), /发现新版本 v3\.2\.0/);
  assert.match(dlg.fullText(), /内置元数据自动解析/);
  assert.equal(dlg.byClass("ms-btn-primary").length, 1);
  await dlg.click("立即下载更新");
  assert.deepEqual(events, ["download"]);

  const links = dlg.nodes("a");
  assert.equal(links.length, 1);
  assert.equal(links[0].props.href, samplePkg.download_url);

  // 2. 下载校验就绪态 -> 一键重启并更新
  dlg.state.state = {
    ...dlg.state.state,
    status: "ready",
    progress: 100,
    downloaded_bytes: samplePkg.size,
    message: "v3.2.0 已下载并校验通过，可一键重启更新。"
  };
  await flushPromises();
  assert.equal(dlg.byClass("ms-btn-primary").length, 1);
  await dlg.click("立即重启并更新");
  assert.deepEqual(events, ["download", "apply"]);
});

test("GlobalSettingsDialog: 展示软件版本与在线更新分区并触发手动检查更新", async (t) => {
  let checkClicks = 0;
  const dlg = mountComponent(
    t,
    GlobalSettingsDialog,
    {
      open: true,
      initialTab: "settings",
      updateState: {
        status: "latest",
        current_version: "3.1.0",
        auto_check: true,
        message: "当前已是最新版本 v3.1.0",
        server_package: {
          platform: "windows",
          filename: "墨枢书阁-v3.1.0-win64.exe",
          version: "3.1.0",
          size: 27350774,
          download_path: "/novel/api/updates/download/windows/moshu.exe"
        },
        is_cloud: false
      },
      onCheckUpdate: () => {
        checkClicks += 1;
      }
    },
    {
      fetchRoute: (url) => {
        if (url.includes("/app_settings")) return { ok: true, settings: {} };
        if (url.includes("/auto_write/status")) return { ok: true, enabled: false, probe_reports: {}, novel_reports: {} };
        if (url.includes("/trash")) return { ok: true, items: [] };
        return { ok: true };
      }
    }
  );
  await flushPromises();

  assert.match(dlg.fullText(), /软件版本与在线更新/);
  assert.match(dlg.fullText(), /v3\.1\.0/);
  await dlg.click("检查更新");
  assert.equal(checkClicks, 1);
});
