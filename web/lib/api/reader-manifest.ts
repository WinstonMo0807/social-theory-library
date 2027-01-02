import { adaptApiWork as adaptWork } from "../public-data-adapters";
import type { ReaderManifest, ReaderManifestPayload } from "./public-catalog";
import type { ReaderFailure } from "./reader-failure";

export type ReaderManifestResult = { ok: true; manifest: ReaderManifest } | { ok: false; failure: ReaderFailure };

export function selectedManifest(payload: ReaderManifestPayload, assetId: string): ReaderManifest | null {
  const selected = payload.work.edition;
  // Never hide a mismatched source by replacing only the presentation IDs.
  // The title, cover, citation and PDF must describe the same selected edition.
  if (payload.asset_id.toLowerCase() !== assetId.toLowerCase()
    || !selected || selected.id !== payload.edition_id
    || selected.readable_asset?.id !== payload.asset_id) {
    return null;
  }
  return {
    work: {
      ...adaptWork(payload.work),
      pages: payload.page_count,
    },
    outline: payload.outline,
    documentRevisionId: payload.document_revision_id,
    scholars: payload.related_scholars.flatMap((scholar) => typeof scholar.slug === "string" && scholar.slug ? [{ ...scholar, slug: scholar.slug }] : []),
    theories: payload.related_theories,
    topics: payload.related_topics,
  };
}
