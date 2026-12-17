"use client";

import {useEffect,useRef,useState} from "react";
import {ArrowUpRight} from "lucide-react";
import {subscribeToSessionChanges} from "@/lib/api";
import {post} from "./intelligent-client";
import {scholarLabels,scholarConflicts,type ScholarFacts,type ScholarFields,type ScholarKey} from "./guide-context";
import css from "./intelligent-references.module.css";

type Link={label:string;url:string};
type Reply={term:string;links:(Link&{text:string;kind:string;identity?:ScholarFacts;partial?:boolean})[];manual_links:Link[];notes:string[]};
const types={book:"题名、ISBN 或 DOI",person:"姓名",subject:"学术词"};
type Kind=keyof typeof types;

export function References({owner,initial,category,disabled,scholar,lookup}:{
  owner:string;initial?:string;category:Kind;disabled?:boolean;scholar?:ScholarFields;
  lookup?:{term:string;run:()=>void};
}){
  const [filled,setFilled]=useState<ScholarFacts>({});
  const changed=(Object.keys(filled) as ScholarKey[]).filter(k=>filled[k]!==scholar?.[k]);
  if(changed.length){
    const kept={...filled};
    for(const k of changed)delete kept[k];
    setFilled(kept);
  }
  const [term,setTerm]=useState(initial||""),[kind,setKind]=useState<Kind>(category);
  const [result,setResult]=useState<Reply>(),[notice,setNotice]=useState("");
  const [busy,setBusy]=useState(false);
  const active=useRef<AbortController|null>(null);
  function reset(){
    active.current?.abort();active.current=null;setFilled({});setResult(undefined);setNotice("");setBusy(false);
  }
  useEffect(()=>{
    const stop=subscribeToSessionChanges(()=>{reset();setTerm("");});
    return ()=>{active.current?.abort();stop();};
  },[owner]);
  async function search(){
    if(!term.trim()||busy||disabled)return;
    reset();
    if(kind==="book"&&lookup&&term.trim()===lookup.term){lookup.run();return;}
    const ctrl=new AbortController();
    active.current=ctrl;setBusy(true);
    try{
      const reply=await post<Reply>(owner,{action:"references",reference_kind:kind,online:true,command:term.trim()},ctrl.signal);
      if(!ctrl.signal.aborted)setResult(reply);
    }catch{
      if(!ctrl.signal.aborted)setNotice("没能查到记录。请检查检索词，或稍后再试。");
    }finally{if(!ctrl.signal.aborted)setBusy(false);}
  }
  const hit=result?.links.length===1?result.links[0]:undefined;
  const facts=kind==="person"&&hit?.kind==="Wikidata"&&hit.label===result?.term&&
    result?.term===scholar?.name.trim()?hit.identity:undefined;
  const conflict=scholar&&facts?scholarConflicts(scholar,facts,hit?.partial):"";
  const signed=kind==="book"&&lookup&&term.trim()===lookup.term;
  return <details className={css.references} data-disclosure="collection">
    <summary>联网比对</summary>
    <div className={css.controls}>
      <select data-stl-select aria-label="资料类别" value={kind} onChange={e=>{reset();setKind(e.target.value as Kind);setTerm("");}}>
        <option value="book">书目</option><option value="person">人物</option><option value="subject">学术文献</option>
      </select>
      <input aria-label="公开检索词" value={term} maxLength={64} placeholder={types[kind]}
        onChange={e=>{reset();setTerm(e.target.value);}} onKeyDown={e=>{
          if(e.key==="Enter"&&!e.nativeEvent.isComposing){e.preventDefault();void search();}
        }}/>
      <button type="button" onClick={()=>void search()} disabled={busy||disabled||!term.trim()}>{busy?"查询中":signed?"查空栏":"查询"}</button>
    </div>
    <small>{signed?"用当前编号查书目。找到匹配版本后，可选择要填的空栏。":
      <>只向{kind==="subject"?" Crossref ":kind==="person"?" Wikidata ":"开放书目库"}发送上面的检索词。</>}查询不消耗 AI 额度。</small>
    <div role="status">{notice}{result?.notes.map(s=><p key={s}>{s}</p>)}</div>
    {result&&<>
      {result.links.length>0&&<p>{kind==="subject"?"题名含这个词。请读原文，再判断理论归属。":
        kind==="person"?"同名人物可能有多位，请核对著作和年代。":"请核对版本。首版年份可能与本版不同。"}</p>}
      {result.links.map(r=><div className={css.hit} key={r.url}>
        <a target="_blank" rel="noreferrer" href={r.url}>{r.label}<ArrowUpRight size={13}/></a>
        <small>{r.kind} · {r.text}</small>
      </div>)}
      {facts&&scholar&&<div className={css.fields}>
        {conflict&&<p role="status">{conflict}</p>}
        {(Object.keys(scholarLabels) as ScholarKey[]).map(k=>{
          const value=facts[k],current=scholar[k];
          if(!value)return null;
          const undo=filled[k]===value&&current===value;
          if(!undo&&(current||conflict))return null;
          return <div key={k}><span>{scholarLabels[k]} · {value}</span>
            <button type="button" disabled={busy||disabled} aria-label={(undo?"撤销":"填入")+scholarLabels[k]} onClick={()=>{
              scholar.change(k,current,undo?"":value);
              setFilled(prev=>{
                const next={...prev};
                if(undo)delete next[k];else next[k]=value;
                return next;
              });
            }}>{undo?"撤销":"填入"}</button>
          </div>;
        })}
        {Object.keys(filled).length>0&&<small role="status">已填入表单，尚未保存。</small>}
      </div>}
      <div className={css.more}>手动查证{result.manual_links.map(r=>
        <a key={r.url} href={r.url} target="_blank" rel="noreferrer">{r.label}<ArrowUpRight size={12}/></a>)}</div>
    </>}
  </details>;
}
