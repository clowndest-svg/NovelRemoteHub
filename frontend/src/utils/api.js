// 统一纯小说 API 客户端与 SSE 实时任务流（彻底消除 /cloud/* 分裂与登录态逻辑）

import {
  BASE_PREFIX,
  IS_APK_WEBVIEW,
  IS_CLOUD_WEB,
  apiUrl,
  assetUrl,
  computeBasePrefix,
  computeIsApkWebview,
  computeIsCloudWeb,
  isLocalOrPrivateHost,
  novelApiUrl,
  readCookie,
  safeSessionStorage,
  safeStorage
} from "./urlBase.js";

export {
  BASE_PREFIX,
  IS_APK_WEBVIEW,
  IS_CLOUD_WEB,
  apiUrl,
  assetUrl,
  computeBasePrefix,
  computeIsApkWebview,
  computeIsCloudWeb,
  isLocalOrPrivateHost,
  novelApiUrl,
  readCookie,
  safeSessionStorage,
  safeStorage
};

/** 通用同源请求（自动携带设备 Cookie，不注入任何旧登录 Token 头） */
export function apiFetch(path, options = {}, basePrefix = BASE_PREFIX) {
  return fetch(apiUrl(path, basePrefix), {
    credentials: "include",
    ...options,
    headers: { ...(options.headers || {}) }
  });
}

/** 统一纯小说接口请求：一律走 ${BASE_PREFIX}/api/novel/* */
export function novelApiFetch(path, options = {}, basePrefix = BASE_PREFIX) {
  return fetch(novelApiUrl(path, basePrefix), {
    credentials: "include",
    ...options,
    headers: { ...(options.headers || {}) }
  });
}

export function formatApiError(res, data, fallback = "请求失败，请稍后重试") {
  if (data && typeof data === "object") {
    if (typeof data.detail === "string" && data.detail.trim()) return data.detail;
    if (typeof data.error === "string" && data.error.trim()) return data.error;
    // 兼容 HTTP 200 但业务返回 { ok: false, message: "..." } 的引擎探测/连通接口，避免吞掉真实诊断原因
    if (typeof data.message === "string" && data.message.trim() && (data.ok === false || (res && !res.ok))) {
      return data.message;
    }
  }
  if (res && typeof res.status === "number" && res.status >= 400) {
    return `${fallback}（HTTP ${res.status}）`;
  }
  return fallback;
}

export async function novelJson(path, options = {}, { fallback = "请求失败，请重试", basePrefix = BASE_PREFIX } = {}) {
  const init = { ...options };
  if (init.body && typeof init.body === "object" && !(init.body instanceof FormData)) {
    init.headers = { "Content-Type": "application/json", ...(init.headers || {}) };
    init.body = JSON.stringify(init.body);
  }
  const res = await novelApiFetch(path, init, basePrefix);
  const data = await res.json().catch(() => ({}));
  if (!res.ok || data?.ok === false) {
    const err = new Error(formatApiError(res, data, fallback));
    err.status = res.status;
    err.data = data;
    throw err;
  }
  return data;
}

/** 封面缩略图真实 HTTP URL（无 Token 参数） */
export function coverUrl(bookId, version = 0, size = "thumb", basePrefix = BASE_PREFIX) {
  if (!bookId) return "";
  return novelApiUrl(
    `/cover?book=${encodeURIComponent(bookId)}&size=${encodeURIComponent(size)}&v=${encodeURIComponent(version)}`,
    basePrefix
  );
}

/** 章节插图真实 HTTP URL */
export function illustrationUrl(bookId, chapterKey, filename, basePrefix = BASE_PREFIX) {
  if (!bookId || !chapterKey || !filename) return "";
  return novelApiUrl(
    `/illustration?book=${encodeURIComponent(bookId)}&file=${encodeURIComponent(chapterKey)}&name=${encodeURIComponent(filename)}`,
    basePrefix
  );
}

/**
 * 番茄全本 ZIP 导出 URL：
 * 严禁改为 blob: URL，必须保持真实 HTTP(S) GET URL 以兼容 Android APK 2.5.1 DownloadManager。
 */
export function tomatoZipUrl(bookId, basePrefix = BASE_PREFIX) {
  return novelApiUrl(`/export_tomato_zip?book=${encodeURIComponent(bookId)}`, basePrefix);
}

