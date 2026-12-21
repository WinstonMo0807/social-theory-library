// Private service only. Enrolment must precede a change of writer for a document.
import {authenticate,cookie,digest,readPost,hex} from "./identity.mjs";
import {readerOperations} from "./reader-operations.mjs";
const enc = new TextEncoder(), dec = new TextDecoder();
const uuid = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/;
const json = (data,status=200) => Response.json(data,{status,headers:{"cache-control":"private, no-store"}});
function check(condition,status=400) {
  if(!condition) throw json({detail:status===409?"内容已变化，请保留输入并核对原请求。":"未能核对当前账户、资料或提交内容。"},status);
}
function aad(row) {
  return enc.encode(JSON.stringify([row.actor,row.operation,row.series,row.parent,row.created]));
}
async function seal(key,row,data) {
  const iv=crypto.getRandomValues(new Uint8Array(12));
  const text=enc.encode(JSON.stringify(data));
  const encrypted=await crypto.subtle.encrypt({name:"AES-GCM",iv,additionalData:aad(row)},key,text);
  const bytes=new Uint8Array(12+encrypted.byteLength);
  bytes.set(iv);bytes.set(new Uint8Array(encrypted),12);
  return bytes;
}
async function open(key,row) {
  const bytes=new Uint8Array(row.sealed);
  const data=await crypto.subtle.decrypt({name:"AES-GCM",iv:bytes.slice(0,12),additionalData:aad(row)},key,bytes.slice(12));
  return JSON.parse(dec.decode(data));
}
function noteReceipt(body,created,sha) {
  const {request_id:id,body:body_text,...rest}=body;
  return {...rest,id,body_text,asset_sha256:sha,orphaned:false,created_at:created,updated_at:created};
}
async function priorRecords(env,key,grant,data){
  check(/^[a-f0-9]{64}$/.test(grant.history||""),503);
  const object=await env.PRIVATE.get((grant.epoch?"continuity-v1/":"history/")+grant.history);
  check(object && object.size<=1048576+28,503);
  const blob=new Uint8Array(await object.arrayBuffer());
  check(hex(await crypto.subtle.digest("SHA-256",blob))===grant.history,503);
  const identity=["stl.reader.v1",grant.actor,grant.generation,grant.asset,grant.document,data.sha];
  const plain=await crypto.subtle.decrypt({name:"AES-GCM",iv:blob.slice(0,12),
    additionalData:enc.encode(JSON.stringify(identity))},key,blob.slice(12));
  const prior=JSON.parse(dec.decode(plain));
  check([prior.notes,prior.bookmarks].every(rows=>Array.isArray(rows) &&
    rows.every(item=>item.asset===grant.asset && uuid.test(item.id))),503);
  return prior;
}
function validateNote(b,source) {
  const s=b.selector;
  check(uuid.test(b.page) && ["note","underline","highlight"].includes(b.kind) && b.color==="yellow");
  check(typeof b.body==="string" && b.body===b.body.trim() && typeof b.quote==="string" && b.quote===b.quote.trim());
  check(Array.isArray(b.tags) && b.tags.length<=12 && b.tags.every(x=>typeof x==="string" && x.length>0 &&
    x.length<=40 && x===x.trim()) && new Set(b.tags).size===b.tags.length);
  check(s?.type==="TextQuoteSelector" && typeof s.exact==="string" && s.exact.trim()===b.quote &&
    Number.isInteger(s.page_index) && s.page_index>0 && source.pages[s.page_index-1]===b.page &&
    Array.isArray(s.bboxes) && s.bboxes.every(box=>Array.isArray(box)&&box.length===4&&box.every(Number.isFinite)));
  return {request_id:b.request_id,asset:b.asset,page:b.page,kind:b.kind,quote:b.quote,body:b.body,
    tags:b.tags,color:b.color,selector:{type:s.type,exact:s.exact,page_index:s.page_index,bboxes:s.bboxes}};
}
async function snapshot(env,grant,kind){
  const digest=grant[kind+"_key"];
  if(!grant.epoch)return env.PRIVATE.get("records/"+grant.document+"/"+kind+".json");
  check(/^[a-f0-9]{64}$/.test(digest||""),503);
  const object=await env.PRIVATE.get("continuity-v1/"+digest);
  check(object && object.customMetadata?.sha256===digest,503);
  return object;
}
async function readAsset(req,env,session,match){
  const [,domain,asset,action,page]=match;
  const grant=await env.DB.prepare("SELECT document,edition,epoch,source_key FROM active_grants WHERE session_hash=? AND asset=? AND can_read=1 "+
    "AND disabled=0 AND expires>unixepoch()").bind(session,asset).first();
  check(grant,403);
  const prefix="records/"+grant.document+"/";
  const source=await snapshot(env,grant,"source");
  check(source,503);
  const data=await source.json();
  check(data.document===grant.document && data.asset===asset && data.manifest.edition_id===grant.edition &&
    data.manifest.asset_id===asset && data.manifest.document_revision_id===grant.document,409);
  if(domain==="catalog"){
    if(action==="manifest")return json(data.manifest);
    check(page && data.pages[Number(page)-1],404);
    const pack=data.packs?.[Number(page)-1];
    const result=await env.PRIVATE.get(grant.epoch?"continuity-v1/"+pack:prefix+"page-"+page+".json");
    check(result && (!grant.epoch || pack && result.customMetadata?.sha256===pack),503);
    const pages=await result.json();
    const content=grant.epoch?pages[page]:pages;
    check(content.page_id===data.pages[Number(page)-1] && content.asset_id===asset &&
      content.document_revision_id===data.document && content.page_index===Number(page),409);
    return json(content);
  }
  check(action==="access"||action==="file",404);
  const url="/api/distribution/assets/"+asset+"/file/";
  if(action==="access")return json({requested_asset_id:asset,served_asset_id:asset,edition_id:grant.edition,
    url,source:"r2",sha256:data.sha,page_count:data.pages.length,expires_in:null,source_artifact_id:null,
    ocr_status:"not_required",rendition:"normalized",reader_rendition_policy:"original"});
  const range=req.headers.get("range");
  const part=range&&/^bytes=(\d+)-(\d*)$/.exec(range);
  const offset=part?Number(part[1]):0, end=part?.[2]?Math.min(data.size-1,Number(part[2])):data.size-1;
  check((!range||part)&&Number.isSafeInteger(offset)&&offset<=end,416);
  const length=end-offset+1;
  check(/^[0-9a-f]{64}$/.test(data.sha) && data.entry?.id===asset && data.entry.sha256===data.sha,409);
  const obj=await env.READING.get("reading-v1/"+data.sha+".pdf",range?{range:{offset,length}}:{});
  check(obj && obj.size===data.size && obj.customMetadata?.sha256===data.sha &&
    (!range||obj.range?.offset===offset&&obj.range?.length===length),503);
  return new Response(obj.body,{status:range?206:200,headers:{"cache-control":"private, no-store","content-type":"application/pdf",
    "accept-ranges":"bytes","content-length":String(length),"x-content-type-options":"nosniff",
    ...(range?{"content-range":"bytes "+offset+"-"+end+"/"+data.size}:{})}});
}

