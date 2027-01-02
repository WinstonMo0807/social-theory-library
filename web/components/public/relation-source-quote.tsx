
import { BookReference } from "@/components/book-reference";
import { SourceText } from "@/components/source-text";
import type { components } from "@/lib/api/generated/schema";
import styles from "./relation-source-quote.module.css";

export function RelationSourceQuote({ material }: { material?: components["schemas"]["RelationAnchorMaterial"] | null }) {
  if (!material?.available || !material.public_eligible || !material.reader_href) return null;
  return <figure className={styles.quote}>
    <blockquote><SourceText text={(material.quote) || ""} /></blockquote>
    <figcaption><BookReference source={material} />
      <a href={material.reader_href}>阅读准确原文 ↗</a></figcaption>
  </figure>;
}
