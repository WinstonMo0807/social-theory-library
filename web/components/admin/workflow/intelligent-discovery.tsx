"use client";

import {useEffect,useState} from "react";
import {post} from "./intelligent-client";
import {safeLink} from "./intelligent-state";
import css from "./intelligent-desk.module.css";

type Source={source:string;kind?:string;title:string;url:string;author?:string;license?:string;
  publication?:string;year?:string;venue?:string;link?:string;pin?:string;doi?:string};
type Reading=Source&{ref:string;picked:boolean;excerpt?:string};
type Answer={raw?:string;review?:string[];notice?:string;indices?:number[];receipt?:string};
type Citation={title:string;url:string;doi:string;page:string;year:string};
type Findings={cursor:string;steps:{label:string;terms:string[]}[];facts:Source[];leads:Source[];
  notes:string[];review?:string[];summary?:string;options?:string;check?:string;materials?:Source[];raw?:string;receipt?:string;
  can_deepen?:boolean;
  scope?:{terms:{terms:string[];contrast:string[]};coverage:{doi:string;title:string;author:string;sections?:number;paragraphs?:number;pages?:number;readable?:number}[]};
  can_revise?:boolean;revision?:Answer;can_verify?:boolean;previous_revision?:Answer;
  verification?:{receipt?:string;accepted?:boolean;candidate?:Answer;notice?:string};
  bibliography?:{book?:{title:string;year:string;url:string;publisher:string;chapters:Citation[]}|null;
    reviews:(Citation&{kind:string;venue:string;author:string;confirmed?:string})[]};
  followup?:{question:string;wide?:boolean;passages:{title:string;pin:string;index?:number;link:string;author?:string;year?:string;doi?:string;publication?:string;license?:string}[]};
  readings?:Reading[];plan_raw?:string;plan:{names?:string[];research?:string[];local?:string[]};
  local?:{chapters?:{title:string;url:string;page:number;printed?:string;edition:string}[];records:{type:string;label:string;url:string}[];pages:{title:string;page:number;url:string;excerpt?:string;term?:string;printed?:string;edition?:string}[]}};
const phases=[["discover","核对书名和研究线索"],["research","查论文、书评和参考文献"],["synthesize","整理材料，对照本馆"]];

function license(value?:string){
  if(!value)return "";
  const tag=value.match(/^https:\/\/creativecommons\.org\/licenses\/by\/(\d\.0)\/?$/);
  return tag?"CC BY "+tag[1]:value.toLowerCase()==="cc by"?"CC BY":value;
}

function Reference({row,index}:{row:Source;index?:number}){
  return <article>{index!==undefined?"["+String(index+1)+"] ":""}
    <a href={safeLink(row.url)} target="_blank" rel="noreferrer">{row.source}{row.kind?" · "+row.kind:""}</a>
    {row.publication&&<p>{row.publication}</p>}
    <p>{row.title}</p>{row.author&&<small>{[row.author,row.year,row.venue,license(row.license)].filter(Boolean).join(" · ")}</small>}
    {row.pin&&<a href={safeLink(row.link)} target="_blank" rel="noreferrer">{row.pin}</a>}</article>;
}