// Internal request. Start with anonymous metadata, then attach
// only the selected version's reading link after checking the viewer's grant.
async function workDetail(req,env,url){
  const response=await env.STL_CATALOG.fetch("https://catalog.invalid"+url.pathname);
  check(response.ok,503);
  const work=await response.json(), edition=work.edition;
  if(!edition || !uuid.test(edition.id) || !cookie(req,"stl_access"))return json(work);
  const grant=await env.DB.prepare("SELECT asset,document,source_key,epoch FROM active_grants WHERE session_hash=? AND work_id=? "+
    "AND edition=? AND disabled=0 AND expires>unixepoch() AND can_read=1")
    .bind(await digest(cookie(req,"stl_access")),work.id,edition.id).first();
  if(!grant)return json(work);
  const object=await snapshot(env,grant,"source");
  check(object,503);
  const data=await object.json();
  check(data.asset===grant.asset && data.document===grant.document && data.manifest.edition_id===edition.id &&
    data.manifest.document_revision_id===grant.document && data.entry?.id===grant.asset &&
    data.entry.sha256===data.sha && ["public","registered"].includes(data.entry.access_status),409);
  for(const version of [edition,...(work.editions||[])]){
    if(version.id===edition.id){
      version.readable_asset=data.entry;
      version.access_state="readable";
    }
  }
  return json(work);
}

