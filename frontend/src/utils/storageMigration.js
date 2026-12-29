// 幂等缓存无损迁移与垃圾键清理（保留个人阅读/创作偏好与未保存草稿，清退登录态与漫画残留）

export const READER_PREFS_KEY = "tangmange_novel_reader_prefs_v1";
export const ACTIVE_BOOK_KEY = "nrh_active_book";
export const AGENT_PREFS_KEY = "nrh_agent_prefs";
export const LIBRARY_PREFS_KEY = "tmg_novel_library_prefs_v1";

const DEFAULT_READER_PREFS = Object.freeze({
  pageMode: "curl",
  theme: "ivory",
  lastDayTheme: "sepia",
  fontSize: 19,
  lineHeight: 1.85,
  fontFamily: "sans",
  brightness: 100,
  volumeKeyTurn: true,
  keepScreenOn: true,
  autoScrollSpeed: 2
});

const DEFAULT_LIBRARY_PREFS = Object.freeze({
  filter: "all",
  sort: "recent_read",
  expandedVols: {}
});

const EXACT_LOCAL_GARBAGE = new Set([
  "novel_token",
  "novel_username",
  "novel_token_expires_at",
  "tmg_session_marker",
  "tmg_sid",
  "tmg_logged_out",
  "novel_submission_retry",
  "novel_extras_tasks",
  "novel_main_vol_page",
  "novel_agent",
  "novel_agent_preferences",
  "novel_agent_prefs",
  "novel_reader_prefs"
]);

const PREFIX_LOCAL_GARBAGE = ["u_", "novel_reader_", "comic_", "series_", "studio_"];
const PREFIX_SESSION_GARBAGE = ["tmg_dismissed_ver_", "u_", "comic_", "series_", "studio_"];
const EXACT_SESSION_GARBAGE = new Set([
  "novel_token",
  "novel_username",
  "tmg_sid",
  "tmg_logged_out",
  "tmg_session_marker"
]);

const LEGACY_COOKIES = ["novel_token", "tmg_sid", "tmg_logged_out"];
const LEGACY_COOKIE_PATHS = ["/", "/novel/", "/comic/"];

function safeParseJson(raw) {
  if (typeof raw !== "string" || !raw.trim()) return null;
  try {
    const val = JSON.parse(raw);
    return val && typeof val === "object" ? val : null;
  } catch {
    return null;
  }
}

function listStorageKeys(store) {
  if (!store) return [];
  if (typeof store.keys === "function") return store.keys();
  const keys = [];
  try {
    if (typeof store.length === "number" && typeof store.key === "function") {
      for (let i = 0; i < store.length; i++) {
        const k = store.key(i);
        if (typeof k === "string") keys.push(k);
      }
      return keys;
    }
  } catch {}
  return keys;
}

function getItem(store, key) {
  if (!store) return null;
  try {
    if (typeof store.getItem === "function") return store.getItem(key);
    if (typeof store.get === "function") return store.get(key);
  } catch {}
  return null;
}

function setItem(store, key, value) {
  if (!store) return;
  try {
    if (typeof store.setItem === "function") store.setItem(key, String(value));
    else if (typeof store.set === "function") store.set(key, String(value));
  } catch {}
}

function removeItem(store, key) {
  if (!store) return;
  try {
    if (typeof store.removeItem === "function") store.removeItem(key);
    else if (typeof store.remove === "function") store.remove(key);
  } catch {}
}

function isPreservedDraftKey(key) {
  return key.startsWith("tmg_draft:") || key.startsWith("tmg_wf_draft:");
}

function coerceNumber(raw, min, max) {
  const n = Number(raw);
  if (!Number.isFinite(n)) return undefined;
  return Math.max(min, Math.min(max, n));
}

function coerceBool(raw) {
  if (raw === true || raw === "true" || raw === "1") return true;
  if (raw === false || raw === "false" || raw === "0") return false;
  return undefined;
}

