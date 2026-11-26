export const BASE_PREFIX =
  typeof window !== "undefined" && window.location.pathname.startsWith("/comic") ? "/comic" : "";

export const IS_CLOUD_WEB =
  typeof window !== "undefined" &&
  window.location.hostname !== "127.0.0.1" &&
  window.location.hostname !== "localhost";

function buildAuthHeaders(extraHeaders = {}) {
  const headers = { ...extraHeaders };
  try {
    const tok = localStorage.getItem("novel_token") || "";
    if (tok && !headers["X-Novel-Token"]) {
      headers["X-Novel-Token"] = tok;
    }
    if (!IS_CLOUD_WEB && localStorage.getItem("tmg_logged_out") === "1") {
      headers["X-Logged-Out"] = "1";
    }
  } catch {}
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

/** Unified Auth API resolver: /novel/api/* on Cloud/APK, /api/auth/* in Desktop EXE */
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
