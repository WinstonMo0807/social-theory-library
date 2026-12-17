"use client";

import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { apiRequest } from "@/lib/api";
import { withPrivateOwner } from "@/lib/api/private-owner";

const labels = {
  title:"作品题名", publisher:"出版社", responsibility_statement:"贡献说明原文",
  publication_year:"本版年份", isbn13:"ISBN-13", series:"丛书",
};
type Field = keyof typeof labels;
type Entry = {field:Field; value:string; line:number};
type Result = {
  owner_id:string; edition:string; fingerprint:string; lines:{page:number;value:string}[];
  notes:string[]; info:string; remaining:number; available:boolean; fields:Entry[]; allowed:Field[];
};
type Props = {
  edition:string; owner:string; version:string; token:string|null; disabled:boolean;
  values:Record<string,unknown>; update:(section:"work"|"bibliography",field:Field,value:string)=>void;
};
const section = (field:Field) => field==="title" ? "work" : "bibliography";

export function IntelligentIntake(props:Props) {
  const [data,setData]=useState<Result|null>(null);
  const [lines,setLines]=useState<number[]>([]);
  const [choices,setChoices]=useState<Field[]>([]);
  const [undo,setUndo]=useState<Entry[]>([]);
  const [busy,setBusy]=useState(false);
  const [message,setMessage]=useState("");
  const active=useRef<AbortController|null>(null);
  const latest=useRef(props);
  useLayoutEffect(()=>{latest.current=props;});
  useEffect(()=>()=>{active.current?.abort();},[]);
  const unavailable=busy || props.disabled || !props.version;
  const vacant=(key:Field)=>!String(props.values[key]??"").trim();
  const options=data?.fields.filter(x=>vacant(x.field))??[];
  const selected=options.filter(x=>choices.includes(x.field));
  const size=new TextEncoder().encode(JSON.stringify(data?.lines.filter((_,i)=>lines.includes(i)).map(row=>row.value)??[])).length;
  async function run(action:"preview"|"extract"|"check"){
    if(unavailable || active.current)return;
    const {owner,edition,version,token}=props;
    const controller=new AbortController();
    active.current=controller;
    setBusy(true);setMessage("");
    try {
      const response = await withPrivateOwner(owner,()=>apiRequest<Result>(
        "/catalog/admin/editions/"+encodeURIComponent(edition)+"/intelligent/",
        {method:"POST",cache:"no-store",headers:{"X-Editor-Owner":owner},signal:controller.signal,
         body:JSON.stringify({version,action,fingerprint:data?.fingerprint,selection:lines})},token,false),controller.signal);
      if(controller.signal.aborted || latest.current.disabled || latest.current.version!==version ||
         latest.current.edition!==response.edition || latest.current.owner!==response.owner_id)return;
      if(action==="check") {
        if(data?.fingerprint!==response.fingerprint || selected.some(row=>!response.allowed.includes(row.field)||String(latest.current.values[row.field]??"").trim())){
          setMessage("资料或目标字段已变化。请重新核对。");return;
        }
        for(const row of selected) props.update(section(row.field),row.field,row.value);
        setUndo(selected);setChoices([]);setMessage("已填入空白栏目，尚未保存。请核对后再保存书目。");
      } else {
        setData(response);setChoices([]);
        if(action==="preview")setLines([]);
        setMessage(response.info);
      }
    } catch(e) {
      if(!controller.signal.aborted){
        if(action!=="extract"){setData(null);setLines([]);setChoices([]);}
        setMessage(e instanceof Error ? e.message : "暂时无法分析，仍可手工编目。");
      }
    } finally {
      active.current=null;
      if(!controller.signal.aborted)setBusy(false);
    }
  }
  const undoable=undo.filter(item=>String(props.values[item.field]??"")===item.value);
  return <details data-disclosure="collection" data-stl-intake>
    <summary>核对题名页与版权页</summary>
    <p>先在本机查找前六页的书目行，核对年份和 ISBN。只建议空白、未锁定的栏目。</p>
    <button type="button" disabled={unavailable} onClick={()=>void run("preview")}>{data?"重新读取本版":"提取书目行"}</button>
    {data && <>
      {data.notes.map((t,i)=><p key={i}>{t}</p>)}
      {!data.lines.length && <p>未找到可核对的文字。请检查阅读文件和 OCR 进度。</p>}
      {data.available && data.lines.length>0 && <>
        <p>勾选允许发送给 Cloudflare Workers AI 的书目信息。请排除私人资料和未获授权的片段。不会发送整页或 PDF。</p>
        <fieldset disabled={unavailable}><legend>来源 · PDF 页序</legend>
          {data.lines.map((line,i)=><label key={i}>
            <input type="checkbox" checked={lines.includes(i)}
              onChange={e=>setLines(e.target.checked?[...lines,i]:lines.filter(n=>n!==i))}/>
            <span>第 {line.page} 页　{line.value}</span></label>)}
        </fieldset>
        <p>今日可用至多 {data.remaining} 次 · 已选 {lines.length} 行</p>
        {size>2400 && <p>超过单次限额，请减少选中行。</p>}
        <button type="button" disabled={unavailable||!lines.length||size>2400||data.remaining===0}
          onClick={()=>void run("extract")}>发送所选行并提取候选</button>
      </>}
      {!data.available && <p>当前没有可用的云端提取项。可继续核对本地结果。</p>}
      {data.available && data.remaining===0 && <p>免费额度保护已暂停调用，或暂时无法确认额度。</p>}
      {options.length>0 && <fieldset disabled={unavailable}>
        <legend>核对后选用</legend>
        {options.map(row=><label key={row.field}><input type="checkbox" checked={choices.includes(row.field)}
          onChange={e=>setChoices(e.target.checked?[...choices,row.field]:choices.filter(k=>k!==row.field))}/>
          <span>{labels[row.field]}　{row.value}<br/><small>第 {data.lines[row.line].page} 页　{data.lines[row.line].value}</small></span></label>)}
        <button type="button" disabled={!selected.length} onClick={()=>void run("check")}>填入所选 {selected.length} 项</button>
      </fieldset>}
    </>}
    {undoable.length>0 && <button type="button" disabled={unavailable} onClick={()=>{
      undoable.forEach(row=>props.update(section(row.field),row.field,""));
      setUndo([]);setMessage("已撤销上次仍未改动的填入项。");
    }}>撤销上次填入</button>}
    <p role="status">{busy?"正在核对当前版本…":message}</p>
  </details>;
}
