"use client";

import { useEffect, useRef, useState } from "react";
import { ExternalLink, Search } from "lucide-react";
import { apiRequest } from "@/lib/api";
import { withPrivateOwner } from "@/lib/api/private-owner";
import { theorySearchTerms } from "./curation-next-field";
import styles from "./curation-sidebar.module.css";
import { compareEdition, doubanEdition } from "./intelligent-state";
import { materialSourceHref } from "./material-assistant";

type Hit = {url:string;title:string;snippet:string;fields?:Record<string,string>};
const fieldLabels:Record<string,string> = {title:"书名",authors:"作者",translators:"译者",publisher:"出版社",publication_date:"出版时间",isbn:"ISBN",edition:"版次",book_number:"统一书号",entry_name:"词条名"};
type Response = {owner_id:string;edition_id:string|null;results:Hit[];entry_url?:string;state?:string;message?:string};
export function CurationWebSearch({owner,editionId,token,title,abstract,context,step}:{
  owner:string;editionId:string|null;token:string|null;title:string;abstract:string;context:Record<string,unknown>;step:string;
}) {
  const douban=doubanEdition({...context,title});
  const theoryStep = step === "knowledge" || step === "curation";
  const isbn = douban?.isbn??String(context.isbn13 || context.isbn10 || context.isbn || "").trim();
  const [pickedSource,setPickedSource] = useState("");
  const source = pickedSource || (theoryStep ? (/[\u3400-\u9fff]/.test(theorySearchTerms(context)[0] || title) ? "wikidata" : "stanford") : step === "contributors" ? "wikidata" : context.document_type === "book" || isbn ? "douban" : "web");
  const terms = theorySearchTerms(context);
  const automaticQuery = source === "douban" ? (isbn || title) : step === "contributors" && source !== "web" ? (Array.isArray(context.authors) ? String(context.authors.find(Boolean) || "") : "") : theoryStep ? (terms[0] || title) : title;
  const [query,setQuery]=useState(automaticQuery);
  const [edited,setEdited]=useState(false);
  const [hits,setHits]=useState<Hit[]>([]);
  const [message,setMessage]=useState("");
  const [entryUrl,setEntryUrl]=useState("");
  const [choosing,setChoosing]=useState(false);
  const [pending,setPending]=useState("");
  const request=useRef<AbortController|null>(null);
  const effective=edited?query:automaticQuery;
  const fingerprint=JSON.stringify([owner,editionId,step,source,effective,context.title,context.authors,context.translators,
    context.document_type,isbn,context.doi,context.publisher,context.publication_year,
    context.publication_date,context.version_label,context.language,context.theories,context.topics]);
  const [receivedFor,setReceivedFor]=useState("");
  const currentHits=receivedFor===fingerprint?hits:[];
  const currentMessage=receivedFor===fingerprint?message:"";
  const differences=source==="douban"&&currentHits[0]?.fields?compareEdition({...context,title},currentHits[0].fields):undefined;
  const busy=pending===fingerprint;
  useEffect(()=>()=>request.current?.abort(),[fingerprint]);
  async function search() {
    if (busy || effective.trim().length<2) return;
    request.current?.abort();
    const active=new AbortController();request.current=active;
    setPending(fingerprint);setHits([]);setMessage("");setEntryUrl("");setChoosing(false);
    try {
      const data=await withPrivateOwner(owner,()=>apiRequest<Response>("/catalog/admin/curation/web-search/",{
        method:"POST",cache:"no-store",signal:active.signal,headers:{"X-Editor-Owner":owner},
        body:JSON.stringify({edition_id:editionId,query:effective.trim(),source}),
      },token,false),active.signal);
      if (active.signal.aborted) return;
      if (data.owner_id!==owner || data.edition_id!==editionId) throw Error("无法核对来源所属的版本。");
      const rows=data.results.filter(row=>/^https?:\/\//i.test(row.url) && materialSourceHref(row.url));
      setReceivedFor(fingerprint);setHits(rows);
      setEntryUrl(data.entry_url && materialSourceHref(data.entry_url) ? data.entry_url : "");
      setChoosing(data.state==="choose_entry");
      if (data.message) {setMessage(data.message);return;}
      if (data.state==="matched") {setMessage("已读到这个条目的资料。");return;}
      setMessage(rows.length?`找到 ${rows.length} 个网页。打开来源，核对书名和版本。`:source === "web" ? "没有找到网页。可换个检索词再查。" : "这个来源没有匹配结果。可换用另一个来源，或修改检索词。");
    } catch(error) {
      if(!active.signal.aborted){setReceivedFor(fingerprint);setMessage(error instanceof Error?error.message:"网页检索暂时不可用。");}
    } finally {if(request.current===active)setPending("");}
  }
  return <section className={styles.webSearch} aria-label="查网页，核对这份书目">
    <label>网页来源<select data-stl-select value={source} onChange={event=>{setPickedSource(event.target.value);setEdited(false);}}>
      <option value="douban">豆瓣读书 · 指定版本</option><option value="baidu">百度百科 · 指定词条</option><option value="wikidata">Wikidata · 人名与概念</option><option value="stanford">斯坦福哲学百科 · 英文词条</option><option value="pku_sociology">北京大学社会学系</option><option value="web">其他公开网页</option>
    </select></label>
    {source === "douban" && <p>输入 ISBN 或粘贴豆瓣读书条目链接。{douban&&<a href={douban.url} target="_blank" rel="noreferrer">{douban.label} <ExternalLink size={12}/></a>}</p>}
    {source === "baidu" && <p>输入一个人名、流派名或概念，也可以粘贴具体词条链接。</p>}
    {source === "wikidata" && <p>可核对姓名、别名与同名条目。判断流派归属时，请回到原文。</p>}
    {theoryStep && terms.length>0 && <div className={styles.fields}>{terms.map(term=><button type="button" key={term} onClick={()=>{setQuery(term);setEdited(true);}}>{term}</button>)}</div>}
    <label>用什么词查？<input type="search" value={effective} maxLength={300} onChange={event=>{setEdited(true);setQuery(event.target.value);}}/></label>
    <button type="button" disabled={busy || effective.trim().length<2} onClick={()=>void search()}><Search size={14}/>{busy?"正在检索…":"检索网页"}</button>
    {abstract && <details data-disclosure="collection"><summary>查看已填的简介</summary><p>{abstract}</p></details>}
    <div role="status" aria-live="polite" className={styles.searchStatus} data-pending={busy || undefined}>{busy ? "正在查询所选来源…" : currentMessage}</div>
    {receivedFor===fingerprint && entryUrl && currentHits.length===0 && <a href={entryUrl} target="_blank" rel="noreferrer">打开来源核对</a>}
    {differences&&<article><strong>{differences.message}</strong>
      {differences.rows.map(r=><p key={r.label}>{r.label}　{r.local?"已填“"+r.local+"”":"尚未填写"}，豆瓣显示“{r.source}”</p>)}
    </article>}
    {currentHits.length>0 && <ol aria-label="来源记录">{currentHits.map((hit,i)=><li key={hit.url+i}><small>{new URL(hit.url).hostname}</small><a href={hit.url} target="_blank" rel="noreferrer">{hit.title} <ExternalLink size={12}/></a>{hit.snippet && <p>{hit.snippet}</p>}{hit.fields && <dl>{Object.entries(hit.fields).map(([key,value])=><div key={key}><dt>{fieldLabels[key]||key}</dt><dd>{value}</dd></div>)}</dl>}
      {choosing && <button type="button" onClick={()=>{setQuery(hit.url);setEdited(true);}}>选择这条书目</button>}</li>)}</ol>}
  </section>;
}
