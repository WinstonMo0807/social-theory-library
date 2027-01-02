"use client";

import { confirmAction } from "@/lib/ui-dialog";

import { createRequestKey } from "../../../lib/request-key";
import { memo, useState, type MouseEvent } from "react";
import { ArrowDown, ArrowUp, ChevronLeft, GripVertical, Plus, Trash2, X, Check, Pencil, ArrowLeftRight } from "lucide-react";
import type { IssueBlock, IssueSourceReference } from "@/lib/api/recommendation-issues.types";
import { Dialog } from "@/components/ui/dialog";
import { BookNote, BookReference } from "@/components/book-reference";
import { bookReference, readerPage } from "@/lib/book-reference";
import { IssueBlockView } from "@/components/public/issue-block-view";
import { isIssueCredit } from "@/components/public/issue-reading";
import reader from "@/components/public/editorial.module.css";
import { insertRelative, sectionHeading } from "./issue-desk";
import Image from "next/image";
import { InlineMediaPicker } from "./inline-media-picker";
import { IssueSourceSummary, IssueSourceThumbnail } from "./issue-source-summary";
import { IssueTextEditor } from "./issue-text-editor";
import { IssueSourcePicker, type IssueSourceChoice } from "./issue-source-picker";
import styles from "./issue-editor.module.css";
import ui from "./issue-canvas.module.css";

export const blockNames: Record<IssueBlock["type"],string> = {paragraph:"导读",heading:"小标题",quote:"引文",link:"链接",image:"图像",evidence:"原文",work:"馆藏",person:"人物",concept:"概念",node:"理论",timeline:"时间线",reading_path:"阅读路径",analysis:"来源分析",comparison:"比较"};
const references: Partial<Record<IssueBlock["type"],IssueSourceReference["type"]>> = {evidence:"span",work:"work",person:"person",concept:"node",node:"node",timeline:"timeline",reading_path:"reading_path"};
export function blockTitle(block:IssueBlock) { return block.resolved_sources?.[0]?.title || block.text.trim().split("\n")[0] || `${blockNames[block.type]}内容待填写`; }
type Picker = {id:string;type?:IssueSourceReference["type"];purpose:"target"|"reference"|"person"|"cell";row?:number;cell?:number};

const writingName = (type: IssueBlock["type"]) => type==="paragraph" ? "正文段落" : blockNames[type];
const blockKey = (block: IssueBlock, index: number) => block.id || String(index);
export const groups: [string, IssueBlock["type"][]][] = [
  ["写作", ["paragraph","heading","quote","link","image"]],
  ["原书与分析", ["evidence","work","analysis","comparison"]],
  ["知识关联", ["person","concept","node","timeline","reading_path"]],
];

const placementHints: Record<IssueBlock["type"], string> = {
  paragraph:"继续论述", heading:"划分章节", quote:"手动录入引文及出处", link:"标注外部资料",
  image:"插图与图注", evidence:"摘引书页并附导读", work:"关联馆藏版本", analysis:"结合多份材料论述",
  comparison:"逐项比较作者与依据", person:"关联人物", concept:"解释概念", node:"关联理论",
  timeline:"按时间梳理事件", reading_path:"安排延伸阅读",
};

// Only the selected block owns a contenteditable surface and composition state.
const ReadingBlock = memo(function ReadingBlock({ block, credit }: { block: IssueBlock; credit: boolean }) {
  if (!block.text.trim() && !block.resolved_sources?.length && !block.image_url && !block.rows?.length && block.source_status !== "unavailable") {
    return <p className={ui.blank}>{blockNames[block.type]}待填写</p>;
  }
  return <IssueBlockView block={block} credit={credit} />;
});

function caretAtClick(event: MouseEvent<HTMLDivElement>, block: IssueBlock) {
  const line = (event.target as Element).closest("p,h3,h4,h5,li");
  if (!line || !line.textContent) return;
  const start = block.text.indexOf(line.textContent);
  if (start < 0) return;
  const caret = document.caretPositionFromPoint?.(event.clientX, event.clientY);
  const fallback = !caret && document.caretRangeFromPoint?.(event.clientX, event.clientY);
  const node = caret?.offsetNode || (fallback && fallback.startContainer);
  if (!node || !line.contains(node)) return;
  const before = document.createRange();
  before.selectNodeContents(line);
  before.setEnd(node, caret ? caret.offset : fallback ? fallback.startOffset : 0);
  return start + before.toString().length;
}

