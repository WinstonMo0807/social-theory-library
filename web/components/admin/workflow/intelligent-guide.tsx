"use client";

import {useEffect,useLayoutEffect,useRef,useState} from "react";
import {ArrowUpRight,ChevronRight,Undo2} from "lucide-react";
import {subscribeToSessionChanges} from "@/lib/api";
import {relevantDraft,selectedRefs} from "./page-context";
import {draftEvent,post} from "./intelligent-client";
import {References} from "./intelligent-references";
import {initialLines,missingEvidence,names,isNamedPair,selectLines,selectionProblem,taskHints,tasks,type GuideContext,type Hint,type Line,type Task} from "./guide-context";
import type {Result} from "./intelligent-state";
import css from "./intelligent-guide.module.css";

type Anchor={passage:string;revision:string;edition:string;work:string;digest:string};
function readPin(owner:string):Anchor|null{
  try{
    const v=JSON.parse(sessionStorage.getItem("stl:pin:"+owner)||"null");
    if(!v||!["work","edition","passage","revision"].every(k=>typeof v[k]==="string"&&/^[a-f0-9-]{36}$/i.test(v[k]))
        ||!/^[a-f0-9]{64}$/.test(v.digest))return null;
    return {work:v.work,edition:v.edition,passage:v.passage,revision:v.revision,digest:v.digest};
  }catch{return null;}
}
type Reply=Pick<Result,"archive_ref"|"quota"|"configured"|"fingerprint"|"notes">&{
  skills?:{id:string;label:string;rule:string}[];
  pins?:Record<string,Anchor>;rows:Line[];ready:boolean;choice:{kind:string;rows?:number[];cue?:string;text?:string}|null;
};
const copy:Record<Task,[string,string,Hint["kind"]]>={
  edition:["选出能区分两个版本的出版信息。","书名或版次","name"],
  structure:["对照原页，检查篇名、署名和目录顺序。","输入目录标题","heading"],
  identity:["核对署名和分工。同名时，请对照年代和著作。","署名，如李明 译","role"],
  taxonomy:["对照馆内分类，分清研究对象和分析方法。","输入学科、主题或概念","term"],
  attribution:["对照上下文，分清作者的话和引述。","书中用过的词","term"],
  relation:["对照出处，核对谁回应了谁。","另一方的名称","name"],
  reading:["选好材料，拟一个具体的阅读问题。","这次想弄清什么？","goal"],
  prose:["选好依据，先看一句短稿。","想介绍什么？","goal"],
  consistency:["对照两处说法，找出要复核的差异。","要核对的名称或年份","name"],
};
const roles:Partial<Record<Hint["kind"],string>>={name:"名称",goal:"目标",role:"署名",term:"检索词",heading:"目录",year:"时间",description:"公开说明",caption:"图注",stage:"阶段"};
function headline(task:Task,label:string){
  switch(task){
    case "edition":return `请对照两版的${label}`;
    case "identity":return label==="同名"?"可能有同名人物":`请核对${label}的署名`;
    case "taxonomy":return label==="仅提及"?"可能只提到了这个名称":`请核对是否属于${label}`;
    case "relation":return label==="仅可比较"?"可以比较，关系尚无依据":`请核对是否有${label}的依据`;
    case "attribution":return `这段话可能是${label}`;
    case "reading":return `建议${label}`;
    case "prose":return `${label}草稿`;
    case "consistency":return `请核对两处的${label}`;
    case "structure":return `请核对目录中的${label}`;
  }
}
type Props={owner:string;context:GuideContext;instruction?:string;disabled?:boolean;close:()=>void};
export function IntelligentGuide({owner,context,disabled,close,instruction=""}:Props){
  const options=tasks(context);
  const [task,setTask]=useState<Task>(options[0]);
  const [last,setResult]=useState<(Reply&{key:string})|null>(null),[busy,setBusy]=useState(false);
  const [notice,setNotice]=useState(""),[extra,setExtra]=useState<Hint[]>([]),[value,setValue]=useState("");
  const [kind,setKind]=useState<Hint["kind"]>(context.section==="media"?"caption":context.section==="timeline"?"year":copy[task][2]);
  const [ids,setIds]=useState<number[]>([]),[consent,setConsent]=useState(false);
  const [applied,setApplied]=useState("");
  const [anchor,setAnchor]=useState(()=>readPin(owner));
  const [usePin,setUsePin]=useState(false);
  const canBring=!context.passage&&["prose","taxonomy","reading","relation","attribution","consistency"].includes(task);
  const [shelf,setShelf]=useState(false);
  const [material,setMaterial]=useState<NonNullable<GuideContext["refs"]>>([]);
  function pin(item:Anchor|null){
    try{
      if(item)sessionStorage.setItem("stl:pin:"+owner,JSON.stringify(item));
      else sessionStorage.removeItem("stl:pin:"+owner);
      setAnchor(item);
      setUsePin(false);setConsent(false);
      setNotice(item?"已保留这段原文的位置。换页后可再次核对。":"已移除原文位置。");
    }catch{setNotice("浏览器无法保留位置。请在当前页核对。");}
  }
  function includeShelf(){
    try{
      const items=JSON.parse(sessionStorage.getItem("stl:compare:"+owner)||"[]");
      const list=Array.isArray(items)?items.filter(r=>r?.id&&r.kind!=="issue"&&(!context.placement||r.kind==="work")&&
        (r.id!==context.object?.id||r.kind!==context.object?.kind||r.edition_id!==context.object?.edition_id)):[];
      if(list.length+selectedRefs(context).length>8){setNotice("一次最多使用 8 项。请先减少对读材料。");return;}
      if(!list.length){setNotice("请先返回，在“更多”里选择材料对读。");return;}
      setMaterial(list);setShelf(true);changed();
    }catch{setNotice("请重新选择对读材料。");}
  }
  const controller=useRef<AbortController|null>(null);
  const {jump,destination:prose,readingDestination,scholar,scope,hints,pageDraft,...args}=context;
  const namedPair=task==="reading"&&isNamedPair(instruction,context);
  const destination=task==="reading"?readingDestination:task==="prose"?prose:undefined;
  const combined=[...selectedRefs(context),...(shelf?material:[])].filter((r,i,a)=>a.findIndex(v=>v.id===r.id&&v.kind===r.kind&&v.edition_id===r.edition_id)===i);
  const relevant=taskHints(task,hints);
  if(task==="reading"&&(/对读/.test(instruction)||(shelf&&combined.length>=2))&&!context.placement&&
      !relevant.some(h=>h.kind==="goal"&&h.value.includes("对读")))
    relevant.unshift({kind:"goal",value:"为两项材料拟一个对读问题"});
  const facts=relevantDraft(context,task,instruction,extra);
  const frame=pageDraft?{section:context.section,tab:/^[A-Za-z0-9_-]{1,64}$/.test(pageDraft.tab)?pageDraft.tab:undefined,dirty:pageDraft.dirty,facts,total:namedPair?0:combined.length}:undefined;
  const body={action:"guide",...args,task,instruction,frame,...(usePin&&canBring&&anchor?{pin:anchor}:{}),refs:namedPair?[]:combined.slice(0,8),hints:[...relevant,...extra].slice(0,12),
    command:extra.filter(h=>h.kind==="term"||h.kind==="name").at(-1)?.value||""};
  const requestKey=JSON.stringify([body,owner,scope,pageDraft?.tab,pageDraft?.selected]);
  const result=last?.key===requestKey?last:null;
  const includesQuestion=result?.rows.some((r,i)=>r.draft&&ids.includes(i+1));
  const latest=useRef({disabled,destination,requestKey});
  useLayoutEffect(()=>{latest.current={disabled,destination,requestKey};});
  async function check(mode:"local"|"cloud"|"apply"){
    controller.current?.abort();
    const ctrl=new AbortController();
    controller.current=ctrl;setBusy(true);setNotice("");
    const cloud=mode==="cloud";
    try{
      const reply=await post<Reply>(owner,{...body,cloud,selected:cloud?ids:[],allow_excerpt:cloud&&consent,allow_question:!!(cloud&&includesQuestion&&consent),
        fingerprint:mode==="local"?undefined:result?.fingerprint},ctrl.signal);
      if(ctrl.signal.aborted||latest.current.requestKey!==requestKey)return;
      if(mode==="apply"){
        const field=latest.current.destination;
        const draft=result?.choice?.text;
        if(field&&!field.value&&draft&&!latest.current.disabled){
          field.change(draft);setApplied(draft);
          draftEvent(owner,result?.archive_ref,"insert",[{field:field.label,value:draft}],()=>setNotice("填入变动未能归档。"));
        }else setNotice("栏目已有内容或已锁定。请对照短稿手动编辑。");
        return;
      }
      setResult({...reply,key:requestKey});
      if(!cloud){setIds(initialLines(reply.rows,task));setConsent(false);}
      else setConsent(false);
      if(cloud&&!reply.choice)setNotice("没能核实这条建议。请打开来源核对。");
    }catch(e){
      if(!ctrl.signal.aborted){
        if(!cloud||!result)setResult(null);
        setConsent(false);setNotice(e instanceof Error?e.message:"没有读到资料。请重新查找。");
      }
    }finally{if(!ctrl.signal.aborted)setBusy(false);}
  }
  const load=useRef(check);
  useLayoutEffect(()=>{load.current=check;});
  useEffect(()=>{
    const stop=subscribeToSessionChanges(()=>{controller.current?.abort();setResult(null);setIds([]);setApplied("");setBusy(false);setNotice("账户已切换。请重新打开助手。");});
    const timer=window.setTimeout(()=>void load.current("local"),facts.length?320:0);
    return ()=>{window.clearTimeout(timer);controller.current?.abort();stop();};
  },[requestKey,facts.length]);
  const choice=result?.choice;
  const group=result?.rows.some((r,i)=>r.group&&ids.includes(i+1));
  const quota=result?.quota;
  const problem=result?selectionProblem(task,result.rows,ids):"";
  const enabled=Boolean(result?.configured&&quota?.calls&&result.ready&&!problem&&(!(group||includesQuestion)||consent));
  const changed=()=>{controller.current?.abort();setConsent(false);setNotice("");setResult(null);};
  // Once the editor changes a suggestion, retyping it must not restore undo.
  if(applied&&destination?.value!==applied)setApplied("");
  const add=()=>{
    if(value.trim()&&extra.length+relevant.length<12){
      changed();setExtra([...extra,{kind,value:value.trim()}]);setValue("");
    }
  };
  const mainLabel=task==="prose"&&destination?"起草"+destination.label:names[task];
  const row=(r:Line,i:number,select:boolean)=><div className={css.line} key={i}>
    <label>{select&&r.allowed&&<input type="checkbox" checked={ids.includes(i+1)} disabled={busy||(!ids.includes(i+1)&&ids.length>=16)}
        onChange={()=>{
          const next=selectLines(result!.rows,ids,i+1);
          setNotice(next===ids?"请少选几行。原文需要和前后文一起选中。":"");
          setConsent(false);setIds(next);
        }}/>}
      <span><small>{r.title}{!r.allowed?" · 仅馆内":""}</small>{r.text}</span></label>
    {r.role==="passage"&&result?.pins?.[r.group]&&<button type="button" onClick={()=>pin(result.pins![r.group])}
      disabled={busy||anchor?.passage===r.group}>{anchor?.passage===r.group?"已保留":"留作依据"}</button>}
    {r.url&&/^\/(admin|reader)\//.test(r.url)&&<a href={r.url} target="_blank" rel="noreferrer" aria-label={"打开"+r.title}><ArrowUpRight size={16}/></a>}
  </div>;
  return <section className={css.guide} aria-label="核对当前栏目">
    <header>{options.length>1?<select data-stl-select aria-label="核对内容" value={task} onChange={e=>{
      const t=e.target.value as Task;changed();setUsePin(false);setTask(t);setApplied("");setExtra([]);setValue("");setKind(copy[t][2]);
    }}>{options.map(t=><option value={t} key={t}>{t==="prose"&&prose?"起草"+prose.label:names[t]}</option>)}</select>:<strong>{mainLabel}</strong>}
      <button type="button" onClick={close}>返回</button></header>
    {facts.length>0&&<small>已带入{facts.length}项表单内容。{task==="reading"&&result?.rows.some(r=>r.draft&&r.allowed)?"发送前请勾选要用的问题。":"只在馆内核对。"}</small>}
    {instruction&&<small>本次要求 · {instruction}</small>}
    {!!result?.skills?.length&&<details data-disclosure="collection"><summary>本次核对标准</summary>
      {result.skills.map(s=><p key={s.id}>{s.rule}</p>)}</details>}
    {busy&&<p role="status">{result?"正在核对所选资料…":"正在查找馆内资料…"}</p>}
    {notice&&<p role="status">{notice}</p>}
    {result?.notes[0]&&<p className={css.first}>{result.notes[0]}</p>}
    {!choice&&!namedPair&&canBring&&(task==="reading"||anchor||shelf)&&<div className={css.attach}>
      {anchor&&<><button type="button" disabled={busy} onClick={()=>{changed();setUsePin(!usePin);}}>{usePin?"暂不引用":"引用上次原文"}</button>
        <button type="button" disabled={busy} onClick={()=>{if(usePin)changed();pin(null);}}>移除原文</button></>}
      <button type="button" disabled={busy} onClick={()=>{if(shelf){setShelf(false);changed();}else includeShelf();}}>{shelf?"移出对读材料":"加入对读材料"}</button>
    </div>}
    {!choice&&!namedPair&&result&&["edition","identity","taxonomy","relation","reading","prose"].includes(task)&&
      !["file","ocr","outline","publication","media"].includes(context.section)&&
      <References key={requestKey} owner={owner} disabled={disabled||busy}
        scholar={task==="identity"&&result.rows.filter(r=>r.role==="person").length<=1?scholar:undefined}
        category={task==="identity"?"person":task==="edition"||context.section==="work"?"book":"subject"}
        initial={task==="identity"&&scholar?scholar.name:result.rows.find(r=>r.allowed&&["term","name"].includes(r.role)&&r.text.length<=48)?.text}/>}

    {result&&choice&&<div className={css.output} aria-live="polite">
      {choice.kind==="skip"?<p>现有资料不足以判断。请换一组材料，或打开来源核对。</p>:<>
        <strong>{headline(task,choice.kind)}</strong>
        {choice.text&&<blockquote className={css.draft}>{choice.text}</blockquote>}
        {choice.cue&&!["→","↔"].includes(choice.cue)&&<small>来源中写着“{choice.cue}”</small>}

        {choice.text&&<div className={css.actions}>
          {destination&&!destination.value&&<button type="button" disabled={busy||disabled} onClick={()=>void check("apply")}>填入{destination.label}</button>}
          <button type="button" onClick={async()=>{try{await navigator.clipboard.writeText(choice.text!);setNotice("已复制。");}catch{setNotice("复制失败。请选中文字复制。");}}}>{task==="reading"?"复制问题":"复制短稿"}</button>
        </div>}
        {choice.rows?.length&&<details data-disclosure="collection" open={!choice.text}><summary>核对依据 · {choice.rows.length} 条</summary>
          {choice.rows.map(n=>row(result.rows[n-1],n-1,false))}</details>}
      </>}
      <button type="button" onClick={()=>setResult({...result,choice:null})}>重新选材</button>
    </div>}
    {applied&&destination?.value===applied&&<button type="button" disabled={disabled||busy} onClick={()=>{destination.change("");setApplied("");
        draftEvent(owner,result?.archive_ref,"undo",[{field:destination.label,value:applied}],()=>setNotice("撤销记录未能归档。"));}}><Undo2 size={14}/>撤销填入</button>}
    {!choice&&result&&<>
      <p>{context.placement?"选一项公开作品，对照当前推荐位。":namedPair?"先核对两本书，再确认这次想比较什么。":copy[task][0]}</p>
      {result.rows.length>0&&<div className={css.lines}>{result.rows.map((r,i)=>row(r,i,true))}</div>}
      <details data-disclosure="collection" open={!result.rows.length||extra.length>0}>
        <summary>{task==="reading"?"补充阅读问题":"补充资料"}</summary>
      <div className={css.input}>
        {!namedPair&&<select data-stl-select aria-label="补充内容的类型" value={kind} onChange={e=>setKind(e.target.value as Hint["kind"])}>
          {Object.entries(roles).map(([k,name])=><option key={k} value={k}>{name}</option>)}</select>}
        <input maxLength={80} value={value} placeholder={kind===copy[task][2]?copy[task][1]:"输入"+roles[kind]} aria-label={copy[task][1]}
          onChange={e=>setValue(e.target.value)} onKeyDown={e=>{if(e.key==="Enter"&&!e.nativeEvent.isComposing){e.preventDefault();add();}}}/>
        <button type="button" disabled={!value.trim()||extra.length+relevant.length>=12} onClick={add}>补充</button>
      </div>
      {extra.map((h,i)=><button type="button" key={i} onClick={()=>{changed();setExtra(extra.filter((_,j)=>i!==j));}}>移除“{h.value}”</button>)}
      </details>
      {!result.ready?<small>{missingEvidence(task,result.rows,context.section,namedPair)}</small>:
        !result.configured?<small>尚未连接 Workers AI。可以继续查阅馆内资料。</small>:
        !quota?.calls?<small>免费额度暂不可用。可以继续在馆内核对。</small>:<>
          {problem&&<small role="status">{problem}</small>}
          {(group||includesQuestion)&&!problem&&<label><input type="checkbox" checked={consent} onChange={e=>setConsent(e.target.checked)}/>{includesQuestion?(group?"确认可以发送问题、原文和上下文":"确认可以发送勾选的阅读问题"):"我有权发送所选原文和上下文"}</label>}
          {!problem&&<small>只把勾选的 {ids.length} 行发给 Cloudflare。请先确认可以公开。</small>}
          <button className={css.submit} type="button" disabled={!enabled||busy||disabled||!!value.trim()} onClick={()=>void check("cloud")}>请 AI 核对</button>
        </>}
    </>}
    {result&&result.notes.length>1&&<details data-disclosure="collection"><summary>其余 {result.notes.length-1} 条说明</summary>
      {result.notes.slice(1).map((n,i)=><p key={i}>{n}</p>)}</details>}
    {!choice&&canBring&&task!=="reading"&&!anchor&&!shelf&&<button type="button" disabled={busy} onClick={includeShelf}>加入对读材料</button>}
    {jump&&<button type="button" onClick={jump.run}>{jump.label}<ChevronRight size={14}/></button>}
    {(!result||notice)&&!busy&&<button type="button" onClick={()=>void check("local")}>重新查找</button>}
  </section>;
}
