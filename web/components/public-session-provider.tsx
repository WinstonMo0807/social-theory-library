"use client";

import { createContext, type ReactNode, useContext, useEffect, useState } from "react";
import { hasPendingLogout, hasSessionHint, syncPendingLogout } from "@/lib/api";
import { usePathname } from "next/navigation";
import { useSessionBootstrap } from "@/lib/use-session-bootstrap";

type PublicSessionValue = ReturnType<typeof useSessionBootstrap>;

const PublicSessionContext = createContext<PublicSessionValue | null>(null);

function isPublicSessionRoute(pathname: string) {
  // Shared appearance also belongs to the signed-in account in the back office.
  // AdminShell independently enforces its role/capability permissions.
  return !["/login", "/register", "/reset-password"].includes(pathname);
}

export function PublicSessionProvider({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const session = useSessionBootstrap(undefined, isPublicSessionRoute(pathname));
  const [offline, setOffline] = useState(false);
  const [fallbackUnavailable, setFallbackUnavailable] = useState(false);
  useEffect(() => {
    const update = () => {
      setOffline(!navigator.onLine);
      if (navigator.onLine && hasPendingLogout()) void syncPendingLogout().catch(() => {
        // The pending marker remains. The next bootstrap retries the same sign-out.
      });
    };
    update();
    window.addEventListener("online", update);
    window.addEventListener("offline", update);
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("/stl-session-worker.js", { updateViaCache: "none" })
        .catch(() => setFallbackUnavailable(true));
    } else setFallbackUnavailable(true);
    return () => {
      window.removeEventListener("online", update);
      window.removeEventListener("offline", update);
    };
  }, []);
  return <PublicSessionContext.Provider value={session}>{children}
    {offline && (session.state.status === "authenticated" || hasSessionHint() || hasPendingLogout()) ?
      <p role="status" className="session-connection-note">{hasPendingLogout() ? "本机已退出，联网后继续确认退出。" :
        "网络已断开，联网后将自动核对登录状态。"}{fallbackUnavailable ? "请先保留当前页面。" : ""}</p> : null}
  </PublicSessionContext.Provider>;
}

export function usePublicSession() {
  const value = useContext(PublicSessionContext);
  if (!value) throw new Error("PublicSessionProvider is missing.");
  return value;
}
