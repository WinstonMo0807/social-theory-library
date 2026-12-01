"use client";

import { createContext } from "react";

// A page with a field-aware assistant takes precedence over shell guidance.
export const AssistantPresence = createContext<((mounted: boolean) => void) | null>(null);
