"use client";

import { useEffect, useState, type ReactNode } from "react";
import { apiRequest } from "@/lib/api";
import type { ApiWork } from "@/lib/api/public-catalog";
import type { Work } from "@/lib/data";
import { adaptApiWork } from "@/lib/public-data-adapters";
import { usePublicSession } from "../public-session-provider";
import { WorkDetailView } from "../work-detail-view";

export function PublishedWork({ initial, slug, footer }: { initial: Work; slug: string; footer: ReactNode }) {
  const { state } = usePublicSession();
  const user = state.status === "authenticated" ? state.user?.id : null;
  const [detail, setDetail] = useState<{ user: number; slug: string; work: Work }>();
  useEffect(() => {
    if (!user) { setDetail(undefined); return; }
    const controller = new AbortController();
    apiRequest<ApiWork>("/catalog/works/" + encodeURIComponent(slug) + "/", {
      signal: controller.signal, cache: "no-store",
    }).then(payload => {
      const work = adaptApiWork(payload);
      if (!controller.signal.aborted && work.editionId === initial.editionId) setDetail({ user, slug, work });
    }).catch(() => { /* Keep the published bibliography. Never guess a reading URL. */ });
    return () => controller.abort();
  }, [slug, user, initial.editionId]);
  const work = detail && detail.slug === slug && detail.user === user ? detail.work : initial;
  return <WorkDetailView work={work} footer={work.kind === "期刊论文" || work.readerHref ? footer : null} sessionLoadedInBrowser />;
}
