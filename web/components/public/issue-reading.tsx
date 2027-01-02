import { BookNote, BookReference } from "@/components/book-reference";
import { bookReference, readerPage } from "@/lib/book-reference";
import { formatSourceText } from "@/lib/source-text";
import type { IssueBlock } from "@/lib/api/recommendation-issues.types";
import { IssueInline, IssueProse } from "./issue-prose";
import styles from "./issue-reading.module.css";

/** Keep bibliography and illustration credit entries flush, including plain text entries. */
export function isIssueCredit(blocks: IssueBlock[], index: number) {
  if (!["paragraph", "link"].includes(blocks[index]?.type)) return false;
  for (let i = index - 1; i >= 0; i--) {
    const b = blocks[i];
    if (b.type === "heading" || b.type === "analysis" && b.style === "heading") {
      return /^(?:参考文献|参考书目|引用文献|资料来源|图版来源|图片来源|图注|注释)\s*$/.test(b.text.trim());
    }
  }
  return false;
}

export function IssueIntroduction({ text, className }: { text: string; className?: string }) {
  return <>{text.split(/\r?\n/).filter(line => line.trim()).map((line, index) =>
    <p className={[styles.paragraph, className].filter(Boolean).join(" ")} key={index}>{line.trim()}</p>)}</>;
}

// Split before rendering so that every paragraph starts a fresh two-em indent.
// Preserve UTF-16 mark positions even when a link crosses a paragraph break.
export function IssueParagraphs({ block, credit }: { block: IssueBlock; credit?: boolean }) {
  if (credit || block.text_style === "ordered" || block.text_style === "unordered") return <IssueProse block={block} />;
  const paragraphs = Array.from(block.text.matchAll(/[^\r\n]+/g)).map(match => {
    const line = match[0], start = match.index ?? 0;
    if (!line.trim()) return null;
    const content = <IssueInline block={block} from={start + line.length - line.trimStart().length} to={start + line.trimEnd().length} />;
    return <p className={styles.paragraph} key={start}>
      {block.type === "link" ? <a href={block.url} rel="noopener noreferrer">{content}</a> : content}
    </p>;
  });
  return block.text_style === "quote" && block.type !== "quote"
    ? <blockquote className={styles.excerpt}>{paragraphs}</blockquote> : <>{paragraphs}</>;
}

export function SourceParagraphs({ text }: { text: string }) {
  return <>{formatSourceText(text).split(/\n+/).map((paragraph, index) => {
    const credit = paragraph.startsWith("——");
    return <p key={index} className={credit ? styles.credit : styles.paragraph}>{paragraph}</p>;
  })}</>;
}

export function QuotedPassage({ block }: { block: IssueBlock }) {
  // Legacy quotations carry a reader link as a text mark. Leave other credits
  // and mixed-source quotations as the editor wrote them.
  const mark = block.text_marks?.find(m => m.kind === "link" && m.start === 0 && m.end === block.text.length);
  const target = readerPage(mark?.href);
  const verified = target && bookReference(target).verified;
  return <blockquote className={styles.excerpt}>
    <IssueParagraphs block={block} />
    {verified || block.source ? <BookNote>
      {verified
        ? <a href={mark?.href} rel="noopener noreferrer"><BookReference source={target} /></a>
        : block.source}
    </BookNote> : null}
  </blockquote>;
}