function ManualQuoteSource({block}: {block: IssueBlock}) {
  const link = block.text_marks?.find(m => m.kind==="link" && m.start===0 && m.end===block.text.length);
  const target = readerPage(link?.href);
  if (block.source_status==="unavailable" || !target || !bookReference(target).verified) return null;
  return <BookNote action={<a href={link?.href} target="_blank" rel="noopener noreferrer">核对原页 ↗</a>}>
    <BookReference source={target} />
  </BookNote>;
}

export function ArticleBodyFields({issueId,blocks,onChange,selected,onSelect,protectedHeadings=[],disabled=false,composing=false,onComposition}:{disabled?:boolean;composing?:boolean;onComposition?:(value:boolean)=>void;issueId:string;blocks:IssueBlock[];onChange:(blocks:IssueBlock[])=>void;selected:string;onSelect:(id:string)=>void;protectedHeadings?:string[]}) {
  const structuralLocked=disabled||composing;
  const [caret,setCaret]=useState<{id: string; offset?: number} | null>(null);
  const [insertAfter,setInsertAfter]=useState<string | null>(null), [newType,setNewType]=useState<IssueBlock["type"]|null>(null);
  const [picking,setPicking]=useState<Picker|null>(null), [dragging,setDragging]=useState<number|null>(null);
  const [dropTarget,setDropTarget] = useState<number|null>(null);
  const full = blocks.length >= 150;
  const anchor = blocks.findIndex((b,i) => blockKey(b,i)===insertAfter);
  function openInsert(after: string) {
    if (structuralLocked || full) return;
    setNewType(null);
    setInsertAfter(after);
  }
  function edit(id:string, offset?:number) {
    if (structuralLocked) return;
    setCaret({id,offset});
    onSelect(id);
  }
  function update(index:number,patch:Partial<IssueBlock>) {
    if(disabled)return;
    const current=blocks[index];
    // Removed cells must also disappear from the citation inspector before saving.
    if(current.type==="comparison" && patch.rows && !patch.resolved_sources){
      const people=new Set(patch.rows.map(row=>row.person_id));
      const spans=new Set(patch.rows.flatMap(row=>row.cells.flatMap(cell=>cell.evidence.map(ref=>ref.id))));
      patch.resolved_sources=current.resolved_sources?.filter(source=>
        source.type==="person"?people.has(source.id):spans.has(source.id));
    }
    onChange(blocks.map((row,i)=>i===index?{...row,...patch}:row));
  }
  function clearDrag(){
    setDragging(null);
    setDropTarget(null);
  }
  function move(index:number,destination:number) { if(structuralLocked||destination<0||destination>=blocks.length||index===destination)return;const rows=[...blocks];const [item]=rows.splice(index,1);rows.splice(destination,0,item);onChange(rows); }
  function insert(type:IssueBlock["type"], choice?:IssueSourceChoice, after=insertAfter) {
    if(structuralLocked || full || after===null)return;
    const block:IssueBlock={id:createRequestKey(),type,text:"",...(choice?{target:choice.target,resolved_sources:[choice.source],source_status:"available" as const}:{}),...(type==="comparison"?{dimensions:["比较维度"],rows:[]}:{}),...(type==="analysis"?{references:choice?[choice.target]:[],style:"paragraph" as const}:{}),...(type==="image"?{alt_text:"",source:"",image_rendition_id:null}:{})};
    if(type==="analysis")delete block.target;
    const next = insertRelative(blocks,block,after);
    if (!next) return;
    onChange(next);
    edit(block.id!,choice ? undefined : 0);
    setInsertAfter(null);setNewType(null);
  }
  function applySource(choice:IssueSourceChoice) {
    if(structuralLocked||!picking)return;
    const index=blocks.findIndex((row,i)=>blockKey(row,i)===picking.id);
    if(index<0){setPicking(null);return;}
    const block=blocks[index], resolved=[...(block.resolved_sources || []).filter(row=>!(row.type===choice.source.type&&row.id===choice.source.id)),choice.source];
    if(picking.purpose==="target")update(index,{target:choice.target,resolved_sources:[choice.source],source_status:"available"});
    else if(picking.purpose==="reference")update(index,{references:[...(block.references || []).filter(row=>!(row.type===choice.target.type&&row.id===choice.target.id)),choice.target],resolved_sources:resolved});
    else if(picking.purpose==="person"&&!block.rows?.some(row=>row.person_id===choice.target.id))update(index,{rows:[...(block.rows || []),{person_id:choice.target.id,cells:(block.dimensions || []).map(dimension=>({dimension,text:"",evidence:[],missing:true}))}],resolved_sources:resolved});
    else if(picking.purpose==="cell")update(index,{rows:block.rows?.map((row,r)=>r===picking.row?{...row,cells:row.cells.map((cell,c)=>c===picking.cell?{...cell,evidence:[...cell.evidence.filter(ref=>ref.id!==choice.target.id),choice.target],missing:false}:cell)}:row),resolved_sources:resolved});
    setPicking(null);
  }
  return <section className={ui.canvas} aria-label="正文编辑">
    <div className={ui.top}>
      <h2>正文</h2>
      {full ? <span role="status">已达 150 块上限</span> : null}
      <button type="button" disabled={structuralLocked||full} onClick={()=>openInsert(selected)}>
        <Plus size={15}/>插入内容块
      </button>
    </div>
    {!blocks.length?<button type="button" className={ui.empty} disabled={structuralLocked} onClick={()=>insert("paragraph",undefined,"")}>开始写正文…</button>:null}
    {blocks.map((block,index)=>{
      const id=blockKey(block,index), open=selected===id, credit=isIssueCredit(blocks,index);
      const name=blockNames[block.type], heading=sectionHeading(block);
      const hasSource=Boolean(references[block.type] || block.type==="analysis" || block.type==="comparison");
      const protectedHeading=protectedHeadings.includes(id);
      const label=name+" "+blockTitle(block).slice(0,72);
      const grip=<button type="button" disabled={structuralLocked} draggable={!structuralLocked}
        className={ui.grip} title="拖动或按 Alt + 上下方向键调整位置" aria-label={`拖动第${index+1}块，也可使用上下移动按钮`}
        onKeyDown={event=>{
          if(!event.altKey || !["ArrowUp","ArrowDown"].includes(event.key))return;
          event.preventDefault();move(index,index+(event.key==="ArrowUp"?-1:1));
        }}
        onDragStart={event=>{event.dataTransfer.effectAllowed="move";event.dataTransfer.setData("application/x-stl-article-block",id);setDragging(index);}}
        onDragEnd={clearDrag}><GripVertical size={16}/></button>;
      return <article key={id} id={`editor-block-${id}`} className={ui.block} data-selected={open || undefined}
        data-type={block.type} data-heading={heading?(block.heading_level||1):undefined} data-credit={credit||undefined} data-dragging={dragging===index||undefined}
        data-drop={dragging!==null&&dropTarget===index&&index!==dragging?(index>dragging?"after":"before"):undefined}
        onDragOver={event=>{
          if(dragging===null)return;
          event.preventDefault();
          if(dropTarget!==index)setDropTarget(index);
        }}
        onDragLeave={event=>{if(!(event.relatedTarget instanceof Node) || !event.currentTarget.contains(event.relatedTarget))setDropTarget(null);}}
        onDrop={event=>{event.preventDefault();if(dragging!==null)move(dragging,index);clearDrag();}}>
        {!open?<><div className={ui.gutter}>
          <button type="button" className={ui.add} aria-label={`在第${index+1}块后插入`} title="在下方插入" disabled={structuralLocked||full} onClick={()=>openInsert(id)}><Plus size={16}/></button>
          <button type="button" className={ui.edit} disabled={structuralLocked} aria-label={label} title="编辑本段" onClick={()=>edit(id,0)}><Pencil size={14}/></button>
          {grip}
        </div>
        <div className={`${reader.prose} ${ui.reading}`} onClick={event=>{
          // The source drawer and citation dialog can portal outside the manuscript.
          const target = event.target as Element;
          if (structuralLocked || !event.currentTarget.contains(target) ||
              target.closest("a,button,summary,input,select,textarea,dialog,[role=dialog]"))return;
          const range = window.getSelection();
          if (range && !range.isCollapsed && range.containsNode(event.currentTarget,true)) return;
          edit(id,caretAtClick(event,block) ?? 0);
        }}>
          <ReadingBlock block={block} credit={credit} />
        </div></>:<div id={`block-${id}`} className={ui.selected}>
          <div className={ui.tools} role="group" aria-label={`第${index+1}块编辑操作`}>
            {grip}
            <strong>{writingName(block.type)}</strong>
            <span className={ui.sequence}>第{index+1}段</span>
            <button type="button" disabled={structuralLocked||!index} aria-label={`第${index+1}块上移`} title="上移" onClick={()=>move(index,index-1)}><ArrowUp size={15}/></button>
            <button type="button" disabled={structuralLocked||index===blocks.length-1} aria-label={`第${index+1}块下移`} title="下移" onClick={()=>move(index,index+1)}><ArrowDown size={15}/></button>
            <button type="button" className={ui.remove} disabled={structuralLocked||protectedHeading} aria-label="移除区块"
              title={protectedHeading?"请先在相关材料中移出该分组的展项":"移除区块，保留原材料"}
              onClick={async ()=>{if(structuralLocked||protectedHeading||!(await confirmAction("从文章中移除这个内容块？原材料保留，本块尚未保存的填写将移除。")))return;onChange(blocks.filter((_,i)=>i!==index));onSelect("");}}><Trash2 size={14}/></button>
            <button type="button" className={ui.insert} aria-label="在下方插入" disabled={structuralLocked||full} onClick={()=>openInsert(id)}><Plus size={15}/><span>下方插入</span></button>
            <button type="button" className={ui.done} disabled={structuralLocked} onClick={()=>onSelect("")}><Check size={15}/>完成</button>
          </div>
          <div className={`${styles.blockFields} ${ui.fields}`}>
            {hasSource?<div className={ui.sources}>
              {block.source_status==="unavailable"?<p className={styles.warning} role="status">当前材料不可读。发布前请核对来源或更换材料。</p>:null}
              {block.source_status!=="unavailable" && block.resolved_sources?.length?
                block.type==="analysis"||block.type==="comparison"?
                  <details data-disclosure="reference"><summary>核对引用材料（{block.resolved_sources.length}）</summary>
                    {block.resolved_sources.map(source=><IssueSourceSummary key={source.type+":"+source.id} source={source}/>)}
                  </details>:
                  <IssueSourceSummary source={block.resolved_sources[0]}/>:null}
              {references[block.type]?<button type="button" className={ui.replace} disabled={structuralLocked} onClick={()=>setPicking({id,type:references[block.type],purpose:"target"})}><ArrowLeftRight aria-hidden="true" size={14}/>更换所引材料</button>:null}
            </div>:null}
            <IssueTextEditor disabled={disabled} onComposition={onComposition} block={block} inArticle
              initialCaret={caret?.id===id?caret.offset:undefined}
              onInsertParagraph={structuralLocked||full?undefined:()=>insert("paragraph",undefined,id)}
              label={hasSource?"本页导读 / 说明":heading?"章节标题":block.type==="image"?"图题":"内容"}
              onChange={patch=>update(index,patch)}/>
            {block.type==="quote"?<ManualQuoteSource block={block}/>:null}
            {heading?<label>标题层级<select data-stl-select value={block.heading_level||1} onChange={event=>update(index,{heading_level:Number(event.target.value) as 1|2|3})}><option value={1}>一级标题</option><option value={2}>二级标题</option><option value={3}>三级标题</option></select></label>:null}
            {block.type==="quote"||block.type==="link"||block.type==="image"?<label>{block.type==="link"?"链接地址":"出处"}<input value={(block.type==="link"?block.url:block.source)||""} onChange={event=>update(index,{[block.type==="link"?"url":"source"]:event.target.value})}/></label>:null}
            {block.type==="image"?<><label>图像文字说明<textarea value={block.alt_text||""} onChange={event=>update(index,{alt_text:event.target.value})}/></label>{block.image_url?<Image unoptimized width={420} height={240} className={styles.imagePreview} src={block.image_url} alt={block.alt_text || "当前图片"}/>:null}<InlineMediaPicker selectedRenditionId={block.image_rendition_id} onSelect={(image_rendition_id,image_url)=>update(index,{image_rendition_id,image_url})}/>{block.image_rendition_id?<button type="button" onClick={()=>update(index,{image_rendition_id:null,image_url:""})}>移除图片，保留说明</button>:null}</>:null}
            {block.type==="analysis"?<><label>显示方式<select data-stl-select value={block.style || "paragraph"} disabled={structuralLocked||protectedHeadings.includes(id)} onChange={event=>update(index,{style:event.target.value as "paragraph"|"heading",heading_level:event.target.value==="heading"?block.heading_level||1:undefined})}><option value="paragraph">分析段落</option><option value="heading">章节标题</option></select></label><button type="button" disabled={(block.references?.length || 0)>=40} onClick={()=>setPicking({id,purpose:"reference"})}>添加分析依据</button>{block.references?.map(ref=><p key={`${ref.type}:${ref.id}`}><CellReference block={block} reference={ref}/><button type="button" onClick={()=>update(index,{references:block.references?.filter(row=>row!==ref),resolved_sources:block.resolved_sources?.filter(row=>!(row.id===ref.id&&row.type===ref.type))})}>移出依据</button></p>)}</>:null}
            {block.type==="comparison"?<ComparisonFields block={block} update={patch=>update(index,patch)} choose={value=>setPicking({id,...value})}/>:null}
          </div>
        </div>}
      </article>;
    })}
    {blocks.length?<div className={ui.end}>
      <button type="button" disabled={structuralLocked||full} onClick={()=>insert("paragraph",undefined,"")}><Plus size={15}/>续写正文</button>
      <button type="button" disabled={structuralLocked||full} onClick={()=>openInsert("")}>文末插入</button>
    </div>:null}
    <Dialog open={insertAfter!==null} onRequestClose={()=>setInsertAfter(null)} className={`${styles.dialog} ${ui.dialog}`} aria-label="插入内容块">
      <header><h2>插入内容块</h2><button type="button" aria-label="关闭插入内容块" onClick={()=>setInsertAfter(null)}><X size={18}/></button></header>
      {insertAfter&&anchor<0?<p role="alert">原来的插入位置已变更，请关闭后重新选择。</p>:<>
        <div className={ui.anchor}>
          <span>{anchor>=0?`第 ${anchor+1} 段之后`:"文章末尾"}</span>
          {anchor>=0?<span>{blockTitle(blocks[anchor])}</span>:null}
        </div>
        {newType?<><button type="button" className={ui.back} onClick={()=>setNewType(null)}><ChevronLeft size={16}/>返回类型选择</button>
          <h3>{blockNames[newType]} · 选择材料</h3>
          <IssueSourcePicker disabled={structuralLocked||full} key={newType} issueId={issueId} type={references[newType]} conceptOnly={newType==="concept"} onChoose={choice=>insert(newType,choice)}/>
        </>:<div className={ui.palette}>{groups.map(([title,types])=><section key={title} className={ui.choices}>
          <h3>{title}</h3>
          <div>{types.map(type=><button type="button" key={type} disabled={structuralLocked||full} aria-label={writingName(type)} onClick={()=>{
            if(references[type]||type==="analysis")setNewType(type);else insert(type);
          }}>
            <IssueSourceThumbnail kind={type}/>
            <span><strong>{writingName(type)}</strong><small>{placementHints[type]}</small></span>
          </button>)}</div>
        </section>)}</div>}
      </>}
    </Dialog>
    <Dialog open={Boolean(picking)} onRequestClose={()=>setPicking(null)} className={`${styles.dialog} ${ui.dialog}`} aria-label="选择区块材料"><header><h2>选择区块材料</h2><button type="button" aria-label="关闭材料选择" onClick={()=>setPicking(null)}><X size={18}/></button></header>{picking?<IssueSourcePicker disabled={structuralLocked} key={`${picking.id}:${picking.purpose}:${picking.type}`} issueId={issueId} type={picking.type} conceptOnly={blocks.find((row,i)=>blockKey(row,i)===picking.id)?.type==="concept"} onChoose={applySource}/>:null}</Dialog>
  </section>;
}

