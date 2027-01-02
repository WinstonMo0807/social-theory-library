import { apiEndpoint, getApiBase, normalizePublicResourceUrl } from "./runtime-api";

export { getApiBase, normalizePublicResourceUrl };

let activeRefresh: Promise<string | null> | null = null;
const COOKIE_SESSION = "cookie-session";
const SESSION_HINT_KEY = "library_session_active";
const SIGN_IN_EVENT_KEY = "library_session_sign_in";
const PENDING_LOGOUT_KEY = "library_session_pending_logout";
let pendingLogout = "";
let logoutRequest: Promise<void> | null = null;
const REFRESH_REVISION_KEY = "library_session_refresh_revision";
const SESSION_CHANGE_EVENT = "social-theory-library:session-change";
const LEGACY_SESSION_KEYS = [
  "library_access_token",
  "library_refresh_token",
  "library_user",
] as const;

export type ClientErrorCategory =
  | "auth_401"
  | "auth_403"
  | "auth_5xx"
  | "network_error"
  | "resource_error";

export class ApiRequestError extends Error {
  status: number;

  constructor(message: string, status = 0) {
    super(message);
    this.name = "ApiRequestError";
    this.status = status;
  }
}

export function isAuthenticationError(reason: unknown) {
  return reason instanceof ApiRequestError && reason.status === 401;
}

export const isUnauthenticatedError = isAuthenticationError;

export function classifyClientError(
  reason: unknown,
  context: "auth" | "resource" = "resource",
): ClientErrorCategory {
  if (!(reason instanceof ApiRequestError)) return "resource_error";
  if (reason.status === 0) return "network_error";
  if (reason.status === 401) return "auth_401";
  if (reason.status === 403) return "auth_403";
  if (context === "auth" && reason.status >= 500) return "auth_5xx";
  return "resource_error";
}

function readStorage(key: string) {
  if (typeof window === "undefined") return null;
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeStorage(key: string, value: string) {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(key, value);
  } catch {
    // Cookie authentication must keep working when browser storage is unavailable.
  }
}

function removeStorage(key: string) {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.removeItem(key);
  } catch {
    // Cookie authentication must keep working when browser storage is unavailable.
  }
}

function clearLegacyStoredTokens() {
  for (const key of LEGACY_SESSION_KEYS) removeStorage(key);
}

function clearTabPrivateDrafts(researchOnly = false) {
  if (typeof window === "undefined") return;
  try {
    for (const key of Object.keys(window.sessionStorage)) {
      if (key.startsWith("stl:research-input:v1:") || !researchOnly && key.startsWith("stl:issue-draft:v1:")) window.sessionStorage.removeItem(key);
    }
  } catch {
    // A disabled browser store must not prevent logout.
  }
}

export function clearStoredSession() {
  const hadStoredSession = Boolean(
    readStorage(SESSION_HINT_KEY)
    || LEGACY_SESSION_KEYS.some((key) => readStorage(key)),
  );
  clearLegacyStoredTokens();
  clearTabPrivateDrafts();
  removeStorage(SESSION_HINT_KEY);
  removeStorage(REFRESH_REVISION_KEY);
  removeStorage(SIGN_IN_EVENT_KEY);
  if (hadStoredSession && typeof window !== "undefined") {
    window.dispatchEvent(new Event(SESSION_CHANGE_EVENT));
  }
}

export function hasSessionHint() {
  return readStorage(SESSION_HINT_KEY) === "1";
}

export function hasPendingLogout() {
  return Boolean(pendingLogout || readStorage(PENDING_LOGOUT_KEY));
}

export function markSessionActive() {
  if (hasPendingLogout()) return;
  clearLegacyStoredTokens();
  writeStorage(SESSION_HINT_KEY, "1");
}

