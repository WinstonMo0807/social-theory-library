"use client";

import { useEffect, useState } from "react";
import { LayoutPanelLeft } from "lucide-react";
import type { IssueBlock } from "@/lib/api/recommendation-issues.types";
import { materialFamily } from "./issue-desk";
import { blockNames,blockTitle } from "./article-body-fields";
import css from "./issue-atlas.module.css";

export function useVisibleBlock(blocks:IssueBlock[], view:string, current:string) {
  const [id,setId]=useState("");
  useEffect(()=>{
    if (view==="atlas") return;
    let frame=0;
    const prefix=view==="preview"?"proof-block-":"editor-block-";
    const anchors=blocks.map((block,i)=>document.getElementById(prefix+(block.id||String(i))));
    const selected=current ? document.getElementById(prefix+current) : null;
    const measure=()=>{
      frame=0;
      if (!anchors.length||!anchors[0]?.getClientRects().length) return;
      const line=Math.max(130,window.innerHeight*.33);
      const active=selected?.getBoundingClientRect();
      if(active && active.top<window.innerHeight*.75 && active.bottom>130) {
        setId(current);
        return;
      }
      let l=0,r=anchors.length-1;
      while(l<r) {
        const mid=Math.ceil((l+r)/2);
        if((anchors[mid]?.getBoundingClientRect().top??Infinity)<=line)l=mid;
        else r=mid-1;
      }
      setId(blocks[l]?.id||String(l));
    };
    const schedule=()=>{if(!frame)frame=requestAnimationFrame(measure);};
    schedule();
    const resize=new ResizeObserver(schedule);
    const surface=document.getElementById("issue-writing-surface");
    if (surface) resize.observe(surface);
    window.addEventListener("scroll",schedule,true);
    window.addEventListener("resize",schedule);
    return ()=>{
      window.removeEventListener("scroll",schedule,true);
      window.removeEventListener("resize",schedule);
      resize.disconnect();cancelAnimationFrame(frame);
    };
  },[blocks,view,current]);
  return id;
}

export function IssueMap({blocks,position,disabled,onOpen,onLocate}:{
  blocks:IssueBlock[];position:string;disabled:boolean;onOpen:()=>void;onLocate:(id:string)=>void;
}) {
  const [point,setPoint]=useState<number|null>(null);
  if (!blocks.length) return null;
  const here=Math.max(0,blocks.findIndex((b,i)=>(b.id||String(i))===position));
  const i=point!==null && blocks[point]?point:here;
  const block=blocks[i], kind=block.type==="paragraph"?"正文":blockNames[block.type];
  const hint=block.source_status==="unavailable"?"来源待核对":blockTitle(block);
  const go=(n:number)=>{if (!disabled && blocks[n])onLocate(blocks[n].id||String(n));setPoint(null);};
  return <div className={css.mini}>
    <div className={css.miniMeta}>
      <button type="button" disabled={disabled} onClick={onOpen} aria-label="打开全篇编排"><LayoutPanelLeft size={16}/>段落分布</button>
      <small>第 {i+1} / {blocks.length} 段</small>
    </div>
    <div className={css.strip} style={{gridTemplateColumns:"repeat("+blocks.length+",minmax(0,1fr))"}}
      onPointerMove={e=>{if(e.pointerType==="touch")return;const r=e.currentTarget.getBoundingClientRect();setPoint(Math.max(0,Math.min(blocks.length-1,Math.floor((e.clientX-r.left)/r.width*blocks.length))));}}
      onPointerLeave={()=>setPoint(null)}>
      {blocks.map((b,n)=><i key={b.id||n} data-family={materialFamily(b)} data-at={n===i||undefined}
        style={{height:materialFamily(b)==="text"?Math.max(6,Math.min(22,Math.round(b.text.trim().length/10))):undefined}}/>)}
      <input type="range" min={0} max={Math.max(0,blocks.length-1)} step={1} value={i} disabled={disabled}
        aria-label="按段落位置跳转" aria-valuetext={"第"+(i+1)+"段 "+kind+" "+hint.slice(0,32)}
        onChange={e=>setPoint(e.currentTarget.valueAsNumber)}
        onPointerUp={e=>go(e.currentTarget.valueAsNumber)}
        onKeyUp={e=>{if(["Enter"," ","Home","End","ArrowLeft","ArrowRight","ArrowUp","ArrowDown","PageUp","PageDown"].includes(e.key))go(e.currentTarget.valueAsNumber);}}
        onBlur={()=>setPoint(null)}/>
    </div>
    {point!==null?<div className={css.hint}>{kind}　{hint.slice(0,32)}</div>:<div className={css.legend}>
      <span><i data-family="source"/>书摘</span><span><i data-family="figure"/>图像与比较</span><span><i data-family="related"/>关联</span>
    </div>}
  </div>;
}
