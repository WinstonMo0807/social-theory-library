"use client";

import {IntelligentAnswer} from "./intelligent-answer";
import {adviceFor,suggestedQuestion,answerPrompt,questionContext,wantsAnswer,continuation,forget,remember,type Continuation} from "./intelligent-questions";
import {IntelligentBatch} from "./intelligent-batch";
import {EntrySuggestions} from "./intelligent-entry";
import {IntelligentTasks} from "./intelligent-tasks";
import { useCallback, createContext, useContext, useEffect, useLayoutEffect, useRef, useState } from "react";
import { ArrowUpRight, ArrowUp, Check, ChevronRight, Ellipsis, Undo2 } from "lucide-react";
import { subscribeToSessionChanges } from "@/lib/api";
import { EditorTools } from "./intelligent-tools";
import {draftEvent,post} from "./intelligent-client";
import { Materials, type RefItem } from "./intelligent-materials";
import type { ManualMetadataCandidate } from "./manual-metadata-prefill";
import { confirmAction } from "@/lib/ui-dialog";
import { context, doubanEdition, eligible, labels, prefillFields, safeLink, warning, type Entry, type Fill, type Kind,
  type Preferences, type Result } from "./intelligent-state";
import {pageDraft} from "./page-context";
import {IntelligentGuide} from "./intelligent-guide";
import {References} from "./intelligent-references";
import {hintsFor,names,requestedTask,tasks,type GuideContext,type Task} from "./guide-context";
import css from "./intelligent-desk.module.css";

export type DeskProps = {
  manuscript?: React.ReactNode;
  citation?:import("./intelligent-tasks").CitationInput;
  owner:string;kind:Kind;values:Record<string,unknown>;disabled?:boolean;edition?:string;version?:string;
  edited?:string[];fields?:readonly string[];apply?:(edits:Fill[])=>void;onLocate?:(field:string)=>void;
  guide?:GuideContext;object?:RefItem;section?:string;advice?:string;
  manual?:{shared:boolean;pending:string[];fill:(candidate:ManualMetadataCandidate,fields:string[])=>void;undo:(fields:string[])=>void};
  onHints?:(hints:Hints)=>void;publication?:boolean;insertIntroduction?:(text:string)=>void;
};
export type Hints = {key:string;entries:Entry[]};
export const FieldHints = createContext<Entry[]>([]);
export function FieldHint({name,value}:{name:string;value:string}){
  const item=useContext(FieldHints).find(e=>e.field===name);
  const text=warning(name,value)||item?.reason||(item?.category==="review"?"来源有分歧，保留当前输入":
    item?.category==="missing"&&item.options.length?"可在 STL Intelligent 查看建议":"");
  return text?<small className={css.hint} role="status">{text}</small>:null;
}

function entryPreference(owner:string){
  try{return typeof window!=="undefined"&&localStorage.getItem("stl:entry:"+owner)!=="off";}catch{return false;}
}
function automaticPreference(owner:string){
  try{return typeof window!=="undefined"&&localStorage.getItem("stl:ask:research:"+owner)!=="off";}catch{return false;}
}

function DailyUsage({owner}:{owner:string}){
  const [state,show]=useState<Pick<Result,"configured"|"quota"|"archive_days">|null>();
  useEffect(()=>{
    const ctrl=new AbortController();
    post<Pick<Result,"configured"|"quota"|"archive_days">>(owner,{action:"quota"},ctrl.signal).then(
      result=>{if(!ctrl.signal.aborted)show(result);},
      ()=>{if(!ctrl.signal.aborted)show(null);},
    );
    return ()=>ctrl.abort();
  },[owner]);
  if(state===undefined)return <small role="status">正在查今天的用量…</small>;
  const q=state?.quota;
  const notice=state?.archive_days?<small>为核查助手结果和来源，本站记录提交的问题、选段、答复、草稿变动及用量。本人和获授权馆主可按资料权限查看，保留 {state.archive_days} 天。如需查阅、更正或删除，请联系馆主。</small>:null;
  if(!q||q.used_neurons===undefined)return <>{notice}<small>暂时查不到用量，仍可查看馆内资料。</small></>;
  const status=!state?.configured?"当前环境未连接模型":q.resetting?"额度即将刷新":q.blocked?"模型请求今天已暂停":
    q.study_available?"可提问和补查修订":q.answer_available?"仍可提问，余额暂不够长篇修订":"剩余额度不足，仍可查看馆内资料";
  return <>
    {notice}
    <p>今日已用及预扣 {q.used_neurons.toFixed(2)} / {q.free_limit} Neurons</p>
    <small>{status} · 北京时间 08:00 刷新<br/>
      问答和自动查证已调用 {q.my_requests} 次，按用量结算。<br/>
      常规核对最多还可调用 {q.calls} 次，共用每日免费额度。
    </small>
  </>;
}

