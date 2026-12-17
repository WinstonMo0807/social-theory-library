"use client";

import {useCallback,useEffect,useState} from "react";

import { reviewReason } from "./workspace-advice";

type Target = { node: HTMLElement; label: string; empty: boolean; invalid: boolean };
function pageTargets(): Target[] {
  const root = document.querySelector(".admin-content");
  if (!root) return [];
  return [...root.querySelectorAll<HTMLElement>("input:not([type=hidden]):not([type=password]), select, textarea, h2, h3, summary, a[href], button")].flatMap(node => {
    if (!node.getClientRects().length || node.closest("[hidden],[inert],dialog:not([open])") || node.matches(":disabled,[readonly],[aria-disabled=true]")) return [];
    const field = node instanceof HTMLInputElement || node instanceof HTMLTextAreaElement || node instanceof HTMLSelectElement ? node : null;
    const label = (node.getAttribute("aria-label") || field?.labels?.[0]?.innerText || node.getAttribute("placeholder") || node.innerText || "").trim().split("\n")[0].slice(0,80);
    if (!label) return [];
    const empty = Boolean(field && !field.value.trim() && !["search","checkbox","radio","file"].includes(field.type));
    return [{node,label,empty,invalid:node.getAttribute("aria-invalid")==="true" || Boolean(field?.required && !field.validity.valid)}];
  });
}

export function GuideTools({terms}:{terms:string}) {
  const [query,setQuery] = useState("");
  const [targets,setTargets] = useState<Target[]>([]);
  const scan = useCallback(()=>setTargets(pageTargets()),[]);
  useEffect(()=>{
    const root=document.querySelector(".admin-content");
    if (!root) return;
    let timer=0;
    const rescan=()=>{clearTimeout(timer);timer=window.setTimeout(scan,120);};
    scan();
    const observer=new MutationObserver(rescan);
    observer.observe(root,{childList:true,subtree:true,attributes:true,attributeFilter:["hidden","disabled","aria-invalid","readonly","aria-disabled"]});
    root.addEventListener("input",rescan);
    return ()=>{observer.disconnect();clearTimeout(timer);root.removeEventListener("input",rescan);};
  },[scan]);
  const priority=targets.map(row=>({row,reason:reviewReason(row.label,row.invalid)}))
    .filter(hit=>hit.reason).sort((a,b)=>Number(b.row.invalid)-Number(a.row.invalid))[0];
  const keywords=query.trim()?query.trim().split(/\s+/):terms.split(" ");
  const ranked=targets.map(row=>({row,score:keywords.filter(word=>row.label.includes(word)).length+(query?0:row.invalid?4:row.empty?1:0)})).filter(hit=>hit.score>0).sort((a,b)=>b.score-a.score);
  const curating=!/\/preview(?:\/|$)/.test(window.location.pathname) && /^\/admin\/(?:cataloging|intake|library\/works|scholars|theories|topics|recommendations|content|reading-paths|welcome|about)(?:\/|$)/.test(window.location.pathname);
  return <section>
    {priority && !query && <><p>{priority.reason}</p>
      <button type="button" onClick={()=>{const node=priority.row.node;
        if(!node.isConnected){scan();return;}
        node.scrollIntoView({block:"center"});node.focus({preventScroll:true});
      }}>先核对 · {priority.row.label}</button></>}
    <label>查找本页字段、材料或操作<input type="search" value={query} onChange={e=>setQuery(e.target.value)} placeholder={terms.split(" ").slice(0,3).join("、")}/></label>
    <p>{targets.filter(row=>row.invalid).length} 项需要核对 · {targets.filter(row=>row.empty).length} 个可填写的空栏</p>
    {ranked.slice(0,8).map(({row},i)=><button key={i} type="button" onClick={()=>{
      row.node.scrollIntoView({block:"center"});if(row.node.tabIndex<0)row.node.tabIndex=-1;row.node.focus({preventScroll:true});
    }}>{row.label}{row.invalid?" · 待核对":row.empty?" · 可留空":""}</button>)}
    {!ranked.length && <p>当前画面没有匹配项，可展开相应栏目后再查找。</p>}
    {curating && <ExcerptDraft/>}
  </section>;
}

