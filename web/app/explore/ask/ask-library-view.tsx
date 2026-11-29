import { ExploreAskClient, type LibraryScope } from "@/components/explore-ask-client";
import { SiteFooter } from "@/components/site-footer";

type SearchParams = Record<string, string | string[] | undefined>;
const contexts: LibraryScope["context"][] = [
  "global", "works", "scholars", "disciplines", "subdisciplines", "theories", "topics", "reading_paths",
];

function first(value: SearchParams[string]) {
  return Array.isArray(value) ? value[0] : value;
}

export function AskLibraryView({ params }: { params: SearchParams }) {
  const context = contexts.find(value => value === first(params.context)) ?? "global";
  const ids = Array.isArray(params.id) ? params.id : params.id ? [params.id] : [];
  const scope: LibraryScope = { context, ids, asset_id: first(params.asset_id), visibility: "public" };
  return (
    <>
      <div className="page-shell explore-page ask-library-page">
        <ExploreAskClient initialQuestion={first(params.q)?.trim() ?? ""} initialScope={scope} />
      </div>
      <SiteFooter />
    </>
  );
}
