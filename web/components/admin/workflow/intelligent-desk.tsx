"use client";

import { createContext, useContext, useEffect, useLayoutEffect, useRef, useState } from "react";
import { ArrowUpRight, ArrowUp, Check, ChevronRight, Ellipsis, Undo2 } from "lucide-react";
import { subscribeToSessionChanges } from "@/lib/api";
import { EditorTools } from "./intelligent-tools";
import { post } from "./intelligent-client";
import { Materials, type RefItem } from "./intelligent-materials";
import type { ManualMetadataCandidate } from "./manual-metadata-prefill";
import { confirmAction } from "@/lib/ui-dialog";
import { context, eligible, labels, prefillFields, safeLink, warning, type Entry, type Fill, type Kind,
  type Preferences, type Result, type Choice, type Job } from "./intelligent-state";
import {IntelligentGuide} from "./intelligent-guide";
import {References} from "./intelligent-references";
import {hintsFor,names,requestedTask,tasks,type GuideContext,type Task} from "./guide-context";
import css from "./intelligent-desk.module.css";

type Props = {
  manuscript?: React.ReactNode;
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

function Queue({owner,online,cloud}:{owner:string;online:boolean;cloud:boolean}){
  const [choices,setChoices]=useState<Choice[]>([]),[checked,setChecked]=useState<string[]>([]);
  const [job,setJob]=useState<Job|null>(null),[busy,setBusy]=useState(false),[message,setMessage]=useState("");
  const active=useRef<AbortController|null>(null);
  async function run(action:string){
    if(active.current)return;
    const ctrl=new AbortController();
    active.current=ctrl;setBusy(true);setMessage("");
    try{
      if(action==="list"){
        const result=await post<{choices:Choice[];scheduler:boolean}>(owner,{action},ctrl.signal);
        setChoices(result.scheduler?result.choices:[]);setChecked([]);
        if(!result.scheduler)setMessage("后台调度未配置。");
        else if(!result.choices.length)setMessage("没有待核对的草稿。");
      }else{
        const items=action==="start"?choices.filter(c=>checked.includes(c.id)).map(({id,version})=>({id,version})):undefined;
        const result=await post<{job:Job|null}>(owner,{action,online,cloud,items},ctrl.signal);
        setJob(result.job);if(action==="start"){setChoices([]);setChecked([]);}
      }
    }catch{if(!ctrl.signal.aborted)setMessage("批次状态未确认，请刷新进度。");}
    finally{active.current=null;if(!ctrl.signal.aborted)setBusy(false);}
  }
  useEffect(()=>{
    const stop=subscribeToSessionChanges(()=>{active.current?.abort();setJob(null);setChoices([]);});
    return ()=>{active.current?.abort();stop();};
  },[]);
  const running=job?.state==="running",finished=!job||job.state==="complete";
  const groups=new Map<string,number[]>();
  job?.results.forEach((r,i)=>r.fields?.forEach(f=>groups.set(f,[...(groups.get(f)||[]),i])));
  const states:Record<string,string>={running:"核对中",complete:"已完成",paused:"已暂停",tomorrow:"保留实时额度，次日继续"};
  return <details data-disclosure="collection" onToggle={e=>{if(e.currentTarget.open)void run("status");}}>
    <summary>后台批次 {job&&" · "+job.done+" / "+job.total}</summary>
    {job&&<><progress value={job.done} max={job.total}/><p>{states[job.state]} · 每分钟最多一本</p>
      {Array.from(groups).filter(([,books])=>books.length>1).map(([field,books])=><details key={field} data-disclosure="collection">
        <summary>{books.length} 本要核对{labels[field]||"同一栏"}</summary>
        {books.map(i=>{const r=job.results[i];return <p key={r.edition}><a target="_blank" rel="noreferrer"
          href={`/admin/library/works/${r.work}?edition=${r.edition}`}>打开第 {i+1} 本</a></p>;})}
      </details>)}
      {job.results.map((r,i)=><p key={r.edition}>{r.work?<a href={"/admin/library/works/"+r.work+"?edition="+r.edition} target="_blank" rel="noreferrer">第 {i+1} 本 · {r.review} 项复核，{r.missing} 项可补{r.fallback?" · 有资料未能读取":""}</a>:"第 "+(i+1)+" 本已变化，跳过"}</p>)}</>}
    <div className={css.actions}>
      <button type="button" disabled={busy} onClick={()=>void run("status")}>刷新进度</button>
      {finished?<button type="button" disabled={busy} onClick={()=>void run("list")}>选择近期草稿</button>:<>
        <button type="button" disabled={busy} onClick={()=>void run(running?"pause":"resume")}>{running?"暂停":"继续"}</button>
        <button type="button" disabled={busy} onClick={async()=>{if(await confirmAction("结束本批核对并移除进度记录？书目不变。"))void run("cancel");}}>结束批次</button></>}
    </div>
    {choices.map(c=><label key={c.id}><input type="checkbox" checked={checked.includes(c.id)}
      onChange={e=>setChecked(e.target.checked?[...checked,c.id]:checked.filter(id=>id!==c.id))}/>{c.title}</label>)}
    {choices.length>0&&<><small>仅核对已保存草稿 · {online?"含开放检索":"馆内"}{cloud&&online?" · AI 只比较公开记录的差异":""} · 不改书目</small>
      <button type="button" disabled={busy||!checked.length} onClick={()=>void run("start")}>核对所选 {checked.length} 本</button></>}
    {message&&<p role="status">{message}</p>}
  </details>;
}

const categories={review:"建议复核",missing:"可以补充",checked:"与来源一致"};
export function IntelligentDesk(props:Props){
  const {owner,edition="",version="",kind,values,disabled,edited=[],fields=[],publication=false}=props;
  const book=kind==="catalog"||kind==="manual";
  const guide=props.guide??(kind==="manual"?{section:"work",prefer:"edition" as const,hints:hintsFor("work",values)}:undefined);
  const tools=useContext(EditorTools);
  const [view,setView]=useState<"now"|"guide"|"check"|"compare"|"settings"|"menu">("now");
  const [focusTask,setFocusTask]=useState<Task|undefined>(undefined);
  const [cursor,setCursor]=useState(0);
  const [online,setOnline]=useState(false),[cloud,setCloud]=useState(false),[auto,setAuto]=useState(false);
  const [result,setResult]=useState<(Result&{key:string})|null>(null),[busy,setBusy]=useState(false);
  const [command,setCommand]=useState(""),[notice,setNotice]=useState(""),[undo,setUndo]=useState<Fill[]>([]);
  const [skipped,setSkipped]=useState<string[]>([]);
  const [lastFill,setLastFill]=useState("");
  const [manualUndo,setManualUndo]=useState<string[]>([]);
  const active=useRef<AbortController|null>(null),scheduled=useRef<number|undefined>(undefined);
  const key=JSON.stringify([owner,kind,edition,version,props.object,props.guide?.section,props.guide?.scope,context(values),values.document_type,edited,online,cloud,auto,publication,props.manual?.shared,props.manual?.pending]);
  const current=useRef({props,key});
  useLayoutEffect(()=>{current.current={props,key};});
  const data=result?.key===key?result:null;
  const idle=!disabled&&(!edition||!!version);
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
    await post(owner,{...client,action:"verify",fingerprint},ctrl.signal);
    if(!valid(ctrl))return;
    if(reverse)setAuto(false);
    setCursor(0);
    setLastFill(reverse?"":fingerprint);
    current.current.props.apply?.(items);
    setUndo(last=>reverse?[]:[...last.filter(i=>!items.some(j=>j.field===i.field)),...items]);
    setNotice(reverse?"已撤销，保留之后的手工修改。":"已填入草稿，尚未保存。");
  }
  async function request(intent:string,action:"review"|"fill"|"undo"|"preference"|"lookup"|"local"="review",item?:Entry,scope?:string,hidden?:boolean){
    if(!idle||current.current.key!==key)return;
    const target=action==="review"?requestedTask(intent,guide):undefined;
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
    const stop=subscribeToSessionChanges(()=>{active.current?.abort();setResult(null);setUndo([]);setManualUndo([]);setOnline(false);setCloud(false);});
    return ()=>{active.current?.abort();stop();};
  },[]);
  useEffect(()=>{
    if(!idle||(!edition&&!String(values.title??"").trim()&&kind!=="manual"))return;
    scheduled.current=window.setTimeout(()=>void latestRequest.current(publication?"发布质检":"","local"),1500);
    return ()=>{window.clearTimeout(scheduled.current);active.current?.abort();};
  },[key,idle,publication,edition,values.title,kind]);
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
  const suggestion=first&&book?first.kind+" · "+first.label:
    !book&&related?`馆内找到 ${related} 部作品。`+(data?.links.some(l=>l.kind.includes("原页"))?"可回到原页核对。":"先核对署名和版本。"):
    props.advice||(data?"暂无明显冲突。可以继续补录或查证。":!edition&&!String(values.title??"").trim()?"填写题名，或直接输入任务。":"正在整理当前材料…");
  const cue=book?(publication?"上架前检查":"书目核对"):props.manuscript?"正文出处":props.section||"策展";
  const usable=priority&&props.apply&&eligible(priority,values,edited,fields);
  const title=view==="settings"?"来源与用量":view==="compare"?"对读":view==="menu"?"更多":"核对明细";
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
      <button type="button" onClick={()=>setView("settings")}>联网与 AI 用量{edition?" · 批次":""}</button>
      <button type="button" onClick={()=>setView("check")}>查看全部依据</button>
      <button type="button" onClick={()=>setView("compare")}>选择材料对读</button>
      {tools&&<button type="button" onClick={()=>{setView("now");tools();}}>逐栏编辑</button>}
      {tools&&<button type="button" onClick={()=>{setView("now");tools(true);}}>手动联网检索</button>}

    </div>}
    {view==="now"&&props.manuscript}
    {view==="now"&&(!props.manuscript||!!data?.blockers.length||!!priority||!!guide?.jump&&guide.prefer==="consistency")&&<div className={css.focus} aria-live="polite">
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
    {view==="now"&&book&&!publication&&<References key={JSON.stringify([owner,edition,version,query])}
      owner={owner} category="book" disabled={!idle||busy} initial={query.length<=64?query:""}
      lookup={signed?{term:identifier,run:()=>void request("","lookup")}:undefined}/>}
    {view==="compare"?<Materials owner={owner} object={props.object} initial={command} cloud={cloud}/>:view!=="settings"&&view!=="menu"&&<>
    <div className={css.ask}>
      <input aria-label="给助手布置任务" maxLength={240} value={command} placeholder={book?"还想核对什么？":guide?.section==="reading_path"?"对读《书名》和《书名》":"找作品、比观点、拟导读…"}
        onChange={e=>setCommand(e.target.value)} onKeyDown={e=>{if(e.key==="Enter"&&!e.nativeEvent.isComposing){e.preventDefault();void request(command);}}}/>
      <button type="button" aria-label="执行任务" disabled={!idle||busy} onClick={()=>void request(command)}><ArrowUp size={17}/></button>
    </div>
    {view==="check"&&<div className={css.actions}>{quick.map(([label,text])=><button key={text} type="button" disabled={!idle||busy} onClick={()=>void request(text)}>{label}</button>)}

      <button type="button" onClick={()=>setView("compare")}>对读</button>

    </div>}</>}
    {view==="settings"&&<>
      <small>以下设置只影响本页的任务输入框和批次。勾选后，提交任务才会查询。</small>
      <label><input type="checkbox" checked={online} onChange={e=>setOnline(e.target.checked)}/>核对时检索开放资料</label>
      <small>只查询 ISBN、DOI、题名或公开主题。使用 Open Library、Crossref 或开放参考资料。</small>
      <label><input type="checkbox" checked={cloud} onChange={e=>setCloud(e.target.checked)}/>允许 Workers AI 辅助核对</label>
      <small>请只输入可公开的短指令。每次最多发送 16 行书目信息或材料标题。</small>
      <button type="button" onClick={()=>setView("now")}>回到当前任务</button>
      {edition&&<label><input type="checkbox" checked={auto} onChange={e=>setAuto(e.target.checked)}/>自动填入无冲突的空白 ISBN</label>}
      {data&&<p>{!data.configured?"模型未配置":data.quota.used===undefined?"额度记录暂不可用":
        "今日预扣及已用 "+data.quota.used+" / "+data.quota.limit+" Neurons · 最多还可调用 "+data.quota.calls+" 次"} · 北京时间 08:00 刷新</p>}
      {edition&&<Queue owner={owner} online={online} cloud={cloud}/>}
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
