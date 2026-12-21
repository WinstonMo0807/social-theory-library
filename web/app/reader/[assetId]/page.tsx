import { requireReaderSession } from "@/lib/reader-access.server";
import type { Metadata } from "next";
import { ReaderPageView } from "@/components/reader/reader-page-view";
import { PublishedReader } from "@/components/continuity/published-reader";
import { loadReaderManifestResult } from "@/lib/api/reader.server";
import { loadSiteChromeConfig } from "@/lib/api/site.server";

export const metadata: Metadata = {
  title: "在线阅读",
};

export default async function ReaderPage({
  params,
  searchParams,
}: {
  params: Promise<{ assetId: string }>;
  searchParams: Promise<{ mode?: string; alignment?: string; right_asset?: string; right_revision?: string; page?: string; q?: string; focus?: string; passage?: string; evidence?: string; citation?: string; research_project?: string; research_turn?: string; reference?: string; revision?: string; return_to?: string }>;
}) {
  const [{ assetId }, query] = await Promise.all([params, searchParams]);
  if (process.env.STL_CLIENT_PAGES === "1") return <PublishedReader config={(await loadSiteChromeConfig()).config} />;
  await requireReaderSession(`/reader/${encodeURIComponent(assetId)}`, query);
  const [result, { config }] = await Promise.all([loadReaderManifestResult(assetId), loadSiteChromeConfig()]);
  return <ReaderPageView result={result} assetId={assetId} config={config} query={query} />;
}
