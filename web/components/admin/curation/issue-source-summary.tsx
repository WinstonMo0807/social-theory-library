"use client";
import { BookNote, BookReference } from "@/components/book-reference";
import { bookReferenceParts } from "@/lib/book-reference";
import { SourceParagraphs } from "@/components/public/issue-reading";
import ui from "./issue-canvas.module.css";

import { BookOpen, FileText, Heading, Image, Lightbulb, Link, Quote, Route, Scale, Text, UserRound, Waypoints } from "lucide-react";
import type { IssueBlock, IssueResolvedSource } from "@/lib/api/recommendation-issues.types";
import { EditorialImage } from "@/components/public/editorial-directory";
import { safeEditorialLink } from "@/components/public/issue-prose";
import styles from "./issue-editor.module.css";

const icons = {paragraph:Text,heading:Heading,quote:Quote,link:Link,image:Image,evidence:BookOpen,span:BookOpen,work:BookOpen,edition:BookOpen,person:UserRound,concept:Lightbulb,node:Lightbulb,timeline:Waypoints,reading_path:Route,analysis:FileText,comparison:Scale};
export function IssueSourceThumbnail({kind,src="",className=""}:{kind:IssueBlock["type"]|IssueResolvedSource["type"];src?:string;className?:string}) {
  const Icon=icons[kind];
  return <span className={`${styles.sourceThumbnail} ${className}`} aria-hidden="true">{src?<EditorialImage key={src} src={src} portrait={kind==="person"}/>:<Icon size={22} strokeWidth={1.3}/>}</span>;
}

export function IssueSourceSummary({source}:{source:IssueResolvedSource}) {
  const book=["span","work","edition"].includes(source.type);
  const version=[source.edition_label,source.publisher,source.publication_year].filter(Boolean).map(String);
  const href=[source.reader_url,source.work_url,source.href].find(value=>value&&safeEditorialLink(value));
  const {author, ordinal, heading, pageNumber, pageSource} = bookReferenceParts(source);
  const section = source.section?.trim();
  const action = href ? <a href={href} target="_blank" rel="noopener noreferrer">{source.reader_url===href?"查看原文":"查看资料"} ↗</a>
    : source.edit_url?.startsWith("/admin/") ? <a href={source.edit_url} target="_blank" rel="noopener">查看处理状态 ↗</a> : null;
  return <section className={ui.summary} aria-label={`来源信息：${source.title}`}>
    {source.text?<blockquote className={ui.excerpt}><SourceParagraphs text={source.text}/></blockquote>:null}
    {book ? <BookNote action={action}><BookReference source={source}/></BookNote>
      : <div className={ui.note}><strong>{source.title}</strong>{action}</div>}
    <div className={ui.record}>
      {source.image_url?<IssueSourceThumbnail kind={source.type} src={source.image_url} className={styles.sourceCover}/>:null}
      <dl>
        {book?<>{!author?<div><dt>作者</dt><dd>未注明</dd></div>:null}<div><dt>版本</dt><dd>{[...new Set(version)].join(" · ")||"未注明"}</dd></div></>:null}
        {source.page_start&&(!book||(pageNumber&&!pageSource))?<div><dt>PDF 页</dt><dd>{source.page_start}</dd></div>:null}
        {!book&&pageNumber&&!pageSource?<div><dt>书页</dt><dd>{pageNumber}</dd></div>:null}
        {section && !ordinal && !heading && !/^\d+$|\.pdg$/i.test(section)?<div><dt>原文位置</dt><dd>{section}</dd></div>:null}
        {source.summary&&!book?<div><dt>资料说明</dt><dd>{source.summary}</dd></div>:null}
      </dl>
    </div>
  </section>;
}
