import { requireReaderSession } from "@/lib/reader-access.server";
import type { Metadata } from "next";
import { AskLibraryView } from "./ask-library-view";

export const metadata: Metadata = { title: "向书库提问" };

type SearchParams = Record<string, string | string[] | undefined>;

export default async function AskLibraryRoute({ searchParams }: { searchParams: Promise<SearchParams> }) {
  const params = await searchParams;
  await requireReaderSession(`/explore/ask`, params);
  return <AskLibraryView params={params} />;
}
