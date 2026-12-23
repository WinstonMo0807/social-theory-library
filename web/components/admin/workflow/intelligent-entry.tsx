"use client";

import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { subscribeToSessionChanges } from "@/lib/api";
import {draftEvent,post} from "./intelligent-client";
import {Discovery} from "./intelligent-discovery";
import { entryTerm, labels, referenceConflict, safeLink } from "./intelligent-state";
import { scholarConflicts, scholarLabels, type ScholarKey } from "./guide-context";
import type { DeskProps } from "./intelligent-desk";
import type { ManualMetadataCandidate } from "./manual-metadata-prefill";
import css from "./intelligent-desk.module.css";

type Item={title:string;source:string;url:string;isbn?:string;publisher?:string;publication_year?:string;
  authors?:string;translators?:string;version_label?:string;clue?:string;douban?:string;baidu?:string};
type Result={archive_ref?:string;ticket:string;fields:Record<string,string|string[]>;sources:Item[];notice:string;can_compose:boolean;
  raw?:string;preview?:string;preview_only?:boolean;materials?:string[];notes:string[];manual?:ManualMetadataCandidate};
const names:Record<string,string>={...labels,...scholarLabels,isbn:"ISBN",abstract:"简介"};
const show=(value:unknown)=>Array.isArray(value)?value.filter(Boolean).join("、"):String(value??"").trim();

function conflict(props:DeskProps,result:Result){
  return props.guide?.scholar?scholarConflicts(props.guide.scholar,result.fields):
    referenceConflict(result.fields,props.values);
}

function destination(p:DeskProps,field:string){
  if(p.manual)return p.values[field];
  if(field==="abstract")return p.guide?.destination?.value;
  if(field in scholarLabels)return p.guide?.scholar?.[field as ScholarKey];
  return p.values[field];
}

function canFill(p:DeskProps,k:string){
  if(p.disabled||show(destination(p,k)))return false;
  if(p.manual)return !p.manual.pending.includes(k)&&!(p.manual.shared&&["title","abstract"].includes(k));
  if(k==="abstract")return !!p.guide?.destination&&!p.edited?.includes("abstract");
  return k in scholarLabels&&!!p.guide?.scholar;
}

