import type { ManualMetadataCandidate } from "./manual-metadata-prefill";

export const labels: Record<string,string> = {
  title:"题名",subtitle:"副题名",original_title:"原书名",authors:"作者",translators:"译者",language:"语言",
  publisher:"出版社",publication_year:"出版年份",publication_date:"出版日期",publication_place:"出版地",
  version_label:"版次",series:"丛书",volume:"卷",issue:"期",journal_title:"刊名",doi:"DOI",
  isbn10:"ISBN-10",isbn13:"ISBN-13",page_range:"起止页码",responsibility_statement:"署名原文",topics:"主题",theories:"理论",disciplines:"学科",
};
export type Source = {label:string;quote:string;page:number|null;url:string};
export type Entry = {field:string;current:string;category:"review"|"checked"|"missing";reason:string;
  options:{value:string;sources:Source[]}[];writable:boolean;auto:boolean};
export type Preferences = {library:string[];object:string[]};
export type Result = {
  manual?:ManualMetadataCandidate|null;
  steps?:string;fingerprint:string;entries:Entry[];notes:string[];blockers:string[];draft:string;preferences?:Preferences;
  links:{label:string;kind:string;text:string;url?:string;rank?:number}[];
  quota:{used?:number;limit?:number;calls:number;tier:string};configured:boolean;
};
export type Choice = {id:string;version:string;title:string};
export type Job = {state:string;done:number;total:number;results:{work?:string;edition:string;fields?:string[];review:number;missing:number;fallback?:boolean}[]};
export type Fill = {field:string;value:string};
export type Kind = "catalog"|"manual"|"scholar"|"topic"|"theory"|"issue";
function normalizeISBN(value:string){
  return value.normalize("NFKC").trim().toUpperCase().replace(/^ISBN(?:-1[03])?\s*:?/,"").replace(/[\s‐‑–—-]/g,"");
}
export function context(values:Record<string,unknown>){
  const result=Object.fromEntries(Object.keys(labels).filter(k=>k in values).map(k=>[k,values[k]]));
  // New manual records use a single ISBN input until a saved edition exists.
  if(typeof values.isbn==="string" && !result.isbn10 && !result.isbn13){
    const isbn=normalizeISBN(values.isbn);
    if(isbn)result[isbn.length===10?"isbn10":"isbn13"]=isbn;
  }
  return result;
}
export function warning(name:string,value:string){
  const v=value.trim();
  if(!v)return "";
  if(name==="publication_year"&&!/^(?:1[5-9]\d{2}|20\d{2})$/.test(v))return "请核对四位出版年份";
  if(name==="doi"&&!/^(?:(?:https?:\/\/(?:dx\.)?doi\.org\/)|doi:\s*)?10\.\d+(?:\.\d+)*\/\S+$/i.test(v))return "请核对 DOI 格式";
  if(name==="isbn13"||name==="isbn10"){
    const digits=normalizeISBN(v);
    const ten=name==="isbn10";
    if(!(ten?/^\d{9}[\dX]$/:/^97[89]\d{10}$/).test(digits))return "请核对 ISBN 位数和格式";
    if([...digits].reduce((total,n,i)=>total+(n==="X"?10:Number(n))*(ten?10-i:i%2?3:1),0)%(ten?11:10))return "ISBN 校验位有误";
  }
  return "";
}
export function eligible(entry:Entry,values:Record<string,unknown>,edited:string[],fields:readonly string[]){
  return entry.writable && entry.category==="missing" && entry.options.length===1 && !entry.current &&
    fields.includes(entry.field) && !edited.includes(entry.field) && !String(values[entry.field]??"").trim();
}
export function prefillFields(candidate:ManualMetadataCandidate|null|undefined,values:Record<string,unknown>,
  shared:boolean,pending:string[]){
  if(!candidate?.token)return [];
  const publication=["journal_article","journal_issue"].includes(String(values.document_type))
    ?["journal_title","publication_year","volume","issue","page_range"]
    :["publisher","publication_place","publication_year"];
  const fields=[...(shared?[]:["title","subtitle"]),...publication,"version_label","authors","translators"];
  return fields.filter(field=>{
    const value=candidate.fields[field],existing=values[field];
    if(pending.includes(field))return false;
    if(field==="authors"||field==="translators"){
      return Array.isArray(value)&&value.length>0&&Array.isArray(existing)&&existing.every(v=>!String(v??"").trim());
    }
    return !String(existing??"").trim()&&(typeof value==="number"||typeof value==="string")&&!!String(value).trim();
  });
}
export function safeLink(value?:string){
  return value && /^(?:https:\/\/[^/\s]+\/|\/(?:reader|admin\/library\/works)\/)/.test(value) ? value : undefined;
}
