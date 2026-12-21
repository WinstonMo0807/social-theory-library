"use client";

import { usePathname, useSearchParams } from "next/navigation";
import { useSyncExternalStore } from "react";

// Never use the rendering fixture's params as real IDs. Wait for the browser,
// then follow the original router on both navigation and direct entry.
const subscribe = () => () => {};
export function usePage() {
  const path = usePathname();
  const search = useSearchParams();
  const ready = useSyncExternalStore(subscribe, () => true, () => false);
  if (!ready) return null;
  return { id: path.split("/").at(-1) || "", query: new URLSearchParams(search.toString()) };
}
