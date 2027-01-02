import type { ReactNode } from "react";
import { bookReferenceParts, type BookSource } from "@/lib/book-reference";
import styles from "./book-reference.module.css";

/** A source under a passage, distinct from compact locators in tables and pickers. */
export function BookNote({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return <span className={styles.frame} data-book-note="">
    <cite className={styles.credit}>{children}</cite>
    {action ? <span className={styles.action}>{action}</span> : null}
  </span>;
}

export function BookReference({ source, locatorOnly = false, hidePage = false }: { source: BookSource; locatorOnly?: boolean; hidePage?: boolean }) {
  const {author, bookTitle, ordinal, heading, pageSource, pageNumber} = bookReferenceParts(source);
  const showBook = !locatorOnly && (author || bookTitle);
  const showPage = !hidePage && pageNumber;
  if (!showBook && !ordinal && !heading && !showPage) return null;
  return <span className={styles.note}>
    {showBook ? <span className={styles.book}>
      {author && <span className={styles.author} data-book-author="">{author}</span>}
      {bookTitle && <span className={styles.title} data-book-title="">{bookTitle}</span>}
    </span> : null}
    {ordinal || heading ? <span className={styles.chapter} data-book-chapter="">
      {ordinal && <span className={styles.ordinal}>{ordinal}</span>}
      {heading && <span className={styles.heading}>{heading}</span>}
    </span> : null}
    {showPage ? <span className={styles.page} data-book-page="" data-wide-page={(pageNumber.length + pageSource.length > 6) || undefined}>{pageSource}第<span className={styles.number}>{pageNumber}</span>页</span> : null}
  </span>;
}

export function ClaimReference({ evidence }: { evidence: {
  source: BookSource; locator: { section?: string; page: number; printed_page_label?: string | null }; reader_url?: string;
} }) {
  return <BookNote><BookReference source={{ ...evidence.source, reader_url: evidence.reader_url,
    section: evidence.locator.section || evidence.source.section, page_start: evidence.locator.page, printed_label: evidence.locator.printed_page_label }} /></BookNote>;
}
