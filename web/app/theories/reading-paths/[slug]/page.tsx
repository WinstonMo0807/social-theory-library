import { PublishedPlacements } from "@/components/public/published-placements";
import type { Metadata } from "next";
import { publicMediaMetadata } from "@/lib/public-image-metadata";
import { notFound } from "next/navigation";
import Link from "next/link";
import { ReadingPathPublicView } from "@/components/public/reading-path-public-view";
import { SiteFooter } from "@/components/site-footer";
import { loadPublicReadingPath } from "@/lib/api/reading-paths.server";
import { ServerApiError } from "@/lib/api/server-request";
import type { PublicReadingPath, ReadingPathSearchParams } from "@/lib/api/reading-paths.types";

type Props = { params: Promise<{ slug: string }>; searchParams: Promise<ReadingPathSearchParams> };
const first = (value: string | string[] | undefined) => (Array.isArray(value) ? value[0] : value) || "";
export async function generateMetadata({ params, searchParams }: Props): Promise<Metadata> {
  const [{ slug }, search] = await Promise.all([params, searchParams]);
  try { const path = await loadPublicReadingPath(slug, first(search.revision)); return { title: path.title, description: path.introduction || "按研究问题选书，分阶段阅读。", ...await publicMediaMetadata(path.cover_media, path.title) }; }
  catch { return { title: "阅读路径" }; }
}
export default async function ReadingPathPage({ params, searchParams }: Props) {
  const [{ slug }, search] = await Promise.all([params, searchParams]);
  let path: PublicReadingPath | null = null;
  try { path = await loadPublicReadingPath(slug, first(search.revision)); } catch (failure) {
    if (failure instanceof ServerApiError && failure.status === 404) notFound();
  }
  if (!path) return <><main className="page-shell"><h1>阅读路径暂时无法读取</h1><p>阅读路径未加载，请重试。进度和笔记已保留。</p><Link href={`/theories/reading-paths/${encodeURIComponent(slug)}`}>重新读取路径</Link><p><Link href="/theories/reading-paths">返回阅读路径列表</Link></p></main><SiteFooter reference="reading-path" /></>;
  return <ReadingPathPublicView path={path} footer={<><PublishedPlacements type="reading_path" id={path.id}/><SiteFooter reference="reading-path" /></>} initialCopy={first(search.action) === "copy-plan"} initialRevision={first(search.revision)} initialPlanId={first(search.copy)} initialStage={first(search.stage)} />;
}