export function Discovery({owner,body,ticket}:{owner:string;body:string;ticket?:string}){
  const [data,show]=useState<Findings>();
  const [notice,say]=useState("");
  useEffect(()=>{
    const ctrl=new AbortController();
    const clock=window.setTimeout(async()=>{
      if(document.hidden)return;
      let cursor:string|undefined;
      let revising=false,verifying=false;
      try{
        const input=JSON.parse(body);
        let proof=ticket;
        if(!proof){
          say("正在查找其他公开资料…");
          const initial=await post<{ticket:string;notice:string}>(owner,{...input,stage:"find"},ctrl.signal);
          proof=initial.ticket;
          if(!proof){if(!ctrl.signal.aborted)say(initial.notice);return;}
        }
        for(const [stage,label] of phases){
          if(ctrl.signal.aborted)return;
          say(label+"…");
          let next=await post<Findings>(owner,{...input,ticket:proof,stage,cursor},ctrl.signal);
          if(ctrl.signal.aborted)return;
          cursor=next.cursor;show(next);
          if(stage==="synthesize"&&next.can_deepen){
            say("正在按待查问题追查其他章节和论文…");
            next=await post<Findings>(owner,{...input,ticket:proof,stage:"deepen",cursor},ctrl.signal);
            if(ctrl.signal.aborted)return;
            cursor=next.cursor;show(next);
          }
          if(stage==="synthesize"&&next.can_revise&&next.followup){
            revising=true;
            say("已找到补充材料，正在复核初答…");
            const result=await post<Findings>(owner,{...input,ticket:proof,stage:"revise",cursor},ctrl.signal);
            if(ctrl.signal.aborted)return;
            show(result);
            if(result.can_verify){
              verifying=true;
              say("正在逐篇核对作者和引文…");
              const checked=await post<Findings>(owner,{...input,ticket:proof,stage:"verify",cursor:result.cursor},ctrl.signal);
              if(ctrl.signal.aborted)return;
              show(checked);
            }
          }
        }
        say("");
      }catch{
        if(!ctrl.signal.aborted)say(verifying?"署名核对暂时中断。请对照原文查看已有回答。":revising?"这次没能完成修订，初答和补查原文仍可查看。":"扩展检索暂时中断，已查到的资料仍可查看。");
      }
    },600);
    return ()=>{window.clearTimeout(clock);ctrl.abort();};
  },[owner,body,ticket]);
  if(!data)return notice?<small role="status">{notice}</small>:null;
  const used=data.materials||data.facts;
  const revision=data.revision;
  const updated=revision?.raw;
  const parent=data.followup?.passages[0]?.index;
  const article=parent?used[parent-1]:undefined;
  const passages=data.followup?.passages||[];
  const sources=[...new Set(passages.map(part=>part.doi).filter(Boolean))];
  const caution=updated?revision.review:data.review;
  const readings=data.readings||[];
  const located=readings.filter(r=>r.pin);
  const numbered=[...(data.materials||[]),...(updated?passages:[])];
  const sent=located.filter(r=>r.doi&&numbered.some(m=>m.doi===r.doi));
  const checked=data.verification;
  const atlas=data.bibliography;
  const book=atlas?.book;
  const reviews=atlas?.reviews||[];
  const formal=reviews.filter(item=>item.kind==="书评");
  const earlier=data.previous_revision||checked?.candidate;
  const remaining=data.facts.filter(r=>!used.some(f=>f.url===r.url&&f.title===r.title));
  const catalog=data.local;
  const names=data.plan.names||[],terms=data.plan.research||[];
  const note=data.notes.find(n=>n.includes("年份不同"));
  const hits=(catalog?.records.length||0)+(catalog?.pages.length||0);
  return <div className={css.discovery}>
    {notice&&<small role="status">{notice}</small>}
    {note&&<small className={css.caution}>{note}</small>}
    {revision?.notice&&<small>{revision.notice} 已保留初答。</small>}
    {checked?.notice&&<small className={css.caution}>{checked.notice}</small>}
    {!!caution?.length&&<small className={css.caution}>{caution[0]}</small>}
    {updated&&<details data-disclosure="collection" className={css.followQuestion}>
      <summary>STL Intelligent{revision.review?.length?" · 待核对":""}</summary>
      {checked?.accepted&&<small>已对照摘录复核署名。学术判断仍请结合原文审阅。</small>}
      {!!revision.review?.length&&<small className={css.caution}>{revision.review[0]}</small>}
      {revision.review?.slice(1).map(n=><small key={n} className={css.caution}>{n}</small>)}
      <p className={css.entryOriginal}>{updated}</p>
    </details>}
    {!updated&&data.summary&&<><strong>学术编纂 · 供审阅</strong><p>{data.summary}</p></>}
    {!updated&&data.options&&<details data-disclosure="collection"><summary>比较策展方案</summary>
      {data.options.split("\n").filter(Boolean).map((line,i)=><p key={i}>{line}</p>)}
      {data.check&&<small>还需核对　{data.check}</small>}</details>}
    {data.followup&&data.followup.wide&&<details data-disclosure="collection" className={css.followQuestion}>
      <summary>补查原文 · {sources.length} 份文献，{passages.length} 处</summary>
      <p>{data.followup.question}</p>
      <small>{updated?"以下摘录已用于复核。":"以下摘录供你核对。"}同一篇文献的不同段落只算一份。</small>
      {sources.map(doi=>{
        const item=passages.find(p=>p.doi===doi)!;
        return <article key={doi}>
          <strong>{[item.author,item.year,license(item.license)].filter(Boolean).join(" · ")}</strong>
          <p>{item.publication}</p>
          {passages.map((part,i)=>part.doi===doi&&<div key={i}>
            <a href={safeLink(part.link)} target="_blank" rel="noreferrer">
              {revision?.indices?.[i]?"["+revision.indices[i]+"] ":""}{part.pin}
            </a>
            <p>{part.title}</p>
          </div>)}
        </article>;
      })}
    </details>}
    {data.followup&&!data.followup.wide&&passages.length>0&&<details data-disclosure="collection" className={css.followQuestion}>
      <summary>补查原文{revision?.indices?.map(n=>" ["+n+"]").join("")}</summary>
      <p>{data.followup.question}</p>
      {article&&<small>{[article.author,article.year,article.publication].filter(Boolean).join(" · ")}</small>}
      <small>{updated?"已用以下原文复核初答。":"可对照以下原文查看初答。"}摘自 [{parent}] 所在的同一段。</small>
      {data.followup.passages.map((part,i)=><article key={i}>
        <p>{revision?.indices?.[i]&&<strong>[{revision.indices[i]}] </strong>}{part.title}</p>
        <a href={safeLink(part.link)} title={part.pin} target="_blank" rel="noreferrer">在论文中查看</a>
      </article>)}
    </details>}
    {!!(book||reviews.length)&&<details data-disclosure="collection">
      <summary>{[formal.length?"书评题录 "+formal.length+" 篇":reviews.length?"评述线索 "+reviews.length+" 条":"",
        book?"原著章节 "+book.chapters.length+" 处":""].filter(Boolean).join(" · ")}</summary>
      <small>这些题录和页码帮助定位原文，不能用来判断作者的观点。</small>
      {book&&<>
        <a href={safeLink(book.url)} target="_blank" rel="noreferrer">{book.title}</a>
        <small>{book.publisher} · {book.year} · 原版页码与中译本不同</small>
        {book.chapters.map(part=><p key={part.doi}><a href={safeLink(part.url)} target="_blank" rel="noreferrer">
          {part.page}　{part.title}</a></p>)}
      </>}
      {reviews.map((r,i)=><article key={r.doi}>
        {i===formal.length&&<strong>其他评述与待查线索</strong>}
        <a href={safeLink(r.url)} target="_blank" rel="noreferrer">{r.author}（{r.year}） · {r.venue}</a>
        <small>{r.kind} · 第 {r.page} 页{r.confirmed?" · 出版社标注为 "+r.confirmed:r.kind==="书评"?" · 题名标明书评":""}</small>
        <p>{r.title}</p>
      </article>)}
    </details>}
    {readings.length>0&&<details data-disclosure="collection">
      <summary>论文、访谈与书评 · {located.length} 份可查阅</summary>
      <small>追查 {readings.length} 条线索，{sent.length} 份材料的摘录用于回答。同一篇只计一次。</small>
      {[...located,...readings.filter(r=>!r.pin)].map(r=><article key={r.ref}>
        <small>{r.ref} · {r.picked?"优先查阅":"补查"} · {r.kind}</small>
        <a href={safeLink(r.url)} target="_blank" rel="noreferrer">{r.title}</a>
        <small>{[r.author,r.year,r.venue].filter(Boolean).join(" · ")}</small>
        {r.pin?<><a href={safeLink(r.link)} target="_blank" rel="noreferrer">{r.pin}</a>
          <small>{sent.includes(r)?"回答依据 "+numbered.flatMap((m,i)=>m.doi===r.doi?["["+(i+1)+"]"]:[]).join(""):r.excerpt?"已核对，未用于回答":"只提供原文链接，未将正文发给云端模型"}{r.license?" · "+license(r.license):""}</small>{used.map((m,i)=>m.doi===r.doi&&<p key={i}>
            <a href={safeLink(m.link)} target="_blank" rel="noreferrer">[{i+1}]</a>{" "}{m.title}</p>)}</>:<small>仅查到题录，未用于回答。</small>}
      </article>)}
    </details>}
    {!!(hits||catalog?.chapters?.length)&&catalog&&<details data-disclosure="collection"><summary>对照本馆原文{catalog.chapters?.length?" · "+catalog.chapters.length+" 个章首":""}</summary>
      {!!catalog.chapters?.length&&<>
        <small>{catalog.chapters[0].edition} · 按本馆版本定位，原文不发送给云端模型。</small>
        {catalog.chapters.map(ch=><p key={ch.url}><a href={safeLink(ch.url)} target="_blank" rel="noreferrer">
          {ch.title} · PDF 第 {ch.page} 页</a></p>)}
      </>}
      {catalog.records.map(r=><p key={r.url}><a href={/^\/admin\/[a-z0-9/-]+$/.test(r.url)?r.url:undefined} target="_blank" rel="noreferrer">{r.type} · {r.label}</a></p>)}
      {catalog.pages.map(r=><article key={r.url}>
        <a href={safeLink(r.url)} target="_blank" rel="noreferrer">{r.term||r.title} · PDF 第 {r.page} 页{r.printed?"（书页 "+r.printed+"）":""}</a>
        {r.excerpt&&<><small>{r.title} · {r.edition} · 只在本馆查阅</small><p>{r.excerpt}</p></>}
      </article>)}
      <small>按检索词匹配。请先看原文，再判断学术关系。</small>
    </details>}
    <details data-disclosure="collection"><summary>检索过程与来源 · {data.leads.length} 条待查线索</summary>
      {data.materials&&<small>编号对应 云端模型实际收到的摘录，同一篇文献可以有多个编号。</small>}
      {data.scope&&<>
        <strong>全文检索范围</strong>
        <small>书库在本机检索可读取的正文，只把命中的摘录发给云端模型。页数包含封面和参考文献，参考文献表不作论据。</small>
        {data.scope.coverage.map(r=><p key={r.doi}>{r.author} · {r.pages!==undefined?
          "可读 "+r.readable+" / "+r.pages+" 页":r.sections+" 节，"+r.paragraphs+" 段"}</p>)}
        {!data.scope.coverage.length&&<small>暂无可复核的全文。</small>}
      </>}
      {data.steps.map(r=><p key={r.label}>{r.label}　{r.terms.join("、")}</p>)}
      {!!(names.length+terms.length)&&<small>建议的检索词仅用于查找资料。</small>}
      {used.map((r,i)=><Reference key={r.url+i} row={r} index={i}/>)}
      {remaining.length>0&&<strong>其他核对资料</strong>}
      {remaining.map((r,i)=><Reference key={r.url+i} row={r}/>)}
      {!!data.leads.length&&<><strong>待查线索</strong><small>这些网页和论文还需核实，未作为编纂依据。</small>
        {data.leads.map(r=><Reference key={r.url} row={r}/>)}</>}
      {catalog&&!hits&&!catalog.chapters?.length&&<small>本次没有找到可对照的本馆记录。</small>}
      {data.notes.filter(n=>n!==note).map(n=><small key={n}>{n}</small>)}
      {data.receipt&&<small>本次编纂依据已留存 · {checked?.receipt||revision?.receipt||data.receipt}</small>}
      {data.plan_raw&&<details data-disclosure="collection"><summary>查看原始检索词</summary><p className={css.entryOriginal}>{data.plan_raw}</p></details>}
    </details>
    {earlier?.raw&&<details data-disclosure="collection">
      <summary>{checked?.accepted?"复核前的回答":"核对记录 · 未采用"}</summary>
      {earlier.review?.map(n=><small key={n} className={css.caution}>{n}</small>)}
      <p className={css.entryOriginal}>{earlier.raw}</p>
    </details>}
    {data.raw&&<details data-disclosure="collection"><summary>{updated?"最初的回答":"STL Intelligent"}</summary>{data.review?.map(n=><small key={n} className={css.caution}>{n}</small>)}<p className={css.entryOriginal}>{data.raw}</p></details>}
  </div>;
}
