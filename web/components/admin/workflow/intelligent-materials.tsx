"use client";

import { useEffect, useState } from "react";
import { ArrowUp, Plus, X } from "lucide-react";
import { subscribeToSessionChanges } from "@/lib/api";
import { IntelligentGuide } from "./intelligent-guide";
import { post } from "./intelligent-client";
import css from "./intelligent-desk.module.css";

export type RefItem = {kind:string;id:string;edition_id?:string};
type Card=RefItem & {label:string;type:string;url:string;target:string;action:string};
type MaterialSet={
  items:Card[];hits:Card[];notes:string[];draft:string;
  quotes:{id:string;work?:string;edition_id?:string;revision?:string;text:string;title:string;edition:string;page:number;printed:string;url:string}[];
  relations:{left:Card;right:Card;direction:string;relation:string;pin:string}[];
};
const same=(a:RefItem,b:RefItem)=>a.id===b.id&&a.kind===b.kind&&a.edition_id===b.edition_id;
const id=(r:RefItem)=>r.kind+"/"+r.id+"/"+(r.edition_id||"");
function restore(key:string):RefItem[]{
  try{
    const entries=JSON.parse(sessionStorage.getItem(key)||"[]");
    return Array.isArray(entries)?entries.filter(r=>typeof r?.kind==="string"&&typeof r.id==="string").slice(0,8):[];
  }catch{return [];}
}

export function Materials({owner,object,initial,cloud}:{owner:string;object?:RefItem;initial:string;cloud:boolean}){
  const storage="stl:compare:"+owner;
  const [refs,setRefs]=useState(()=>restore(storage));
  const [query,setQuery]=useState(initial),[submitted,setSubmitted]=useState(initial);
  const [data,setData]=useState<MaterialSet|null>(null),[error,setError]=useState("");
  const [run,setRun]=useState(0),[busy,setBusy]=useState(false);
  const [generate,setGenerate]=useState(false);
  const [source,setSource]=useState<MaterialSet["quotes"][number]|"set"|null>(null);
  useEffect(()=>{
    const ctrl=new AbortController();
    const stop=subscribeToSessionChanges(()=>{ctrl.abort();setData(null);setError("账户发生变化，请重新打开。");});
    const allowCloud=cloud&&generate;
    post<MaterialSet>(owner,{action:"materials",refs,command:submitted,cloud:allowCloud},ctrl.signal)
      .then(result=>{if(!ctrl.signal.aborted)setData(result);})
      .catch(()=>{if(!ctrl.signal.aborted)setError("暂时无法读取材料，请重新查找。");})
      .finally(()=>{if(!ctrl.signal.aborted)setBusy(false);});
    return ()=>{ctrl.abort();stop();};
  },[owner,refs,submitted,run,cloud,generate]);
  function change(r:RefItem){
    const list=refs.some(v=>same(v,r))?refs.filter(v=>!same(v,r)):[...refs,{kind:r.kind,id:r.id,edition_id:r.edition_id}];
    if(list.length>8)return;
    setGenerate(false);
    setRefs(list);setData(null);setError("");setBusy(true);
    try{sessionStorage.setItem(storage,JSON.stringify(list));}catch{setError("浏览器禁止临时存储，选材仅在当前浮窗保留。");}
  }
  function search(ai=false){
    setGenerate(ai);setSubmitted(query);setRun(n=>n+1);setBusy(true);setError("");setData(null);
  }
  if(source&&data){
    const current=source==="set"?null:source;
    return <IntelligentGuide owner={owner} close={()=>setSource(null)}
      context={current?{section:"curation",passage:current.id,revision:current.revision,
        refs:[{kind:"work",id:current.work!,edition_id:current.edition_id}]}:{section:"materials",refs,hints:[{kind:"goal",value:"为两项材料拟一个对读问题"}]}}/>;
  }
  const hits=data?.hits.filter(r=>!refs.some(v=>same(v,r)))||[];
  return <div className={css.shelf}>
    <div className={css.ask}><input value={query} aria-label="查找材料和书内原文" maxLength={200}
      placeholder="学者、主题、书名或书内关键词" onChange={e=>setQuery(e.target.value)}
      onKeyDown={e=>{if(e.key==="Enter"&&!e.nativeEvent.isComposing){e.preventDefault();search();}}}/>
      <button type="button" disabled={busy} aria-label="查找材料" onClick={()=>search()}><ArrowUp size={16}/></button></div>
    <div className={css.actions}>
      {object&&!refs.some(v=>same(v,object))&&<button type="button" disabled={refs.length>=8} onClick={()=>change(object)}><Plus size={14}/>加入当前对象</button>}
      <small>本标签页 · {refs.length} / 8</small>
    </div>
    {error&&<p role="alert">{error}</p>}
    {busy&&<p role="status">正在核对当前版本…</p>}
    {data&&<>
      {refs.map(ref=>{
        const item=data.items.find(v=>same(v,ref));
        return <article key={id(ref)}><header><strong>{item?.label||"该记录已不可用"}</strong>
          <button type="button" aria-label={"移出"+(item?.label||"材料")} onClick={()=>change(ref)}><X size={14}/></button></header>
          {item&&<a href={item.target} target="_blank" rel="noreferrer">{item.type} · {item.action}</a>}</article>;
      })}
      {data.items.length>=2&&<>
        <button type="button" onClick={()=>setSource("set")}>用所选材料拟问题</button>
        {cloud&&<>
          <small>只发送已发布的作品题名和你输入的问题。请确认内容可公开。</small>
          <button type="button" disabled={busy||refs.filter(r=>r.kind==="work").length<2} onClick={()=>search(true)}>用 Workers AI 选择对读材料</button>
        </>}
      </>}
      {data.draft&&<><small>{generate?"对读问题 · 待核实":"馆内选读提示"}</small><p>{data.draft}</p></>}
      {data.relations.length>0&&<details data-disclosure="collection"><summary>已发布的学术关系 · {data.relations.length}</summary>
        {data.relations.map((r,i)=><article key={i}>{r.left.label} {r.direction==="directed"?"→":"↔"} {r.right.label}
          <p>{r.relation}</p>{data.quotes.some(q=>q.id===r.pin)?<a href={data.quotes.find(q=>q.id===r.pin)?.url} target="_blank" rel="noreferrer">回到依据</a>:<small>原文定位待查</small>}</article>)}</details>}
      {data.quotes.length>0&&<details data-disclosure="collection" open><summary>可回看的原文 · {data.quotes.length}</summary>
        {data.quotes.map(q=><article key={q.id}><a href={q.url} target="_blank" rel="noreferrer">《{q.title}》 · PDF 第 {q.page} 页</a>
          <p>{q.text}</p><small>{q.edition} {q.printed&&"印刷页 "+q.printed}</small>
          {q.work&&q.edition_id&&q.revision&&/^[a-f0-9-]{36}$/i.test(q.id)&&<button type="button" onClick={()=>setSource(q)}>核对说话者</button>}</article>)}</details>}
      {data.notes.map((n,i)=><p key={i} className={css.note}>{n}</p>)}
      {hits.length>0&&<details data-disclosure="collection" open><summary>可选材料 · {hits.length}</summary>
        {hits.map(r=><button type="button" disabled={refs.length>=8} key={id(r)} onClick={()=>change(r)}><Plus size={14}/>{r.label}<small>{r.type}</small></button>)}</details>}
      {submitted&&!hits.length&&!data.quotes.length&&<p>没有更多匹配，请试试异名或缩短关键词。</p>}
    </>}
  </div>;
}
