"use client";

import {useEffect,useRef,useState} from "react";
import {post} from "./intelligent-client";
import css from "./intelligent-desk.module.css";

export type Assignment={discovery?:{kind:"manual"|"scholar"|"subject";term:string};brief:string[];automatic:boolean;topics:string[];allowed:boolean;required:boolean;term:string;providers:string[];restricted:boolean;notice:string;objective?:string;checkpoint?:string};
type Task={id:string;goal:string;total:number;done:number;disputed:number};
export type Plan={reset_plan?:boolean;objective?:string;checkpoint?:string};
export type Research={term:string;providers:string[];automatic?:boolean};
export type Paper={id:string;title:string;provider:string;year:number;author:string;url:string;venue:string;
  doi:string;license:string;excerpt:string};
export type Study=Research&{terms:string[];token:string;selected:string[];papers:Paper[];library:boolean;can_compare:boolean;note:string;
  trace:{name:string;term:string;examined:number;matched:number;note:string;cached:boolean;time?:string}[]};
export function selection(s?:Study){
  return s?{source_token:s.token,papers:s.selected,library:s.library}:{};
}

export function Citation({paper:p}:{paper:Paper}){
  return <article className={css.paper}>
    <a href={p.url} target="_blank" rel="noreferrer">{p.title}</a>
    <small>第一作者 {p.author} · {p.venue} · {p.year}</small>
    <p lang="und">{p.excerpt}</p>
    <small>{p.provider} · DOI {p.doi} · {p.license.startsWith("https://creativecommons.org/")?
      <a href={p.license} target="_blank" rel="noreferrer">开放许可</a>:p.license}</small>
  </article>;
}

export function StudyTrace({study}:{study:Study}){
  const total=study.trace.reduce((n,r)=>n+r.examined,0);
  return <>
    <p>查阅 {total} 条记录，保留 {study.papers.length} 篇备选。按问题和摘要的相关程度排序，优先选不同作者和期刊。</p>
    {study.trace.map(r=><p key={r.name+r.term}>{r.name} · {r.term}　{r.note||"查阅 "+r.examined+" 条，符合条件 "+r.matched+" 条。"}
      {r.time&&<small>{new Date(r.time).toLocaleString("zh-CN")}{r.cached?" · 复用上次结果":""}</small>}</p>)}
    <small>仅选有 DOI、期刊、作者、年份和开放许可的正式论文摘要。按 DOI、题名和摘要去重。收录不保证结论可靠。</small>
  </>;
}

export function AssignmentPanel({owner,plan,assignment,disabled,update}:{
  owner:string;plan:Plan;assignment:Assignment;disabled:boolean;update:(p:Plan)=>void;
}){
  const [draft,change]=useState(plan.objective||assignment.objective||"");
  const [task,select]=useState(plan.checkpoint||assignment.checkpoint||"");
  const [items,list]=useState<Task[]>([]),[notice,say]=useState("");
  const controller=useRef<AbortController|null>(null);
  useEffect(()=>()=>controller.current?.abort(),[]);
  async function history(){
    controller.current?.abort();
    const active=new AbortController();controller.current=active;say("正在读取任务…");
    try{
      const data=await post<{history:Task[]}>(owner,{tool:"history",heads:true},active.signal,true);
      if(active.signal.aborted)return;
      list(data.history);say(data.history.length?"":"还没有保存过任务。");
    }catch{if(!active.signal.aborted)say("未能读取任务，请稍后再试。");}
  }
  return <details data-disclosure="collection" className={css.study}>
    <summary>本次任务</summary>
    {assignment.brief.map(s=><p key={s}>{s.replace("｜","　")}</p>)}
    <label>补充目标
      <textarea rows={2} maxLength={120} placeholder="例如，给初学者解释两派的分歧" value={draft}
        disabled={disabled} onChange={e=>change(e.target.value)}/>
    </label>
    {items.length?<label>接续哪项任务
      <select data-stl-select disabled={disabled} value={task} onChange={e=>select(e.target.value)}>
        <option value="">不带入进度</option>
        {items.map(t=><option key={t.id} value={t.id}>{t.goal.slice(0,42)} · 已核对 {t.done}/{t.total}</option>)}
      </select>
    </label>:<button type="button" disabled={disabled} onClick={()=>void history()}>查看已保存的任务</button>}
    {task&&items.some(t=>t.id===task)&&<button type="button" disabled={disabled} onClick={()=>{
      const text=items.find(t=>t.id===task)?.goal||"";
      if(text.length<=120)change(text);else say("任务目标较长，请概括后再填写。");
    }}>将目标带入编辑框</button>}
    {notice&&<small role="status">{notice}</small>}
    <small>只带入进度数字，目标请用可公开的文字补充。更新后需重新选取资料。</small>
    <button type="button" disabled={disabled} onClick={()=>update({reset_plan:true,objective:draft.trim()||undefined,checkpoint:task||undefined})}>更新本次任务</button>
  </details>;
}