/** Explicit sign-in clears old account views even when the hint was already set. */
export function announceAuthenticatedSession() {
  pendingLogout = "";
  removeStorage(PENDING_LOGOUT_KEY);
  clearTabPrivateDrafts(true);
  markSessionActive();
  writeStorage(SIGN_IN_EVENT_KEY, nextRefreshRevision());
  if (typeof window !== "undefined") window.dispatchEvent(new Event(SESSION_CHANGE_EVENT));
}

export function subscribeToSessionChanges(listener: () => void) {
  if (typeof window === "undefined") return () => undefined;
  const handleStorage = (event: StorageEvent) => {
    if (event.key === SIGN_IN_EVENT_KEY && event.newValue) {
      pendingLogout = "";
      clearTabPrivateDrafts();
      listener();
      return;
    }
    if (event.key === PENDING_LOGOUT_KEY) {
      pendingLogout = event.newValue || "";
      if (pendingLogout) clearTabPrivateDrafts();
      listener();
      return;
    }
    if (event.key !== null && event.key !== SESSION_HINT_KEY) return;
    if (!event.newValue) clearTabPrivateDrafts();
    listener();
  };
  const handleSameTabChange = () => listener();
  window.addEventListener("storage", handleStorage);
  window.addEventListener(SESSION_CHANGE_EVENT, handleSameTabChange);
  return () => {
    window.removeEventListener("storage", handleStorage);
    window.removeEventListener(SESSION_CHANGE_EVENT, handleSameTabChange);
  };
}

function csrfToken() {
  if (typeof document === "undefined") return "";
  const match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
  return match ? decodeURIComponent(match[1]) : "";
}

function errorText(value: unknown): string {
  if (typeof value === "string") return value;
  if (Array.isArray(value)) return value.map(errorText).filter(Boolean).join("；");
  if (value && typeof value === "object") {
    return Object.entries(value as Record<string, unknown>)
      .flatMap(([field, detail]) => {
        const text = errorText(detail);
        return text ? [`${field}：${text}`] : [];
      })
      .join("；");
  }
  return "";
}

function nextRefreshRevision() {
  const random = typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID()
    : Math.random().toString(36).slice(2);
  return `${Date.now()}-${random}`;
}

async function withBrowserRefreshLock<T>(callback: () => Promise<T>) {
  if (typeof navigator === "undefined" || !navigator.locks) return callback();
  return navigator.locks.request("social-theory-library-auth-refresh", { signal: AbortSignal.timeout(30000) }, callback);
}

async function refreshAccessToken() {
  if (typeof window === "undefined") return null;
  if (!activeRefresh) {
    const observedRevision = readStorage(REFRESH_REVISION_KEY);
    activeRefresh = withBrowserRefreshLock(async () => {
      const currentRevision = readStorage(REFRESH_REVISION_KEY);
      if (currentRevision && currentRevision !== observedRevision) {
        markSessionActive();
        return COOKIE_SESSION;
      }

      let response: Response;
      try {
        response = await fetch(apiEndpoint("/auth/token/refresh/"), {
          method: "POST",
          signal: AbortSignal.timeout(15000),
          headers: {
            "Content-Type": "application/json",
            ...(csrfToken() ? { "X-CSRFToken": csrfToken() } : {}),
          },
          credentials: "include",
          body: JSON.stringify({}),
        });
      } catch {
        throw new ApiRequestError("暂时无法连接认证服务，请稍后重试。", 0);
      }
      // This endpoint is called with an empty JSON body because the refresh
      // token lives in an HttpOnly cookie. DRF/SimpleJWT returns 400 when that
      // cookie is missing and 401 when it is expired or invalid; both mean
      // there is no recoverable browser session, not a service outage.
      if (response.status === 400 || response.status === 401) {
        if (readStorage(SESSION_HINT_KEY)) window.dispatchEvent(new Event("stl:auth-required"));
        clearStoredSession();
        return null;
      }
      if (!response.ok) {
        if (response.headers.get("x-stl-session") === "origin-offline") {
          throw new ApiRequestError("馆内设备暂时离线。原登录已保留，可等待恢复或使用离线登录。", 503);
        }
        throw new ApiRequestError(`认证服务暂时不可用（${response.status}）。`, response.status);
      }
      markSessionActive();
      writeStorage(REFRESH_REVISION_KEY, nextRefreshRevision());
      return COOKIE_SESSION;
    })
      .finally(() => {
        activeRefresh = null;
      });
  }
  return activeRefresh;
}

