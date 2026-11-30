import { LoadingState } from "@/components/ui/loading-state";
export default function OpinionSearchLoading() {
  return <main className="page-shell semantic-loading-page"><LoadingState variant="rows">正在打开观点检索…</LoadingState></main>;
}
