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
  archive_ref?:string;archive_days?:number;
  manual?:ManualMetadataCandidate|null;
  steps?:string;fingerprint:string;entries:Entry[];notes:string[];blockers:string[];draft:string;preferences?:Preferences;
  links:{label:string;kind:string;text:string;url?:string;rank?:number}[];
  quota:{used?:number;limit?:number;free_limit?:number;used_neurons?:number;my_requests?:number;resetting?:boolean;blocked?:boolean;
    answer_available?:boolean;study_available?:boolean;calls:number;tier:string};configured:boolean;
};
export type Choice = {id:string;work:string;version:string;title:string;detail?:string};
export type Job = {batch:string;step?:string;local:boolean;state:string;done:number;total:number;results:{work?:string;duplicate?:boolean;edition:string;fields?:string[];review:number;missing:number;fallback?:boolean}[]};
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

// This is an edition reference, never evidence for GLM or a source of automatic edits.
function isbnKey(value:unknown){
  const isbn=normalizeISBN(String(value||""));
  if(!isbn||warning(isbn.length===10?"isbn10":"isbn13",isbn))return "";
  if(isbn.length===13)return isbn;
  const base="978"+isbn.slice(0,9);
  const check=(10-[...base].reduce((sum,n,i)=>sum+Number(n)*(i%2?3:1),0)%10)%10;
  return base+check;
}

export function doubanEdition(values:Record<string,unknown>){
  const title=String(values.title||"").trim(),language=String(values.language||"").trim().toLowerCase();
  if(values.document_type&&values.document_type!=="book")return;
  const raw=[values.isbn13,values.isbn10,values.isbn].map(v=>String(v||"").trim()).filter(Boolean);
  const codes=[...new Set(raw.map(isbnKey))];
  const local=/^(zh|zh[-_](cn|hans)([-_]cn)?|chi|zho|简体中文|中文|汉语)$/.test(language);
  if(!local&&(language||(!/[\u3400-\u9fff]/.test(title)&&!/^9787/.test(codes[0]||""))))return;
  const isbn=codes.length===1?codes[0]:"";
  const issue=raw.length&&!isbn?"请先核对书号。":"";
  const safeTitle=title&&title.length<160&&!/[@\r\n]|https?:|草稿|内部|机密|私人|未公开|保密|私稿|未发表|未出版|未刊|私有|密钥|账号|笔记|口令|密码/i.test(title);
  if(!isbn&&!safeTitle)return;
  const url=isbn?"https://book.douban.com/isbn/"+isbn+"/":"https://search.douban.com/book/subject_search?search_text="+encodeURIComponent(title);
  return {isbn,issue,url,label:isbn?"在豆瓣核对这个版本":"在豆瓣查找同名版本"};
}

export function compareEdition(v:Record<string,unknown>,hit:Record<string,string>){
  const actual=isbnKey(hit.isbn),target=doubanEdition(v);
  if(!target)return;
  if(target.issue||!target.isbn||!actual)return {message:"还不能确认版本。请核对版权页和 ISBN。",rows:[]};
  if(target.isbn!==actual)return {message:"ISBN 不同，请勿混用两个版本的信息。",rows:[]};
  const pairs=[
    ["title","书名",v.title],["authors","作者",v.authors],["translators","译者",v.translators],
    ["publisher","出版社",v.publisher],["publication_date","出版时间",v.publication_date||v.publication_year],
    ["edition","版次",v.version_label]
  ] as const;
  const rows=pairs.flatMap(([k,label,raw])=>{
    const local=Array.isArray(raw)?raw.filter(Boolean).join("、"):String(raw||"").trim();
    const source=String(hit[k]||"").trim();
    if(!source)return [];
    const norm=(s:string)=>s.normalize("NFKC").replace(/[\s/、，,]+/g,"").toLowerCase();
    const same=norm(source)===norm(local)||(k==="publication_date"&&/^\d{4}$/.test(local)&&new RegExp("^"+local+"(?:$|年|[./-])").test(source));
    return same?[]:[{label,local,source}];
  });
  return {message:rows.length?"ISBN 相同。以下项目需对照版权页。":"ISBN 相同，可比的栏位未见差异。",rows};
}

// Only an edited identifier goes to public discovery. Other form values stay in the editor.
export function entryTerm(kind:Kind,values:Record<string,unknown>){
  const term=String(values.title||"").normalize("NFKC").trim();
  if(/[\n\r@]|https?:|草稿|保密|内部|机密|未公开|私人|私有|未发表|未刊|未发布|未出版|笔记|密码|私稿|账号|密钥|隐私|地址|手机|电话|邮箱|验证码|指令|draft|private|confidential|\d{7}/i.test(term))return "";
  const foreign=/^[\p{L}][\p{L}\p{M}·.'’ -]{2,57}$/u.test(term)&&!(/[\u3400-\u9fff]/.test(term));
  if(kind==="scholar")return foreign||/^[\u3400-\u9fff·]{2,12}$/.test(term)?term:"";
  if(kind!=="manual"&&kind!=="catalog")return "";
  const book=doubanEdition(values);
  if(!book){
    if(values.document_type&&values.document_type!=="book")return "";
    const codes=[values.isbn13,values.isbn10,values.isbn].filter(v=>String(v||"").trim()).map(v=>isbnKey(String(v)));
    if(codes.length)return new Set(codes).size===1&&!/^9787/.test(codes[0])?codes[0]:"";
    return foreign?term:"";
  }
  if(book.issue)return "";
  return book.isbn||(/^[\p{L}\p{M}\d·\-'’《》(): 、]{2,58}$/u.test(term)&&/\p{L}/u.test(term)?term:"");
}
export function referenceConflict(fields:Record<string,unknown>,values:Record<string,unknown>){
  const key=(s:unknown)=>String(s||"").normalize("NFKC").replace(/[《》\s、,，/]/g,"").toLowerCase();
  for(const k of ["title","authors","publisher","publication_year","translators"]){
    if(key(fields[k])&&key(values[k])&&key(fields[k])!==key(values[k]))
      return labels[k]+"与来源不同，已保留原稿。";
  }
  return "";
}