/** 章节插图打包 ZIP 真实 HTTP GET URL */
export function illustrationsZipUrl(bookId, chapterKey, basePrefix = BASE_PREFIX) {
  return novelApiUrl(
    `/export_chapter_illustrations_zip?book=${encodeURIComponent(bookId)}&file=${encodeURIComponent(chapterKey)}`,
    basePrefix
  );
}

/** 番茄作家后台油猴自动发布脚本真实 HTTP GET URL */
export function fanqieScriptUrl(basePrefix = BASE_PREFIX) {
  return novelApiUrl("/fanqie_publisher.user.js", basePrefix);
}

/** 任务 SSE 流 URL */
export function tasksStreamUrl(basePrefix = BASE_PREFIX) {
  return novelApiUrl("/tasks/stream", basePrefix);
}

/** 唤醒或检测指定本地/云端创作引擎连通状态 */
export function wakeEngine(engine, basePrefix = BASE_PREFIX) {
  return novelJson(
    "/engines/wake",
    {
      method: "POST",
      body: { engine }
    },
    { fallback: "唤醒检测引擎失败", basePrefix }
  );
}

/** 读取电脑端远程引擎桥接在线与配对状态 */
export function fetchBridgeStatus(basePrefix = BASE_PREFIX) {
  return novelJson(
    "/bridge/status",
    {},
    { fallback: "读取电脑端桥接状态失败", basePrefix }
  );
}

/** 云端/手机端生成一次性 8 位电脑配对码 */
export function createBridgePairCode(basePrefix = BASE_PREFIX) {
  return novelJson(
    "/bridge/pair_code",
    { method: "POST" },
    { fallback: "生成电脑配对码失败", basePrefix }
  );
}

/** Windows 桌面端输入配对码或设备通行密钥并接入云端桥接 */
export function connectDesktopBridge(payload, basePrefix = BASE_PREFIX) {
  return novelJson(
    "/bridge/connect",
    {
      method: "POST",
      body: payload
    },
    { fallback: "连接云端桥接失败", basePrefix }
  );
}

/** Windows 桌面端立即触发云端桥接重连 */
export function reconnectDesktopBridge(basePrefix = BASE_PREFIX) {
  return novelJson(
    "/bridge/reconnect",
    { method: "POST" },
    { fallback: "触发桥接重连失败", basePrefix }
  );
}

/** 断开当前电脑端云端桥接配对 */
export function disconnectDesktopBridge(basePrefix = BASE_PREFIX) {
  return novelJson(
    "/bridge/disconnect",
    { method: "POST" },
    { fallback: "断开电脑端桥接失败", basePrefix }
  );
}

/** 丢弃并清理未合入的 AI 生成草稿（严格无体 DELETE Query 请求） */
export function discardPendingDraft(bookId, draftId, basePrefix = BASE_PREFIX) {
  return novelJson(
    `/pending_draft?book=${encodeURIComponent(bookId)}&draft_id=${encodeURIComponent(draftId)}`,
    { method: "DELETE" },
    { fallback: "清理待处理草稿失败", basePrefix }
  );
}

/** 获取用于书旗/七猫/番茄建档一键粘贴的作品完整档案 */
export function fetchNovelSynopsis(bookId, basePrefix = BASE_PREFIX) {
  return novelJson(
    `/novel_synopsis?book=${encodeURIComponent(bookId)}`,
    {},
    { fallback: "读取新书建档档案失败", basePrefix }
  );
}

/** 获取单章番茄/油猴标准发布 JSON 数据包 */
export function fetchFanqiePackage(bookId, relPath, basePrefix = BASE_PREFIX) {
  return novelJson(
    `/fanqie_publish_package?book=${encodeURIComponent(bookId)}&rel_path=${encodeURIComponent(relPath)}`,
    {},
    { fallback: "获取发布数据包失败", basePrefix }
  );
}

/** 通用根 /api/* JSON 请求辅助函数（供在线更新接口复用） */
async function rootApiJson(path, options = {}, { fallback = "请求失败，请重试", basePrefix = BASE_PREFIX } = {}) {
  const init = { ...options };
  if (init.body && typeof init.body === "object" && !(init.body instanceof FormData)) {
    init.headers = { "Content-Type": "application/json", ...(init.headers || {}) };
    init.body = JSON.stringify(init.body);
  }
  const res = await apiFetch(path, init, basePrefix);
  const data = await res.json().catch(() => ({}));
  if (!res.ok || data?.ok === false) {
    const err = new Error(formatApiError(res, data, fallback));
    err.status = res.status;
    err.data = data;
    throw err;
  }
  return data;
}

