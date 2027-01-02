"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { subscribeToSessionChanges } from "./api";
import {
  bootstrapSession,
  type SessionState,
} from "./session";

const initialState: SessionState = { status: "loading" };

export function useSessionBootstrap(allowedRoles?: readonly string[], enabled = true) {
  const [state, setState] = useState<SessionState>(initialState);
  const [attempt, setAttempt] = useState(0);
  const stateRef = useRef<SessionState>(initialState);
  const backgroundRefreshRef = useRef(false);
  const lastValidationAtRef = useRef(0);
  const rolesKey = allowedRoles?.join("|") ?? "";
  const stableRoles = useMemo(
    () => rolesKey ? rolesKey.split("|") : undefined,
    [rolesKey],
  );

  useEffect(() => {
    stateRef.current = state;
  }, [state]);

  const scheduleValidation = useCallback((background: boolean, immediate = false) => {
    if (!enabled) return;
    const now = Date.now();
    // Focus/pageshow can fire repeatedly while a user is dragging a file or
    // switching between browser windows. Avoid turning that normal browser
    // behavior into a destructive remount of the current workspace.
    if (background && !immediate && now - lastValidationAtRef.current < 30_000) return;
    lastValidationAtRef.current = now;
    backgroundRefreshRef.current = background;
    if (!background) setState({ status: "loading" });
    setAttempt((value) => value + 1);
  }, [enabled]);

  const retry = useCallback(() => {
    scheduleValidation(false);
  }, [scheduleValidation]);

  useEffect(() => {
    if (!enabled) return;
    // A storage change is an explicit cross-tab session event (including
    // logout), so it is authoritative. Visibility/pageshow checks remain
    // background probes and are deliberately non-destructive to uploads.
    const unsubscribe = subscribeToSessionChanges(() => scheduleValidation(false));
    const revalidateVisibleSession = () => {
      if (document.visibilityState === "visible") scheduleValidation(true);
    };
    const reconnect = () => scheduleValidation(true, true);
    window.addEventListener("online", reconnect);
    document.addEventListener("visibilitychange", revalidateVisibleSession);
    window.addEventListener("pageshow", revalidateVisibleSession);
    return () => {
      unsubscribe();
      window.removeEventListener("online", reconnect);
      document.removeEventListener("visibilitychange", revalidateVisibleSession);
      window.removeEventListener("pageshow", revalidateVisibleSession);
    };
  }, [enabled, retry, scheduleValidation]);

  useEffect(() => {
    if (!enabled) return;
    let active = true;
    const background = backgroundRefreshRef.current;
    backgroundRefreshRef.current = false;
    const previous = stateRef.current;
    let timer: ReturnType<typeof setTimeout> | undefined;
    bootstrapSession({ allowedRoles: stableRoles }).then((nextState) => {
      if (!active) return;
      lastValidationAtRef.current = Date.now();
      // A background 5xx/network response must not unmount an authenticated
      // upload, intake, or review workspace. A failed renewal or revocation
      // still takes effect immediately.
      if ((nextState.status === "temporary_error" || nextState.user?.library_offline) && navigator.onLine !== false) {
        timer = setTimeout(() => scheduleValidation(true, true), 30_000);
      }
      if (
        background
        && previous.status === "authenticated"
        && (nextState.status === "temporary_error" && stateRef.current.status === "authenticated"
          || nextState.status === "authenticated" && stateRef.current === previous
             && JSON.stringify(previous.user) === JSON.stringify(nextState.user))
      ) return;
      setState(nextState);
    });
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [attempt, enabled, stableRoles, scheduleValidation]);

  return { state, retry };
}
