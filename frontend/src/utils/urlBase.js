// 安全的 Web Storage 封装与前后端路径前缀判定（零登录、桌面/云端双端统一）

function createSafeStorage(getNative) {
  const memory = new Map();
  return {
    get(key) {
      const k = String(key);
      try {
        const store = getNative();
        if (store && typeof store.getItem === "function") {
          return store.getItem(k);
        }
      } catch {}
      return memory.has(k) ? memory.get(k) : null;
    },
    set(key, value) {
      const k = String(key);
      const v = String(value);
      memory.set(k, v);
      try {
        const store = getNative();
        if (store && typeof store.setItem === "function") {
          store.setItem(k, v);
        }
      } catch {}
    },
    remove(key) {
      const k = String(key);
      memory.delete(k);
      try {
        const store = getNative();
        if (store && typeof store.removeItem === "function") {
          store.removeItem(k);
        }
      } catch {}
    },
    keys() {
      try {
        const store = getNative();
        if (store && typeof store.length === "number" && typeof store.key === "function") {
          const out = [];
          for (let i = 0; i < store.length; i++) {
            const k = store.key(i);
            if (typeof k === "string") out.push(k);
          }
          return out;
        }
      } catch {}
      return [...memory.keys()];
    }
  };
}

export const safeStorage = createSafeStorage(() =>
  typeof globalThis !== "undefined" && "localStorage" in globalThis ? globalThis.localStorage : null
);

export const safeSessionStorage = createSafeStorage(() =>
  typeof globalThis !== "undefined" && "sessionStorage" in globalThis ? globalThis.sessionStorage : null
);

export function readCookie(name) {
  if (typeof document === "undefined" || typeof document.cookie !== "string") return "";
  const escaped = String(name).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const matched = document.cookie.match(new RegExp(`(?:^|;\\s*)${escaped}=([^;]*)`));
  if (!matched) return "";
  try {
    return decodeURIComponent(matched[1]);
  } catch {
    return matched[1];
  }
}

/** 同步计算部署挂载前缀：云端挂 /novel，桌面端挂根路径 "" */
export function computeBasePrefix(pathname = "") {
  const p = String(pathname || "");
  if (p === "/novel" || p.startsWith("/novel/")) return "/novel";
  return "";
}

export function isLocalOrPrivateHost(hostname = "") {
  const h = String(hostname || "").trim().toLowerCase().replace(/^\[|\]$/g, "");
  if (!h || h === "localhost" || h === "::1" || /^127\./.test(h) || h.endsWith(".local")) {
    return true;
  }
  if (/^(10\.|192\.168\.|169\.254\.|172\.(1[6-9]|2\d|3[01])\.)/.test(h)) {
    return true;
  }
  if (/^(fe80:|fc[0-9a-f]{2}:|fd[0-9a-f]{2}:)/.test(h)) {
    return true;
  }
  return false;
}

export function computeIsApkWebview(userAgent = "") {
  return /NovelRemoteHubApp\//i.test(String(userAgent || ""));
}

export function computeIsCloudWeb({ pathname = "", hostname = "", userAgent = "" } = {}) {
  return (
    computeBasePrefix(pathname) === "/novel" ||
    computeIsApkWebview(userAgent) ||
    !isLocalOrPrivateHost(hostname)
  );
}

export const BASE_PREFIX =
  typeof window !== "undefined" ? computeBasePrefix(window.location?.pathname) : "";

export const IS_APK_WEBVIEW =
  typeof window !== "undefined" && computeIsApkWebview(window.navigator?.userAgent);

export const IS_CLOUD_WEB =
  typeof window !== "undefined" &&
  computeIsCloudWeb({
    pathname: window.location?.pathname,
    hostname: window.location?.hostname,
    userAgent: window.navigator?.userAgent
  });

export function apiUrl(path, basePrefix = BASE_PREFIX) {
  if (!path) return "";
  if (path.startsWith("http://") || path.startsWith("https://")) return path;
  const clean = path.startsWith("/") ? path : `/${path}`;
  if (basePrefix && (clean === basePrefix || clean.startsWith(`${basePrefix}/`))) return clean;
  return `${basePrefix}${clean}`;
}

export function assetUrl(path, basePrefix = BASE_PREFIX) {
  if (!path) return "";
  if (path.startsWith("http://") || path.startsWith("https://") || path.startsWith("data:")) return path;
  return apiUrl(path, basePrefix);
}

export function novelApiUrl(path, basePrefix = BASE_PREFIX) {
  const clean = path.startsWith("/") ? path : `/${path}`;
  if (clean.startsWith("/api/novel/") || clean === "/api/novel") {
    return apiUrl(clean, basePrefix);
  }
  return apiUrl(`/api/novel${clean}`, basePrefix);
}
