import { PublishedReaderNotebook } from "@/components/continuity/PublishedReaderNotebook";
import type { Metadata } from "next";
import { ReaderNotebook } from "@/components/research/reader-notebook";

export const metadata: Metadata = { title: "作品笔记" };

export default async function ReaderBookNotesPage({
  params,
}: {
  params: Promise<{ assetId: string }>;
}) {
  if (process.env.STL_CLIENT_PAGES === "1") return <PublishedReaderNotebook />;
  const { assetId } = await params;
  return <ReaderNotebook assetId={assetId} />;
}
