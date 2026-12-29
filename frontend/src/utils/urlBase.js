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

export function computeBasePrefix(pathname = "") {
  const p = String(pathname || "");
  return p === "/comic" || p.startsWith("/comic/") ? "/comic" : "";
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
    computeBasePrefix(pathname) === "/comic" ||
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

export function writeSessionMarker(marker) {
  if (marker) safeStorage.set("tmg_session_marker", marker);
  else safeStorage.remove("tmg_session_marker");
}

export function readSessionMarker() {
  const cookieSid = readCookie("tmg_sid") || readCookie("novel_token") || "";
  const storageSid = safeStorage.get("tmg_session_marker") || safeStorage.get("novel_token") || "";
  const loggedOut = safeStorage.get("tmg_logged_out") || readCookie("tmg_logged_out") || "";
  return JSON.stringify([cookieSid, storageSid, loggedOut]);
}

export function buildAuthHeaders(extraHeaders = {}) {
  const headers = { ...extraHeaders };
  const tok = safeStorage.get("novel_token") || "";
  if (tok && !headers["X-Novel-Token"]) {
    headers["X-Novel-Token"] = tok;
  }
  const loggedOut = safeStorage.get("tmg_logged_out") === "1" || readCookie("tmg_logged_out") === "1";
  if (loggedOut && !headers["X-Logged-Out"]) {
    headers["X-Logged-Out"] = "1";
  }
  return headers;
}

export function apiUrl(path) {
  if (!path) return "";
  if (path.startsWith("http://") || path.startsWith("https://")) return path;
  const clean = path.startsWith("/") ? path : `/${path}`;
  return `${BASE_PREFIX}${clean}`;
}

export function assetUrl(path) {
  if (!path) return "";
  if (path.startsWith("http://") || path.startsWith("https://") || path.startsWith("data:")) return path;
  const clean = path.startsWith("/") ? path : `/${path}`;
  if (BASE_PREFIX && clean.startsWith(BASE_PREFIX + "/")) return clean;
  return `${BASE_PREFIX}${clean}`;
}

export function apiFetch(path, options = {}) {
  return fetch(apiUrl(path), {
    credentials: "include",
    ...options,
    headers: buildAuthHeaders(options.headers || {})
  });
}

/** Unified Novel API path resolver: /novel/api/* on Cloud/APK, /api/novel/* in Desktop EXE */
export function novelApiUrl(path) {
  const clean = path.startsWith("/") ? path : `/${path}`;
  if (IS_CLOUD_WEB) {
    if (/^\/(chapters?|books)(?:\?|$)/.test(clean)) return apiUrl(`/api/novel${clean}`);
    const stripped = clean.startsWith("/cloud/") ? clean.slice(6) : clean;
    return `/novel/api${stripped}`;
  }
  return `/api/novel${clean}`;
}

export function novelApiFetch(path, options = {}) {
  return fetch(novelApiUrl(path), {
    credentials: "include",
    ...options,
    headers: buildAuthHeaders(options.headers || {})
  });
}

/** Unified Auth API resolver */
export function authApiUrl(action) {
  const clean = action.replace(/^\/+/, "");
  return apiUrl(`/api/auth/${clean}`);
}

export function authApiFetch(action, options = {}) {
  return fetch(authApiUrl(action), {
    credentials: "include",
    ...options,
    headers: buildAuthHeaders(options.headers || {})
  });
}
