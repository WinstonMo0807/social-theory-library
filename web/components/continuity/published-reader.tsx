"use client";

import { useEffect, useState } from "react";
import { apiRequest, ApiRequestError } from "@/lib/api";
import { selectedManifest } from "@/lib/api/reader-manifest";
import { readerFailure, readerReturnPath } from "@/lib/api/reader-failure";
import type { ReaderManifestPayload } from "@/lib/api/public-catalog";
import type { ReaderManifestResult } from "@/lib/api/reader-manifest";
import type { SiteConfig } from "@/lib/site-config";
import { usePublicSession } from "../public-session-provider";
import { ReaderPageView } from "../reader/reader-page-view";
import { LoadingState } from "../ui/loading-state";
import { usePage } from "./use-page";

export function PublishedReader({ config }: { config: SiteConfig }) {
  const page = usePage();
  const { state } = usePublicSession();
  const assetId = page?.id || "";
  const owner = state.status === "authenticated" ? state.user?.id : null;
  const route = assetId + ":" + owner;
  const [data, setData] = useState<{ route: string; result: ReaderManifestResult }>();
  useEffect(() => {
    if (!assetId || !owner) return;
    const controller = new AbortController();
    const save = (result: ReaderManifestResult) => {
      if (!controller.signal.aborted) setData({ route, result });
    };
    apiRequest<ReaderManifestPayload>("/catalog/assets/" + encodeURIComponent(assetId) + "/manifest/",
      { signal: controller.signal, cache: "no-store" }).then(payload => {
      const manifest = selectedManifest(payload, assetId);
      save(manifest ? { ok: true, manifest } : { ok: false, failure: readerFailure(502) });
    }).catch(error => save({ ok: false, failure: readerFailure(error instanceof ApiRequestError ? error.status : undefined) }));
    return () => controller.abort();
  }, [assetId, owner, route]);
  const query = Object.fromEntries(page?.query ?? []);
  const destination = readerReturnPath(assetId, query);
  useEffect(() => {
    if (assetId && state.status === "unauthenticated") {
      window.location.replace("/login?next=" + encodeURIComponent(destination) + "&resume=1");
    }
  }, [assetId, state.status, destination]);
  const result: ReaderManifestResult | undefined = state.status === "temporary_error" || state.status === "forbidden"
    ? { ok: false, failure: readerFailure(state.status === "forbidden" ? 403 : undefined) }
    : owner && data?.route === route ? data.result : undefined;
  if (!result) return <LoadingState variant="page">正在核对阅读权限…</LoadingState>;
  return <ReaderPageView assetId={assetId} query={query} config={config} result={result} />;
}