export function StudyPanel({assignment,study,disabled,search,adjust,clear,collapsed}:{
  assignment:Assignment;study?:Study;disabled:boolean;collapsed?:boolean;search:(q:Research)=>void;
  adjust:(s:Study)=>void;clear:()=>void;
}){
  const [term,edit]=useState(study?.term||assignment.term);
  const [providers,set]=useState<string[]>(study?.providers||assignment.providers);
  return <details className={css.study} data-disclosure="collection" open={!collapsed&&(!!study||assignment.required)}>
    <summary>{study?(collapsed?"调整参考论文":"已选 "+study.selected.length+" 篇论文"):"查学术论文"}</summary>
    {study?<>
      <p>检索词　{study.terms.join("、")}</p>
      <details data-disclosure="collection">
        <summary>检索过程与筛选规则</summary><StudyTrace study={study}/>
      </details>
      {study.trace.filter(t=>t.note).map(t=><small key={t.name}>{t.name}　{t.note}</small>)}
      {study.can_compare&&<label><input type="checkbox" disabled={disabled} checked={study.library}
        onChange={e=>adjust({...study,library:e.target.checked})}/>对照本馆已公开的条目</label>}
      <small>{study.library?"先比较论文，再对照本馆。":"仅以勾选的论文为依据。"}可换选，最多 12 篇。只供这次回答参考，不会入库。</small>
      {study.papers.map(p=><div key={p.id} className={css.pick}>
        <label><input type="checkbox" checked={study.selected.includes(p.id)}
          disabled={disabled||(!study.selected.includes(p.id)&&study.selected.length>=12)}
          onChange={e=>adjust({...study,selected:e.target.checked?[...study.selected,p.id]:study.selected.filter(i=>i!==p.id)})}/>
          {p.title}</label>
        <small>{p.venue} · {p.year}</small>
        <details data-disclosure="collection"><summary>看摘要与出处</summary><Citation paper={p}/></details>
      </div>)}
      {study.note&&<small role="status" className={css.caution}>{study.note}</small>}
      <button type="button" disabled={disabled} onClick={clear}>重选资料库或检索词</button>
    </>:<>
      <label>公开检索词<input type="text" maxLength={48} disabled={disabled} value={term} onChange={e=>edit(e.target.value)}
        placeholder="学者姓名、术语或英文题名"/></label>
      <div className={css.actions}>
        {["Crossref","OpenAlex"].map(name=>{
          const id=name.toLowerCase();
          return <label key={id}><input type="checkbox" disabled={disabled||assignment.restricted} checked={providers.includes(id)}
            onChange={e=>set(e.target.checked?[...providers,id]:providers.filter(v=>v!==id))}/>{name}</label>;
        })}
      </div>
      <small>只向勾选的资料库发送检索词。建议使用通行的英文名称，检索不消耗 模型额度。</small>
      <button type="button" className={css.primary} disabled={disabled||term.trim().length<2||!providers.length}
        onClick={()=>search({term:term.trim(),providers})}>检索论文</button>
    </>}
  </details>;
}