function CellReference({block,reference}:{block:IssueBlock;reference:IssueSourceReference}) {
  const source=block.resolved_sources?.find(item=>item.type===reference.type&&item.id===reference.id);
  if (!source || block.source_status==="unavailable")return <>来源暂不可用</>;
  return source.type==="span"?<BookReference source={source}/>:<span>{source.title}</span>;
}

function ComparisonFields({block,update,choose}:{block:IssueBlock;update:(patch:Partial<IssueBlock>)=>void;choose:(value:Omit<Picker,"id">)=>void}) {
  function changeCell(r:number,c:number,patch:Partial<NonNullable<IssueBlock["rows"]>[number]["cells"][number]>) { update({rows:block.rows?.map((row,i)=>i===r?{...row,cells:row.cells.map((cell,j)=>j===c?{...cell,...patch}:cell)}:row)}); }
  return <><h4>比较维度</h4>{block.dimensions?.map((dimension,d)=><div key={d} className={styles.dimension}><input aria-label={`比较维度${d+1}`} maxLength={160} value={dimension} onChange={event=>update({dimensions:block.dimensions?.map((value,i)=>i===d?event.target.value:value),rows:block.rows?.map(row=>({...row,cells:row.cells.map((cell,i)=>i===d?{...cell,dimension:event.target.value}:cell)}))})}/><button type="button" disabled={block.dimensions?.length===1} onClick={()=>update({dimensions:block.dimensions?.filter((_,i)=>i!==d),rows:block.rows?.map(row=>({...row,cells:row.cells.filter((_,i)=>i!==d)}))})}>移除</button></div>)}<button type="button" disabled={(block.dimensions?.length || 0)>=12} onClick={()=>{const dimension=`维度 ${(block.dimensions?.length || 0)+1}`;update({dimensions:[...(block.dimensions || []),dimension],rows:block.rows?.map(row=>({...row,cells:[...row.cells,{dimension,text:"",evidence:[],missing:true}]}))});}}>添加维度</button>
    {block.rows?.map((row,r)=><section className={styles.comparisonRow} key={row.person_id}><h4>{block.resolved_sources?.find(source=>source.type==="person"&&source.id===row.person_id)?.title || "作者信息待核对"}</h4><button type="button" onClick={()=>update({rows:block.rows?.filter((_,i)=>i!==r)})}>移出这一行</button>{row.cells.map((cell,c)=><div key={c}><label>{cell.dimension}<textarea rows={3} maxLength={6000} value={cell.text} onChange={event=>changeCell(r,c,{text:event.target.value})}/></label>{cell.evidence.map(ref=><p key={ref.id}><CellReference block={block} reference={ref}/><button type="button" onClick={()=>changeCell(r,c,{evidence:cell.evidence.filter(item=>item.id!==ref.id),missing:cell.evidence.length===1})}>移出依据</button></p>)}{!cell.evidence.length?<small>此维度尚缺原文依据。</small>:null}<button type="button" disabled={cell.evidence.length>=8} onClick={()=>choose({purpose:"cell",type:"span",row:r,cell:c})}>选择原文依据</button></div>)}</section>)}<button type="button" disabled={(block.rows?.length || 0)>=12} onClick={()=>choose({purpose:"person",type:"person"})}>添加比较人物</button></>;
}
