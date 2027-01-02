"use client";

import { useMemo, useState } from "react";
import { Search, X, Check, ArrowUp } from "lucide-react";
import type { IssueBlock } from "@/lib/api/recommendation-issues.types";
import { blockNames, blockTitle, groups } from "./article-body-fields";
import { excerptNotes, sectionHeading } from "./issue-desk";
import { IssueMap, useVisibleBlock } from "./issue-map";
import ui from "./issue-desk.module.css";

type Props = {
  blocks: IssueBlock[]; current: string; disabled: boolean;
  onLocate: (id: string) => void;
  onStart: () => void; onOverview:()=>void; view:string;
};

export function IssueNavigator({ blocks, current, disabled, onLocate, onStart, onOverview, view }: Props) {
  const position=useVisibleBlock(blocks,view,current);
  const [query,setQuery] = useState("");
  const [tab,setTab] = useState("sections");
  const [kind,setKind] = useState("");
  const needle = query.trim().toLowerCase();
  const { rows,counts } = useMemo(() => {
    const counts = new Map<IssueBlock["type"],number>();
    let section = "";
    const rows = [];
    for (const [index,block] of blocks.entries()) {
      const notes = excerptNotes(block);
      const label = blockTitle(block);
      const heading = sectionHeading(block);
      const unavailable = block.source_status === "unavailable";
      if (heading) section = block.text.trim() || label;
      counts.set(block.type,(counts.get(block.type) || 0) + 1);
      const sources = unavailable ? [] : block.resolved_sources?.map(s=>[s.title,s.text].join(" ")) || [];
      rows.push({ id:block.id || String(index), index, type:block.type, heading, section,
        level:block.heading_level || 1, label, notes, unavailable,
        searchable:[label, block.text, block.source, ...notes, ...sources, blockNames[block.type]].join(" ").toLowerCase() });
    }
    return {rows,counts};
  }, [blocks]);
  const hasSections = rows.some(row => row.heading);
  const shown = rows.filter(row => {
    if (needle && !row.searchable.includes(needle)) return false;
    if (tab==="sources") return row.notes.length>0;
    if (tab==="arrangement") return kind ? row.type===kind : !["paragraph","heading","link"].includes(row.type);
    return tab!=="sections" || !hasSections || Boolean(needle) || row.heading;
  });
  const selected = rows.find(row => row.id === (position || current));
  const active = selected && tab === "sections" && hasSections && !needle
    ? rows.slice(0,selected.index+1).reverse().find(row=>row.heading)?.id : current;
  return <nav className={ui.index} aria-label="正文结构定位">
    <IssueMap blocks={blocks} disabled={disabled} position={position||current} onOpen={onOverview} onLocate={onLocate}/>
    <div className={ui.indexTabs}>
      <button type="button" aria-pressed={tab==="sections"} onClick={()=>setTab("sections")}>目录</button>
      <button type="button" aria-pressed={tab==="sources"} onClick={()=>setTab("sources")}>出处</button>
      <button type="button" aria-pressed={tab==="arrangement"} onClick={()=>setTab("arrangement")}>编排</button>
      <button type="button" aria-pressed={tab==="all"} onClick={()=>setTab("all")}>全部</button>
    </div>
    {tab==="arrangement"?<select data-stl-select aria-label="本期内容类型与数量" className={ui.kinds} value={kind} onChange={e=>setKind(e.target.value)}>
      <option value="">引文、图像与专题材料</option>
      {groups.map(([group,types])=><optgroup key={group} label={group}>{types.map(type=>
        <option key={type} value={type}>{type==="paragraph"?"正文段落":blockNames[type]}（{counts.get(type)||0}）</option>
      )}</optgroup>)}
    </select>:null}
    <label className={ui.search}><Search size={15} />
      <input aria-label="查找正文和出处" placeholder={tab==="sources"?"查书名、章名或页码":"查找段落或书名"} value={query} onChange={e=>setQuery(e.target.value)}
        onKeyDown={event=>{if(event.nativeEvent.isComposing)return;
          if(event.key==="Enter"&&shown[0]&&!disabled)onLocate(shown[0].id);
          if(event.key==="Escape"&&query){event.stopPropagation();setQuery("");}}} />
      {query?<button aria-label="清空查找" type="button" onClick={()=>setQuery("")}><X size={14}/></button>:null}
    </label>
    {needle || tab==="sources" ? <small role="status">{shown.length} 处{tab==="sources"?"引文与依据":"匹配"}</small> : null}
    <ol className={ui.entries}>
      {shown.map(row => {
        const title = tab==="sources" ? row.notes.join(" · ") : row.label;
        const headingOnly = tab==="sections" && hasSections && !needle;
        return <li key={row.id}>
          <button type="button" disabled={disabled} data-level={headingOnly?row.level:1} aria-current={active===row.id || undefined}
            aria-label={"定位第"+(row.index+1)+"段　"+title} onClick={()=>onLocate(row.id)}>
            {!headingOnly?<small>第{row.index+1}段　{row.type==="paragraph"?"正文":blockNames[row.type]}{row.unavailable?" · 待核对":""}</small>:null}
            {tab==="arrangement"&&row.section&&!row.heading?<span className={ui.sectionName}>{row.section}</span>:null}
            {tab==="sources"?row.notes.map(note=><span key={note}>{note}</span>):<span>{title}</span>}
            {active===row.id&&!headingOnly?<Check size={13} aria-hidden/>:null}
          </button>
        </li>;
      })}
    </ol>
    {!shown.length?<p className={ui.quiet}>{needle?"没有匹配的段落。":tab==="sources"?"插入引文后可在这里核对出处。":tab==="arrangement"?"本期尚未使用这类内容。":"还没有正文。"}</p>:null}
    <button className={ui.toStart} type="button" disabled={disabled} onClick={onStart}><ArrowUp size={14}/>回到标题</button>
  </nav>;
}
