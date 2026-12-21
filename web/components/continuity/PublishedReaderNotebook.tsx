"use client";

import { ReaderNotebook } from "../research/reader-notebook";
import { usePage } from "./use-page";

export function PublishedReaderNotebook() {
  const page = usePage();
  return page ? <ReaderNotebook key={page.id} assetId={page.id} /> : null;
}