export function EntrySuggestions({desk,enabled,visible}:{desk:DeskProps;enabled:boolean;visible:boolean}){
  const {owner,kind,edition,version,values,guide}=desk;
  const person=kind==="scholar";
  const term=entryTerm(kind,values);
  const scholar=person?guide?.object?.id:undefined;
  const scope=JSON.stringify([owner,kind,edition,version,scholar,guide?.scope]);
  const key=JSON.stringify([scope,term]);
  const inputScope=useRef("");
  const [event,change]=useState(0);
  const [state,set]=useState<{key:string;event:number;result?:Result;status:string}>();
  const [undo,keep]=useState<{key:string;field:string;text:string;ref?:string}>();
  const active=useRef<AbortController|null>(null);
  const target=useRef({desk,key,enabled});
  useLayoutEffect(()=>{target.current={desk,key,enabled};});
  const body=JSON.stringify({action:"entry",kind,term,edition,version:edition?version:undefined,scholar});
  const edited=useRef(0);

  useEffect(()=>{
    // A route change, loading a saved record, or applying our own suggestion must not launch a search.
    function onInput(e:Event){
      if(!enabled||!(e.target instanceof HTMLInputElement))return;
      const selector=person?'[data-editor-section="identity-name"]':
        '[data-manual-field="isbn"],[data-manual-field="title"],[data-field="isbn13"],[data-field="isbn10"],[data-field="isbn"],[data-field="title"]';
      if(!e.target.closest(selector))return;
      active.current?.abort();
      inputScope.current=scope;
      change(++edited.current);
    }
    document.addEventListener("input",onInput,true);
    const stop=subscribeToSessionChanges(()=>{active.current?.abort();set(undefined);keep(undefined);change(0);});
    return ()=>{stop();document.removeEventListener("input",onInput,true);active.current?.abort();};
  },[enabled,person,scope]);

  const started=useRef(0);
  useEffect(()=>{
    if(!event||inputScope.current!==scope||started.current===event||!term||!enabled)return;
    const ctrl=new AbortController();
    active.current=ctrl;
    const valid=()=>!ctrl.signal.aborted&&target.current.enabled&&target.current.key===key&&edited.current===event;
    const timer=window.setTimeout(async()=>{
      started.current=event;
      if(!valid()||document.hidden)return;
      const payload=JSON.parse(body);
      let result:Result|undefined;
      try{
        set({key,event,status:person?"正在核对高校名录和同名人物…":"正在核对书名和版本…"});
        result=await post<Result>(owner,{...payload,stage:"find"},ctrl.signal);
        if(!valid())return;
        if(!result.ticket){set({key,event,status:result.notice});return;}
        if(result.can_compose&&!conflict(target.current.desk,result)){
          set({key,event,result,status:"正在根据公开资料拟写简介…"});
          result=await post<Result>(owner,{...payload,stage:"compose",ticket:result.ticket},ctrl.signal);
        }
        if(valid())set({key,event,result,status:""});
      }catch(e){
        if(valid())set({key,event,status:e instanceof Error?e.message:"这次查证没有完成，原稿已保留。"});
      }
    },1100);
    return ()=>{window.clearTimeout(timer);ctrl.abort();};
  },[body,enabled,event,key,owner,person,scope,term]);

  if(!visible||!enabled||!state||state.key!==key||state.event!==event)return null;
  const r=state.result;
  if(!r)return <small role="status">{state.status}</small>;
  const problem=conflict(desk,r);
  const already=undo?.key===key&&show(destination(desk,undo.field))===undo.text;
  const baidu=person?"https://baike.baidu.com/item/"+encodeURIComponent(term):"";
  const selected=r.sources[0];
  const links=r.sources.filter(i=>i.douban||i.baidu);
  const linked=links.length===1&&links[0].douban&&r.fields.isbn===links[0].isbn?links[0].douban:"";
  async function fill(field:string,suggestion:string|string[]){
    if(problem||!r||state?.status||!canFill(desk,field))return;
    const ctrl=new AbortController();
    active.current?.abort();active.current=ctrl;
    set({key,event,result:r,status:"正在复核来源…"});
    try{
      const checked=await post<Result>(owner,{...JSON.parse(body),stage:"pick",ticket:r.ticket,field},ctrl.signal);
      if(ctrl.signal.aborted||target.current.key!==key||edited.current!==event||!target.current.enabled)return;
      const p=target.current.desk;
      if(checked.ticket!==r.ticket||JSON.stringify(checked.fields[field])!==JSON.stringify(suggestion)||
        conflict(p,checked)||!canFill(p,field))throw new Error("填写或资料已变化，请重新核对。");
      const value=show(suggestion);
      if(p.manual&&checked.manual)p.manual.fill(checked.manual,[field]);
      else if(field==="abstract"&&p.guide?.destination)p.guide.destination.change(value);
      else if(field in scholarLabels&&p.guide?.scholar)p.guide.scholar.change(field as ScholarKey,"",value);
      else throw new Error("请先打开可编辑的栏目。");
      keep({key,field,text:value,ref:checked.archive_ref});
      draftEvent(owner,checked.archive_ref,"insert",[{field,value}],()=>set({key,event,result:r,status:"草稿已填入，未能归档。"}));
      set({key,event,result:r,status:""});
    }catch(e){
      if(!ctrl.signal.aborted)set({key,event,status:e instanceof Error?e.message:"这次无法复核，原稿已保留。"});
    }
  }
  function revert(){
    if(!undo||!already||desk.disabled)return;
    if(desk.manual)desk.manual.undo([undo.field]);
    else if(undo.field==="abstract")desk.guide?.destination?.change("");
    else desk.guide?.scholar?.change(undo.field as ScholarKey,undo.text,"");
    draftEvent(owner,undo.ref,"undo",[{field:undo.field,value:undo.text}],()=>set({key,event,result:r,status:"撤销记录未能归档。"}));
    keep(undefined);
  }

  return <section className={css.entry} aria-label="自动查证" data-match={r.sources.length?"yes":undefined}
    data-linked={linked?"yes":undefined}>
    <strong>{problem||(!r.sources.length?(person?"还需核实学者身份。":"暂未确认手中版本。"):r.notice)}</strong>
    {selected&&<small>{person?selected.title+" · "+selected.source:
      r.sources.length>1&&Object.keys(r.fields).length===0?"可核对 "+new Set(r.sources.map(s=>s.isbn)).size+" 个书号":
        [r.fields.title||selected.title,r.fields.publisher,r.fields.publication_year].filter(Boolean).join(" · ")}</small>}
    {linked&&<a target="_blank" rel="noreferrer" href={linked}>查看豆瓣对应版本</a>}
    {person&&<a target="_blank" rel="noreferrer" href={links.find(x=>x.baidu)?.baidu||baidu}>在百度百科核对同名人物</a>}
    {state.status&&<small role="status">{state.status}</small>}
    {r.fields.abstract&&<p>{show(r.fields.abstract)}</p>}
    {r.preview&&<><small>两版共同内容 · 仅供参考</small><p>{r.preview}</p></>}
    {r.notes.map(note=><small key={note}>{note}</small>)}
    {!problem&&<div className={css.actions}>
      {Object.entries(r.fields).filter(([k])=>canFill(desk,k)).map(([k,v])=>
        <button key={k} type="button" disabled={!!state.status} onClick={()=>void fill(k,v)}>填入{names[k]}</button>)}
      {already&&<button type="button" onClick={revert}>撤销填入{names[undo.field]}</button>}
    </div>}
    {!!r.sources.length&&<details data-disclosure="collection"><summary>查看差异与来源</summary>
      {Object.entries(r.fields).filter(([k])=>k!=="abstract").map(([k,v])=>{
        const from=show(destination(desk,k));
        return <p key={k}>{names[k]}　{show(v)}{from&&from!==show(v)?"（已填“"+from+"”）":""}</p>;
      })}
      {r.sources.map((row,index)=><article key={row.url+index}>
        <a href={safeLink(row.url)} target="_blank" rel="noreferrer">{r.preview_only&&index<2?(index===0?"版本甲 · ":"版本乙 · "):""}{row.source} · {row.title}</a>
        {row.isbn&&<small>{[row.authors,row.translators?row.translators+" 译":"",row.publisher,row.publication_year,row.version_label,"ISBN "+row.isbn].filter(Boolean).join(" · ")}</small>}
        {row.clue&&<small>{row.clue}（待核对）</small>}
        {!linked&&row.douban&&row.douban!==row.url&&<a href={row.douban} target="_blank" rel="noreferrer">豆瓣读书 · 对应版本</a>}
      </article>)}
      {r.materials?.map((value,j)=><p key={j}>[{j+1}] {value}</p>)}
    </details>}
    {r.raw&&<details data-disclosure="collection"><summary>展开完整回答</summary><p className={css.entryOriginal}>{r.raw}</p></details>}
    {!problem&&<Discovery key={r.ticket} owner={owner} body={body} ticket={r.ticket}/>}
  </section>;
}
