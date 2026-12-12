"use client";

import { useCallback, useState, type ReactNode } from "react";
import { usePathname, useSearchParams } from "next/navigation";
import { MaterialAssistantProvider } from "./material-assistant";
import { CurationSidebar } from "./curation-sidebar";
import { GuideTools } from "./guide-tools";
import { AssistantPresence } from "./assistant-presence";
import { useAdminSession } from "@/lib/admin-session";

import { workspaceGuide } from "./workspace-advice";

export function WorkspaceAssistant({children,allowed}:{children:ReactNode;allowed:boolean}){
  const path=usePathname(), params=useSearchParams(), user=useAdminSession();
  const [specialized,setSpecialized]=useState(0);
  const register=useCallback((mounted:boolean)=>setSpecialized(n=>n+(mounted?1:-1)),[]);
  const scope=path+(path==="/admin/recommendations" && params.get("view")==="home" ? "?view=home" : "");
  const [,title,reason,terms]=workspaceGuide(scope);
  return <AssistantPresence.Provider value={register}>{children}
    {allowed && user?.role==="admin" && !specialized && <MaterialAssistantProvider dirty={false}>
      <CurationSidebar key={JSON.stringify([path,params.toString()])} general step="manual" stepLabel={title} formContext={{title}} dirty={false} issues={[]} onNavigate={()=>{}}
        pageAdvice={{label:title,reason,scope}} localContent={<GuideTools terms={terms}/>}>{null}</CurationSidebar>
    </MaterialAssistantProvider>}
  </AssistantPresence.Provider>;
}
