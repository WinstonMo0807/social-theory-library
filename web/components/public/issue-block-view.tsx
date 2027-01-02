
import { BookNote, BookReference } from "@/components/book-reference";
import { bookReference } from "@/lib/book-reference";
import type { IssueBlock, IssueResolvedSource } from "@/lib/api/recommendation-issues.types";
import { CollectionLink } from "@/components/collection-link";
import { SharedCitationButton } from "@/components/shared-citation-overlay";
import { EditorialSource } from "./editorial-source";
import { EditorialImage } from "./editorial-directory";
import { IssueInline } from "./issue-prose";
import { IssueParagraphs, QuotedPassage, SourceParagraphs } from "./issue-reading";
import reading from "./issue-reading.module.css";
import styles from "./editorial.module.css";

function SourceLink({ source }: { source: IssueResolvedSource }) {
  const label = source.type === "span" || source.page_start || source.printed_label
    ? <BookReference source={source} /> : source.title;
  if (source.type === "span" || source.edition_id || source.href) return <EditorialSource source={source}>{label}</EditorialSource>;
  const href = source.reader_url || source.work_url || "";
  if (!/^\/(reader|works)\//.test(href) || /[\\\u0000-\u001f]/.test(href)) return <span>{label}</span>;
  return <CollectionLink href={href}>{label}</CollectionLink>;
}

/** Multiple spans on one page still open independently. Print the common credit once. */
function CellSources({ sources }: { sources: IssueResolvedSource[] }) {
  if (!sources.length) return <small>此维度尚缺原文依据。</small>;
  const first = sources[0], labels = sources.map(bookReference);
  const common = sources.length > 1 && first.asset_id && first.document_revision_id && labels[0].chapter &&
    sources.every((source, i) => source.type === "span" && source.asset_id === first.asset_id &&
      source.document_revision_id === first.document_revision_id && labels[i].book === labels[0].book &&
      labels[i].chapter === labels[0].chapter && labels[i].page);
  if (!common) return <>{sources.map(source => <p key={source.id} className={reading.compactSource}><SourceLink source={source} /></p>)}</>;
  const samePage = sources.every(s => s.page_start === first.page_start);
  return <p className={reading.compactSource}>
    <BookReference source={first} hidePage={!samePage} />
    <span className={reading.locators}>{sources.map((source, i) =>
      <EditorialSource key={source.id} source={source}>
        {samePage ? "引文" + (i + 1) : labels[i].page}
      </EditorialSource>)}</span>
  </p>;
}

/** The same published-source payload renders in the editor preview and public article. */
export function IssueBlockView({ block, credit }: { block: IssueBlock; credit?: boolean }) {
  if (block.type === "image") return <figure className={styles.inlineImage}><EditorialImage key={block.image_url} src={block.image_url || ""} className={styles.articleImage} retry /><figcaption><strong><IssueInline block={block}/></strong><p>{block.alt_text}</p>{block.source ? <cite>{block.source}</cite> : null}</figcaption></figure>;
  if (block.source_status === "unavailable") return <p>本段来源当前不可访问，原文与定位暂不展示。</p>;
  const sources = block.resolved_sources || [];
  if (block.type === "heading" || (block.type === "analysis" && block.style === "heading")) {
    const Heading=block.heading_level===3?"h5":block.heading_level===2?"h4":"h3";
    return <Heading><IssueInline block={block}/></Heading>;
  }
  if (block.type === "quote") return <QuotedPassage block={block} />;
  if (block.type === "link" && credit) return <p><a href={block.url} rel="noopener noreferrer"><IssueInline block={block}/></a></p>;
  if (block.type === "evidence") {
    const source = sources[0];
    return <div>
      {source?.text ? <blockquote className={reading.excerpt}>
        <SourceParagraphs text={source.text} />
        <BookNote action={source.type === "span" ? <SharedCitationButton
          reference={{ evidence_span_id: source.id }} selectedText={source.text} /> : null}>
          <SourceLink source={source} />
        </BookNote>
      </blockquote> : <p>原文尚未核实。</p>}
      {block.text ? <IssueParagraphs block={block} /> : null}
    </div>;
  }
  if (block.type === "comparison") return <div>{block.text ? <IssueParagraphs block={block} credit={credit} /> : null}<table><caption>不同作者的论述与原文依据</caption><thead><tr><th scope="col">作者</th>{block.dimensions?.map(dimension => <th scope="col" key={dimension}>{dimension}</th>)}</tr></thead><tbody>{block.rows?.map(row => <tr key={row.person_id}><th scope="row">{sources.find(source => source.type === "person" && source.id === row.person_id)?.title || "作者身份待核对"}</th>{block.dimensions?.map(dimension => {
    const cell = row.cells.find(candidate => candidate.dimension === dimension);
    const references = cell?.evidence.map(reference => sources.find(source => source.type === reference.type && source.id === reference.id)).filter((source): source is IssueResolvedSource => Boolean(source)) || [];
    return <td key={dimension}><p>{cell?.text}</p><CellSources sources={references} /></td>;
  })}</tr>)}</tbody></table></div>;
  if (!sources.length) return <IssueParagraphs block={block} credit={credit} />;
  return <div><IssueParagraphs block={block} credit={credit} /><p>{block.type === "analysis" ? "策划说明所依据的材料：" : "关联馆藏："}{sources.map((source, index) => <span key={`${source.type}:${source.id}:${index}`}>{index ? "、" : ""}<SourceLink source={source} /></span>)}</p></div>;
}
