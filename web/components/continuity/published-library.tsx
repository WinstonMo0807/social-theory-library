"use client";

import { useEffect, useState } from "react";
import { apiRequest, ApiRequestError } from "@/lib/api";
import type { Paginated } from "@/lib/api/pagination";
import type { ApiWork } from "@/lib/api/public-catalog";
import { adaptApiWork } from "@/lib/public-data-adapters";
import { libraryApiQuery, libraryParams } from "@/lib/library-browse";
import { LibraryBrowse } from "../public/library-browse";
import { LoadingState } from "../ui/loading-state";
import { usePage } from "./use-page";

export function PublishedLibrary() {
  const page = usePage();
  const query = page && libraryParams(page.query).toString();
  const [result, setResult] = useState<{ query: string; payload?: Paginated<ApiWork>; error?: string }>();
  useEffect(() => {
    if (query === null) return;
    const controller = new AbortController();
    apiRequest<Paginated<ApiWork>>("/catalog/works/?" + libraryApiQuery(query),
      { cache: "no-store", signal: controller.signal }, null, false).then(payload => {
      if (!controller.signal.aborted) setResult({ query, payload });
    }).catch(reason => {
      if (!controller.signal.aborted) setResult({ query, error: reason instanceof ApiRequestError && reason.status === 404
        ? "这一页当前没有书目，请返回第一页。" : "馆藏暂时无法读取，筛选条件已保留。" });
    });
    return () => controller.abort();
  }, [query]);
  if (!result || query !== result.query) return <LoadingState variant="page">正在筛选馆藏…</LoadingState>;
  const { payload } = result;
  return <LibraryBrowse queryString={query} works={payload?.results.map(adaptApiWork) ?? []}
    count={payload?.count ?? null} hasNext={Boolean(payload?.next)} error={result.error || ""} />;
}
