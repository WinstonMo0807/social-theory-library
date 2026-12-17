"use client";
import {useEffect,useRef,useState} from "react";
import {subscribeToSessionChanges} from "@/lib/api";
import {post} from "./intelligent-client";
import css from "./intelligent-guide.module.css";

type Page={offset:number;active:number;duplicates:number;groups:{label:string;count:number}[];
  items:{id:string;label:string;title:string;detail:string;url:string;batch:string;updated:string}[];
  causes:{code:string;total:number}[]};
export function Workload({owner}:{owner:string}){
  const key="stl:workload:"+owner;
  const [items,setItems]=useState<Page|null>(null),[query,setQuery]=useState("");
  const [busy,setBusy]=useState(false),[error,setError]=useState("");
  const [cause,setCause]=useState("");
  const [offset,setOffset]=useState(0),[batch,setBatch]=useState("");
  const current=useRef<AbortController|null>(null);
  useEffect(()=>{
    const stop=subscribeToSessionChanges(()=>{current.current?.abort();setBusy(false);setItems(null);setQuery("");setCause("");setBatch("");setOffset(0);
      try{sessionStorage.removeItem(key);}catch{}});
    return ()=>{current.current?.abort();stop();};
  },[key]);
  async function load(group:number|null=null,start=0,batchId=batch,reason=cause){
    const control=new AbortController();
    current.current?.abort();current.current=control;
    setBusy(true);setError("");setItems(null);setBatch(batchId);setCause(reason);
    try{
      const page=await post<Page>(owner,{action:"workload",command:query,cause:reason,group_index:group,offset:start,
        batch:batchId||undefined},control.signal);
      if(control.signal.aborted)return;
      setOffset(page.offset);setItems(page);
      try{
        if(query.trim())sessionStorage.removeItem(key);
        else sessionStorage.setItem(key,JSON.stringify({active:page.active,start:page.offset,batchId,reason}));
      }catch{}
    }catch{if(!control.signal.aborted)setError("没能读取收件记录。请重新查找。");}
    finally{if(!control.signal.aborted)setBusy(false);}
  }
  function resume(){
    try{
      const old=JSON.parse(sessionStorage.getItem(key)||"null");
      if(old){void load(old.active,old.start,old.batchId,old.reason||"");return;}
    }catch{}
    void load();
  }
  return <details className={css.workload} data-disclosure="collection" onToggle={e=>{if(e.currentTarget.open&&!items&&!busy)resume();}}>
    <summary>查看收件进度</summary>
    <div className={css.input}><input aria-label="按文件名或书名查找收件" maxLength={120} value={query}
      onChange={e=>setQuery(e.target.value)} onKeyDown={e=>{if(e.key==="Enter"&&!e.nativeEvent.isComposing){e.preventDefault();void load();}}}
      placeholder="文件名或书名"/><button type="button" onClick={()=>void load()} disabled={busy}>查找</button></div>
    {batch&&<button type="button" onClick={()=>void load(null,0,"")}>返回所有批次</button>}
    {cause&&<button type="button" onClick={()=>void load(null,0,batch,"")}>清除筛选 · {cause}</button>}
    {error&&<p role="alert">{error}</p>}{busy&&<p role="status">正在查找收件…</p>}
    {items&&<>
      <div className={css.filters}>{items.groups.map((g,i)=><button key={i} type="button" aria-pressed={items.active===i}
        onClick={()=>void load(i)}>{g.label} {g.count}</button>)}</div>
      {items.duplicates>0&&<small>有 {items.duplicates} 组原件重复。请先对照版本。</small>}
      {!cause&&items.causes.map(c=><button type="button" key={c.code} onClick={()=>void load(items.active,0,batch,c.code)}>只看 {c.code} · {c.total} 项</button>)}
      {!items.items.length&&<p>这组没有收件。请换一组或清除搜索词。</p>}
      <div className={css.tray}>{items.items.map((r,i)=><article key={r.id}>
        <a href={r.url} target="_blank" rel="noreferrer">{i===0?"下一项 · ":""}{r.title}</a>
        <small>{r.label} · {new Date(r.updated).toLocaleString("zh-CN")}</small><p>{r.detail}</p>
        {!batch&&<button type="button" onClick={()=>void load(null,0,r.batch)}>只看这一批</button>}
      </article>)}</div>
      <div className={css.actions}><button type="button" onClick={()=>void load(items.active,offset)}>刷新进度</button>{offset>0&&<button type="button" onClick={()=>void load(items.active,offset-10)}>上一组</button>}
        {offset+10<items.groups[items.active].count&&<button type="button" onClick={()=>void load(items.active,offset+10)}>下一组</button>}</div>
    </>}
  </details>;
}
