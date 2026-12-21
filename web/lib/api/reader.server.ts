// Server-side public API domain. Browser components use pure adapters and type-only imports.
import { works as demoWorks } from "../data";
import { selectedManifest } from "./reader-manifest";
import type { ReaderManifest, ReaderManifestPayload } from "./public-catalog";
import { serverRequest, allowDemoFallback, ServerApiError } from "./server-request";
import { readerFailure, type ReaderFailure } from "./reader-failure";

export type ReaderManifestResult = { ok: true; manifest: ReaderManifest } | { ok: false; failure: ReaderFailure };

export async function loadReaderManifestResult(assetId: string): Promise<ReaderManifestResult> {
  try {
    const path = `/catalog/assets/${encodeURIComponent(assetId)}/manifest/`;
    const payload = await serverRequest<ReaderManifestPayload>(path, { forwardSession: true });
    const manifest = selectedManifest(payload, assetId);
    if (!manifest) throw new ServerApiError(502, path);
    return { ok: true, manifest };
  } catch (reason) {
    const failure = readerFailure(reason instanceof ServerApiError ? reason.status : undefined);
    if (!allowDemoFallback) return { ok: false, failure };
    // Even development fixtures must never substitute a different document.
    const fallback = demoWorks.find((item) => item.id === assetId);
    return fallback ? { ok: true, manifest: {
      work: { ...fallback, id: assetId },
      outline: [],
      scholars: [],
      theories: [],
      topics: [],
    } } : { ok: false, failure };
  }
}

/** Legacy server-client export; the Reader route uses the classified result. */
export async function loadReaderManifest(assetId: string): Promise<ReaderManifest | null> {
  const result = await loadReaderManifestResult(assetId);
  return result.ok ? result.manifest : null;
}
