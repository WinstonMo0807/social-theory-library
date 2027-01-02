"use client";

import { insertRelative } from "./issue-desk";
import { BookReference } from "@/components/book-reference";
import { createRequestKey } from "../../../lib/request-key";
import { useState } from "react";
import { ArrowDown, ArrowUp, Plus, X, GripVertical, MoreHorizontal, Pencil, BookOpen, BookMarked, ListFilter, TextCursorInput, Library, Check, ScanSearch, Users, FileQuestion, ListTree, Columns2 } from "lucide-react";
import type { IssueBlock, IssueSelection, IssueSourceReference, RecommendationIssue } from "@/lib/api/recommendation-issues.types";
import type { EditorialAssistance } from "@/lib/api/curation-workspace.client";
import { Dialog } from "@/components/ui/dialog";
import { IssueSourcePicker, type IssueSourceChoice } from "./issue-source-picker";
import { IssueSourceThumbnail } from "./issue-source-summary";
import { IssueAssistanceReview } from "./issue-assistance-review";
import { IssueRelatedMaterials } from "./issue-related-materials";
import { IssueDiscoveryMaterials } from "./issue-discovery-materials";
import styles from "./issue-selection.module.css";

const empty:IssueSelection={question:"",query:"",filters:{},references:[]};
const key=(ref:IssueSourceReference)=>JSON.stringify([ref.type,ref.id,ref.edition_id||"",ref.document_revision_id||""]);
const types:Partial<Record<IssueSourceReference["type"],IssueBlock["type"]>>={span:"evidence",work:"work",person:"person",node:"node",timeline:"timeline",reading_path:"reading_path"};
const labels:Record<IssueSourceReference["type"],string>={
  span:"原文",work:"馆藏",edition:"版本",person:"人物",node:"理论与概念",timeline:"时间线",reading_path:"阅读路径"
};
const tabs = [
  ["all","选取资料",Library], ["evidence","原文候选",ScanSearch], ["related","关联人物 / 概念",Users],
  ["gaps","资料缺口",FileQuestion], ["assistant","提纲建议",ListTree], ["comparison","比较视角",Columns2]
] as const;
function snippet(block:IssueBlock) {
  const label=block.source_status==="unavailable"?"来源待核对":block.resolved_sources?.[0]?.title;
  return (block.text.trim() || label || block.alt_text || "尚未填写").replace(/\s+/gu," ");
}

