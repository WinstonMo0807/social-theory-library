"use client";

import { useEffect, useRef } from "react";

/** The optional shelf script must leave the server-rendered siblings alone until hydration. */
export function ShelfReady() {
  const marker = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    const node = marker.current;
    if (!node) return;
    node.dataset.shelfReady = "true";
    return () => { delete node.dataset.shelfReady; };
  }, []);
  return <span hidden ref={marker} data-shelf-marker="" />;
}