/** 吸收旧版 reader.html 遗留的 u_admin_novel_reader_* / novel_reader_* 偏好键 */
function absorbLegacyReaderPrefs(store, keys) {
  const existing = safeParseJson(getItem(store, READER_PREFS_KEY));
  if (existing) return false;

  const merged = {};
  let found = false;

  // 先检查整块 JSON 偏好
  for (const jsonKey of ["u_admin_novel_reader_prefs", "novel_reader_prefs"]) {
    const obj = safeParseJson(getItem(store, jsonKey));
    if (obj) {
      Object.assign(merged, obj);
      found = true;
    }
  }

  // 再检查散装键值（u_admin_novel_reader_* 优先于通用 novel_reader_*）
  const fieldMap = {
    theme: (v) => (["sepia", "jade", "ivory", "warm", "ink", "obsidian"].includes(v) ? v : undefined),
    pagemode: (v) => (["curl", "slide", "scroll"].includes(v) ? v : undefined),
    page_mode: (v) => (["curl", "slide", "scroll"].includes(v) ? v : undefined),
    fontsize: (v) => coerceNumber(v, 14, 30),
    font_size: (v) => coerceNumber(v, 14, 30),
    lineheight: (v) => coerceNumber(v, 1.3, 2.6),
    line_height: (v) => coerceNumber(v, 1.3, 2.6),
    fontfamily: (v) => (["sans", "serif", "kai"].includes(v) ? v : undefined),
    font_family: (v) => (["sans", "serif", "kai"].includes(v) ? v : undefined),
    brightness: (v) => coerceNumber(v, 30, 100),
    volumekeyturn: coerceBool,
    volume_key_turn: coerceBool,
    keepscreenon: coerceBool,
    keep_screen_on: coerceBool,
    autoscrollspeed: (v) => coerceNumber(v, 1, 5),
    auto_scroll_speed: (v) => coerceNumber(v, 1, 5)
  };

  const targetField = {
    theme: "theme",
    pagemode: "pageMode",
    page_mode: "pageMode",
    fontsize: "fontSize",
    font_size: "fontSize",
    lineheight: "lineHeight",
    line_height: "lineHeight",
    fontfamily: "fontFamily",
    font_family: "fontFamily",
    brightness: "brightness",
    volumekeyturn: "volumeKeyTurn",
    volume_key_turn: "volumeKeyTurn",
    keepscreenon: "keepScreenOn",
    keep_screen_on: "keepScreenOn",
    autoscrollspeed: "autoScrollSpeed",
    auto_scroll_speed: "autoScrollSpeed"
  };

  const orderedPrefixes = ["novel_reader_", "u_admin_novel_reader_"];
  for (const prefix of orderedPrefixes) {
    for (const key of keys) {
      if (!key.startsWith(prefix)) continue;
      const suffix = key.slice(prefix.length).toLowerCase();
      const parser = fieldMap[suffix];
      if (!parser) continue;
      const parsed = parser(getItem(store, key));
      if (parsed !== undefined) {
        merged[targetField[suffix]] = parsed;
        found = true;
      }
    }
  }

  if (!found) return false;
  setItem(store, READER_PREFS_KEY, JSON.stringify({ ...DEFAULT_READER_PREFS, ...merged }));
  return true;
}

/** 吸收旧版 novel_agent / novel_agent_preferences 等键至 nrh_agent_prefs */
function absorbLegacyAgentPrefs(store, keys) {
  const existing = safeParseJson(getItem(store, AGENT_PREFS_KEY));
  if (existing) return false;

  const candidates = [
    "u_admin_nrh_agent_prefs",
    "u_admin_novel_agent_preferences",
    "u_admin_novel_agent_prefs",
    "u_admin_novel_agent",
    "novel_agent_preferences",
    "novel_agent_prefs",
    "novel_agent"
  ];
  for (const key of keys) {
    if ((key.startsWith("novel_agent") || key.startsWith("u_admin_novel_agent")) && !candidates.includes(key)) {
      candidates.push(key);
    }
  }

  for (const key of candidates) {
    const raw = getItem(store, key);
    if (!raw) continue;
    const obj = safeParseJson(raw);
    if (obj) {
      const normalized = { ...obj };
      if (!normalized._engine && typeof obj.engine === "string") {
        normalized._engine = obj.engine;
      }
      setItem(store, AGENT_PREFS_KEY, JSON.stringify(normalized));
      return true;
    }
    if (typeof raw === "string" && ["antigravity", "codex", "deepseek"].includes(raw.trim())) {
      setItem(store, AGENT_PREFS_KEY, JSON.stringify({ _engine: raw.trim() }));
      return true;
    }
  }
  return false;
}

/** 清理历史登录与旧路径遗留 Cookie，绝不触碰云端设备通行证 Cookie */
function expireLegacyCookies(cookieTarget) {
  if (!cookieTarget) return 0;
  let expiredCount = 0;
  for (const name of LEGACY_COOKIES) {
    for (const path of LEGACY_COOKIE_PATHS) {
      try {
        cookieTarget.cookie = `${name}=; path=${path}; max-age=0; expires=Thu, 01 Jan 1970 00:00:00 GMT; SameSite=Lax`;
        expiredCount++;
      } catch {}
    }
  }
  return expiredCount;
}

