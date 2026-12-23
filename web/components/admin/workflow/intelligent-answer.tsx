"use client";

import {useEffect,useRef,useState} from "react";
import {subscribeToSessionChanges} from "@/lib/api";
import {draftEvent,post} from "./intelligent-client";
import {Discovery} from "./intelligent-discovery";
import type {RefItem} from "./intelligent-materials";
import {remember,recordActivity,mayAdopt,type Continuation,type questionContext} from "./intelligent-questions";
import {IntelligentResponse,type DraftControl,type FullReply} from "./intelligent-response";
import {StudyPanel,AssignmentPanel,selection,type Study,type Assignment,type Research,type Plan} from "./intelligent-study";
import css from "./intelligent-desk.module.css";

type Subject=RefItem&{label:string;type:string;url:string};
type Link={url:string;label:string;text?:string};
type Passage={url:string;title:string;text:string;edition:string;page:number;printed:string};
type Edge={from:string;to:string;directed:boolean;type:string;source:string};
type Result={archive_ref?:string;assignment?:Assignment;study?:Study;prompt_ref?:string;response?:FullReply;keep_local?:boolean;context?:Subject[];focus?:string;auto_lookup?:boolean;discussion?:boolean;terms?:string[];
  passages?:Passage[];edges?:Edge[];hits?:Subject[];answer:string;intent:string;subject?:Subject;matches:Subject[];facts:{title:string;text:string;url:string}[];
  fingerprint:string;public_lines:string[];term:string;extra_terms?:string[];draft?:string;citations?:string[];reference?:string;links?:Link[];
  manual_links?:Link[];notes:string[];configured:boolean;quota:{calls:number;limit?:number;used?:number}};
type Input=Continuation&{question:string;context:ReturnType<typeof questionContext>;follow?:RefItem};
function link(url:string){
  return /^\/(admin|reader)\//.test(url)||/^https:\/\/[^/\s]+\//.test(url)?url:undefined;
}