async function handle(req,env) {
  const url=new URL(req.url), post=req.method==="POST", db=env.DB;
  if(url.origin==="https://catalog-reader.invalid" && req.method==="GET" && /^\/api\/catalog\/works\/[\w.%~-]+\/$/.test(url.pathname))
    return workDetail(req,env,url);
  if(url.origin==="https://books.winstonmo.com" && (url.pathname.startsWith("/api/reading/") ||
    url.pathname==="/api/catalog/admin/library/works/") &&
    await db.prepare("SELECT 1 FROM continuity_state WHERE singleton=1 AND epoch<>''").first())
    return readerOperations(req,env,url,{json,check,seal,open,validateNote,snapshot});
  const edit=/^\/api\/catalog\/admin\/library\/works\/([a-f0-9-]{36})\/(edits\/)?$/.exec(url.pathname);
  const note=/^\/api\/reading\/annotations\/(?:([a-f0-9-]{36})\/)?$/.exec(url.pathname);
  if(url.origin==="https://books.winstonmo.com" && url.pathname.startsWith("/api/auth/"))return authenticate(req,env);
  const read=/^\/api\/(catalog|distribution)\/assets\/([a-f0-9-]{36})\/(manifest|pages\/([1-9]\d*)|access|file)\/$/.exec(url.pathname);
  const bookmarks=url.pathname==="/api/reading/bookmarks/";
  check(url.origin==="https://books.winstonmo.com" && (edit||note||read||bookmarks),404);
  check(post ? (edit?edit[2]:note&&!note[1]) : req.method==="GET" && !edit?.[2],405);
  const access=cookie(req,"stl_access");
  check(access,401);
  const session=await digest(access);
  if(read)return readAsset(req,env,session,read);
  const bodyInput=post?await readPost(req):null;
  if(post)check(uuid.test(bodyInput.request_id));
  let body=bodyInput;
  const owner=req.headers.get(edit?"X-Editor-Owner":"X-Reader-Owner");
  const selector=edit ? "edition" : "asset";
  let id=post ? (edit?body.edition_id:body.asset) : url.searchParams.get(selector);
  const key=await crypto.subtle.importKey("raw",Uint8Array.from(atob(env.RECORD_KEY),c=>c.charCodeAt(0)),
    "AES-GCM",false,["encrypt","decrypt"]);
  let detail,prior;
  if(note?.[1]){
    prior=await db.prepare("SELECT asset,history FROM prior_notes WHERE note_id=? AND actor=?").bind(note[1],owner).first();
    if(prior)id=prior.asset;
    else{
      detail=await db.prepare("SELECT * FROM pending_journal WHERE operation=? AND actor=? AND series LIKE 'note:%'").bind(note[1],owner).first();
      check(detail,404);
      id=(await open(key,detail)).asset;
    }
  }
  check(uuid.test(id));
  const grant=await db.prepare("SELECT * FROM active_grants WHERE session_hash=? AND "+selector+"=? AND actor=? AND disabled=0 AND expires>unixepoch()")
    .bind(session,id,owner).first();
  check(grant && (edit ? grant.can_edit && grant.work_id===edit[1] : grant.can_note && grant.can_read),403);
  const asset=grant.asset;
  const file=await snapshot(env,grant,edit?"workspace":"source");
  check(file,503);
  const data=await file.json();
  if(!edit){
    check(data.asset===asset && data.document===grant.document,409);
    const history=await priorRecords(env,key,grant,data);
    if(prior){
      const item=history.notes.find(n=>n.id===note[1]);
      check(item && grant.history===prior.history,404);
      return json(item);
    }
    if(detail){
      const record=await open(key,detail);
      check(record.document===grant.document,409);
      return json(noteReceipt(record.body,detail.created,data.sha));
    }
    if(!post){
      const page=url.searchParams.get("page"), kind=url.searchParams.get("kind");
      let results=history.bookmarks;
      if(!bookmarks){
        const series="note:"+asset+":"+owner+":";
        const rows=(await db.prepare("SELECT * FROM pending_journal WHERE series>=? AND series<? AND actor=? ORDER BY seq DESC LIMIT 101")
          .bind(series,series+"g",owner).all()).results;
        check(rows.length<=100,409);
        const recent=await Promise.all(rows.map(async r=>{
          const record=await open(key,r);
          check(record.document===grant.document && record.sha===data.sha,409);
          return noteReceipt(record.body,r.created,data.sha);
        }));
        const seen=new Set(recent.map(r=>r.id));
        results=recent.concat(history.notes.filter(item=>!seen.has(item.id)));
      }
      if(kind)results=results.filter(item=>item.kind===kind);
      if(page)results=results.filter(item=>item.page===page);
      return json({results,count:results.length,next:null,previous:null});
    }
    check(!history.notes.some(item=>item.id===body.request_id),409);
    body=validateNote(body,data);
  }
  const series=edit?"draft:"+grant.work_id:"note:"+asset+":"+owner+":"+body.request_id;
  const latest=await db.prepare("SELECT * FROM pending_journal WHERE series=? ORDER BY seq DESC LIMIT 1").bind(series).first();
  if(edit){
    check(data.context?.edition_id===id && data.context.work_id===grant.work_id,409);
    const revisions=latest?(await db.prepare("SELECT * FROM pending_journal WHERE series=? AND epoch=? ORDER BY seq LIMIT 101")
      .bind(series,grant.epoch).all()).results:[];
    check(revisions.length<=100 && (revisions.at(-1)?.operation||"")===(latest?.operation||""),409);
    let base=data.data;
    for(const revision of revisions){
      const previous=await open(key,revision);
      check(previous.document===grant.document && previous.edition===id && previous.kind==="draft" &&
        data.editing.edit_version===revision.parent,409);
      if(revision.operation===body?.request_id)base=structuredClone(data.data);
      for(const [step,patch] of Object.entries(previous.body.sections))Object.assign(data.data[step],patch);
      data.editing.edit_version=await digest(revision.operation);
    }
    if(!post)return json(data);
    check(body.sections && !body.item_id &&
      [body.confirm_sections,body.suggestions,body.field_locks].every(v=>v===undefined || (Array.isArray(v)&&!v.length)));
    const fields=grant.epoch?data.editing.offline_fields:{work:{abstract:10000}}, sections={};
    for(const [step,items] of Object.entries(body.sections)){
      check(fields && Object.hasOwn(fields,step) && items && typeof items==="object" && !Array.isArray(items));
      for(const [name,value] of Object.entries(items)){
        if(JSON.stringify(base[step]?.[name])===JSON.stringify(value))continue;
        check(Object.hasOwn(fields[step],name));
        const rule=data.editing.field_locks?.find(r=>r.name===name);
        check(!grant.epoch || rule?.can_edit && !rule.locks.length,403);
        if(name==="publication_year")check(value===null || Number.isInteger(value)&&value>=1000&&value<=2100);
        else check(typeof value==="string" && value===value.trim() && !value.includes("\0") &&
          value.length<=fields[step][name] && (value || !["title","language"].includes(name)));
        (sections[step]??={})[name]=value;
      }
    }
    check(Object.keys(sections).length && (revisions.length<100 || latest?.operation===body.request_id),409);
    check(/^[a-f0-9]{64}$/.test(body.edit_version));
    body={edition_id:id,request_id:body.request_id,edit_version:body.edit_version,sections};
  }
  const row={actor:owner,operation:body.request_id,series,parent:edit?body.edit_version:"",created:new Date().toISOString()};
  const event={generation:grant.generation,asset,document:grant.document,edition:grant.edition,work:grant.work_id,
    kind:edit?"draft":"note",sha:edit?null:data.sha,body};
  const sealed=await seal(key,row,event);
  // Compare with the current head in the write itself. Never replay a write on the Mac after a lost reply.
  const prefix="note:"+asset+":"+owner+":";
  const [insert,receipt]=await db.batch([
    db.prepare("INSERT INTO journal(actor,operation,series,parent,created,sealed,epoch) SELECT ?,?,?,?,?,?,? WHERE "+
      "EXISTS (SELECT 1 FROM active_grants WHERE epoch=? AND session_hash=? AND actor=? AND asset=? AND document=? AND generation=? "+
      "AND disabled=0 AND expires>unixepoch() AND "+(edit?"can_edit=1) ":
        "can_note=1 AND can_read=1 AND history=?) AND NOT EXISTS (SELECT 1 FROM prior_notes WHERE note_id=?) "+
        "AND (SELECT COUNT(*) FROM pending_journal WHERE series>=? AND series<? AND actor=?)<100 ")+
      "AND COALESCE((SELECT operation FROM pending_journal WHERE series=? ORDER BY seq DESC LIMIT 1),'')=? AND ?=? ON CONFLICT DO NOTHING")
      .bind(owner,row.operation,series,row.parent,row.created,sealed,grant.epoch,grant.epoch,session,owner,asset,grant.document,grant.generation,
        ...(edit?[]:[grant.history,row.operation,prefix,prefix+"g",owner]),
        series,latest?.operation||"",row.parent,edit?data.editing.edit_version:""),
    db.prepare("SELECT * FROM pending_journal WHERE operation=? AND actor=? AND series=?").bind(row.operation,owner,series)
  ]);
  const saved=receipt.results[0];
  check(saved && JSON.stringify(await open(key,saved))===JSON.stringify(event),409);
  if(!edit)return json(noteReceipt(body,saved.created,data.sha),201);
  check(insert.meta.changes || latest?.operation===saved.operation,409);
  for(const [step,patch] of Object.entries(body.sections))Object.assign(data.data[step],patch);
  data.editing.edit_version=await digest(saved.operation);
  data.save_result={request_id:saved.operation,saved_at:saved.created,sections:Object.keys(body.sections),replayed:!insert.meta.changes};
  return json(data);
}
export default {async fetch(request,env) {
  try{return await handle(request,env);}
  catch(e){return e instanceof Response?e:json({detail:"保存结果尚未确认，请保留原输入。"},503);}
}};
