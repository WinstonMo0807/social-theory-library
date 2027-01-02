"use client";

import { createPortal } from "react-dom";
import { Bot } from "lucide-react";
import { useCallback, useState, type ReactNode } from "react";
import { usePathname, useSearchParams } from "next/navigation";
import { MaterialAssistantProvider } from "./material-assistant";
import { CurationSidebar } from "./curation-sidebar";
import { GuideTools } from "./guide-tools";
import { AssistantPresence } from "./assistant-presence";
import { IntelligentDesk } from "./intelligent-desk";
import { onPage,type GuideContext } from "./guide-context";
import { hasAdminCapability,useAdminSession } from "@/lib/admin-session";

import { Workload } from "./intelligent-workload";
import { workspaceGuide } from "./workspace-advice";

export function WorkspaceAssistant({children,allowed,launcherSlot}:{children:ReactNode;allowed:boolean;launcherSlot?:HTMLElement|null}){
  const path=usePathname(), params=useSearchParams(), user=useAdminSession();
  const [specialized,setSpecialized]=useState(0);
  const register=useCallback((mounted:boolean)=>setSpecialized(n=>n+(mounted?1:-1)),[]);
  const scope=path+(path==="/admin/recommendations" && params.get("view")==="home" ? "?view=home" : "");
  const [,title,reason,terms]=workspaceGuide(scope);
  const guide=onPage(path);
  const workload=/^\/admin(?:\/(?:uploads|processing|distribution|review|search|system-health|status))?\/?$/.test(path)
    &&hasAdminCapability(user,"can_upload")&&hasAdminCapability(user,"can_edit_metadata")&&hasAdminCapability(user,"can_run_enrichment");
  const editorial=guide&&hasAdminCapability(user,"can_edit_metadata")&&hasAdminCapability(user,"can_run_enrichment");

  const assistant=allowed && user && ["admin","superadmin"].includes(user.access_level||user.role) && !specialized && <MaterialAssistantProvider dirty={false}>
      <CurationSidebar launcher={launcherSlot?<><Bot size={18} strokeWidth={1.65}/><span>助手</span></>:undefined} intakeTools={editorial&&<IntelligentDesk guide={guide} owner={String(user.id)} kind="topic" values={{}} section={title} advice={reason}/>} key={JSON.stringify([path,params.toString()])} general step="manual" stepLabel={title} formContext={{title}} dirty={false} issues={[]} onNavigate={()=>{}}
        pageAdvice={{label:title,reason,scope}} localContent={<>{workload&&<Workload owner={String(user.id)}/>}<GuideTools terms={terms}/></>}>{null}</CurationSidebar>
    </MaterialAssistantProvider>;
  return <AssistantPresence.Provider value={register}>{children}
    {assistant && launcherSlot ? createPortal(assistant, launcherSlot) : assistant}
  </AssistantPresence.Provider>;
}

export function PageAssistant({guide,label,reason,disabled}:{guide:GuideContext;label:string;reason:string;disabled?:boolean}){
  const user=useAdminSession();
  if(!user||!hasAdminCapability(user,"can_edit_metadata")||!hasAdminCapability(user,"can_run_enrichment"))return null;
  return <MaterialAssistantProvider dirty={false}>
    <CurationSidebar startClosed={!!guide.candidate||guide.section==="file"} step="manual" stepLabel={label} formContext={{}} dirty={false} issues={[]} onNavigate={()=>{}}
      pageAdvice={{label,reason,scope:guide.section}}
      intakeTools={<IntelligentDesk owner={String(user.id)} guide={guide} section={label} kind="topic" values={{}}
        disabled={disabled} advice={reason}/>}>{null}</CurationSidebar>
  </MaterialAssistantProvider>;
}