function requireActiveSession(token?: string | null) {
  if (token === COOKIE_SESSION && hasPendingLogout()) {
    throw new ApiRequestError("本机已退出。联网后会完成退出，请稍后再试。", 0);
  }
}

export async function apiRequest<T>(
  path: string,
  options: RequestInit = {},
  token?: string | null,
  allowRefresh = true,
): Promise<T> {
  if (path !== "/auth/logout/") requireActiveSession(token);
  const headers = new Headers(options.headers);
  if (!(options.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }
  if (token && token !== COOKIE_SESSION) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  const method = (options.method || "GET").toUpperCase();
  if (!["GET", "HEAD", "OPTIONS", "TRACE"].includes(method)) {
    const csrf = csrfToken();
    if (csrf) headers.set("X-CSRFToken", csrf);
  }
  let response: Response;
  try {
    response = await fetch(apiEndpoint(path), {
      ...options,
      headers,
      credentials: "include",
    });
  } catch (reason) {
    if (reason instanceof DOMException && reason.name === "TimeoutError") {
      throw new ApiRequestError("请求等待超时，操作结果尚未确认；请重新读取后再继续。", 0);
    }
    if (reason instanceof DOMException && reason.name === "AbortError") {
      throw new ApiRequestError("请求已取消。", 0);
    }
    throw new ApiRequestError("无法连接书库服务，请检查网络后重试。", 0);
  }
  if (
    response.status === 401
    && token
    && !path.includes("/auth/token/refresh/")
    && allowRefresh
  ) {
    const nextToken = await refreshAccessToken();
    if (nextToken) {
      if (nextToken === COOKIE_SESSION) {
        headers.delete("Authorization");
      } else {
        headers.set("Authorization", `Bearer ${nextToken}`);
      }
      return apiRequest<T>(path, { ...options, headers }, nextToken, false);
    }
  }
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    const nested = payload?.error?.detail;
    const reasons = payload?.reasons ?? nested?.reasons;
    const detail = nested?.detail ?? payload?.detail ?? nested;
    // DRF field validation sits next to the common error envelope. Display
    // these user-facing messages, not diagnostic details or technical keys.
    const reserved = new Set(["code", "message", "field", "severity", "details", "error", "detail", "reasons", "diagnostics", "traceback"]);
    const fieldErrors = payload && typeof payload === "object" ? Object.entries(payload)
      .filter(([key, value]) => !reserved.has(key) && Array.isArray(value) && value.every(item => typeof item === "string"))
      .map(([, value]) => errorText(value)) : [];
    const pieces = [...new Set([errorText(detail), errorText(reasons), ...fieldErrors].filter(Boolean))];
    const message = typeof payload?.message === "string" ? payload.message : "";
    throw new ApiRequestError(pieces.join("；") || message || `请求失败（${response.status}）`, response.status);
  }
  if (response.status === 204) {
    return undefined as T;
  }
  return response.json() as Promise<T>;
}

