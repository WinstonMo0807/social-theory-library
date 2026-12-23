"use client";

import {useEffect,useRef,useState} from "react";
import type {Destination} from "./guide-context";
import {Citation,StudyTrace,type Paper,type Assignment,type Study} from "./intelligent-study";
import css from "./intelligent-desk.module.css";

export type FullReply={text:string;body?:string;rationale?:string;scope?:string;checked?:number;provided?:number;in_body?:number;anchors?:number[];quotes?:{number:number;phrase:string;exact:boolean}[];
  references?:{number:number;cited:boolean;text:string;paper?:Paper}[];materials:string[];warnings:string[];limited:boolean};
export type DraftControl={
  fields:Destination[];
  apply:(label:string,from:string,value:string)=>boolean;
};

export function IntelligentResponse({reply,targets,disabled,verify,study,assignment,activity}:{
  study?:Study;assignment?:Assignment;activity:(action:"insert"|"undo",field:string,value:string)=>void;
  reply:FullReply;targets:DraftControl;disabled:boolean;verify:()=>Promise<boolean>;
}){
  const [choosing,choose]=useState(false),[value,edit]=useState(""),[message,say]=useState("");
  const [field,select]=useState(""),[checked,check]=useState<number[]>([]);
  const [pending,wait]=useState(false),[inserted,record]=useState<{label:string;value:string}[]>([]);
  const prose=useRef<HTMLDivElement>(null);
  const heading=useRef<HTMLElement>(null);
  useEffect(()=>{
    const title=heading.current;
    const panel=title?.closest("aside,[role=complementary]");
    if(title&&panel&&title.getBoundingClientRect().top<panel.getBoundingClientRect().top)
      title.scrollIntoView({block:"start"});
  },[reply.text]);
  const body=reply.body||reply.text;
  const paragraphs=body.split(/\n\s*\n/).filter(p=>p.trim());
  const target=targets.fields.find(t=>t.label===field)??targets.fields.find(t=>!t.value)??targets.fields[0];
  const max=target?.maxLength??400;
  const draft=value.trim();
  const busy=disabled||pending;
  function prepare(text:string){
    edit(text.replace(/[ \t]*\[(\d{1,4})\]/g,(match,n)=>+n>0&&+n<=reply.materials.length?"":match).replace(/\*\*([^*\n]+)\*\*/g,"$1").trim());
    say("");
  }
  function begin(){
    const selection=window.getSelection();
    const selected=selection&&prose.current?.contains(selection.anchorNode)&&prose.current.contains(selection.focusNode)?
      selection.toString().trim():"";
    choose(true);check([]);prepare(selected);
  }
  async function copy(text:string){
    try{await navigator.clipboard.writeText(text);say("已复制。");}
    catch{say("请选中文字后手动复制。");}
  }
  async function insert(){
    if(!target||busy||!draft||target.value||draft.length>max)return;
    wait(true);
    try{
      if(!await verify())return;
      if(!targets.apply(target.label,"",draft)){say("栏位已有变化，请重新核对。");return;}
      activity("insert",target.label,draft);record(rows=>[...rows,{label:target.label,value:draft}]);select("");choose(false);say("");
    }finally{wait(false);}
  }
  return <section className={css.fullReply} aria-label="STL Intelligent">
    <strong ref={heading}>STL Intelligent</strong>
    {reply.scope&&<small>参考 {reply.provided} 篇摘要{study?.library?"及本馆条目":""} · 正文标注 {reply.in_body} 篇</small>}
    {reply.warnings.length>0&&<details data-disclosure="collection" open={reply.limited||undefined}>
      <summary className={css.caution}>{reply.limited?"回答可能不完整":reply.warnings.length+" 项需要核对"}</summary>
      {reply.warnings.map((item,i)=><p key={i} className={css.caution}>{item}</p>)}
    </details>}
    <div ref={prose} className={css.prose} data-answer-text>{body}</div>
    <details data-disclosure="collection">
      <summary>判断依据与检索过程</summary>
      {reply.rationale?<p className={css.prose}>{reply.rationale}</p>:<small>这次回答没有单列判断依据。</small>}
      {study&&<><StudyTrace study={study}/><small>正文及判断依据等共标注 {reply.checked} 篇论文。编号仅作核对线索。</small></>}
      {assignment?.brief.map(t=><p key={t}>{t.replace("｜","　")}</p>)}
    </details>
    {reply.materials.length>0&&<details data-disclosure="collection">
      <summary>引用与材料 · {reply.materials.length} 条</summary>
      <small>编号只表示引用位置。请核对材料是否支持对应的说法。</small>
      {reply.references?.map(r=><div key={r.number}>
        <small>[{r.number}] {r.cited?"回答中标了这个编号":"已提供给模型，回答中未标号"}</small>
        {reply.quotes?.filter(q=>q.number===r.number).map((q,i)=><p key={i} className={q.exact?undefined:css.caution}>
          {q.exact?"原词相符":"未能逐字对应"}　「{q.phrase}」</p>)}
        {r.paper?<Citation paper={r.paper}/>:<p>{r.text}</p>}
      </div>)??reply.materials.map((line,i)=><p key={i}>[{i+1}] {line}</p>)}
    </details>}
    <details data-disclosure="collection">
      <summary>展开完整回答</summary>
      <div className={css.prose} data-raw-answer>{reply.text}</div>
      <button type="button" onClick={()=>void copy(reply.text)}>复制原始回复</button>
    </details>
    <div className={css.actions}>
      {!choosing&&<button type="button" onMouseDown={event=>event.preventDefault()} onClick={begin}>{targets.fields.length?"选择内容填入":"选取片段"}</button>}
      <button type="button" onClick={()=>void copy(body)}>复制全文</button>
    </div>
    {choosing&&<div className={css.extract}>
      {paragraphs.map((p,i)=><label key={i}>
        <input type="checkbox" disabled={busy} checked={checked.includes(i)} onChange={e=>{
          const ids=e.target.checked?[...checked,i].sort((a,b)=>a-b):checked.filter(id=>id!==i);
          check(ids);prepare(ids.map(id=>paragraphs[id]).join("\n\n"));
        }}/>第 {i+1} 段　{p.slice(0,20)}{p.length>20?"…":""}
      </label>)}
      <textarea aria-label="选取的文字" rows={5} placeholder="勾选段落后，可以在这里删改。" disabled={busy}
        value={value} onChange={e=>{edit(e.target.value);say("");}}/>
      {target&&<>
        <label>填入
          <select data-stl-select aria-label="填入栏位" value={target.label} disabled={busy} onChange={e=>select(e.target.value)}>
            {targets.fields.map(t=><option key={t.label} value={t.label}>{t.label}{t.value?"（已有内容）":""}</option>)}
          </select>
        </label>
        <small>{target.value?"这栏已有内容。请复制选段，或选择空栏。":
          draft.length>max?"超过本栏上限，请精简至 "+max+" 字以内。":
          "请核对事实和出处。这里只填入草稿，仍需在编辑器中保存。"}</small>
      </>}
      <div className={css.actions}>
        {target&&!target.value&&<button type="button" className={css.primary} disabled={busy||!draft||draft.length>max}
          onClick={()=>void insert()}>{pending?"正在核对…":"确认填入"+target.label}</button>}
        <button type="button" disabled={busy||!draft} onClick={()=>void copy(draft)}>复制选段</button>
        <button type="button" disabled={busy} onClick={()=>{choose(false);say("");}}>取消</button>
      </div>
    </div>}
    {inserted.map(item=><div key={item.label} className={css.actions}>
      <small role="status">已填入{item.label}。</small>
      <button type="button" disabled={busy} onClick={()=>{
        if(targets.apply(item.label,item.value,"")){activity("undo",item.label,item.value);record(rows=>rows.filter(row=>row!==item));say("已撤销填入。");}
        else say("内容已改动，保留手动编辑。");
      }}>{inserted.length>1?"撤销"+item.label:"撤销填入"}</button>
    </div>)}
    {message&&<small role="status">{message}</small>}
  </section>;
}
