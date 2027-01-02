import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import {
  ApiRequestError,
  apiBlob,
  apiRequest,
  apiStreamRequest,
  apiUpload,
  clearStoredSession,
  getServerSessionCredential,
  logoutCurrentSession,
  subscribeToSessionChanges,
} from "../lib/api.ts";
import { bootstrapSession } from "../lib/session.ts";

function response(status, payload = {}) {
  return new Response(status === 204 ? null : JSON.stringify(payload), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function installBrowser(t, { hint = false, storageThrows = false, locks } = {}) {
  const originals = new Map();
  for (const key of ["window", "document", "navigator", "fetch"]) {
    originals.set(key, Object.getOwnPropertyDescriptor(globalThis, key));
  }
  const values = new Map(hint ? [["library_session_active", "1"]] : []);
  const listeners = new Map();
  const localStorage = {
    getItem(key) {
      if (storageThrows) throw new Error("storage disabled");
      return values.get(key) ?? null;
    },
    setItem(key, value) {
      if (storageThrows) throw new Error("storage disabled");
      values.set(key, String(value));
    },
    removeItem(key) {
      if (storageThrows) throw new Error("storage disabled");
      values.delete(key);
    },
  };
  Object.defineProperty(globalThis, "window", {
    configurable: true,
    writable: true,
    value: {
      location: {
        protocol: "https:",
        hostname: "books.example.test",
        port: "",
        origin: "https://books.example.test",
      },
      localStorage,
      addEventListener(type, listener) {
        const values = listeners.get(type) ?? new Set();
        values.add(listener);
        listeners.set(type, values);
      },
      removeEventListener(type, listener) {
        listeners.get(type)?.delete(listener);
      },
      dispatchEvent(event) {
        for (const listener of listeners.get(event.type) ?? []) listener(event);
        return true;
      },
    },
  });
  Object.defineProperty(globalThis, "document", {
    configurable: true,
    writable: true,
    value: { cookie: "csrftoken=test-csrf" },
  });
  Object.defineProperty(globalThis, "navigator", {
    configurable: true,
    writable: true,
    value: { locks },
  });
  clearStoredSession();
  if (hint && !storageThrows) values.set("library_session_active", "1");

  t.after(() => {
    clearStoredSession();
    for (const [key, descriptor] of originals) {
      if (descriptor) {
        Object.defineProperty(globalThis, key, descriptor);
      } else {
        delete globalThis[key];
      }
    }
  });
  return {
    values,
    setFetch(handler) {
      Object.defineProperty(globalThis, "fetch", {
        configurable: true,
        writable: true,
        value: handler,
      });
    },
    emitStorage(key, newValue) {
      for (const listener of listeners.get("storage") ?? []) listener({ key, newValue });
    },
  };
}

const reader = {
  id: 7,
  email: "reader@example.test",
  display_name: "Reader",
  role: "reader",
};

test("valid HttpOnly cookie recovers a session without a localStorage hint", async (t) => {
  const browser = installBrowser(t);
  let meCalls = 0;
  browser.setFetch(async (url, options) => {
    assert.equal(options.credentials, "include");
    assert.match(String(url), /\/auth\/me\/$/);
    meCalls += 1;
    return response(200, reader);
  });

  const session = await bootstrapSession();

  assert.equal(session.status, "authenticated");
  assert.equal(session.user?.email, reader.email);
  assert.equal(meCalls, 1);
  assert.equal(browser.values.get("library_session_active"), "1");
});

test("browser storage failure cannot block a valid cookie session", async (t) => {
  const browser = installBrowser(t, { storageThrows: true });
  browser.setFetch(async () => response(200, reader));

  const session = await bootstrapSession();

  assert.equal(session.status, "authenticated");
  assert.equal(getServerSessionCredential(), "cookie-session");
});

test("stale hint is cleared only after an unrecoverable 401", async (t) => {
  const browser = installBrowser(t, { hint: true });
  browser.setFetch(async (url) => (
    String(url).includes("/auth/token/refresh/") ? response(401) : response(401)
  ));

  const session = await bootstrapSession();

  assert.equal(session.status, "unauthenticated");
  assert.equal(session.errorCategory, "auth_401");
  assert.equal(browser.values.has("library_session_active"), false);
});

test("missing refresh cookie 400 is an unauthenticated session, not an outage", async (t) => {
  const browser = installBrowser(t);
  browser.setFetch(async (url) => (
    String(url).includes("/auth/token/refresh/") ? response(400, { detail: "missing refresh cookie" }) : response(401)
  ));

  const session = await bootstrapSession();

  assert.equal(session.status, "unauthenticated");
  assert.equal(session.errorCategory, "auth_401");
  assert.equal(browser.values.has("library_session_active"), false);
});

for (const [name, fetchResult, expectedStatus, expectedCategory] of [
  ["auth 403", async () => response(403, { detail: "forbidden" }), "forbidden", "auth_403"],
  ["auth 500", async () => response(500), "temporary_error", "auth_5xx"],
  ["network error", async () => { throw new TypeError("offline"); }, "temporary_error", "network_error"],
]) {
  test(`${name} retains the local session hint`, async (t) => {
    const browser = installBrowser(t, { hint: true });
    browser.setFetch(fetchResult);

    const session = await bootstrapSession();

    assert.equal(session.status, expectedStatus);
    assert.equal(session.errorCategory, expectedCategory);
    assert.equal(browser.values.get("library_session_active"), "1");
  });
}

test("reader and admin roles are distinguished after the same bootstrap", async (t) => {
  const browser = installBrowser(t);
  browser.setFetch(async () => response(200, reader));
  const forbidden = await bootstrapSession({ allowedRoles: ["admin", "editor", "reviewer"] });
  assert.equal(forbidden.status, "forbidden");
  assert.equal(forbidden.user?.role, "reader");

  browser.setFetch(async () => response(200, { ...reader, role: "admin" }));
  const allowed = await bootstrapSession({ allowedRoles: ["admin", "editor", "reviewer"] });
  assert.equal(allowed.status, "authenticated");
});

test("refresh 403 and service failures do not clear the session", async (t) => {
  const browser = installBrowser(t, { hint: true });
  browser.setFetch(async (url) => (
    String(url).includes("/auth/token/refresh/") ? response(403) : response(401)
  ));

  await assert.rejects(
    apiRequest("/protected/", {}, "cookie-session"),
    (error) => error instanceof ApiRequestError && error.status === 403,
  );
  assert.equal(browser.values.get("library_session_active"), "1");
});

test("concurrent 401 responses use one refresh request", async (t) => {
  const browser = installBrowser(t, { hint: true });
  let refreshCalls = 0;
  let protectedCalls = 0;
  browser.setFetch(async (url) => {
    if (String(url).includes("/auth/token/refresh/")) {
      refreshCalls += 1;
      await new Promise((resolve) => setTimeout(resolve, 15));
      return response(200);
    }
    protectedCalls += 1;
    return protectedCalls <= 2 ? response(401) : response(200, { ok: true });
  });

  const results = await Promise.all([
    apiRequest("/protected/", {}, "cookie-session"),
    apiRequest("/protected/", {}, "cookie-session"),
  ]);

  assert.equal(refreshCalls, 1);
  assert.deepEqual(results, [{ ok: true }, { ok: true }]);
});

test("Web Locks and refresh revision prevent duplicate refresh across tabs", async (t) => {
  let tail = Promise.resolve();
  const locks = {
    request(_name, _options, callback) {
      const result = tail.then(callback);
      tail = result.then(() => undefined, () => undefined);
      return result;
    },
  };
  const browser = installBrowser(t, { hint: true, locks });
  let refreshCalls = 0;
  let protectedCalls = 0;
  browser.setFetch(async (url) => {
    if (String(url).includes("/auth/token/refresh/")) {
      refreshCalls += 1;
      await new Promise((resolve) => setTimeout(resolve, 15));
      return response(200);
    }
    protectedCalls += 1;
    return protectedCalls <= 2 ? response(401) : response(200, { ok: true });
  });
  const tabA = await import("../lib/api.ts?tab=a");
  const tabB = await import("../lib/api.ts?tab=b");

  const results = await Promise.all([
    tabA.apiRequest("/protected/", {}, "cookie-session"),
    tabB.apiRequest("/protected/", {}, "cookie-session"),
  ]);

  assert.equal(refreshCalls, 1);
  assert.deepEqual(results, [{ ok: true }, { ok: true }]);
});

test("storage changes notify mounted pages to revalidate server state", (t) => {
  const browser = installBrowser(t, { hint: true });
  let notifications = 0;
  const unsubscribe = subscribeToSessionChanges(() => {
    notifications += 1;
  });

  browser.emitStorage("library_session_active", null);
  browser.emitStorage("unrelated", "value");
  unsubscribe();
  browser.emitStorage("library_session_active", "1");

  assert.equal(notifications, 1);
});

test("same-tab session clearing notifies mounted providers immediately", (t) => {
  installBrowser(t, { hint: true });
  let notifications = 0;
  const unsubscribe = subscribeToSessionChanges(() => {
    notifications += 1;
  });

  clearStoredSession();
  unsubscribe();
  clearStoredSession();

  assert.equal(notifications, 1);
});

test("logout contacts the server even when the local hint is absent", async (t) => {
  const browser = installBrowser(t);
  let logoutCalls = 0;
  browser.setFetch(async (url) => {
    if (String(url).includes("/auth/logout/")) logoutCalls += 1;
    return response(204);
  });

  await logoutCurrentSession();

  assert.equal(logoutCalls, 1);
});

test("logout clears local state but reports a server failure", async (t) => {
  const browser = installBrowser(t, { hint: true });
  browser.setFetch(async () => {
    throw new Error("network unavailable");
  });

  await assert.rejects(
    logoutCurrentSession(),
    /无法连接书库服务/,
  );
  assert.equal(browser.values.has("library_session_active"), false);
});

test("Admin and Reader protected surfaces use the shared bootstrap", () => {
  const admin = readFileSync(new URL("../components/admin-shell.tsx", import.meta.url), "utf8");
  const readerCenter = readFileSync(new URL("../components/reader-center.tsx", import.meta.url), "utf8");
  const readerNotes = readFileSync(new URL("../components/reader-book-notes.tsx", import.meta.url), "utf8");

  assert.match(admin, /useSessionBootstrap\(staffRoles\)/);
  assert.doesNotMatch(admin, /if \(!token\).*login/s);
  assert.match(readerCenter, /useSessionBootstrap\(\)/);
  assert.match(readerCenter, /Promise\.allSettled\(requests\)/);
  assert.match(readerCenter, /isUnauthenticatedError\(result\.reason\)/);
  assert.match(readerNotes, /useSessionBootstrap\(\)/);
});

test("API field validation retains the actionable reason and excludes diagnostics", async (t) => {
  const browser = installBrowser(t);
  browser.setFetch(async () => response(400, {
    items: ["推荐对象不存在或尚未公开。"], code: "request.invalid", message: "请求未能完成。",
    field: null, severity: "blocking", details: { internal_value: "not-for-the-interface" },
  }));
  await assert.rejects(apiRequest("/catalog/admin/recommendations/home_scholars/refresh/"), (error) => {
    assert.equal(error.status, 400);
    assert.equal(error.message, "推荐对象不存在或尚未公开。");
    return true;
  });
});

test("background session revalidation does not remount active workspaces", () => {
  const source = readFileSync(new URL("../lib/use-session-bootstrap.ts", import.meta.url), "utf8");
  assert.match(source, /scheduleValidation\(true\)/);
  assert.match(source, /previous\.status === "authenticated"/);
  assert.match(source, /nextState\.status === "temporary_error"/);
  assert.doesNotMatch(source, /window\.addEventListener\("focus"/);
  assert.match(source, /document\.addEventListener\("visibilitychange"/);
});

test("offline sign-out is confirmed for its owner before the next identity check", async t => {
  const browser = installBrowser(t, {hint: true});
  browser.setFetch(async () => { throw new TypeError("offline"); });
  await assert.rejects(logoutCurrentSession("7"), /本机已退出/);
  assert.equal(browser.values.get("library_session_pending_logout"), "7");
  assert.equal(browser.values.has("library_session_active"), false);
  const credential = getServerSessionCredential();
  await assert.rejects(apiRequest("/auth/me/", {}, credential), /本机已退出/);
  await assert.rejects(apiBlob("/protected/", credential), /本机已退出/);
  await assert.rejects(apiStreamRequest("/protected/", {}, credential), /本机已退出/);
  await assert.rejects(apiUpload("/protected/", new FormData(), credential), /本机已退出/);
  assert.equal((await bootstrapSession()).status, "temporary_error");
  const paths = [];
  browser.setFetch(async (url, options) => {
    paths.push(url);
    if (url.endsWith("/logout/")) {
      assert.equal(options.headers.get("X-Reader-Owner"), "7");
      return response(204);
    }
    return response(401);
  });
  const results = await Promise.all([bootstrapSession(), bootstrapSession()]);
  assert.equal(paths.filter(p => p.endsWith("/logout/")).length, 1);
  assert.match(paths[0], /logout/);
  assert.ok(results.every(item => item.status === "unauthenticated"));
  assert.equal(browser.values.has("library_session_pending_logout"), false);
});

test("device offline, server unavailable, and reconnect retain no credentials in storage", async t => {
  const browser = installBrowser(t, {hint: true});
  browser.setFetch(async () => {throw new TypeError("offline")});
  const offline = await bootstrapSession();
  assert.equal(offline.status, "temporary_error");
  assert.match(offline.message, /自动核对/);
  assert.equal(offline.user, undefined);
  browser.setFetch(async url => url.includes("refresh") ? new Response(null, {status:503,
    headers:{"x-stl-session":"origin-offline"}}) : response(401));
  assert.match((await bootstrapSession()).message, /馆内设备/);
  assert.equal(browser.values.get("library_session_active"), "1");
  browser.setFetch(async () => response(200, reader));
  assert.equal((await bootstrapSession()).user.id, reader.id);
  assert.deepEqual([...browser.values.entries()], [["library_session_active", "1"]]);
});
