import { headers } from "next/headers";
import { serverRequest, ServerApiError } from "./server-request";
import { scholarQuery } from "./scholars.params";
import type { PublicScholarDetail, PublicScholarDirectory, ScholarSearchParams, ScholarSection } from "./scholars.types";

export function loadPublicScholars(params: ScholarSearchParams = {}) {
  const query = scholarQuery(params); query.delete("view"); query.delete("layout");
  return serverRequest<PublicScholarDirectory>(`/catalog/scholars/${query.size ? `?${query}` : ""}`);
}
// Vinext invokes metadata and page renderers separately. Their shared
// incoming Headers object belongs to this request, including its reader.
const readsByRequest = new WeakMap<Headers, Map<string, Promise<PublicScholarDetail | null>>>();
async function readScholar(slug: string, path: string) {
  for (let attempt = 0; ; attempt++) {
    try {
      return await serverRequest<PublicScholarDetail>(path, { forwardSession: true });
    } catch (error) {
      if (error instanceof ServerApiError && error.status === 404) return null;
      const cause = error instanceof TypeError ? error.cause as { code?: string } | undefined : undefined;
      const status = error instanceof ServerApiError ? error.status : undefined;
      const transient = status === 502 || status === 503 || status === 504 ||
        ["ECONNRESET", "EPIPE", "UND_ERR_SOCKET"].includes(cause?.code || "");
      // Record the public page and failure class only. Cookies and search
      // parameters are private. Never retry a denial or a rate limit.
      console.warn("STL scholar read", { slug, status, cause: cause?.code || (error instanceof Error ? error.name : "unknown"), attempt: attempt + 1 });
      if (attempt || !transient) throw error;
    }
  }
}

export async function loadPublicScholar(slug: string, section: ScholarSection = "overview", params: ScholarSearchParams = {}) {
  const query = scholarQuery(params, { section });
  query.delete("view");
  query.delete("layout");
  const path = `/catalog/scholars/${encodeURIComponent(slug)}/?${query}`;
  const incoming = await headers();
  let reads = readsByRequest.get(incoming);
  if (!reads) {
    reads = new Map();
    readsByRequest.set(incoming, reads);
  }
  let result = reads.get(path);
  if (!result) {
    result = readScholar(slug, path);
    reads.set(path, result);
  }
  return result;
}