export async function apiStreamRequest(
  path: string,
  options: RequestInit = {},
  token?: string | null,
  allowRefresh = true,
): Promise<Response> {
  requireActiveSession(token);
  const headers = new Headers(options.headers);
  if (!(options.body instanceof FormData)) {
    headers.set("Content-Type", "application/json");
  }
  if (token && token !== COOKIE_SESSION) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  const method = (options.method || "GET").toUpperCase();
  if (!["GET", "HEAD", "OPTIONS", "TRACE"].includes(method)) {
    const csrf = csrfToken();
    if (csrf) headers.set("X-CSRFToken", csrf);
  }
  let response: Response;
  try {
    response = await fetch(apiEndpoint(path), {
      ...options,
      headers,
      credentials: "include",
    });
  } catch (reason) {
    if (reason instanceof DOMException && reason.name === "TimeoutError") {
      throw new ApiRequestError("请求等待超时，操作结果尚未确认；请重新读取后再继续。", 0);
    }
    if (reason instanceof DOMException && reason.name === "AbortError") throw reason;
    throw new ApiRequestError("无法连接书库服务，请检查网络后重试。", 0);
  }
  if (response.status === 401 && token && allowRefresh) {
    const nextToken = await refreshAccessToken();
    if (nextToken) {
      if (nextToken === COOKIE_SESSION) {
        headers.delete("Authorization");
      } else {
        headers.set("Authorization", `Bearer ${nextToken}`);
      }
      return apiStreamRequest(path, { ...options, headers }, nextToken, false);
    }
  }
  return response;
}

export type UploadProgress = {
  loaded: number;
  total: number;
};

export async function apiUpload<T>(
  path: string,
  body: FormData,
  token?: string | null,
  onProgress?: (progress: UploadProgress) => void,
  allowRefresh = true,
  options: { signal?: AbortSignal; timeoutMs?: number; owner?: string } = {},
): Promise<T> {
  if (typeof window === "undefined") throw new Error("上传只能在浏览器中进行。");
  requireActiveSession(token);
  return new Promise<T>((resolve, reject) => {
    if (options.signal?.aborted) { reject(new ApiRequestError("上传传输已取消，服务器可能已接收请求，请先查询结果。", 0)); return; }
    const request = new XMLHttpRequest();
    request.open("POST", apiEndpoint(path), true);
    request.withCredentials = true;
    if (options.owner) request.setRequestHeader("X-Editor-Owner", options.owner);
    request.timeout = options.timeoutMs === undefined ? 0 : Math.min(30 * 60 * 1000, Math.max(1000, options.timeoutMs || 15 * 60 * 1000));
    const abort = () => request.abort();
    const cleanup = () => options.signal?.removeEventListener("abort", abort);
    options.signal?.addEventListener("abort", abort, { once: true });
    if (token && token !== COOKIE_SESSION) {
      request.setRequestHeader("Authorization", `Bearer ${token}`);
    }
    const csrf = csrfToken();
    if (csrf) request.setRequestHeader("X-CSRFToken", csrf);
    request.upload.onprogress = (event) => {
      onProgress?.({
        loaded: event.loaded,
        total: event.lengthComputable ? event.total : body.get("file") instanceof File
          ? (body.get("file") as File).size
          : 0,
      });
    };
    request.onerror = () => { cleanup(); reject(new ApiRequestError("上传连接中断，服务器可能已接收请求，请先查询结果。", 0)); };
    request.onabort = () => { cleanup(); reject(new ApiRequestError("上传传输已取消，服务器可能已接收请求，请先查询结果。", 0)); };
    request.ontimeout = () => { cleanup(); reject(new ApiRequestError("上传等待超时，服务器可能已接收请求，请先查询结果。", 0)); };
    request.onload = async () => {
      cleanup();
      if (options.signal?.aborted) { reject(new ApiRequestError("上传传输已取消，请先查询服务器结果。", 0)); return; }
      if (request.status === 401 && token && allowRefresh) {
        try {
          const nextToken = await refreshAccessToken();
          if (nextToken) {
            resolve(await apiUpload<T>(path, body, nextToken, onProgress, false, options));
            return;
          }
        } catch (reason) {
          reject(reason);
          return;
        }
      }
      let payload: unknown = {};
      try {
        payload = request.responseText ? JSON.parse(request.responseText) : {};
      } catch {
        payload = {};
      }
      if (request.status < 200 || request.status >= 300) {
        const record = payload && typeof payload === "object"
          ? payload as Record<string, unknown>
          : {};
        const error = record.error;
        const errorRecord = error && typeof error === "object"
          ? error as Record<string, unknown>
          : {};
        const nested = errorRecord.detail ?? error;
        const nestedRecord = nested && typeof nested === "object"
          ? nested as Record<string, unknown>
          : {};
        const detail = nestedRecord.detail ?? record.detail ?? nested;
        reject(new ApiRequestError(errorText(detail) || `上传失败（${request.status || "网络中断"}）`, request.status));
        return;
      }
      resolve(payload as T);
    };
    try { request.send(body); }
    catch (reason) { cleanup(); reject(reason); }
  });
}