// Curators select actual visible excerpts. Draft text is carried through the
// editor's normal input event so its undo, validation and save rules apply.
function fieldLabel(node:HTMLTextAreaElement){
  return (node.getAttribute("aria-label") || node.labels?.[0]?.innerText || node.placeholder || "").trim().split("\n")[0].slice(0,60);
}
const materialRoles: [RegExp,string[]][] = [
  [/reading-paths/, ["阅读起点","阶段材料","进阶理由"]],
  [/relations/, ["关系两端","关系依据","时间与范围"]],
  [/timeline/, ["事件","日期依据","出处"]],
  [/scholars|people/, ["人物身份","研究问题","代表作与原文"]],
  [/topics/, ["主题问题","不同观点","馆藏原文"]],
  [/theories|theory-|disciplines/, ["概念界定","理论争论","代表作与原文"]],
  [/recommendations|content/, ["本期问题","馆藏材料","策展说明"]],
  [/cataloging|intake|library/, ["书目信息","作品摘要","原件依据"]],
  [/./, ["栏目文字","关联材料","来源"]],
];
function ExcerptDraft(){
  const roles=materialRoles.find(([pattern])=>pattern.test(window.location.pathname))![1];
  const [role,setRole]=useState(roles[0]),[reference,setReference]=useState("");
  const [excerpts,setExcerpts]=useState<{text:string;role:string;reference:string}[]>([]);
  const [fields,setFields]=useState<HTMLTextAreaElement[]>([]);
  const [target,setTarget]=useState<HTMLTextAreaElement|null>(null);
  const [draft,setDraft]=useState(""),[message,setMessage]=useState("");
  const [applied,setApplied]=useState<{node:HTMLTextAreaElement; value:string; label:string}|null>(null);
  const [prepared,setPrepared]=useState(new Map<HTMLTextAreaElement,string>());
  function invalidate(){setDraft(""); setPrepared(new Map());setTarget(null);}
  function update(node:HTMLTextAreaElement,value:string){
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,"value")!.set!.call(node,value);
    node.dispatchEvent(new Event("input",{bubbles:true}));
    node.focus();
  }
  function undo(){
    if(!applied)return;
    const {node,label,value}=applied;
    if(!node.isConnected || node.disabled || node.readOnly || node.value!==value || fieldLabel(node)!==label ||
       !node.getClientRects().length || node.closest("[inert],[hidden],[aria-disabled=true]")){
      setMessage("字段已经变化，保留当前内容。");return;
    }
    update(node,"");setApplied(null);setMessage("已撤销本次填入。");
  }
  function collect(){
    const selection=window.getSelection();
    const page=document.querySelector(".admin-content");
    if(!page || !selection?.rangeCount || !page.contains(selection.getRangeAt(0).commonAncestorContainer)){
      setMessage("先在当前工作页选中要摘录的文字。");return;
    }
    const excerpt=selection.toString().trim();
    if(excerpt.length<2 || excerpt.length>1800){setMessage("每段请选择 2 至 1800 字。");return;}
    if(excerpts.some(row=>row.text===excerpt && row.role===role && row.reference===reference.trim())){setMessage("这段已经加入。");return;}
    invalidate();setExcerpts(current=>[...current,{text:excerpt,role,reference:reference.trim()}]);setMessage("");
  }
  function assemble(){
    if(excerpts.some(row=>!row.reference)){
      setMessage("请移除缺少出处的摘录，核实书名、版本和原页后重新加入。");return;
    }
    if(/relations/.test(window.location.pathname) && new Set(excerpts.map(row=>row.reference)).size<2){
      setMessage("关系两端各需一处可回查的依据。可以先保留为线索。");return;
    }
    const list=[...document.querySelectorAll<HTMLTextAreaElement>(".admin-content textarea:not(:disabled):not([readonly])")].filter(node=>node.getClientRects().length>0 && !node.closest("[inert],[hidden]") && /简介|导语|摘要|导读|说明|观点|描述|正文/.test(fieldLabel(node)) && !node.value);
    setPrepared(new Map(list.map(node=>[node,fieldLabel(node)])));setFields(list);setTarget(list[0]||null);setDraft(roles.flatMap(label=>excerpts.filter(row=>row.role===label).map(row=>row.text+(row.reference?"（"+row.reference+"）":""))).join("\n\n"));setMessage("");
  }
  function insert(){
    if(!target?.isConnected || prepared.get(target)!==fieldLabel(target) || target.disabled || target.readOnly || target.closest("[inert],[hidden],[aria-disabled=true]") || target.value || !target.getClientRects().length || !draft.trim()){
      setMessage("目标栏已变化，请重新整理摘录。");return;
    }
    if(target.maxLength>=0 && draft.length>target.maxLength){setMessage("文字超过目标字段的字数上限，请先精简。");return;}
    setApplied({node:target,value:draft,label:fieldLabel(target)});
    update(target,draft);invalidate();setMessage("已填入编辑栏，尚未保存。");
  }
  return <details data-disclosure="collection"><summary>用当前材料整理摘录草稿</summary>
    <label>材料用途<select data-stl-select value={role} onChange={e=>setRole(e.target.value)}>{roles.map(label=><option key={label}>{label}</option>)}</select></label>
    <label>材料出处<input value={reference} maxLength={240} onChange={e=>setReference(e.target.value)} placeholder="书名、版本与页码，或可回查的资料名称"/></label>
    <p>先选择用途、填写已核对的出处，再在本页选中文字。</p>
    <button type="button" disabled={excerpts.length>=8} onMouseDown={e=>e.preventDefault()} onClick={collect}>加入选中文字</button>
    {excerpts.map((row,i)=><blockquote key={i}><strong>{row.role}</strong><p>{row.text}</p>{row.reference && <cite>{row.reference}</cite>}<button type="button" onClick={()=>{invalidate();setExcerpts(current=>current.filter((_,j)=>i!==j));}}>移除</button></blockquote>)}
    {excerpts.length>0&&<button type="button" onClick={assemble}>整理为草稿</button>}
    {draft!==""&&<><label>摘录草稿<textarea rows={4} value={draft} onChange={e=>setDraft(e.target.value)}/></label>
      {fields.length>0&&<><label>填入空栏<select data-stl-select value={fields.indexOf(target!)} onChange={e=>setTarget(fields[Number(e.target.value)])}>
        {fields.map((f,i)=><option key={i} value={i}>{fieldLabel(f)}</option>)}</select></label><p>仅填入所选空栏，保存前可核对并撤销。</p><button type="button" onClick={insert}>填入当前草稿</button></>}
      <button type="button" onClick={()=>void (navigator.clipboard?.writeText(draft) || Promise.reject()).then(()=>setMessage("已复制摘录。"),()=>setMessage("请选中草稿文字复制。"))}>复制摘录</button></>}
    {applied&&<button type="button" onClick={undo}>撤销填入 · {applied.label}</button>}
    {message&&<p role="status">{message}</p>}
  </details>;
}
