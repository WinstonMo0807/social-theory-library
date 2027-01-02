import type { Metadata } from "next";
import { TheoryGraphPage } from "@/components/public/theory-graph-page";
import type { GraphSearchParams } from "@/lib/api/graph.types";

export const metadata: Metadata = { title: "知识地图与学科目录", description: "查阅学者、概念与作品之间的关系和出处。" };

export default async function GraphPage({ searchParams }: { searchParams: Promise<GraphSearchParams> }) {
  return <TheoryGraphPage searchParams={await searchParams} />;
}
