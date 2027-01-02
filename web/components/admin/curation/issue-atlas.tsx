"use client";

import { useMemo, useState } from "react";
import { ArrowLeft, ArrowDownUp, BookOpen, Clock, FileText, GripVertical, Image as ImageIcon, Lightbulb, Link, Move, Quote, Route, Scale, Undo2, UserRound, Waypoints, X } from "lucide-react";
import { Dialog } from "@/components/ui/dialog";
import { EditorialImage } from "@/components/public/editorial-directory";
import type { IssueBlock } from "@/lib/api/recommendation-issues.types";
import { blockNames, blockTitle } from "./article-body-fields";
import { excerptLocations, excerptNotes, issueSections, materialFamily, placeAfter, sectionHeading } from "./issue-desk";
import css from "./issue-atlas.module.css";

const icons = {quote:Quote, image:ImageIcon, work:BookOpen, evidence:BookOpen, person:UserRound, concept:Lightbulb, comparison:Scale, analysis:FileText, reading_path:Route, timeline:Clock, node:Waypoints,link:Link};
const typeLabel = (block:IssueBlock) => block.type==="paragraph" ? "正文" : blockNames[block.type];
const summary = (block: IssueBlock) => {
  if (block.source_status==="unavailable") return "来源待核对";
  if (block.type==="quote"||block.type==="evidence") return excerptNotes(block)[0] || blockTitle(block);
  if (block.type==="comparison") return block.dimensions?.join(" · ") || block.text || "比较材料";
  if (block.type==="analysis"||sectionHeading(block)) return block.text||blockTitle(block);
  return blockTitle(block);
};
const categories = [["section","标题"],["text","正文与链接"],["source","书摘与引文"],["figure","图像与比较"],["related","关联材料"]] as const;

type Props = {
  blocks: IssueBlock[]; current: string; title: string; locked: boolean;
  onSelect:(id:string)=>void; onClose:()=>void; onChange:(blocks:IssueBlock[])=>void;
};