/** 获取桌面端/云端实时更新状态与服务器自动解析的安装包信息 */
export function fetchUpdateStatus(basePrefix = BASE_PREFIX) {
  return rootApiJson("/api/update/status", {}, { fallback: "读取更新状态失败", basePrefix });
}

/** 手动连接云端服务器检查最新版本 */
export function checkAppUpdate(basePrefix = BASE_PREFIX) {
  return rootApiJson("/api/update/check", { method: "POST" }, { fallback: "检查更新失败", basePrefix });
}

/** 启动流式下载新版安装包（含实时 SHA-256 校验） */
export function startAppUpdateDownload(basePrefix = BASE_PREFIX) {
  return rootApiJson("/api/update/download", { method: "POST" }, { fallback: "启动下载失败", basePrefix });
}

/** 取消正在进行中的安装包下载 */
export function cancelAppUpdateDownload(basePrefix = BASE_PREFIX) {
  return rootApiJson("/api/update/cancel", { method: "POST" }, { fallback: "取消下载失败", basePrefix });
}

/** 应用校验通过的安装包（桌面 EXE 备份替换重启，或源码态定位目录） */
export function applyAppUpdate(basePrefix = BASE_PREFIX) {
  return rootApiJson("/api/update/apply", { method: "POST" }, { fallback: "启动更新失败", basePrefix });
}

/** 更新启动自动检查开关 */
export function saveUpdateConfig(autoCheck, basePrefix = BASE_PREFIX) {
  return rootApiJson(
    "/api/update/config",
    { method: "POST", body: { auto_check: Boolean(autoCheck) } },
    { fallback: "保存更新偏好失败", basePrefix }
  );
}

/** 构造真实 HTTP GET 安装包直链（兼容浏览器与 Android APK DownloadManager，绝不使用 blob:） */
export function updateDownloadUrl(pkg, basePrefix = BASE_PREFIX) {
  if (!pkg || typeof pkg !== "object") return "";
  if (typeof pkg.download_url === "string" && /^https?:\/\//i.test(pkg.download_url)) {
    return pkg.download_url;
  }
  if (typeof pkg.download_path === "string" && pkg.download_path.startsWith("/")) {
    return pkg.download_path;
  }
  if (pkg.filename) {
    const plat = encodeURIComponent(pkg.platform || "windows");
    const name = encodeURIComponent(pkg.filename);
    return apiUrl(`/api/updates/download/${plat}/${name}`, basePrefix);
  }
  return "";
}

/**
 * 建立 SSE 实时任务流连接，推送任务状态与实时日志。
 * 若运行环境不支持 EventSource，安全降级返回空句柄，由上层轮询兜底。
 */
export function openTasksStream({
  onEvent,
  onOpen,
  onError,
  basePrefix = BASE_PREFIX,
  EventSourceCtor = typeof globalThis !== "undefined" ? globalThis.EventSource : null
} = {}) {
  if (typeof EventSourceCtor !== "function") {
    return { close() {}, supported: false };
  }
  let es;
  try {
    es = new EventSourceCtor(tasksStreamUrl(basePrefix), { withCredentials: true });
  } catch (err) {
    onError?.(err);
    return { close() {}, supported: false };
  }

  const dispatch = (eventName, rawEvent) => {
    let payload = null;
    if (typeof rawEvent?.data === "string" && rawEvent.data.trim()) {
      try {
        payload = JSON.parse(rawEvent.data);
      } catch {
        payload = { raw: rawEvent.data };
      }
    }
    onEvent?.({ type: eventName, data: payload, rawEvent });
  };

  es.onopen = () => onOpen?.();
  es.onerror = (err) => onError?.(err);
  es.onmessage = (ev) => dispatch("message", ev);

  const namedEvents = ["snapshot", "task_update", "task_log", "chapter_written", "bridge_status", "ping"];
  for (const name of namedEvents) {
    es.addEventListener?.(name, (ev) => dispatch(name, ev));
  }

  return {
    supported: true,
    close() {
      try {
        es?.close?.();
      } catch {}
    }
  };
}
