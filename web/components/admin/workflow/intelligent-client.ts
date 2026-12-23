import { apiRequest, getServerSessionCredential } from "@/lib/api";
import { withPrivateOwner } from "@/lib/api/private-owner";

export async function post<T>(owner:string,body:object,signal:AbortSignal,task=false){
  const response=await withPrivateOwner(owner,()=>apiRequest<T & {owner_id:string;edition:string}>(
    task?"/catalog/admin/intelligent/tasks/":"/catalog/admin/intelligent/",{method:"POST",cache:"no-store",headers:{"X-Editor-Owner":owner,...(!task?{"X-STL-Archive-Version":"1"}:{})},
      signal,body:JSON.stringify(body)},getServerSessionCredential(),false),signal);
  if(signal.aborted || owner!==response.owner_id || ("edition" in body && (body.edition??"")!==response.edition))
    throw new Error("账户或书目发生变化，请重新核对。");
  return response;
}

// Only explicit in-editor actions linked to a server-issued archive reference.
// This receipt never saves or publishes an editorial object.
export function draftEvent(owner:string,ref:string|undefined,change:"insert"|"undo",
  edits:{field:string;value:string}[],failed:()=>void){
  if(!ref)return;
  try {
    const signal=AbortSignal.timeout(8000);
    void post<{recorded:boolean}>(owner,{action:"draft_event",interaction:ref,request_id:crypto.randomUUID(),
      change,edits},signal).then(r=>{if(!r.recorded)failed();},failed);
  } catch {
    failed();
  }
}
