"use client";

import Image from "next/image";
import Fuse from "fuse.js";
import { BookOpen, Check, ChevronLeft, Globe2, ChevronDown, Search } from "lucide-react";
import { useContext, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { useAdminSession } from "@/lib/admin-session";
import { GuideTools } from "./guide-tools";
import { EditorTools } from "./intelligent-tools";
import { AssistantPresence } from "./assistant-presence";
import { FILL_FIELD_LABELS } from "./field-assistant-control";
import { useMaterialWorkspace } from "./material-assistant";
import { suggestNextField } from "./curation-next-field";
import type { WorkflowStepKey } from "./workflow-state";
import styles from "./curation-sidebar.module.css";

const labels: Record<string,string> = {...FILL_FIELD_LABELS, author:"作者", translator:"译者",topic:"主题",theory:"理论传统", core_viewpoint:"核心观点",major_criticism:"主要批评",major_response:"主要回应"};
const keys = new Map(Object.entries(labels).map(([key,label]) => [label,key]));
keys.set("本版本出版年份", "publication_year");
const aliases: Record<string,string> = {
  abstract:"内容简介 摘要 梗概", author:"著者 署名 责任者", translator:"翻译 译本",
  publisher:"出版机构 出版社", publication_year:"年份 出版时间", title:"书名 标题", isbn13:"书号",
  "核心观点":"论点 主张 理论", "主要批评":"批判 争议", "主要回应":"答复 反驳",
};
function contextKey(key: string) {
  return ({author:"authors", translator:"translators", topic:"topics", theory:"theories"} as Record<string,string>)[key] || key;
}
function present(value: unknown) {
  return Array.isArray(value) ? value.length > 0 : value != null && String(value).trim() !== "";
}
function inside(value: number, max: number) { return Math.min(Math.max(0,value),Math.max(0,max)); }

export function CurationSidebar({general=false,startClosed=false,launcher,step,stepLabel,issues,formContext,dirty,onNavigate,pageAdvice,localContent,children,pendingFills,undoFill,intakeTools,manualTools}:{
  intakeTools?: ReactNode; manualTools?:ReactNode;
  general?:boolean; startClosed?:boolean; launcher?: ReactNode; pendingFills?:string[]; undoFill?:(field:string)=>void;
  step:WorkflowStepKey | "manual";onNavigate:(step:WorkflowStepKey, field?:string)=>void;stepLabel:string;issues:string[];formContext:Record<string,unknown>;dirty:boolean;localContent?:ReactNode;children:ReactNode;pageAdvice?:{label:string;reason:string;action?:string;run?:()=>void;fieldLabel?:string;allowWeb?:boolean;scope?:string};
}) {
  const user = useAdminSession();
  const admin=!!user&&["admin","superadmin"].includes(user.access_level||user.role);
  const register = useContext(AssistantPresence);
  useLayoutEffect(()=>{
    if (general || !register || !admin) return;
    register(true);
    return ()=>register(false);
  },[general,register,admin]);
  const workspace = useMaterialWorkspace();
  const [mounted,setMounted] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const [open,setOpen] = useState(!general&&!startClosed);
  const [expanded,setExpanded] = useState(false);
  const [focused,setFocused] = useState<{key:string} | null>(null);
  const [web,setWeb] = useState(false);
  const [query,setQuery] = useState("");
  const [host,setHost] = useState<HTMLDivElement|null>(null);
  const [position,setPosition] = useState({x:0,y:0});
  const frame = useRef<HTMLDivElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const toggle = useRef<HTMLButtonElement>(null);
  const sourceNav = useRef<HTMLElement>(null);
  const restoreFocus = useRef(false);
  const right = useRef(true);
  const moved = useRef(false);
  const drag = useRef<{id:number; dx:number; dy:number} | null>(null);
  const initialized = useRef("");
  const scope = pageAdvice?.scope || step;
  const previousStep = useRef(scope);
  const requestedField = useRef("");
  const next = pageAdvice ? null : suggestNextField(formContext,step);
  useEffect(() => {
    function followFocus(event: FocusEvent) {
      if (!(event.target instanceof HTMLElement) || panel.current?.contains(event.target)) return;
      const section = event.target.closest<HTMLElement>("[data-step]");
      const field = event.target.closest<HTMLElement>("[data-manual-field], [data-field]");
      if (!field || (step !== "manual" && section?.dataset.step !== step)) return;
      let key = field.dataset.manualField || field.dataset.field || "";
      const person = /^items\.(\d+)\.display_name$/.exec(key);
      if (person && section) {
        const role = field.querySelector("label")?.textContent || "";
        key = role.includes("译者") ? "translators" : role.includes("作者") ? "authors" : "";
      }
      if (key) {
        initialized.current="";
        requestedField.current="";
        setFocused({key});
      }
    }
    document.addEventListener("focusin",followFocus);
    return () => document.removeEventListener("focusin",followFocus);
  },[step]);
  useEffect(()=>{
    const request=window.requestAnimationFrame(()=>setMounted(true));
    return ()=>window.cancelAnimationFrame(request);
  },[]);
  useLayoutEffect(()=>{
    if (!restoreFocus.current) return;
    restoreFocus.current=false;
    const target=expanded ? sourceNav.current?.querySelector<HTMLButtonElement>("[aria-pressed=true]") : toggle.current;
    target?.focus({preventScroll:true});
  },[expanded,web]);
  useLayoutEffect(()=>{
    if (!frame.current || !panel.current) return;
    const bounds=frame.current, box=panel.current;
    function fit() {
      const x=bounds.clientWidth-box.offsetWidth, y=bounds.clientHeight-box.offsetHeight;
      setPosition(last=>({x:inside(moved.current?last.x:right.current?x:0,x), y:inside(moved.current?last.y:y,y)}));
    }
    fit();
    const observer=new ResizeObserver(fit);
    observer.observe(bounds);observer.observe(box);
    return ()=>observer.disconnect();
  },[mounted,open]);

  const fields = useMemo(()=> (workspace?.fields || []).map(field=>{
    const key=keys.get(field.label) || field.label;
    const valueKey=contextKey(key);
    return {...field, key, aliases:aliases[key] || "", empty:valueKey in formContext && !present(formContext[valueKey])};
  }),[workspace?.fields,formContext]);
  const results = useMemo(()=>{
    const input=query.trim();
    if (!input) return [...fields].sort((a,b)=>Number(b.empty)-Number(a.empty));
    const index=new Fuse(fields,{keys:["label","key","aliases"],threshold:0.35,ignoreLocation:true});
    return index.search(input).map(match=>match.item);
  },[fields,query]);

  const selected = fields.find(field => field.id === workspace?.dock?.id);
  const applied = pendingFills?.map(key=>key.split(":")[0]).reverse().find(key=>fields.some(field=>field.key===key));
  function leaveField() {
    const current=workspace?.fields.find(field=>field.id===workspace.dock?.id);
    if (current && !current.close()) return false;
    workspace?.setDock(null);
    return true;
  }
  function choose(field:typeof fields[number]) {
    if (!host || !workspace || workspace.disabled) return;
    if (workspace.dock?.id!==field.id && !leaveField()) return;
    workspace.setDock({id:field.id,host,compact:!expanded});
    field.open();
  }
  function collapse() {
    if (!leaveField()) return;
    setOpen(false);setExpanded(false);setWeb(false);setQuery("");setFocused(null);initialized.current="";
    if (launcher) requestAnimationFrame(()=>trigger.current?.focus({preventScroll:true}));
    else toggle.current?.focus();
  }
  useEffect(()=>{
    if (previousStep.current !== scope) {
      if (!leaveField()) return;
      previousStep.current = scope;
      initialized.current = "";
      queueMicrotask(()=>{if(previousStep.current===scope){setFocused(null);setQuery("");setWeb(false);setExpanded(false);}});
      return;
    }
    if ((intakeTools && !expanded) || !workspace || !open || web || (pageAdvice && !pageAdvice.fieldLabel) || !host || !fields.length || workspace.disabled || localContent) return;
    const targetKey = requestedField.current || focused?.key || next?.key;
    const target = fields.find(field => pageAdvice?.fieldLabel ? field.label === pageAdvice.fieldLabel : contextKey(field.key) === targetKey);
    if (!target && !expanded) { if (workspace.dock && leaveField()) initialized.current = ""; return; }
    const entry = target || results[0];
    if (!entry) return;
    if (expanded && initialized.current === "details" && workspace.dock?.host === host) return;
    const key = expanded ? "details" : entry.id;
    if (initialized.current === key && workspace.dock?.host === host && workspace.dock?.compact === !expanded) return;
    choose(entry); initialized.current = key; requestedField.current = "";
  });
  function showTools(network=false) {
    if (!leaveField()) return;
    if (selected) requestedField.current=contextKey(selected.key);
    restoreFocus.current=true;
    setExpanded(true); setWeb(network); initialized.current = "";
  }
  function reviewNext() {
    if (pageAdvice) { pageAdvice.run?.(); return; }
    if (!next || !leaveField()) return;
    if (step === "manual") { onNavigate(next.step,next.key); return; }
    requestedField.current = next.key; setFocused({key:next.key});
    if (next.step !== step) onNavigate(next.step,next.key);
    else showTools();
  }
  function dockSide(key:string) {
    if (!frame.current || !panel.current) return;
    const max=frame.current.clientWidth-panel.current.offsetWidth;
    right.current=key === "ArrowRight" || (key !== "ArrowLeft" && position.x<max/2);
    moved.current=true;
    setPosition(last=>({...last,x:right.current?Math.max(0,max):0}));
  }

  if (!mounted || !workspace || !admin || !user) return null;
  if (launcher && !open) return <button ref={trigger} type="button" aria-label="打开 STL Intelligent" onClick={()=>{
    setOpen(true);
    if(general&&!intakeTools)setExpanded(true);
    requestAnimationFrame(()=>toggle.current?.focus({preventScroll:true}));
  }}>{launcher}</button>;
  return createPortal(<div className={styles.frame} ref={frame}>
      <div className={styles.panel} ref={panel} style={{left:position.x,top:position.y}} data-compact={Boolean(intakeTools)&&!expanded||undefined} data-open={open || undefined} data-expanded={expanded || undefined}
        onKeyDown={event=>{if(event.key==="Escape" && open && !event.defaultPrevented){event.stopPropagation();collapse();}}}>
        <div className={styles.bar} data-curator-grip tabIndex={0} aria-label="移动 STL Intelligent，使用左右方向键靠边"
          onPointerDown={e=>{
            if (!e.isPrimary || e.button!==0 || (e.target as Element).closest("button")) return;
            drag.current={id:e.pointerId,dx:e.clientX-position.x,dy:e.clientY-position.y};
            e.currentTarget.setPointerCapture(e.pointerId);
            e.preventDefault();
          }}
          onPointerMove={e=>{
            const start=drag.current, bounds=frame.current, box=panel.current;
            if (!start || start.id!==e.pointerId || !bounds || !box) return;
            moved.current=true;
            setPosition({x:inside(e.clientX-start.dx,bounds.clientWidth-box.offsetWidth),
                         y:inside(e.clientY-start.dy,bounds.clientHeight-box.offsetHeight)});
          }}
          onLostPointerCapture={()=>{drag.current=null;}}
          onKeyDown={e=>{if(e.target===e.currentTarget && ["ArrowLeft","ArrowRight"].includes(e.key)){e.preventDefault();dockSide(e.key);}}}>
          <span className={styles.toggle}><Image draggable={false} src="/brand/stl-mark-final-r2.png" alt="" width={36} height={27} unoptimized/>STL Intelligent</span>
          {expanded && <button type="button" className={styles.move} aria-label="返回单项建议" onClick={()=>{
            if (leaveField()) {restoreFocus.current=true;setExpanded(false);setWeb(false);initialized.current="";}
          }}><ChevronLeft size={17}/></button>}
          <button ref={toggle} type="button" className={styles.move} aria-expanded={open} aria-label={open?"收起 STL Intelligent":"打开 STL Intelligent"}
            onClick={()=>{if(open)collapse();else {setOpen(true);if(general&&!intakeTools)setExpanded(true);}}}><ChevronDown size={18}/></button>
        </div>
        <aside hidden={!open} className={styles.body} aria-label="智能策展建议">
          {!expanded && !intakeTools && <section className={styles.quick} aria-label="下一项填写建议">
            {(!selected || (pageAdvice && !pageAdvice.fieldLabel)) && <><h3>{pageAdvice?.label || next?.label || stepLabel}</h3>
            <p>{pageAdvice?.reason || next?.reason || "这一栏暂无填写建议。你可以点选字段核对。"}</p></>}
          </section>}
          {intakeTools && <div hidden={expanded}><EditorTools.Provider value={showTools}>{intakeTools}</EditorTools.Provider></div>}
          {manualTools && <div hidden={!expanded||web}>{manualTools}</div>}
          {expanded && <>
          <header><div><small>{stepLabel}{dirty?" · 有修改未保存":""}</small><h2>{String(formContext.title || "待编目文献")}</h2></div></header>
          <nav ref={sourceNav} className={styles.tabs} data-web={web} aria-label="建议来源">{(pageAdvice && !pageAdvice.allowWeb ? ["对照馆内材料"] : ["对照馆内材料","查网上资料"]).map((name,index)=><button key={name} type="button" aria-pressed={web===Boolean(index)}
            onClick={()=>{if(web===Boolean(index) || !leaveField())return;setWeb(Boolean(index));initialized.current="";}}>{index ? <Globe2 size={14}/> : <BookOpen size={14}/>}{name}</button>)}</nav>
          {next && !web && !selected && <section className={styles.next} aria-label="下一项填写建议">
            <span>接下来可以核对</span><strong>{next.label}</strong><p>{next.reason}</p>
            <button type="button" disabled={workspace.disabled || (next.step === step && !fields.some(field => (contextKey(field.key) === next.key)))} onClick={() => {
              const target = fields.find(field => contextKey(field.key) === next.key);
              if (next.step !== step) { if (leaveField()) { requestedField.current = next.key; onNavigate(next.step, next.key); } }
              else if (target) choose(target);
            }}>{next.step === step ? "查看这一项" : "前往" + next.label + "栏"}</button>
          </section>}
          {web ? children : <>
            {issues.length>0 && <details data-disclosure="collection"><summary>上次保存时发现的问题（{issues.length}）</summary><ul>{issues.map((issue,i)=><li key={i}>{issue}</li>)}</ul></details>}
            {general && <p>{pageAdvice?.reason}</p>}
            {localContent || (fields.length>0 ? <details data-disclosure="collection" className={styles.picker}><summary>选择栏目</summary><label className={styles.search}><Search size={15} aria-hidden="true"/><input aria-label="想核对哪一项？" type="search" value={query} placeholder="搜索作者、简介等栏目" onChange={event=>setQuery(event.target.value)}/></label>
              <div className={styles.fields}>{results.map(field=><button type="button" key={field.id} aria-pressed={workspace.dock?.id===field.id}
                disabled={workspace.disabled} onClick={()=>choose(field)}>{field.label}{field.empty?" · 待填":""}</button>)}</div>
              {results.length===0 && <p>这一页没找到匹配的栏目。换个词再试。</p>}</details> :
              <p>先核对这份文件属于哪个版本。打开书目信息、作者或策展页后，可以逐项查看填写建议。</p>)}
          </>}
          </>}
          {!web && <div ref={setHost}/>}
          {expanded && !general && !web && <details data-disclosure="collection"><summary>本页字段与材料清单</summary>
            <GuideTools terms={stepLabel+" 原文 来源 依据 题名"}/></details>}
          {applied && undoFill && <div className={styles.receipt} key={applied}><Check size={15}/><span role="status">{labels[applied]}已填入草稿</span>
            <button type="button" disabled={workspace.disabled} onClick={()=>undoFill(applied)}>撤销</button></div>}
          {!expanded && !intakeTools && <footer className={styles.quickActions}>
            {(!pageAdvice || pageAdvice.allowWeb) && <button type="button" onClick={()=>showTools(true)}><Globe2 size={15}/>联网比对</button>}
            {pageAdvice && selected && pageAdvice.fieldLabel && <button type="button" className={styles.primary} onClick={()=>showTools()}>查看依据</button>}
            {general && <button type="button" onClick={()=>showTools()}>检查当前页面</button>}
            {pageAdvice ? (!selected || !pageAdvice.fieldLabel) && pageAdvice.run && <button type="button" className={styles.primary} onClick={reviewNext}>{pageAdvice.action}</button> :
              <button type="button" className={styles.primary} onClick={()=>selected || !next ? showTools() : reviewNext()}>{selected || !next ? "查看依据" : "核对" + next.label}</button>}
            <button type="button" onClick={collapse}>稍后</button>
          </footer>}
        </aside>
      </div>
  </div>,document.body);
}