const categories={review:"建议复核",missing:"可以补充",checked:"与来源一致"};
export function IntelligentDesk(props:DeskProps){
  const {owner,edition="",version="",kind,values,disabled,edited=[],fields=[],publication=false}=props;
  const book=kind==="catalog"||kind==="manual";
  const douban=book&&!publication?doubanEdition(values):undefined;
  const guide:GuideContext|undefined=props.guide??(kind==="manual"?{section:"work",prefer:"edition" as const,pageDraft:pageDraft("work","manual",values,true),hints:hintsFor("work",values)}:undefined);
  const tools=useContext(EditorTools);
  const [view,setView]=useState<"now"|"answer"|"batch"|"tasks"|"guide"|"check"|"compare"|"settings"|"menu">("now");
  const [batchStep,setBatchStep]=useState("");
  const [outdated,setOutdated]=useState("");
  const inTask=view==="tasks"||view==="batch"||view==="answer";
  const stale=!!edition&&outdated===edition+":"+version;
  const [resumeTasks,setResumeTasks]=useState(false);
  const selected=guide?.batchSelection||[];
  const closeTasks=useCallback(()=>{setBatchStep("");setResumeTasks(false);setView("now");},[]);
  const [focusTask,setFocusTask]=useState<Task|undefined>(undefined);
  const [cursor,setCursor]=useState(0);
  const [online,setOnline]=useState(false),[cloud,setCloud]=useState(false),[auto,setAuto]=useState(false);
  const [entryChoice,setEntryChoice]=useState<{owner:string;enabled:boolean}>();
  const entryOn=entryChoice?.owner===owner?entryChoice.enabled:entryPreference(owner);
  const [autoChoice,setAutoChoice]=useState<{owner:string;enabled:boolean}>();
  const automatic=autoChoice?.owner===owner?autoChoice.enabled:automaticPreference(owner);
  function changeAutomatic(enabled:boolean){
    setAutoChoice({owner,enabled});
    try{localStorage.setItem("stl:ask:research:"+owner,enabled?"on":"off");}catch{/* Keep the tab preference. */}
  }
  const [result,setResult]=useState<(Result&{key:string})|null>(null),[busy,setBusy]=useState(false);
  const [command,setCommand]=useState(""),[notice,setNotice]=useState(""),[undo,setUndo]=useState<Fill[]>([]);
  const [skipped,setSkipped]=useState<string[]>([]);
  const [lastFill,setLastFill]=useState("");
  const [manualUndo,setManualUndo]=useState<string[]>([]);
  const active=useRef<AbortController|null>(null),scheduled=useRef<number|undefined>(undefined);
  const key=JSON.stringify([owner,kind,edition,version,props.object,props.guide?.section,props.guide?.scope,guide?.pageDraft,context(values),values.document_type,edited,online,cloud,auto,publication,props.manual?.shared,props.manual?.pending]);
  const page=questionContext(guide,props.object);
  const pageKey=JSON.stringify([key,page,guide?.refs,guide?.batchSelection,guide?.scope,guide?.version]);
  const [turn,showTurn]=useState<{question:string;number:number;key:string;context:typeof page;follow?:RefItem;trail:Continuation}>();
  const [canCompare,allowCompare]=useState(false);
  const here=page.object;
  useEffect(()=>{
    const pageRef=here?.id?{id:here.id,kind:here.kind,edition_id:here.edition_id}:undefined;
    const prior=remember(owner,pageRef).previous;
    const timer=window.setTimeout(()=>allowCompare(!!prior&&!!pageRef&&prior.id!==pageRef.id),0);
    return ()=>window.clearTimeout(timer);
  },[owner,here?.kind,here?.id,here?.edition_id]);
  const lastSubject=useRef<{key:string;item:RefItem}|null>(null);
  const destinations=[guide?.destination,...(guide?.moreDestinations||[]),guide?.readingDestination]
    .filter((d):d is NonNullable<typeof d>=>!!d);
  // Re-check the same approved question after each insertion. Only our own, unchanged
  // draft values may keep an answer pinned across changes in the editor.
  const scope=JSON.stringify([owner,here,edition,version,guide?.scope,guide?.section,guide?.version,page.frame?.tab,
    page.form_name,page.selected,guide?.refs,guide?.batchSelection,page.frame?.facts.filter(f=>
      ["identity","dates","edition","stage"].includes(f.field))]);
  const [ownEdit,trackEdit]=useState<{scope:string;values:Map<string,string>;turn:number}>();
  const pinned=ownEdit&&ownEdit.scope===scope&&ownEdit.turn===turn?.number&&
    destinations.length===ownEdit.values.size&&destinations.every(f=>ownEdit.values.get(f.label)===f.value);
  const answering=view==="answer"&&(ownEdit?!!pinned:turn?.key===pageKey);
  const current=useRef({props,key,pageKey,destinations,answering});
  useLayoutEffect(()=>{current.current={props,key,pageKey,destinations,answering};});
  function insertAnswer(label:string,from:string,value:string){
    const live=current.current;
    if(!turn||!idle||!live.answering||live.pageKey!==pageKey||!here?.id)return false;
    const target=live.destinations.find(f=>f.label===label);
    if(!target||target.value!==from||value.length>(target.maxLength??400))return false;
    if(from&&(!pinned||ownEdit?.values.get(label)!==from||value))return false;
    const values=new Map(live.destinations.map(f=>[f.label,f.value]));
    values.set(label,value);
    trackEdit({scope,values,turn:turn.number});
    target.change(value);
    return true;
  }
  useEffect(()=>{
    if(turn&&turn.key!==pageKey&&!pinned){
      lastSubject.current=null;
      const timer=window.setTimeout(()=>showTurn(undefined),0);
      return ()=>window.clearTimeout(timer);
    }
  },[pageKey,turn,pinned]);
  const data=result?.key===key?result:null;
  const idle=!disabled&&!stale&&(!edition||!!version);
  const undoable=undo.filter(row=>String(values[row.field]??"")===row.value);
  const prefs=data?.preferences;
  const pendingUndo=manualUndo.filter(f=>props.manual?.pending.includes(f));
  const manual=data?.manual;
  const available=props.manual?prefillFields(manual,values,props.manual.shared,props.manual.pending).filter(f=>!skipped.includes(f)):[];
  function prefill(names:string[]){
    if(!manual||!idle||busy||current.current.key!==key||!names.length||!names.every(f=>available.includes(f)))return;
    current.current.props.manual?.fill(manual,names);
    setManualUndo(names);setCursor(0);setView("now");
  }
  const muted=(field:string,p?:Preferences)=>skipped.includes(field)||p?.library.includes(field)||p?.object.includes(field);
  const client={kind,edition:edition||undefined,version};
  function valid(ctrl:AbortController){
    return !ctrl.signal.aborted&&current.current.key===key&&!current.current.props.disabled;
  }
  async function apply(items:Fill[],fingerprint:string,ctrl:AbortController,reverse=false){
    const verification=await post<{archive_ref?:string}>(owner,{...client,action:"verify",fingerprint},ctrl.signal);
    if(!valid(ctrl))return;
    if(reverse)setAuto(false);
    setCursor(0);
    setLastFill(reverse?"":fingerprint);
    if(current.current.props.apply){
      current.current.props.apply(items);
      draftEvent(owner,verification.archive_ref,reverse?"undo":"insert",items,()=>setNotice("草稿变动未能归档。"));
    }
    setUndo(last=>reverse?[]:[...last.filter(i=>!items.some(j=>j.field===i.field)),...items]);
    setNotice(reverse?"已撤销，保留之后的手工修改。":"已填入草稿，尚未保存。");
  }
  function ask(question:string){
    if(!idle||!question.trim())return;
    window.clearTimeout(scheduled.current);
    active.current?.abort();setBusy(false);setNotice("");setCommand("");
    const trail=continuation(owner,here,question);
    const follow=answering&&lastSubject.current?.key===pageKey?lastSubject.current.item:
      trail.pair?.length===1&&/刚才|上次|接着|继续/.test(question)?trail.pair[0]:undefined;
    lastSubject.current=null;
    trackEdit(undefined);
    showTurn(t=>({question:question.trim(),key:pageKey,context:page,follow,trail,number:(t?.number||0)+1}));
    setView("answer");
  }
  async function request(intent:string,action:"review"|"fill"|"undo"|"preference"|"lookup"|"local"="review",item?:Entry,scope?:string,hidden?:boolean){
    if(!idle||current.current.key!==key)return;
    if(action==="review"&&/批量核对|核对所选|后台批次|批次进度|继续批次/.test(intent)){
      setView("batch");return;
    }
    if(action==="review"&&intent.trim()==="继续任务"){setResumeTasks(true);setView("tasks");return;}
    if(action==="review"&&/馆藏审查|整理任务|继续任务|批量整理|馆藏缺漏|查缺补漏|整理.*文献|检查.*书库/.test(intent)){
      setView("tasks");return;
    }
    if(action==="review"&&/^(?:请|帮我|能否|麻烦)?(?:写|拟|起草|分析|解释|总结|详细|展开|梳理|说说|谈谈|比较).*(?:导语|生平|简介|学术|流派|思想|对读|阅读路径|争议|理论|导读|关系|选材|主题|问题|发展|引言|论点)/.test(intent.trim())&&!/对读《/.test(intent)){
      ask(intent);return;
    }
    if(action==="review"&&(wantsAnswer(intent,book)||(answering&&!!intent.trim()&&!requestedTask(intent,guide)))){ask(intent);return;}
    const target=action==="review"?requestedTask(intent,guide):undefined;
    if(action==="review"&&!target&&intent.trim()&&!/核对|检查|查找|填写|补全|补录|发布|上架|策划|对读|拟写|编写|比较争议|安排|^写|^整理|^查重|^ISBN|^DOI/i.test(intent)){
      ask(intent);return;
    }
    if(target){setFocusTask(target);setView("guide");return;}
    window.clearTimeout(scheduled.current);
    active.current?.abort();
    const ctrl=new AbortController();
    active.current=ctrl;setBusy(true);
    if(action==="review"&&intent){setNotice("");setView("check");setCursor(0);}
    try{
      if(action==="undo"&&undoable.length&&lastFill){
        await apply(undoable.map(e=>({field:e.field,value:""})),lastFill,ctrl,true);
      }else if(action==="review"||action==="lookup"||action==="local"){
        const object=props.object&&/^[0-9a-f-]{36}$/i.test(props.object.id)?props.object:undefined;
        const response=await post<Result>(owner,{...client,object,values:context(values),edited,command:intent,
          online:action==="lookup"||(action==="review"&&online),cloud:action==="review"&&cloud},ctrl.signal);
        if(!valid(ctrl))return;
        if(action==="lookup"){
          setNotice(response.manual?"":response.notes.find(n=>n.includes(" · "))||"没有找到可直接采用的书目。");
          if(!response.manual)setView("check");
        }
        setResult({...response,key});
        props.onHints?.({key:JSON.stringify([edition,version,context(values)]),entries:response.entries});
        if(props.apply&&auto&&response.preferences){
          const edits=response.entries.filter(e=>e.auto&&!muted(e.field,response.preferences)&&eligible(e,values,edited,fields))
            .map(e=>({field:e.field,value:e.options[0].value}));
          if(edits.length)await apply(edits,response.fingerprint,ctrl);
        }
      }else if(data){
        if(action==="fill"&&item&&eligible(item,values,edited,fields))
          await apply([{field:item.field,value:item.options[0].value}],data.fingerprint,ctrl);
        if(action==="preference"&&item){
          const {preferences}=await post<{preferences:Preferences}>(owner,{...client,action,field:item.field,scope,hidden,fingerprint:data.fingerprint},ctrl.signal);
          if(valid(ctrl))setResult({...data,preferences});
        }
      }
    }catch(e){
      if(valid(ctrl)){setNotice(e instanceof Error?e.message:"核对未完成，仍可手工编目。");setResult(null);}
    }finally{
      if(active.current===ctrl){active.current=null;setBusy(false);}
    }
  }
  const latestRequest=useRef(request);
  useLayoutEffect(()=>{latestRequest.current=request;});
  useEffect(()=>{
    const stop=subscribeToSessionChanges(()=>{active.current?.abort();setResult(null);setUndo([]);setManualUndo([]);setOnline(false);setCloud(false);trackEdit(undefined);showTurn(undefined);lastSubject.current=null;forget(owner);allowCompare(false);setCommand("");setView("now");});
    return ()=>{active.current?.abort();stop();};
  },[owner]);
  useEffect(()=>{
    if(inTask||!idle||(!edition&&!String(values.title??"").trim()&&kind!=="manual"))return;
    scheduled.current=window.setTimeout(()=>void latestRequest.current(publication?"发布质检":"","local"),1500);
    return ()=>{window.clearTimeout(scheduled.current);active.current?.abort();};
  },[key,idle,inTask,publication,edition,values.title,kind]);
  const quick=book?[["核对整本书","核对整本书"],["检查上架条件","发布质检"]]:[["查找馆藏","查找相关作品"],["比较争议","比较争议"]];
  const rows=data?.entries.filter(e=>e.category==="review"||!muted(e.field,prefs))??[];
  const ordered=[...rows.filter(r=>r.category==="review"&&(r.current||r.reason)),
    ...rows.filter(r=>r.category==="review"&&!r.current&&!r.reason),...rows.filter(r=>r.category==="missing"&&r.options.length)];
  const record=context(values);
  const number=record.doi?"doi":record.isbn13?"isbn13":record.isbn10?"isbn10":"";
  const identifier=number?String(record[number]).trim():"";
  const signed=kind==="manual"&&!!identifier&&!warning(number,identifier)&&!pendingUndo.length&&!available.length;
  const lookup=signed&&data&&!ordered.length&&(number==="doi"?"DOI":"ISBN");
  const query=identifier||String(record.title||"");
  const priority=ordered.length?ordered[cursor%ordered.length]:undefined;
  const top=priority?.options[0],origin=top?.sources[0],first=data?.links[0];
  const related=data?.links.filter(link=>link.kind==="馆内相关作品").length||0;
  const liveAdvice=adviceFor(guide),suggested=suggestedQuestion(guide);
  const suggestion=liveAdvice|| (first&&book?first.kind+" · "+first.label:
    !book&&related?`馆内找到 ${related} 部作品。`+(data?.links.some(l=>l.kind.includes("原页"))?"可回到原页核对。":"先核对署名和版本。"):
    props.advice||(data?"暂无明显冲突。可以继续补录或查证。":!edition&&!String(values.title??"").trim()?"填写题名，或直接输入任务。":"正在整理当前材料…"));
  const cue=book?(publication?"上架前检查":"书目核对"):props.manuscript?"正文出处":props.section||"策展";
  const usable=priority&&props.apply&&eligible(priority,values,edited,fields);
  const title=view==="answer"?"随页问答":view==="settings"?"来源与用量":view==="compare"?"对读":view==="menu"?"更多":"核对明细";
  if(view==="batch")return <IntelligentBatch key={JSON.stringify([owner,selected])} owner={owner}
    selected={selected.filter(r=>r.edition_id)} online={online} cloud={cloud} disabled={disabled} close={closeTasks}
    openTask={step=>{setBatchStep(step);setView("tasks");}}/>;
  if(view==="tasks")return <IntelligentTasks batchStep={batchStep} resumeTasks={resumeTasks}
    onDraftChange={ids=>{if(edition&&ids.includes(edition))setOutdated(edition+":"+version);}}
    key={JSON.stringify([owner,edition,version,guide?.object,guide?.scope,guide?.refs,guide?.pageDraft,props.citation])}
    owner={owner} context={guide} citation={props.citation} initial={command||guide?.readingDestination?.value||""} disabled={disabled} close={closeTasks}/>;
  if(stale)return <div className={css.desk}>
    <p role="status">这本书的草稿已更新。请先处理本页未保存的内容，再刷新书目。</p>
    {!guide?.pageDraft?.dirty&&<button type="button" onClick={()=>window.location.reload()}>刷新书目</button>}
    <button type="button" onClick={()=>{setResumeTasks(true);setView("tasks");}}>查看任务记录</button>
  </div>;
  if(guide&&view==="guide")return <div className={css.desk}>
    <IntelligentGuide key={JSON.stringify([owner,edition,version,guide.section,guide.scope,guide.object,guide.intake,guide.other,guide.page,guide.hints,guide.refs,guide.version])}
      owner={owner} instruction={focusTask?command:""} context={focusTask?{...guide,prefer:focusTask}:guide} disabled={disabled} close={()=>{setFocusTask(undefined);setView("now");}}/>
  </div>;
  return <section className={css.desk} aria-label="本次核对">
    <div className={css.heading}>
      {view==="now"?<>
        <small>{guide&&book&&!publication?props.section||cue:cue}{busy?" · 查证中":cloud&&online?" · 联网与 AI":cloud?" · AI":online?" · 联网":""}</small>
        <div className={css.controls}>
          {ordered.length>1&&!available.length&&!data?.blockers.length&&<button type="button" aria-label="查看下一项" onClick={()=>setCursor(i=>i+1)}>{cursor%ordered.length+1} / {ordered.length}<ChevronRight size={13}/></button>}
          <button type="button" title="更多" aria-label="更多" onClick={()=>setView("menu")}><Ellipsis size={19}/></button>
        </div></>:<><strong>{title}</strong><button type="button" onClick={()=>setView("now")}>返回</button></>}
    </div>
    {view==="menu"&&<div className={css.menu}>
      <button type="button" onClick={()=>{forget(owner);allowCompare(false);lastSubject.current=null;showTurn(undefined);setView("now");setNotice("已清除这个标签页的问答线索。");}}>清除问答线索</button>
      <button type="button" onClick={()=>setView("tasks")}>整理任务与记录</button>
      <button type="button" onClick={()=>setView("batch")}>批量核对书目</button>
      <button type="button" onClick={()=>setView("settings")}>联网与 AI 用量</button>
      <button type="button" onClick={()=>setView("check")}>查看全部依据</button>
      <button type="button" onClick={()=>setView("compare")}>选择材料对读</button>
      {tools&&<button type="button" onClick={()=>{setView("now");tools();}}>逐栏编辑</button>}
      {tools&&<button type="button" onClick={()=>{setView("now");tools(true);}}>手动联网检索</button>}

    </div>}
    {view==="now"&&canCompare&&!selected.length&&!priority&&!data?.blockers.length&&<div className={css.actions}>
      <button type="button" disabled={!idle} onClick={()=>ask("对比上一页和当前条目，有哪些区别？")}>与上一页比较</button>
    </div>}
    {view==="now"&&!!selected.length&&<div className={css.actions}>
      <button type="button" className={css.primary} onClick={()=>setView("tasks")}>整理选中的 {selected.length} 项</button>
      {selected.length===2&&<button type="button" disabled={!idle} onClick={()=>ask("比较选中的两项，有什么区别？")}>比较这两项</button>}
      {selected.every(r=>r.edition_id)&&<button type="button" onClick={()=>setView("batch")}>核对所选版本</button>}
    </div>}
    {view==="answer"&&(answering&&turn?
      <IntelligentAnswer key={turn.number} input={{question:turn.question,context:turn.context,follow:turn.follow,...turn.trail}}
        ready={subject=>{lastSubject.current=subject?{key:pageKey,item:{kind:subject.kind,id:subject.id,edition_id:subject.edition_id}}:null;}}
        targets={{fields:here?.id?destinations:[],apply:insertAnswer}}
        automatic={automatic} online={online} cloud={cloud} disabled={!idle} owner={owner} onAsk={ask}/>:
      <div role="status"><small>内容已变，已收起旧答复。</small><p>{liveAdvice||"可以按当前内容重新提问。"}</p></div>)}
    {view==="now"&&props.manuscript}
    {(book||kind==="scholar")&&!publication&&<EntrySuggestions desk={props} visible={view==="now"}
      enabled={entryOn&&idle&&!inTask&&(book||!!guide?.scholar)}/>}
    {douban&&view==="now"&&<div className={css.editionRef}>
      <div className={css.actions}><a target="_blank" rel="noreferrer" href={douban.url}>{douban.label} <ArrowUpRight size={13}/></a>
        {tools&&douban.isbn&&["manual","work","bibliography"].includes(guide?.section||"")&&<button type="button" onClick={()=>tools(true)}>比对书目</button>}
      </div>
      <small>{douban.issue}{douban.isbn?"ISBN "+douban.isbn:"按书名检索"} · 版本以版权页为准</small>
    </div>}
    {view==="now"&&(!props.manuscript||!!data?.blockers.length||!!priority||!!guide?.jump&&guide.prefer==="consistency")&&<div className={css.focus} aria-live="polite"
      data-fallback={!data?.blockers.length&&!priority&&!available.length?"yes":undefined}>
      {data?.blockers.length?<><strong>有 {data.blockers.length} 项影响发布</strong><p>{data.blockers[0]}</p>
        <button type="button" onClick={()=>setView("check")}>查看要求</button></>:
        manual&&available.length?<><strong>{String(manual.fields.title||values.title||manual.source_label)}</strong>
          <p>{safeLink(manual.source_url)?<a href={manual.source_url} target="_blank" rel="noreferrer">{manual.source_label}</a>:manual.source_label}
            {" · "}{available.map(f=>labels[f]).join("、")}</p>
          <button type="button" disabled={!idle||busy} onClick={()=>prefill(available)}>填入 {available.length} 个空栏</button>
          <button type="button" onClick={()=>setView("check")}>逐项核对</button></>:
        lookup?<><strong>可用 {lookup} 补全书目</strong><p>仅用该编号查询 {lookup==="DOI"?"Crossref":"Open Library"}。</p>
          <button type="button" disabled={busy||!idle} onClick={()=>void request("","lookup")}>联网查这一本</button></>:
        priority?<><strong>{labels[priority.field]}{priority.category==="review"?"需要复核":"可以补充"}</strong>
          <p>{priority.reason||(priority.current?`当前填写的是“${priority.current}”`:"")}{priority.reason&&top?"。":priority.current&&top?"，":""}
            {top&&<>{origin&&safeLink(origin.url)?<a href={origin.url} target="_blank" rel="noreferrer">{origin.page?"第 "+origin.page+" 页":origin.label}</a>:origin?.page?"第 "+origin.page+" 页":origin?.label}写的是“{top.value}”</>}</p>
          {usable?<button type="button" disabled={!idle||busy} onClick={()=>void request("","fill",priority)}>填入草稿</button>:
            priority.reason&&props.onLocate?<button type="button" onClick={()=>props.onLocate?.(priority.field)}>定位字段</button>:
            <button type="button" onClick={()=>setView("check")}>核对依据 <ChevronRight size={14}/></button>}
        </>:<><strong>{String(values.title||"从当前材料开始").slice(0,52)}</strong>
          <p>{suggestion}</p>
          {book?<button type="button" onClick={()=>setView("check")}>查看核对结果</button>:
            <button type="button" onClick={()=>setView(data?.links.length?"check":"compare")}>{data?.links.length?"查看关联材料":"查找关联材料"} <ChevronRight size={14}/></button>}</>}
    </div>}
    {view==="now"&&guide&&<button className={css.special} type="button" disabled={disabled} onClick={()=>setView("guide")}>
      {tasks(guide)[0]==="prose"&&guide.destination?"起草"+guide.destination.label:names[tasks(guide)[0]]}<ChevronRight size={14}/></button>}
    {view==="now"&&suggested&&!publication&&!priority&&!selected.length&&<button type="button"
      disabled={!idle||busy} onClick={()=>ask(suggested)}>{suggested}</button>}
    {view==="now"&&book&&!publication&&<References key={JSON.stringify([owner,edition,version,query])}
      owner={owner} category="book" disabled={!idle||busy} initial={query.length<=64?query:""}
      lookup={signed?{term:identifier,run:()=>void request("","lookup")}:undefined}/>}
    {view==="compare"?<Materials owner={owner} object={props.object} initial={command} cloud={cloud}/>:view!=="settings"&&view!=="menu"&&<>
    {automatic&&command.trim()&&wantsAnswer(command,book)&&<small>公开学术问题会自动查论文并交给云端模型。只查本馆时请写“不要联网”。</small>}
    <div className={css.ask}>
      <input aria-label="给助手布置任务" maxLength={240} value={command} placeholder={answering?"继续问，或输入其他名称…":book?"还想核对什么？":guide?.section==="reading_path"?"对读《书名》和《书名》":answerPrompt(guide?.section)}
        onChange={e=>setCommand(e.target.value)} onKeyDown={e=>{if(e.key==="Enter"&&!e.nativeEvent.isComposing){e.preventDefault();void request(command);}}}/>
      <button type="button" aria-label="执行任务" disabled={!idle||busy} onClick={()=>void request(command)}><ArrowUp size={17}/></button>
    </div>
    {view==="check"&&<div className={css.actions}>{quick.map(([label,text])=><button key={text} type="button" disabled={!idle||busy} onClick={()=>void request(text)}>{label}</button>)}

      <button type="button" onClick={()=>setView("compare")}>对读</button>

    </div>}</>}
    {view==="settings"&&<>
      {(book||kind==="scholar")&&<>
        <label><input type="checkbox" checked={entryOn} onChange={e=>{
          const on=e.target.checked;setEntryChoice({owner,enabled:on});
          try{localStorage.setItem("stl:entry:"+owner,on?"on":"off");}catch{/* Current session only. */}
        }}/>输入书号、书名或学者姓名后自动查证</label>
        <small>按书名或 ISBN 查找版本和学术资料。云端模型会根据公开摘录拟写简介、复核出处。本馆原文只在本机比对。</small>
      </>}
      <label><input type="checkbox" checked={automatic} onChange={e=>changeAutomatic(e.target.checked)}/>学术提问自动查论文并回答 完整回答</label>
      <small>提问后按公开名称检索。将问题、入选摘要和本馆公开条目交给云端模型。可随时关闭，改为逐次确认。</small>
      <label><input type="checkbox" checked={online} onChange={e=>setOnline(e.target.checked)}/>常规核对时检索开放资料</label>
      <small>只查询 ISBN、DOI、题名、公开姓名或主题。使用 Open Library、Crossref 或开放参考资料。</small>
      <label><input type="checkbox" checked={cloud} onChange={e=>setCloud(e.target.checked)}/>常规核对时使用 Workers AI</label>
      <small>请只输入可公开的短指令。每次最多发送 16 行书目信息或材料标题。</small>
      <button type="button" onClick={()=>setView("now")}>回到当前任务</button>
      {edition&&<label><input type="checkbox" checked={auto} onChange={e=>setAuto(e.target.checked)}/>自动填入无冲突的空白 ISBN</label>}
      <DailyUsage key={owner} owner={owner}/>
      <button type="button" onClick={()=>setView("batch")}>批量核对书目</button>
    </>}
    {notice&&<p role="status" className={css.note}>{notice}</p>}
    {!!pendingUndo.length&&<button type="button" disabled={!idle} onClick={()=>{
      props.manual?.undo(pendingUndo);setManualUndo([]);
    }}><Undo2 size={14}/> 撤销本次预填</button>}
    {!!undoable.length&&<button type="button" disabled={!idle||!lastFill} onClick={()=>void request("","undo")}><Undo2 size={14}/> 撤销填入的 {undoable.length} 项</button>}
    {view==="check"&&data&&<div className={css.results}>
      {data.steps&&<small>{data.steps}</small>}
      {data.blockers.length>0&&<details data-disclosure="collection" open><summary>发布前必须处理 · {data.blockers.length}</summary>
        {data.blockers.map((t,i)=><p key={i}>{t}</p>)}</details>}
      {Object.entries(categories).map(([group,label])=>{
        const groupRows=rows.filter(r=>r.category===group);
        return groupRows.length>0&&<details data-disclosure="collection" key={group} open={group==="review"||group==="missing"&&!rows.some(e=>e.category==="review")}>
          <summary>{label} · {groupRows.length}</summary>
          {groupRows.map(row=><article key={row.field} data-review={group==="review"}>
            <header><strong>{labels[row.field]}</strong>{props.onLocate&&<button type="button" onClick={()=>props.onLocate?.(row.field)}>定位<ChevronRight size={13}/></button>}</header>
            {row.reason&&<p>{row.reason}</p>}
            {row.current&&<small>当前 · {row.current}</small>}
            {row.options.map(opt=><details key={opt.value} data-disclosure="collection" className={css.evidence}>
              <summary>{opt.value} <small> · {opt.sources.length} 处依据</small></summary>
              {opt.sources.map((s,i)=><div key={i}>{safeLink(s.url)?<a href={s.url} target="_blank" rel="noreferrer">{s.label}{s.page?" · 第 "+s.page+" 页":""}<ArrowUpRight size={12}/></a>:s.label}<p>{s.quote}</p></div>)}
            </details>)}
            <div className={css.actions}>
              {available.includes(row.field)&&<button type="button" disabled={!idle||busy} onClick={()=>prefill([row.field])}><Check size={14}/> 填入草稿</button>}
              {props.apply&&eligible(row,values,edited,fields)&&<button type="button" disabled={!idle||busy} onClick={()=>void request("","fill",row)}><Check size={14}/> 填入草稿</button>}
              {group==="missing"&&<button type="button" onClick={()=>setSkipped([...skipped,row.field])}>本次略过</button>}
            </div>
          </article>)}
        </details>;
      })}
      {data.links.length>0&&<details data-disclosure="collection" open={!book||!!data.draft}><summary>关联材料 · {data.links.length}</summary>
        {data.links.map((r,i)=><article key={i}><small>{r.rank?"选读 "+r.rank+" · ":""}{r.kind}</small>
          <p>{safeLink(r.url)?<a href={r.url} target="_blank" rel="noreferrer">{r.label}<ArrowUpRight size={13}/></a>:r.label}</p>{r.text}</article>)}</details>}
      {data.draft&&<article><strong>导读草稿 · 待核实</strong><p>{data.draft}</p>
        {props.insertIntroduction&&<button type="button" onClick={()=>props.insertIntroduction?.(data.draft)}>填入空白导语</button>}
        <button type="button" onClick={async()=>{try{await navigator.clipboard.writeText(data.draft);setNotice("已复制导读草稿。");}catch{setNotice("请选中文字复制。");}}}>复制</button></article>}
      {data.notes.map((n,i)=><p key={i} className={css.note}>{n}</p>)}
      {skipped.length>0&&<button type="button" onClick={()=>setSkipped([])}>恢复本次略过的栏目</button>}
      {prefs&&<details data-disclosure="collection"><summary>空栏提醒偏好</summary><small>仅隐藏补充建议。冲突与发布要求始终显示。</small>
        {Array.from(new Set([...data.entries.filter(e=>e.category==="missing").map(e=>e.field),...prefs.library,...prefs.object])).map(field=>
          <div key={field} className={css.actions}><strong>{labels[field]}</strong>
            {(["object","library"] as const).map(scope=>{
              const hide=!prefs[scope].includes(field);
              const title=(hide?"略过":"恢复")+(scope==="library"?"全馆":"本版");
              return <button type="button" disabled={busy} key={scope} onClick={async()=>{
                if(scope==="library"&&!await confirmAction(`要${title}的“${labels[field]}”空栏提醒吗？这会影响所有管理员。`))return;
                void request("","preference",{field} as Entry,scope,hide);
              }}>{title}</button>;
            })}</div>)}
      </details>}
    </div>}
  </section>;
}