export function IssueAtlas({blocks,current,title,locked,onSelect,onClose,onChange}:Props) {
  const sections=useMemo(()=>issueSections(blocks),[blocks]);
  const [filter,setFilter]=useState("");
  const [move,setMove]=useState("");
  const [anchor,setAnchor]=useState("");
  const [drag,setDrag]=useState("");
  const [over,setOver]=useState("");
  const [undo,setUndo]=useState<{previous:IssueBlock[]; next:IssueBlock[]; message:string}|null>(null);
  const selected=blocks.find(b=>b.id===move);
  const destination=placeAfter(blocks,move,anchor);
  const moved=undo?.next===blocks;
  function relocate(id:string,after:string) {
    if (locked) return;
    const next=placeAfter(blocks,id,after);
    if (!next) return;
    const index=next.findIndex(b=>b.id===id);
    setUndo({previous:blocks,next,message:typeLabel(next[index])+"已移至第 "+(index+1)+" 段"});
    onChange(next);setMove("");setDrag("");setOver("");
  }
  const choose=(index:number)=>onSelect(blocks[index].id || String(index));
  return <section className={css.board} aria-label="全篇编排">
    <header className={css.head}>
      <div><h2>{title||"未题名文章"}</h2>
        <p>{sections.length} 个部分　{blocks.length} 段　·　点按段落返回正文{!locked?"，拖动材料可调整位置":""}</p>
      </div>
      <button type="button" className={css.return} onClick={onClose}><ArrowLeft size={15}/>返回正文</button>
    </header>
    <div className={css.filters} role="group" aria-label="按内容查看">
      <button type="button" aria-pressed={!filter} onClick={()=>setFilter("")}>全篇</button>
      {categories.map(([id,label])=><button type="button" key={id} aria-pressed={filter===id} onClick={()=>setFilter(filter===id?"":id)}>
        <i data-family={id}/>{label}<small>{blocks.filter(b=>materialFamily(b)===id).length}</small>
      </button>)}
      {blocks.some(b=>materialFamily(b)==="missing")?<button type="button" aria-pressed={filter==="missing"} onClick={()=>setFilter(filter==="missing"?"":"missing")}><i data-family="missing"/>待核对</button>:null}
      {moved?<div role="status">{undo.message}
        <button type="button" onClick={()=>{onChange(undo.previous);setUndo(null);}} disabled={locked}><Undo2 size={14}/>撤销移动</button>
      </div>:null}
    </div>
    <div className={css.sheets}>
      {sections.map(({start,end,title:heading,heading:hasHeading})=>{
        const first=start+Number(hasHeading);
        const entries=blocks.slice(start,end+1);
        const hits=entries.filter(block=>!filter||materialFamily(block)===filter);
        const sheetId=blocks[start].id||String(start);
        return <section className={css.sheet} key={sheetId} data-dim={filter&&!hits.length||undefined}>
          <button type="button" className={css.chapter} onClick={()=>choose(start)}
            data-over={over===sheetId||undefined} onDragOver={e=>{
              if (!drag||!blocks[start].id||drag===sheetId)return;
              e.preventDefault();setOver(sheetId);
            }} onDrop={e=>{if(drag&&blocks[start].id){e.preventDefault();relocate(drag,sheetId);}}}>
            <small>{start===end?"第 "+(start+1)+" 段":"第 "+(start+1)+" 至 "+(end+1)+" 段"}</small>
            <strong>{heading}</strong>
            {filter?<span className={css.distribution} aria-hidden="true">
              {entries.map((block,offset)=><i key={block.id||offset} data-family={materialFamily(block)} data-hit={filter===materialFamily(block)||undefined}/>)}
            </span>:null}
          </button>
          {blocks.slice(first,end+1).map((block,offset)=>{
            const n=first+offset;
            const id=block.id||String(n);
            const family=materialFamily(block), headingHere=sectionHeading(block);
            const plain=family==="text";
            if (filter && filter!==family) return null;
            const label=summary(block), name=typeLabel(block);
            const reference=family==="source" ? excerptLocations(block)[0] : undefined;
            const passage=filter==="source" && (block.type==="quote" ? block.text : block.resolved_sources?.find(s=>s.type==="span")?.text);
            const Icon=icons[block.type as keyof typeof icons]||FileText;
            const canMove=Boolean(!locked && !headingHere && !plain && block.id);
            return <div className={css.tile} key={id} data-family={family}
              data-current={current===id||undefined} data-dragging={drag===id||undefined} data-over={over===id||undefined}
              onDragOver={e=>{if(drag&&id!==drag&&block.id){e.preventDefault();setOver(id);}}}
              onDrop={e=>{if(drag&&block.id){e.preventDefault();relocate(drag,id);}}}>
              <button type="button" className={css.jump} title={label} onClick={()=>choose(n)}
                aria-label={"打开第 "+(n+1)+" 段　"+name+"　"+(reference?label:label.slice(0,46))}>
                <small>{n+1}</small>
                {plain||headingHere?<span className={css.line}>{label}</span>:<>
                  <span className={css.marker}><Icon size={15} strokeWidth={1.7}/>{name}</span>
                  {passage?<span className={css.passage}>{passage}</span>:null}
                  <span className={css.caption}>{reference?.book||label}</span>
                  {reference?.book&&(reference.chapter||reference.page)?<span className={css.locator}>
                    {reference.chapter?<span>{reference.chapter}</span>:null}
                    {reference.page?<span>{reference.page}</span>:null}
                  </span>:null}
                  {block.type==="image"&&block.image_url&&family!=="missing"?<EditorialImage src={block.image_url} className={css.picture}/>:null}
                </>}
              </button>
              {canMove?<button type="button" className={css.move} draggable aria-label={"移动第 "+(n+1)+" 段"} title="拖动或点按选择位置"
                onDragStart={e=>{e.dataTransfer.setData("application/x-stl-issue-material",id);e.dataTransfer.effectAllowed="move";setDrag(id);}}
                onDragEnd={()=>{setDrag("");setOver("");}}
                onClick={()=>{setAnchor(blocks[n-1]?.id||"");setMove(id);}}>
                <GripVertical size={16}/><Move size={14}/>
              </button>:null}
            </div>;
          })}
          {filter&&!hits.length?<p className={css.none}>本节未使用</p>:null}
        </section>;
      })}
    </div>
    {!blocks.length?<p>写入正文后，可在这里查看各节和材料的位置。</p>:null}
    <Dialog open={Boolean(selected)} className={css.dialog} aria-label="移动材料" onRequestClose={()=>setMove("")}>
      <header><h2>移动材料</h2><button type="button" aria-label="取消移动" onClick={()=>setMove("")}><X size={17}/></button></header>
      {selected?<><p>{typeLabel(selected)}　{summary(selected).slice(0,90)}</p>
        <label>插入位置<select data-stl-select value={anchor} onChange={e=>setAnchor(e.target.value)}>
          <option value="">文章开头</option>
          {blocks.map((b,i)=>b.id&&b.id!==move?<option key={b.id} value={b.id}>第 {i+1} 段之后　{summary(b).slice(0,25)}</option>:null)}
        </select></label>
        <button className={css.apply} type="button" disabled={locked||!destination} onClick={()=>relocate(move,anchor)}><ArrowDownUp size={15}/>确认移动</button>
      </>:null}
    </Dialog>
  </section>;
}
