"use client";

import { useCallback, useState } from "react";
import { apiRequest, getServerSessionCredential } from "@/lib/api";
import { usePersistentWorkspace } from "@/lib/api/use-persistent-workspace";
import { withPrivateOwner } from "@/lib/api/private-owner";

export type FileChoice = {batch:string;token:string};
type Option = FileChoice & {filename:string;status:string};
export function CatalogUploadPicker({owner,edition,disabled,onSelect,onChanged}:{owner:string;edition?:string;disabled?:boolean;onSelect?:(file:FileChoice|null)=>void;onChanged?:()=>void}){
  const [search,setSearch]=useState(""),[query,setQuery]=useState("");
  const endpoint="/ingestion/catalog-files/"+(edition || "options")+"/";
  const load=useCallback((path:string,signal:AbortSignal)=>apiRequest<{options:Option[];selected:Option|null}>(path,{signal,cache:"no-store",headers:{"X-Editor-Owner":owner}},getServerSessionCredential()),[owner]);
  const list=usePersistentWorkspace<{options:Option[];selected:Option|null}>(endpoint+(query?"?q="+encodeURIComponent(query):""),owner,data=>data.selected?.status==="等待文件接收与核对"?5000:null,load);
  const [key,setKey]=useState(""),[busy,setBusy]=useState(false),[error,setError]=useState("");
  const identity=(row:Option)=>row.batch+"/"+row.token;
  const selected=list.data?.selected, options=list.data?.options || [], file=options.find(row=>identity(row)===key);
  async function apply(row:Option,remove=false){
    if(busy)return;
    setBusy(true);setError("");
    try {
      await withPrivateOwner(owner,()=>apiRequest(endpoint,{method:"POST",headers:{"X-Editor-Owner":owner},body:JSON.stringify({batch:row.batch,token:row.token,remove})},getServerSessionCredential()));
      setKey("");list.reload();onChanged?.();
    }catch(e){setError(e instanceof Error?e.message:"关联未完成，请刷新文件状态。");}
    finally{setBusy(false);}
  }
  return <section className="stl-file-picker"><h3>关联收件台文件</h3>
    {selected?<p>{selected.filename} · {selected.status} {selected.status!=="已关联"&&<button type="button" disabled={disabled||busy} onClick={()=>void apply(selected,true)}>撤回选择</button>}</p>:<>
      <label>按文件名查找<input type="search" value={search} maxLength={160} onChange={event=>setSearch(event.target.value)}/></label>
      <button type="button" onClick={()=>{setKey("");onSelect?.(null);setQuery(search.trim());}}>查找收件</button>
      <label>已上传或正在传输的 PDF<select data-stl-select disabled={disabled||busy} value={key} onChange={event=>{
        setKey(event.target.value);const row=options.find(option=>identity(option)===event.target.value);onSelect?.(row?{batch:row.batch,token:row.token}:null);
      }}><option value="">暂不关联</option>{options.map(row=><option key={identity(row)} value={identity(row)}>{row.filename} · {row.status}</option>)}</select></label>
      {edition&&<button type="button" disabled={!file||disabled||busy} onClick={()=>file&&void apply(file)}>关联到当前版本</button>}
      <small>{edition?"可从当前账户的收件中选择。":"保存书目时记录选择，文件接收后继续同一项编目工作。"}</small>
    </>}
    <button type="button" disabled={busy} onClick={list.reload}>刷新文件状态</button>
    {(error||list.error)&&<p role="alert">{error||list.error}</p>}
  </section>;
}
