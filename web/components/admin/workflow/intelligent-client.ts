import { apiRequest, getServerSessionCredential } from "@/lib/api";
import { withPrivateOwner } from "@/lib/api/private-owner";

export async function post<T>(owner:string,body:object,signal:AbortSignal,task=false){
  const response=await withPrivateOwner(owner,()=>apiRequest<T & {owner_id:string;edition:string}>(
    task?"/catalog/admin/intelligent/tasks/":"/catalog/admin/intelligent/",{method:"POST",cache:"no-store",headers:{"X-Editor-Owner":owner},
      signal,body:JSON.stringify(body)},getServerSessionCredential(),false),signal);
  if(signal.aborted || owner!==response.owner_id || ("edition" in body && (body.edition??"")!==response.edition))
    throw new Error("账户或书目发生变化，请重新核对。");
  return response;
}
