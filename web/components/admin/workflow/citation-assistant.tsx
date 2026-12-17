"use client";

import {useLayoutEffect, useMemo, useRef, useState} from "react";
import type {IssueBlock} from "@/lib/api/recommendation-issues.types";
import {batch,canAttach,citations,withReference,type Check,type Inspect,type Located,type Finding} from "./citation-check";
import css from "./intelligent-desk.module.css";

const reasons = {
  indirect:"这里有转引。请先核实你实际读到的文献，再追查原出处。",
  unclear:"这一句的书名和引文无法一一对应。请在原段确认出处。",
  incomplete:"这条引文不完整或过长。请在选材中核对原页。",
  missing:"没找到题名完全相同的公开版本。请核对书名或另选版本。",
  editions:"找到多个公开版本。请按手头的书核对版次。",
  title_only:"只提到了书名。可作为选读线索，不能据此认定原话。",
  fragment:"引文太短或有省略。请核对完整原句。",
  repeated:"原句出现了不止一次。请核对具体页码。",
  unlocated:"没在当前版本的可查原文中找到这句话。可核对标点、译本或原页。",
};
type Props={blocks:IssueBlock[];version:string;inspect:Inspect;focus:(id:string)=>void;
  change:(id:string,previous:IssueBlock,next:IssueBlock)=>void;disabled?:boolean};
type Undo={id:string;before:IssueBlock;after:IssueBlock};
export function CitationAssistant(props:Props){
  const {blocks,version}=props;
  const all=useMemo(()=>citations(blocks),[blocks]);
  const [start,setOffset]=useState(0);
  const offset=start<all.length?start:0;
  const items=all.slice(offset,offset+8);
  const key=JSON.stringify([version,offset,items.map(i=>[blocks[i.block]?.id,i])]);
  return <CitationBatch key={key} {...props} all={all} offset={offset} setOffset={setOffset}/>;
}

function CitationBatch({blocks,inspect,focus,change,disabled,all,offset,setOffset}:Props&{
  all:Finding[];offset:number;setOffset:(n:number)=>void;
}){
  const [index,setIndex]=useState(0);
  const [undo,setUndo]=useState<Undo|null>(null);
  const [reply,setReply]=useState<Check|null>(null);
  const [error,setError]=useState(""),[busy,setBusy]=useState(false);
  const active=useRef<AbortController|null>(null);
  const items=all.slice(offset,offset+8);
  const {queries,indices}=batch(items);
  useLayoutEffect(()=>()=>{active.current?.abort();active.current=null;},[]);
  const current=useRef({blocks,change,disabled});
  useLayoutEffect(()=>{current.current={blocks,change,disabled};});
  const item=items[index], block=item&&blocks[item.block];
  const result=reply?.results[indices[index]];
  const hit=result?.state==="found"?result:undefined;
  const reason=item?.caution||(result&&result.state!=="found"?result.state:"");
  const attached=hit&&block?.references?.some(r=>r.type==="span"&&r.id===hit.target.id&&r.document_revision_id===hit.target.document_revision_id);
  const reversible=undo&&blocks.find(b=>b.id===undo.id)===undo.after;
  const found=items.filter((_,i)=>reply?.results[indices[i]]?.state==="found").length;
  async function run(confirm?:Located){
    if(active.current||disabled)return;
    const ctrl=new AbortController();
    active.current=ctrl;setBusy(true);setError("");
    try{
      const next=queries.length?await inspect(queries,ctrl.signal,confirm?reply?.fingerprint:undefined):{results:[],fingerprint:""};
      if(ctrl.signal.aborted)return;
      if(next.results.length!==queries.length||queries.length&&!next.fingerprint)throw new Error();
      if(confirm){
        const fresh=next.results[indices[index]], now=current.current;
        if(!block.id||now.disabled||now.blocks[item.block]!==block||fresh?.state!=="found"||
          next.fingerprint!==reply?.fingerprint||fresh.target.id!==confirm.target.id)throw new Error();
        const after=withReference(block,item,fresh);
        now.change(block.id,block,after);setUndo({id:block.id,before:block,after});
      }else{
        setIndex(0);setReply(next);
      }
    }catch{
      if(!ctrl.signal.aborted){setReply(null);setError(confirm?"原文、草稿或权限可能有变化。请重新核对，原段未改。":"还没查到结果。请确认文章版本和访问权限，再试一次。");}
    }finally{if(active.current===ctrl){active.current=null;setBusy(false);}}
  }
  if(!item)return null;
  return <div className={css.trace} aria-label="核对文中出处">
    {!reply?<><strong>文中有 {all.length} 处可核对</strong>
      <p>只查馆内书名和引文，不发送给云端模型。</p>
      <button className={css.primary} type="button" disabled={busy||disabled} onClick={()=>void run()}>
        {busy?"正在核对…":all.length>8?"核对第 "+(offset+1)+" 至 "+(offset+items.length)+" 处":"核对文中出处"}</button></>:
      <>
        <div className={css.actions}>
          <strong>找到 {found} 处原文</strong><small>另有 {items.length-found} 处待查</small>
          <button type="button" disabled={busy} onClick={()=>setReply(null)}>收起</button>
        </div>
        <article data-review={!hit}>
          <small>第 {item.block+1} 段 · {item.title?"《"+item.title+"》":"未标明书名"}</small>
          {hit?<><p>{hit.source.edition_label} · PDF 第 {hit.source.page_start} 页{hit.source.printed_label?" · 书页 "+hit.source.printed_label:""}</p>
            <blockquote>{hit.source.before}<mark>{hit.source.text}</mark>{hit.source.after}</blockquote>
            <p>请核对说话者和上下文。关联后可从这段查看出处。</p>
            {/^\/reader\/[a-z0-9-]+\?/i.test(hit.source.reader_url)&&<a target="_blank" rel="noreferrer" href={hit.source.reader_url}>打开原页</a>}
          </>:<>{item.quote&&<blockquote>“{item.quote.slice(0,100)}{item.quote.length>100?"…":""}”</blockquote>}<p>{reason&&reasons[reason]}</p></>}
          {block.id&&<button type="button" onClick={()=>focus(block.id!)}>定位到第 {item.block+1} 段</button>}
        </article>
        {hit&&(attached?<p role="status">已关联到这一段，正文未改。</p>:canAttach(block,hit)?
          <button type="button" className={css.primary} disabled={busy||disabled} onClick={()=>void run(hit)}>
            {busy?"正在复核版本…":"把出处关联到第 "+(item.block+1)+" 段"}</button>:<p>请在原段手动核对已有来源。</p>)}
        {all.length>1&&<div className={css.actions}>
          <button type="button" disabled={busy||offset+index===0} onClick={()=>index?setIndex(index-1):setOffset(offset-8)}>{!index&&offset?"上一组":"上一处"}</button>
          <small>{offset+index+1} / {all.length}</small>
          <button type="button" disabled={busy||offset+index>=all.length-1}
            onClick={()=>index+1<items.length?setIndex(index+1):setOffset(offset+8)}>{index+1===items.length&&offset+items.length<all.length?"下一组":"下一处"}</button>
        </div>}
      </>}
    {error&&<p role="alert">{error}</p>}
    {reversible&&<button type="button" disabled={busy||disabled} onClick={()=>{change(undo.id,undo.after,undo.before);setUndo(null);}}>撤销刚才的关联</button>}
  </div>;
}