export function IntelligentAnswer({owner,input,ready,disabled,cloud,online,onAsk,targets,automatic}:{
  owner:string;input:Input;ready:(subject?:Subject)=>void;disabled:boolean;automatic:boolean;cloud:boolean;online:boolean;
  onAsk:(question:string)=>void;targets:DraftControl;
}){
  const [data,set]=useState<Result>(),[notice,say]=useState(""),[busy,wait]=useState(true);
  const [plan,changePlan]=useState<Plan>({});
  const [activity]=useState(()=>remember(owner,input.context.object).activity);
  const [status,describe]=useState("");
  const [picking,markPick]=useState<Study>();
  const active=useRef<AbortController|null>(null);
  const started=useRef(false);
  const report=useRef(ready);
  useEffect(()=>{report.current=ready;});
  function payload(task=plan){
    return {...input.context,action:"answer",full:true,guided:true,activity,...task,question:input.question,follow:input.follow,
      prior:input.prior,previous:input.previous,pair:input.pair,focus:input.focus,keep_local:input.keep_local};
  }
  async function verify(){
    if(!data?.response||disabled||busy)return false;
    active.current?.abort();
    const ctrl=new AbortController();active.current=ctrl;
    try{
      const fresh=await post<Result>(owner,{...payload(),...selection(data.study),fingerprint:data.fingerprint,review_answer:true},ctrl.signal);
      if(!ctrl.signal.aborted&&fresh.response?.text===data.response.text&&fresh.fingerprint===data.fingerprint)return true;
    }catch(e){
      if(ctrl.signal.aborted)return false;
      if([401,403,409].includes((e as {status?:number})?.status||0)){set(undefined);report.current();}
    }
    if(!ctrl.signal.aborted)say("本次依据已变化或回答已过期，请重新提问。");
    return false;
  }
  async function run(mode:"local"|"cloud"|"online"|"research"|"select"|"plan",previous?:Result,
    options:{research?:Research;study?:Study;plan?:Plan}={}){
    if(disabled)return;
    active.current?.abort();
    const ctrl=new AbortController();active.current=ctrl;
    wait(true);say("");markPick(options.study);
    describe(mode==="research"?"正在查所选学术库…":mode==="cloud"?"正在比对材料…":mode==="online"?"正在查公开资料…":"正在核对本次任务…");
    try{
      const body=payload(options.plan);
      const picks=mode==="select"?options.study:mode==="cloud"?previous?.study:undefined;
      const res=await post<Result>(owner,{...body,
        ...selection(picks),research:options.research,
        fingerprint:["select","plan"].includes(mode)?undefined:previous?.fingerprint,
        cloud:mode==="cloud",online:mode==="online"},ctrl.signal);
      if(ctrl.signal.aborted)return;
      if(options.plan)changePlan(options.plan);
      const combined=mode==="online"?{...previous,...res}:res;
      set(combined);report.current(res.subject);
      if((mode==="local"&&res.subject)||(mode==="cloud"&&res.prompt_ref))remember(owner,input.context.object,res);
      const here=input.context.object;
      if(mode==="research")recordActivity(owner,here,"search");
      if(mode==="cloud"&&res.response)recordActivity(owner,here,"answer");
      if(mode==="online")recordActivity(owner,here,"online");
      if(mode==="local"&&res.focus&&(res.focus==="verify"||res.focus==="counter"||res.focus==="compare")&&res.context?.length)
        recordActivity(owner,here,res.focus);
      // Only a submitted question can start this sequence. Re-check the page stamp on each hop.
      if(mode==="local"&&automatic&&!started.current&&res.assignment?.automatic&&res.assignment.allowed&&
         !res.keep_local&&!input.keep_local&&res.configured&&res.quota.calls>0){
        started.current=true;
        const task=res.assignment;
        describe("正在查论文，核对作者和版本…");
        try{
          const ranked=await post<Result>(owner,{...body,fingerprint:res.fingerprint,
            research:{automatic:true,term:task.term,providers:task.providers}},ctrl.signal);
          if(ctrl.signal.aborted)return;
          set(ranked);
          recordActivity(owner,here,"search");
          if(!ranked.study||ranked.study.note||!ranked.public_lines.length||!ranked.assignment?.automatic||
              !ranked.configured||!ranked.quota.calls||ranked.keep_local)return;
          describe("正在对照 "+ranked.study.selected.length+" 篇论文…");
          const final=await post<Result>(owner,{...body,...selection(ranked.study),cloud:true,
            fingerprint:ranked.fingerprint},ctrl.signal);
          if(ctrl.signal.aborted)return;
          set(final);report.current(final.subject);
          if(final.response&&final.prompt_ref){
            remember(owner,here,final);
            recordActivity(owner,here,"answer");
          }
        }catch(error){
          if(ctrl.signal.aborted)return;
          if([401,403,409].includes((error as {status?:number})?.status||0))throw error;
          say("这次未能完成论文对照。已保留查到的资料。");
        }
        return;
      }
      if(mode==="local"&&online&&!res.assignment?.required&&res.auto_lookup&&res.term){
        try{
          const extra=await post<Result>(owner,{...body,fingerprint:res.fingerprint,online:true,cloud:false},ctrl.signal);
          if(!ctrl.signal.aborted){set(extra);recordActivity(owner,here,"online");}
        }catch(error){
          if([401,403,409].includes((error as {status?:number})?.status||0))throw error;
          if(!ctrl.signal.aborted)say("联网查询暂不可用，已保留馆内答复。");
        }
      }
    }catch(e){
      if(ctrl.signal.aborted)return;
      const status=(e as {status?:number})?.status;
      if(!previous||[401,403,409].includes(status||0)){set(undefined);report.current();}
      say(e instanceof Error?e.message:"没能核对当前记录。请重新提问。");
    }finally{if(!ctrl.signal.aborted){wait(false);markPick(undefined);}}
  }
  const load=useRef(run);
  useEffect(()=>{load.current=run;});
  useEffect(()=>{
    const stop=subscribeToSessionChanges(()=>{active.current?.abort();set(undefined);wait(false);say("账户已切换，请重新提问。");});
    if(!disabled)void load.current("local");
    return ()=>{active.current?.abort();stop();};
  },[disabled]);
  const links=[...(data?.links||[]),...(data?.manual_links||[])];
  return <div aria-label="本页问答" role="region" className={css.reply}>
    <small>{input.question}</small>
    {busy&&<p role="status">{status||"正在查馆内资料…"}</p>}
    {notice&&<p role="status">{notice}</p>}
    {data&&<>
      {data.context?.length?data.context.map((s,i)=><strong key={i}>{s.type} · <a href={link(s.url)} target="_blank" rel="noreferrer">{s.label}</a></strong>):data.subject&&<strong>{data.subject.type} · <a href={link(data.subject.url)} target="_blank" rel="noreferrer">{data.subject.label}</a></strong>}
      {!disabled&&!busy&&automatic&&data.assignment?.allowed&&data.assignment.discovery&&!data.keep_local&&!input.keep_local&&
        !plan.objective&&!plan.checkpoint&&(!data.study||data.study.automatic)&&
        <Discovery key={data.fingerprint} owner={owner} body={JSON.stringify({action:"entry",...data.assignment.discovery})}/>}
      {data.assignment?.notice&&<small role="status">{data.assignment.notice}</small>}
      {data.assignment&&data.assignment.allowed&&!data.response&&!busy&&<>
        <AssignmentPanel owner={owner} plan={plan} assignment={data.assignment} disabled={disabled||busy}
          update={next=>void run("plan",data,{plan:next})}/>
        <StudyPanel key={data.assignment.providers.join("-")+data.assignment.term} assignment={data.assignment} study={picking||data.study} disabled={disabled||busy}
          search={research=>void run("research",data,{research})}
          adjust={study=>void run("select",data,{study})} clear={()=>void run("plan",data)}/>
      </>}
      {data.response?<><IntelligentResponse reply={data.response} study={data.study} assignment={data.assignment}
        activity={(action,field,value)=>{
          recordActivity(owner,input.context.object,action);
          draftEvent(owner,data.archive_ref,action,[{field,value}],()=>say("本次草稿变动未能归档。"));
        }}
        targets={mayAdopt(input.context,data.context?.length?data.context:data.subject?[data.subject]:[])?targets:{fields:[],apply:()=>false}}
        disabled={disabled||busy} verify={verify}/>
        {data.assignment?.allowed&&<>
          <StudyPanel key={data.fingerprint} assignment={data.assignment} study={picking||data.study}
            disabled={disabled||busy} collapsed search={research=>void run("research",data,{research})}
            adjust={study=>void run("select",data,{study})} clear={()=>void run("plan",data)}/>
          <AssignmentPanel owner={owner} plan={plan} assignment={data.assignment} disabled={disabled||busy}
            update={next=>void run("plan",data,{plan:next})}/>
        </>}
        <details data-disclosure="collection"><summary>馆内核对结果</summary><p style={{whiteSpace:"pre-line"}}>{data.answer}</p></details>
      </>:<p aria-live="polite" style={{whiteSpace:"pre-line"}}>{data.answer}</p>}
      {data.edges?.map((e,i)=><p key={i}>{e.from}{e.directed?" → ":" 与 "}{e.to} · {e.type}　{e.source?
        <a href={link(e.source)} target="_blank" rel="noreferrer">核对原文</a>:"未定位原文"}</p>)}
      {!!data.passages?.length&&<details data-disclosure="collection" open><summary>原文线索 · {data.passages.length} 处</summary>
        {data.passages.map((p,i)=><article key={i}><a href={link(p.url)} target="_blank" rel="noreferrer">
          《{p.title}》{p.edition} · PDF 第 {p.page} 页{p.printed?" · 印刷页 "+p.printed:""}</a><p>{p.text}</p></article>)}
      </details>}
      {!!data.hits?.length&&<details data-disclosure="collection"><summary>可能相关的条目 · {data.hits.length} 项</summary>
        {data.hits.map(h=><p key={h.id}><a href={link(h.url)} target="_blank" rel="noreferrer">{h.type} · {h.label}</a></p>)}
      </details>}
      {data.matches.map(m=><p key={m.id}><a href={link(m.url)} target="_blank" rel="noreferrer">{m.type} · {m.label}</a></p>)}
      {!!data.facts.length&&<details data-disclosure="collection"><summary>馆内依据 · {data.facts.length} 项</summary>
        {data.facts.map((r,i)=><p key={i}><a href={link(r.url)} target="_blank" rel="noreferrer">{r.title}</a>　{r.text}</p>)}
      </details>}
      {data.draft&&<article>
        <strong>STL Intelligent · 待核实</strong><p>{data.draft}</p>
        <details data-disclosure="collection"><summary>{data.discussion?"建议依据":"短稿依据"}</summary>{data.citations?.map(t=><p key={t}>{t}</p>)}</details>
        <button type="button" onClick={async()=>{try{await navigator.clipboard.writeText(data.draft!);say("已复制。");}catch{say("请选中文字复制。");}}}>{data.discussion?"复制建议":"复制短稿"}</button>
      </article>}
      {data.reference&&<p>{data.reference}</p>}
      {links.length>0&&!data.study&&<details data-disclosure="collection" open={!data.response}><summary>公开资料与检索入口</summary>
        {links.map((r,i)=><p key={i}><a target="_blank" rel="noreferrer" href={link(r.url)}>{r.label}</a>{r.text&&" · "+r.text}</p>)}
      </details>}
      {data.notes.map((n,i)=><small key={i}>{n}</small>)}
      {data.keep_local&&<small>本次只查馆内，追问时也会沿用。</small>}
      {!data.keep_local&&!data.public_lines.length&&["bio","history","definition"].includes(data.intent)&&
        <small>本次未向云端模型发送资料。</small>}
      {!busy&&!data.response&&!data.draft&&!!data.public_lines.length&&<details data-disclosure="collection" open={cloud}>
        <summary>请 STL Intelligent 完整回答</summary>
        {data.configured&&data.quota.calls>0?<>
          <small>{data.study?"仅发送下列任务和已选材料。":"本次未选学术论文。"}请确认可以公开后再发送。</small>
          {data.quota.limit&&<small>今日已用及预扣 {data.quota.used} / {data.quota.limit} Neurons</small>}
          <details data-disclosure="collection" open={!data.study}>
            <summary>查看发送内容</summary>
            {data.public_lines.map((t,i)=><p key={i}>{t}</p>)}
          </details>
          <button type="button" disabled={disabled||busy} onClick={()=>void run("cloud",data)}>确认发送给云端模型</button>
        </>:<small>{data.configured?"免费额度暂不可用，仍可查馆内资料。":"当前环境未连接云端模型，已保留馆内答复。"}</small>}
      </details>}
      {!busy&&data.term&&!data.study&&!data.assignment?.required&&!links.length&&<details data-disclosure="collection" open={online}>
        <summary>联网核对</summary>
        <button type="button" disabled={disabled||busy} onClick={()=>void run("online",data)}>只查“{[data.term,...(data.extra_terms||[])].join("”和“")}”</button>
      </details>}
      {data.discussion&&!!data.context?.length&&<div className={css.actions}>
        {data.focus!=="verify"&&<button type="button" disabled={busy||disabled} onClick={()=>onAsk("证据呢？")}>找原文</button>}
        {data.focus!=="counter"&&<button type="button" disabled={busy||disabled} onClick={()=>onAsk("反例呢？")}>查反例</button>}
      </div>}
      {data.subject?.kind==="scholar"&&<div className={css.actions}>
        {data.intent!=="dates"&&<button type="button" disabled={busy||disabled} onClick={()=>onAsk("生卒年呢？")}>生卒年</button>}
        {data.intent!=="bio"&&<button type="button" disabled={busy||disabled} onClick={()=>onAsk("介绍一下生平")}>生平简介</button>}
        {data.intent!=="works"&&<button type="button" disabled={busy||disabled} onClick={()=>onAsk("有哪些代表作？")}>关联作品</button>}
      </div>}
    </>}
  </div>;
}