function InsertionPoint({blocks,anchor,change,disabled}:{blocks:IssueBlock[];anchor:string;change:(id:string)=>void;disabled:boolean}) {
  const index=anchor?blocks.findIndex(row=>row.id===anchor):blocks.length-1;
  const missing=Boolean(anchor)&&index<0;
  function context(i:number) {
    const line=blocks[i];
    if(!line)return null;
    return <span className={styles.neighbour}><small>第 {i+1} 段</small><span>{snippet(line)}</span></span>;
  }
  return <div className={styles.insertion}>
    <label><span><TextCursorInput size={15} aria-hidden/>插入位置</span>
      <select data-stl-select aria-label="插入位置" value={anchor} disabled={disabled||!blocks.length} onChange={event=>change(event.target.value)}>
        {missing?<option value={anchor} disabled>请重新选择</option>:null}
        <option value="">文章末尾</option>
        {blocks.map((block,i)=>block.id?<option key={block.id} value={block.id}>
          第 {i+1} 段之后{anchor!==block.id?"　"+snippet(block).slice(0,26):""}
        </option>:null)}
      </select>
    </label>
    {missing?<p className={styles.warning}>原来的段落已变更，请重新选择位置。</p>:<div className={styles.positionPreview}>
      {context(index)}
      <span className={styles.rule}><span/>{blocks.length>=150?"已达 150 段上限":`新材料 · 第 ${index+2} 段`}<span/></span>
      {context(index+1)}
    </div>}
  </div>;
}
export function IssueSelectionWorkbench({draft,after,onInserted,owner,dirty,disabled,pending,request,auxiliary,onApplied,onChange,onClose,onPending,onReviewDirty}:{draft:RecommendationIssue;after?:string;onInserted?:(id:string)=>void;owner:string;dirty:boolean;disabled:boolean;pending:boolean;request:<T>(url:string,init?:RequestInit)=>Promise<T>;auxiliary:<T>(url:string,body:string,refresh?:boolean)=>Promise<T>;onApplied:()=>Promise<void>;onChange:(patch:Partial<RecommendationIssue>)=>void;onClose:()=>void;onPending:(value:boolean)=>void;onReviewDirty:(value:boolean)=>void}) {
  const [tab,setTab]=useState("all"),[adding,setAdding]=useState(false),[editingQuestion,setEditingQuestion]=useState(false),[scopeOpen,setScopeOpen]=useState(false),[message,setMessage]=useState(""),[dragging,setDragging]=useState<number|null>(null);
  const [operation,setOperation]=useState<EditorialAssistance["operation"]>("outline"),[relatedKind,setRelatedKind]=useState("person");
  const [anchor,setAnchor]=useState(after||"");
  const placements=new Map<string,number>();
  draft.body_blocks.forEach((block,i)=>{
    if(block.target&&!placements.has(key(block.target)))placements.set(key(block.target),i+1);
  });
  const selection=draft.selection_workspace||empty,locked=disabled||pending;
  const update=(patch:Partial<IssueSelection>)=>{if(!locked)onChange({selection_workspace:{...selection,...patch}});};
  function choose(choice:IssueSourceChoice){if(locked||selection.references.length>=40||selection.references.some(ref=>key(ref)===key(choice.target)))return;update({references:[...selection.references,choice.target],materials:[...(selection.materials||[]),{...choice,available:true,public_eligible:Boolean(choice.source.public_eligible)}]});setMessage("已加入当前选材，保存后可在下次继续。");}
  function remove(index:number){update({references:selection.references.filter((_,i)=>i!==index),materials:selection.materials?.filter(row=>key(row.target)!==key(selection.references[index]))});}
  function move(index:number,delta:number){const next=index+delta;if(locked||next<0||next>=selection.references.length)return;const references=[...selection.references];[references[index],references[next]]=[references[next],references[index]];update({references});}
  function insert(choice:IssueSourceChoice){
    const type=types[choice.target.type];if(locked||!type)return;
    if(draft.body_blocks.length>=150){setMessage("正文已达 150 段上限。");return;}
    const placed=placements.get(key(choice.target));
    if(placed){setMessage("这份材料已插入第 "+placed+" 段。");return;}
    const id=createRequestKey();
    const body_blocks=insertRelative(draft.body_blocks,{id,type,text:"",target:choice.target,resolved_sources:[choice.source],source_status:"available"},anchor||undefined);
    if (!body_blocks) {setMessage("请返回文章重新选择插入位置，或确认正文未达 150 段。");return;}
    onChange({body_blocks});onInserted?.(id);
    if(anchor)setAnchor(id);
    setMessage("已插入第 "+(body_blocks.findIndex(b=>b.id===id)+1)+" 段。原文只读，可回正文补写说明。");
  }
  function dropMaterial(target:number){if(locked||dragging===null||dragging===target)return;const references=[...selection.references],item=references.splice(dragging,1)[0];references.splice(target,0,item);setDragging(null);update({references});}
  const sameTitle=Boolean(draft.title && !editingQuestion && draft.title.trim()===selection.question?.trim());
  const missing=selection.references.filter(ref=>!selection.materials?.some(row=>key(row.target)===key(ref)&&row.available&&row.public_eligible));
  return <section className={styles.workbench} aria-label="策划选材工作台">
    <div className={styles.intent}>
      <section className={styles.question}>
        {draft.title&&!sameTitle?<strong className={styles.issueTitle}>{draft.title}{draft.issue_label?<small>{draft.issue_label}</small>:null}</strong>:null}
        <header><h2>{sameTitle&&draft.issue_label?draft.issue_label+"　":""}当前策划问题</h2><button type="button" disabled={locked} onClick={()=>setEditingQuestion(value=>!value)}>
          <Pencil size={13} aria-hidden/>{editingQuestion?"完成修改":"修改问题"}
        </button></header>
        {editingQuestion?<label><span className="sr-only">策划问题</span>
          <textarea maxLength={4000} rows={3} disabled={locked} value={selection.question} onChange={event=>update({question:event.target.value})}/>
        </label>:selection.question?<p className={sameTitle?styles.issueTitle:undefined}>{selection.question}</p>:<p className={styles.hint}>填写这期文章要讨论的问题。</p>}
      </section>
      <InsertionPoint blocks={draft.body_blocks} anchor={anchor} change={id=>{setAnchor(id);setMessage("");}} disabled={locked}/>
    </div>
    <nav className={styles.tabs} aria-label="策划选材视图">
      {tabs.map(([value,label,Icon])=><button type="button" key={value} aria-pressed={tab===value} onClick={()=>{
        setTab(value);
        if(value==="assistant"||value==="comparison")setOperation(value==="comparison"?"comparison":"outline");
      }}><Icon size={16} strokeWidth={1.65} aria-hidden/>{label}{value==="gaps"&&missing.length?<small aria-hidden>{missing.length}</small>:null}</button>)}
    </nav>
    {message?<p className={styles.feedback} role="status">{message}</p>:null}
    <div className={styles.columns} data-tab={tab}>
      <aside className={styles.selection} aria-label="馆藏范围与已选材料">
      <section className={styles.scope}>
        <header><h2><ListFilter size={17} aria-hidden/>馆藏范围</h2>
          <button type="button" aria-expanded={scopeOpen} disabled={locked} onClick={()=>setScopeOpen(value=>!value)}><Pencil size={12} aria-hidden/>{scopeOpen?"收起范围":"修改范围"}</button>
        </header>
        {scopeOpen?<label>检索关键词<input type="search" maxLength={200} value={selection.query} disabled={locked} onChange={event=>update({query:event.target.value})} placeholder="输入关键词或一个简短问题"/></label>:null}
      {scopeOpen?<fieldset disabled={locked}><label>起始年<input type="number" min={1} max={3000} value={String(selection.filters.year_min||"")} onChange={event=>update({filters:{...selection.filters,year_min:event.target.value}})}/></label><label>截止年<input type="number" min={1} max={3000} value={String(selection.filters.year_max||"")} onChange={event=>update({filters:{...selection.filters,year_max:event.target.value}})}/></label><label>文献类型<select data-stl-select value={Array.isArray(selection.filters.document_types)?selection.filters.document_types[0]||"":""} onChange={event=>update({filters:{...selection.filters,document_types:event.target.value?[event.target.value]:[]}})}><option value="">全部类型</option><option value="book">图书</option><option value="journal_article">论文</option><option value="journal_issue">整期期刊</option><option value="thesis">学位论文</option><option value="report">研究报告</option></select></label><label>语言<select data-stl-select value={Array.isArray(selection.filters.languages)?selection.filters.languages[0]||"":""} onChange={event=>update({filters:{...selection.filters,languages:event.target.value?[event.target.value]:[]}})}><option value="">全部语言</option><option value="zh">中文</option><option value="en">英文</option><option value="de">德文</option><option value="fr">法文</option></select></label><button type="button" onClick={()=>update({filters:{}})}>清除范围条件</button></fieldset>:<dl><dt>主题</dt><dd>{selection.query||"尚未指定"}</dd><dt>时间</dt><dd>{selection.filters.year_min || selection.filters.year_max
          ? String(selection.filters.year_min||"不限")+" 至 "+String(selection.filters.year_max||"不限"):"不限"}</dd><dt>文献类型</dt><dd>{Array.isArray(selection.filters.document_types)&&selection.filters.document_types.length?selection.filters.document_types.map(value=>({book:"图书",journal_article:"论文",journal_issue:"整期期刊",thesis:"学位论文",report:"研究报告"}[value]||value)).join("、"):"全部"}</dd><dt>语言</dt><dd>{Array.isArray(selection.filters.languages)&&selection.filters.languages.length?selection.filters.languages.map(value=>({zh:"中文",en:"英文",de:"德文",fr:"法文"}[value]||value)).join("、"):"全部"}</dd></dl>}</section>
      <section className={styles.selected}>
        <header><h2><BookMarked size={17} aria-hidden/>已选材料 <small>{selection.references.length}</small></h2>
          <button type="button" disabled={locked||!selection.references.length} onClick={()=>update({references:[],materials:[]})}>清空</button>
        </header>
        {selection.references.map((ref,index)=>{
          const material=selection.materials?.find(row=>key(row.target)===key(ref));
          const source=material?.source;
          const placed=placements.get(key(ref));
          return <article key={key(ref)} data-moving={dragging===index||undefined}
            onDragOver={event=>{if(dragging!==null&&!locked)event.preventDefault();}}
            onDrop={event=>{event.preventDefault();dropMaterial(index);}}>
            <button type="button" className={styles.dragHandle} disabled={locked} draggable={!locked} aria-label={"拖动第"+(index+1)+"项材料排序"}
              onDragStart={event=>{event.dataTransfer.setData("application/x-stl-selection-material",key(ref));setDragging(index);}}
              onDragEnd={()=>setDragging(null)}><GripVertical size={15}/></button>
            <IssueSourceThumbnail kind={ref.type} src={source?.image_url} className={styles.selectedImage}/>
            <div>
              <small>{index+1}　{labels[ref.type]}</small>
              <h3>{source?.title||"材料待重新核对"}</h3>
              {source?.authors?.length?<p>{source.authors.join("、")}</p>:null}
              {source?.edition_label||source?.publication_year?<p>{[source.edition_label,source.publication_year].filter(Boolean).join(" · ")}</p>:null}
              {source?.page_start?<BookReference source={source} locatorOnly />:null}
              {!material?.available||!material.public_eligible?<small className={styles.warning}>保存时重新核对公开资格</small>:null}
              <footer>
                {placed?<small className={styles.placed}><Check size={14} aria-hidden/>正文第 {placed} 段</small>
                  :material?.available&&source&&types[ref.type]?<button type="button" disabled={locked||draft.body_blocks.length>=150}
                    onClick={()=>insert({target:ref,source})}><Plus size={14} aria-hidden/>插入正文</button>:null}
                <details data-action-menu className={styles.materialMenu}>
                  <summary aria-label={"第"+(index+1)+"项材料更多操作"}><MoreHorizontal size={16}/></summary>
                  <div data-menu-panel>
                    <button type="button" disabled={locked||index===0} aria-label={`第${index+1}项材料上移`} onClick={()=>move(index,-1)}><ArrowUp size={12}/>上移</button>
                    <button type="button" disabled={locked||index===selection.references.length-1} aria-label={`第${index+1}项材料下移`} onClick={()=>move(index,1)}><ArrowDown size={12}/>下移</button>
                  </div>
                </details>
              </footer>
            </div>
            <button type="button" disabled={locked} aria-label={`移出第${index+1}项材料`} onClick={()=>remove(index)}><X size={14}/></button>
          </article>;
        })}
        {!selection.references.length?<p className={styles.empty}><BookOpen size={28} strokeWidth={1.35} aria-hidden/>尚未选取材料</p>:null}
        <button type="button" disabled={locked||selection.references.length>=40} onClick={()=>setAdding(true)}><Plus size={15}/>从馆藏添加资料</button>
      </section></aside>
      <div className={styles.middle}>{tab==="related"?<IssueRelatedMaterials key={relatedKind} initialKind={relatedKind} issueId={draft.id} version={draft.edit_version} dirty={dirty} disabled={locked} references={selection.references} request={request} onChoose={choose} onInsert={insert}/>:tab==="gaps"?<section className={styles.candidates}><h2>资料缺口</h2>{!selection.references.length?<p>请先选取材料，再核对公开资格。</p>:missing.length?<p>已选材料中有 {missing.length} 项尚未确认公开资格，请保存重核或重新选择。</p>:<p>已选来源目前均可公开。</p>}
        {missing.map(ref=><div key={key(ref)} className={styles.candidate}>
          <small>第 {selection.references.indexOf(ref)+1} 项　{labels[ref.type]}</small>
          <h3>{selection.materials?.find(row=>key(row.target)===key(ref))?.source?.title||"材料待重新核对"}</h3>
        </div>)}</section>:<IssueDiscoveryMaterials onQuery={query=>update({query})} issueId={draft.id} owner={owner} selection={selection} disabled={locked} request={request} onChoose={choose} onInsert={insert} onRemove={ref=>{const index=selection.references.findIndex(row=>key(row)===key(ref));if(index>=0)remove(index);}} onAdjustScope={()=>{setTab("all");setScopeOpen(true);}} onRelated={()=>{setRelatedKind("node");setTab("related");}}/>}</div>
      <IssueAssistanceReview owner={owner} onApplied={onApplied} issueId={draft.id} version={draft.edit_version} selection={selection} blocks={draft.body_blocks} operation={operation} onOperation={setOperation} onRelated={()=>{setRelatedKind("node");setTab("related");}} disabled={disabled} dirty={dirty} request={request} auxiliary={auxiliary} onPending={onPending} onDirty={onReviewDirty}/>
    </div>
    <footer className={styles.continue}><span><i/>{dirty?"尚未保存":"已保存"}{!dirty&&!draft.published_at?"未发布":""}</span><button type="button" disabled={pending||disabled} onClick={onClose}>继续编辑</button></footer>
    <Dialog open={adding} onRequestClose={()=>setAdding(false)} className={styles.context} aria-label="添加选材"><header><h2>从馆藏添加资料</h2><button type="button" onClick={()=>setAdding(false)}>关闭</button></header><IssueSourcePicker disabled={locked} issueId={draft.id} included={ref=>selection.references.some(row=>key(row)===key(ref))} onChoose={choice=>{choose(choice);setAdding(false);}}/></Dialog>
  </section>;
}