/**
 * 幂等执行启动期缓存迁移与清理：
 * 1. 无损保留并按需吸收阅读器偏好、当前书籍、AI 引擎偏好、书库偏好及所有未保存草稿；
 * 2. 彻底清除登录态、测试账号键、漫画键、历史 Cookie 与 sessionStorage 垃圾键。
 */
export function migrateAndCleanStorage({
  storage = typeof globalThis !== "undefined" ? globalThis.localStorage : null,
  session = typeof globalThis !== "undefined" ? globalThis.sessionStorage : null,
  cookieTarget = typeof document !== "undefined" ? document : null
} = {}) {
  const report = {
    absorbedReaderPrefs: false,
    absorbedAgentPrefs: false,
    absorbedActiveBook: false,
    initializedLibraryPrefs: false,
    removedLocalKeys: [],
    removedSessionKeys: [],
    expiredCookies: 0
  };

  if (storage) {
    const localKeys = listStorageKeys(storage);

    // 1. 无损吸收个人阅读与创作偏好
    report.absorbedReaderPrefs = absorbLegacyReaderPrefs(storage, localKeys);
    report.absorbedAgentPrefs = absorbLegacyAgentPrefs(storage, localKeys);

    if (!getItem(storage, ACTIVE_BOOK_KEY)) {
      const legacyActive = getItem(storage, "u_admin_nrh_active_book");
      if (legacyActive && legacyActive.trim()) {
        setItem(storage, ACTIVE_BOOK_KEY, legacyActive.trim());
        report.absorbedActiveBook = true;
      }
    }

    if (!safeParseJson(getItem(storage, LIBRARY_PREFS_KEY))) {
      setItem(storage, LIBRARY_PREFS_KEY, JSON.stringify(DEFAULT_LIBRARY_PREFS));
      report.initializedLibraryPrefs = true;
    }

    // 2. 清理 localStorage 垃圾键（绝不触碰保留偏好及 tmg_draft:* / tmg_wf_draft:*）
    for (const key of localKeys) {
      if (
        key === READER_PREFS_KEY ||
        key === ACTIVE_BOOK_KEY ||
        key === AGENT_PREFS_KEY ||
        key === LIBRARY_PREFS_KEY ||
        isPreservedDraftKey(key)
      ) {
        continue;
      }
      const isGarbage =
        EXACT_LOCAL_GARBAGE.has(key) ||
        PREFIX_LOCAL_GARBAGE.some((prefix) => key.startsWith(prefix)) ||
        key.startsWith("novel_agent");
      if (isGarbage) {
        removeItem(storage, key);
        report.removedLocalKeys.push(key);
      }
    }
  }

  // 3. 清理 sessionStorage 垃圾键（同样保留 tmg_draft:* / tmg_wf_draft:*）
  if (session) {
    const sessionKeys = listStorageKeys(session);
    for (const key of sessionKeys) {
      if (isPreservedDraftKey(key)) continue;
      const isGarbage =
        EXACT_SESSION_GARBAGE.has(key) ||
        PREFIX_SESSION_GARBAGE.some((prefix) => key.startsWith(prefix));
      if (isGarbage) {
        removeItem(session, key);
        report.removedSessionKeys.push(key);
      }
    }
  }

  // 4. 清理历史认证 Cookie
  report.expiredCookies = expireLegacyCookies(cookieTarget);
  return report;
}

export function loadLibraryPrefs(storage = typeof globalThis !== "undefined" ? globalThis.localStorage : null) {
  const parsed = safeParseJson(getItem(storage, LIBRARY_PREFS_KEY));
  return {
    filter: ["all", "shelf", "ongoing", "completed"].includes(parsed?.filter) ? parsed.filter : "all",
    sort: ["recent_read", "updated", "words", "title"].includes(parsed?.sort) ? parsed.sort : "recent_read",
    expandedVols: parsed?.expandedVols && typeof parsed.expandedVols === "object" ? { ...parsed.expandedVols } : {}
  };
}

export function saveLibraryPrefs(prefs, storage = typeof globalThis !== "undefined" ? globalThis.localStorage : null) {
  const next = {
    filter: prefs?.filter || "all",
    sort: prefs?.sort || "recent_read",
    expandedVols: prefs?.expandedVols && typeof prefs.expandedVols === "object" ? prefs.expandedVols : {}
  };
  setItem(storage, LIBRARY_PREFS_KEY, JSON.stringify(next));
  return next;
}
