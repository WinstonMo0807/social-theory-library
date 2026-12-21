"use client";

import {useEffect, useRef, useState} from "react";
import {subscribeToSessionChanges} from "@/lib/api";
import {confirmAction} from "@/lib/ui-dialog";
import {post} from "./intelligent-client";
import {labels, type Choice, type Job} from "./intelligent-state";
import type {RefItem} from "./intelligent-materials";
import css from "./intelligent-desk.module.css";

const states:Record<string,string>={
  running:"正在核对", complete:"核对完成", paused:"已暂停", tomorrow:"已保留进度，明天 08:00 后自动继续",
};
type Action="status"|"list"|"start"|"pause"|"resume"|"resume_local"|"cancel";

export function IntelligentBatch({owner,selected,online,cloud,disabled,openTask,close}:{
  owner:string;selected:RefItem[];online:boolean;cloud:boolean;disabled?:boolean;
  openTask:(step:string)=>void;close:()=>void;
}){
  const [choices,setChoices]=useState<Choice[]>([]),[checked,setChecked]=useState<string[]>([]);
  const [job,setJob]=useState<Job|null>(null),[busy,setBusy]=useState(false),[message,say]=useState("");
  const [loaded,setLoaded]=useState(false);
  const active=useRef<AbortController|null>(null);
  const alive=useRef(false);
  async function run(action:Action){
    if(active.current||!alive.current||disabled)return;
    const ctrl=new AbortController();
    active.current=ctrl;setBusy(true);say("");
    try{
      if(action==="list"){
        const result=await post<{choices:Choice[];scheduler:boolean}>(owner,{
          action,selected_editions:selected.length?selected.map(r=>r.edition_id):undefined,
        },ctrl.signal);
        if(ctrl.signal.aborted)return;
        const rows=selected.length?result.choices.filter(c=>selected.some(r=>r.edition_id===c.id&&r.id===c.work)):result.choices;
        setChoices(result.scheduler?rows:[]);setChecked(selected.length?rows.map(c=>c.id):[]);
        if(!result.scheduler)say("批量核对暂不可用。仍可逐本核对。");
        else if(!rows.length)say("没有附带可读文件的未公开草稿。");
        else if(selected.length>rows.length)say("已略过 "+(selected.length-rows.length)+" 个不符合条件的版本。");
      }else{
        const body=action==="start"?{action,online,cloud:cloud&&online,
          items:choices.filter(c=>checked.includes(c.id)).map(({id,version})=>({id,version}))}:
          {action,batch:action==="status"?undefined:job?.batch};
        const result=await post<{job:Job|null}>(owner,body,ctrl.signal);
        if(ctrl.signal.aborted)return;
        setJob(result.job);setLoaded(true);
        if(action!=="status"||result.job?.batch!==job?.batch){setChoices([]);setChecked([]);}
      }
    }catch{
      if(!ctrl.signal.aborted)say("批次或书目可能已变。请刷新进度，再核对要处理的版本。");
    }finally{
      if(active.current===ctrl)active.current=null;
      if(!ctrl.signal.aborted)setBusy(false);
    }
  }
  const latest=useRef(run);
  useEffect(()=>{latest.current=run;});
  useEffect(()=>{
    alive.current=true;
    const stop=subscribeToSessionChanges(()=>{alive.current=false;active.current?.abort();close();});
    if(!disabled)void latest.current("status");
    return ()=>{alive.current=false;active.current?.abort();active.current=null;stop();};
  },[close,disabled]);
  useEffect(()=>{
    if(job?.state!=="running"||message||disabled)return;
    const timer=window.setInterval(()=>{if(!document.hidden)void latest.current("status");},30000);
    return ()=>window.clearInterval(timer);
  },[job?.state,message,disabled]);

  const finished=!job||job.state==="complete",running=job?.state==="running";
  const groups=new Map<string,number[]>();
  job?.results.forEach((r,i)=>r.fields?.forEach(f=>groups.set(f,[...(groups.get(f)||[]),i])));
  return <div className={css.desk}>
    <header><strong>批量核对书目</strong><button type="button" onClick={close}>返回</button></header>
    <fieldset className={css.task} disabled={busy||disabled}>
      {job&&<>
        <p role="status">{states[job.state]} · {job.done} / {job.total} 本</p>
        <progress aria-label="批次进度" value={job.done} max={job.total}/>
        {job.step&&<button type="button" className={css.primary} onClick={()=>openTask(job.step!)}>接着处理核对结果</button>}
        {!finished&&<small>{job.local?"只查馆内资料":"按开始时的授权核对"} · 每分钟最多一本。关闭浮窗不影响进度。</small>}
        {!!job.done&&<details data-disclosure="collection"><summary>查看逐本结果</summary>
          {Array.from(groups).filter(([,n])=>n.length>1).map(([key,n])=>
            <p key={key}>{labels[key]||"同一栏"}需要复核 · 第 {n.map(i=>i+1).join("、")} 本</p>)}
          {job.results.map((r,i)=><p key={r.edition}>{r.work?<a href={"/admin/library/works/"+r.work+"?edition="+r.edition} target="_blank" rel="noreferrer">
            第 {i+1} 本 · {r.review} 项复核，{r.missing} 项可补{r.duplicate?" · 可能重复":""}{r.fallback?" · 有来源暂时不可用":""}
          </a>:"第 "+(i+1)+" 本已变化，跳过"}</p>)}
        </details>}
      </>}
      <div className={css.actions}>
        {loaded&&finished&&!choices.length&&<button type="button" onClick={()=>void run("list")}>
          {selected.length?"查看选中的 "+selected.length+" 个版本":"选择近期草稿"}</button>}
        {!finished&&job&&<>
          <button type="button" onClick={()=>void run(running?"pause":"resume")}>{running?"暂停":"继续核对"}</button>
          {!running&&!job.local&&<button type="button" onClick={()=>void run("resume_local")}>剩下的只查馆内</button>}
          <button type="button" onClick={async()=>{if(await confirmAction("结束本批核对并移除进度记录？书目不变。"))void run("cancel");}}>结束批次</button>
        </>}
        <button type="button" onClick={()=>void run("status")}>刷新进度</button>
      </div>
      {!!choices.length&&<>
        <small>只核对已保存的草稿，书目不会自动改动。{online?"查询开放资料。":"只查馆内。"}{cloud&&online?"AI 只比较公开记录的差异。":""}</small>
        {choices.map(c=><label key={c.id}><input type="checkbox" checked={checked.includes(c.id)}
          onChange={e=>setChecked(e.target.checked?[...checked,c.id]:checked.filter(id=>id!==c.id))}/><span>{c.title}{c.detail&&<small>　{c.detail}</small>}</span></label>)}
        <button type="button" className={css.primary} disabled={!checked.length} onClick={()=>void run("start")}>核对所选 {checked.length} 本</button>
      </>}
    </fieldset>
    {message&&<p role="status">{message}</p>}
  </div>;
}