export async function apiBlob(
  pathOrUrl: string,
  token?: string | null,
  allowRefresh = true,
): Promise<Blob> {
  requireActiveSession(token);
  const headers = new Headers();
  if (token && token !== COOKIE_SESSION) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  const url = /^https?:\/\//i.test(pathOrUrl)
    ? normalizePublicResourceUrl(pathOrUrl)
    : apiEndpoint(pathOrUrl);
  let response: Response;
  try {
    response = await fetch(url, { headers, credentials: "include" });
  } catch {
    throw new ApiRequestError("无法连接书库文件服务，请检查网络后重试。", 0);
  }
  if (response.status === 401 && token && allowRefresh) {
    const nextToken = await refreshAccessToken();
    if (nextToken) {
      return apiBlob(pathOrUrl, nextToken, false);
    }
  }
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    const nested = payload?.error?.detail;
    const detail = nested?.detail ?? payload?.detail ?? nested;
    throw new ApiRequestError(errorText(detail) || `图片读取失败（${response.status}）`, response.status);
  }
  return response.blob();
}

export function getServerSessionCredential() {
  return typeof window === "undefined" ? null : COOKIE_SESSION;
}

function requestLogout(owner?: string) {
  return apiRequest<void>("/auth/logout/", {
    method: "POST", signal: AbortSignal.timeout(15000),
    ...(owner ? { headers: { "X-Reader-Owner": owner } } : {}),
    body: JSON.stringify({}),
  }, COOKIE_SESSION);
}

/** Only a sign-out intent is retryable. Passwords and other writes never enter this queue. */
export async function syncPendingLogout() {
  const owner = pendingLogout || readStorage(PENDING_LOGOUT_KEY);
  if (!owner || !/^\d+$/.test(owner)) return;
  if (!logoutRequest) {
    logoutRequest = (async () => {
      if (!csrfToken()) await apiRequest("/auth/login/", { cache: "no-store", signal: AbortSignal.timeout(12000) });
      if ((pendingLogout || readStorage(PENDING_LOGOUT_KEY)) !== owner) return;
      try {
        await requestLogout(owner);
      } catch (error) {
        if (!isUnauthenticatedError(error)) throw error;
      }
      if ((pendingLogout || readStorage(PENDING_LOGOUT_KEY)) === owner) {
        pendingLogout = "";
        removeStorage(PENDING_LOGOUT_KEY);
      }
    })().finally(() => { logoutRequest = null; });
  }
  await logoutRequest;
}

export async function logoutCurrentSession(expectedOwner?: string) {
  if (typeof window === "undefined") return;
  try {
    await requestLogout(expectedOwner);
  } catch (reason) {
    if (expectedOwner && /^\d+$/.test(expectedOwner) && reason instanceof ApiRequestError &&
        (reason.status === 0 || reason.status >= 500 || reason.status === 429)) {
      pendingLogout = expectedOwner;
      writeStorage(PENDING_LOGOUT_KEY, expectedOwner);
      throw new ApiRequestError("本机已退出，联网后将继续向书库确认退出。", 0);
    }
    throw reason;
  } finally {
    clearStoredSession();
  }
}
