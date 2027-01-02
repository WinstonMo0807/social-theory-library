import type { Metadata } from "next";
import { TheoryOverviewPage, type TheoryOverviewSearchParams } from "@/components/theory/theory-overview";

export const metadata: Metadata = {
  title: "理论流派",
  description: "按学科、理论流派或概念查找馆藏。",
};

export default function TheoriesPage({ searchParams }: { searchParams: Promise<TheoryOverviewSearchParams> }) {
  return <TheoryOverviewPage searchParams={searchParams} actionPath="/theories" />;
}
