"use client";

import { useEffect, type ReactNode } from "react";
import { useSessionBootstrap } from "@/lib/use-session-bootstrap";
import { safeAuthDestination } from "@/lib/auth-navigation";
import { LoadingState } from "@/components/ui/loading-state";

/** Recover only through the existing authenticated refresh flow. */
export function AuthSessionResume({ next, children }: { next?: string; children: ReactNode }) {
  const { state } = useSessionBootstrap();
  useEffect(() => {
    if (state.status === "authenticated") window.location.replace(safeAuthDestination(next ?? new URLSearchParams(window.location.search).get("next")));
  }, [state.status, next]);
  const pending = state.status === "loading" || state.status === "authenticated";
  return pending ? <><LoadingState variant="page">正在恢复阅读会话…</LoadingState><noscript>{children}</noscript></> : children;
}
