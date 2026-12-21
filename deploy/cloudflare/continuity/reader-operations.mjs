// Read only the caller's authorized documents. The journal retains every event,
// but a page view needs just the latest encrypted value per logical record.
import {cookie,digest,hex,readPost} from "./identity.mjs";
const enc=new TextEncoder(), dec=new TextDecoder();
const uuid=/^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/;
const slotOf=(name,item)=>({progress:item.asset,saved:item.work,bookmarks:item.page})[name]||item.id;
const order=(a,b)=>Date.parse(b.updated_at||b.created_at)-Date.parse(a.updated_at||a.created_at);
const clean=({_version,_last,...data})=>data;

export async function readerOperations(req,env,url,{json,check,seal,open,validateNote,snapshot}){
  const notebook=/^\/api\/reading\/notebook\/(?:(annotations|bookmarks)\/([a-f0-9-]{36})\/)?$/.exec(url.pathname);
  const catalogue=url.pathname==="/api/catalog/admin/library/works/";
  const path=catalogue?["","catalogue"]:notebook||/^\/api\/reading\/(progress|history|annotations|bookmarks|saved)\/(?:([a-f0-9-]{36}|note-groups)\/)?$/.exec(url.pathname);
  if(catalogue)check(req.method==="GET",405);
  check(path,404);
  const [,name="annotations",id]=path, groups=id==="note-groups", db=env.DB, method=req.method;
  if(notebook)check(method==="GET" || (id && method==="PATCH"),405);
  const get=method==="GET", post=method==="POST", remove=method==="DELETE";
  const personal=name==="annotations"||name==="bookmarks";
  check(groups?name==="annotations"&&get:get || (post&&!id) || (id&&uuid.test(id)&&
    (remove&&(personal||name==="saved")||method==="PATCH"&&personal)),405);
  const access=cookie(req,"stl_access");
  check(access,401);
  const session=await digest(access), owner=req.headers.get("X-Reader-Owner");
  if(!get)check(req.headers.get("origin")===url.origin && owner,403);
  // D1 returns one verified session and a compact list of only its current grants.
  // Avoid transferring identical policy, digest and session fields per edition.
  const source=post ? "g.source_key" : "NULL";
  const first=await db.prepare("SELECT g.actor,g.epoch,g.generation,g.history,i.policy,"+
    "json_group_array(json_array(g.asset,g.document,g.work_id,g.edition,g.can_note,g.can_edit,"+source+")) AS items "+
    "FROM active_grants g JOIN identities i ON i.actor=g.actor "+
    "WHERE g.session_hash=? AND g.disabled=0 AND g.can_read=1 AND g.expires>unixepoch() AND g.epoch<>'' "+
    "GROUP BY g.actor,g.epoch,g.generation,g.history,i.policy").bind(session).first();
  check(first && (!owner || first.actor===owner),403);
  const {actor,epoch,generation,history,policy}=first;
  const grants=JSON.parse(first.items).map(([asset,document,work_id,edition,can_note,can_edit,source_key])=>
    ({asset,document,work_id,edition,can_note,can_edit,source_key,epoch}));
  if(catalogue)check(grants.some(g=>g.can_edit),403);
  const key=await crypto.subtle.importKey("raw",Uint8Array.from(atob(env.RECORD_KEY),c=>c.charCodeAt(0)),
    "AES-GCM",false,["encrypt","decrypt"]);
  const object=await env.PRIVATE.get("continuity-v1/"+history);
  check(object && object.size<=4194304+28,503);
  const blob=new Uint8Array(await object.arrayBuffer());
  check(hex(await crypto.subtle.digest("SHA-256",blob))===history,503);
  const aad=enc.encode(JSON.stringify(["stl.shelf.v1",actor,generation,policy]));
  const shelf=JSON.parse(dec.decode(await crypto.subtle.decrypt({name:"AES-GCM",iv:blob.slice(0,12),
    additionalData:aad},key,blob.slice(12))));
  const allowed=new Map(grants.map(g=>[g.asset,g]));
  const works=new Map();
  for(const g of grants){
    const meta=shelf.files[g.asset];
    check(meta?.document===g.document && meta.work===g.work_id,409);
    if(meta.primary)works.set(meta.work,g);
  }
  if(catalogue){
    const q=url.searchParams, term=q.get("q")?.trim().toLowerCase(), page=Number(q.get("page")||1);
    check(Number.isSafeInteger(page)&&page>=1);
    const entries=[];
    for(const g of grants){
      if(!g.can_edit || (q.has("work_id") && q.get("work_id")!==g.work_id))continue;
      const {title,version}=shelf.files[g.asset];
      if(term && ![title,version].some(v=>v?.toLowerCase().includes(term)))continue;
      entries.push({id:g.edition,title,label:version,work_id:g.work_id,row_type:"edition",
        workbench_url:"/admin/library/works/"+g.work_id+"?edition="+g.edition});
    }
    return json({offline:true,count:entries.length,page,page_size:25,total_pages:Math.max(1,Math.ceil(entries.length/25)),
      results:entries.slice((page-1)*25,page*25)});
  }
  const visible=(resource,r)=>resource==="saved"?works.has(r.work):allowed.has(r.asset);
  const heads=new Map();
  async function load(resource){
    const prefix="reader:"+actor+":"+resource+":";
    const map=new Map(shelf[resource].filter(r=>visible(resource,r)).map(r=>[slotOf(resource,r),r]));
    const latest=await db.prepare("SELECT * FROM pending_journal WHERE seq IN (SELECT MAX(seq) FROM pending_journal "+
      "WHERE actor=? AND epoch=? AND series>=? AND series<? GROUP BY series LIMIT 1001)")
      .bind(actor,epoch,prefix,prefix+"g").all();
    check(latest.results.length<=1000,409);
    for(const row of latest.results){
      const event=await open(key,row), {slot,result}=event.body;
      const grant=allowed.get(event.asset);
      if(!grant)continue;
      check(grant.document===event.document && generation===event.generation &&
        event.kind==="reader" && row.series===prefix+slot && event.sha===shelf.files[event.asset].sha,409);
      heads.set(row.series,row.operation);
      if(result)map.set(slot,{...result,_last:row.operation});
      else map.delete(slot);
    }
    return Array.from(map.values()).sort(order);
  }
  let rows=await load(name);
  function notebookEntry(r){
    const grant=allowed.get(r.asset), card=shelf.cards[grant.work_id], edition=card?.edition;
    const category=r.kind?"annotations":"bookmarks", page=r.page_index||r.selector?.page_index;
    const valid=page && !r.orphaned && (!r.kind || r.asset_sha256===shelf.files[r.asset].sha);
    const authors=(edition?.contributors||[]).filter(c=>c.role==="author").map(c=>c.person?.preferred_name).filter(Boolean);
    return {owner_id:actor,category,id:r.id,key:category+":"+r.id,revision:r._last||r._version,
      asset_id:r.asset,page_id:r.page,pdf_page:page,kind:r.kind||"bookmark",created_at:r.created_at,updated_at:r.updated_at,
      body:r.body_text||"",tags:r.tags||[],label:r.label||"",saved_quote:r.quote||"",
      work:{id:grant.work_id,title:card?.title||"已同步的文献",authors,year:edition?.publication_year,
        href:edition?.public_slug?"/works/"+edition.public_slug:null,cover_url:null},
      source:valid?{source_status:"available",reader_url:"/reader/"+r.asset+"?page="+page+"&focus="+r.id}:
        {source_status:"unavailable"},notice:valid?"":"原文位置暂时无法核对。"};
  }
  if(notebook && !id){
    const q=url.searchParams, kind=q.get("kind")||"all", term=q.get("q")?.trim().toLowerCase();
    check(!q.has("project")&&!q.has("booklist"),503);
    let all=rows.concat(await load("bookmarks")).sort(order).map(notebookEntry).filter(r=>{
      const day=r.updated_at.slice(0,10);
      return (!q.has("asset")||r.asset_id===q.get("asset")) && (!q.has("work")||r.work.id===q.get("work")) &&
        (!q.has("start")||day>=q.get("start")) && (!q.has("end")||day<=q.get("end")) &&
        (kind==="all"||kind===r.kind||kind==="excerpt"&&["highlight","underline"].includes(r.kind)) &&
        (!term||[r.work.title,...r.work.authors,r.body,r.label,r.saved_quote,...r.tags].some(s=>s.toLowerCase().includes(term)));
    });
    if(q.get("order")==="oldest")all.reverse();
    const page=Number(q.get("page")||1);
    check(Number.isSafeInteger(page)&&page>0);
    return json({owner_id:actor,page,count:all.length,total_pages:Math.max(1,Math.ceil(all.length/20)),
      results:all.slice((page-1)*20,page*20)});
  }
  const progress=name==="saved"?await load("progress"):[];
  function present(item){
    const data=clean(item);
    if(name==="saved"){
      const work=shelf.cards[item.work], recent=progress.find(p=>allowed.get(p.asset).work_id===item.work);
      return {...data,work_data:work,title:work?.title||"",reading_progress:recent?clean(recent):null};
    }
    const work=shelf.cards[allowed.get(item.asset).work_id];
    return {...data,work,...(name==="history"?{issue:null,article:null,title:work?.title||""}:{})};
  }
  const existing=id && !groups ? rows.find(r=>r.id===id):null;
  if(id&&!groups)check(existing,404);
  if(get){
    if(existing)return json(notebook?notebookEntry(existing):present(existing));
    const q=url.searchParams;
    for(const field of ["asset","page","kind","work"])
      if(q.has(field))rows=rows.filter(r=>r[field]===q.get(field));
    if(q.has("work_ids")){
      const ids=new Set(q.get("work_ids").split(","));
      rows=rows.filter(r=>ids.has(r.work));
    }
    if(groups){
      const books=new Map();
      for(const r of rows.filter(r=>r.kind==="note").sort((a,b)=>Date.parse(b.created_at)-Date.parse(a.created_at))){
        if(!books.has(r.asset))books.set(r.asset,{asset:r.asset,work:present(r).work,note_count:0,latest_at:r.created_at,previews:[]});
        const group=books.get(r.asset);
        if(++group.note_count<=3)group.previews.push(present(r));
      }
      return json({count:books.size,results:[...books.values()].slice(0,200)});
    }
    if(name==="progress"){
      const seen=new Set();
      rows=rows.filter(r=>{
        const work=allowed.get(r.asset).work_id;
        if(seen.has(work))return false;
        seen.add(work);return true;
      }).slice(0,5);
    }
    const page=Number(q.get("p")||1);
    check(Number.isSafeInteger(page)&&page>0);
    const results=rows.slice((page-1)*50,page*50).map(present);
    q.set("p",String(page+1));
    return json({results,count:rows.length,next:page*50<rows.length?url.pathname+url.search:null,previous:null});
  }
  const input=remove?{}:await readPost(req);
  const g=name==="saved"?works.get(existing?.work||input.work):allowed.get(existing?.asset||input.asset);
  check(g && (!personal||g.can_note),403);
  const {asset,edition,document,work_id:work}=g, sha=shelf.files[asset].sha;
  const operation=post&&name==="annotations"?input.request_id:crypto.randomUUID();
  check(typeof operation==="string" && uuid.test(operation));
  const created=new Date().toISOString();
  let prior=existing, result=null, values={};
  if(method==="PATCH"){
    if(notebook){
      check(input.expected_version===(existing._last||existing._version),409);
      delete input.expected_version;
      for(const k of ["label","body"])if(typeof input[k]==="string")input[k]=input[k].trim();
    }
    const fields=name==="annotations"?["body","tags","color"]:["label"];
    check(Object.keys(input).length && Object.keys(input).every(k=>fields.includes(k)));
    for(const [field,value] of Object.entries(input)){
      if(field==="tags")check(Array.isArray(value)&&value.length<=12&&new Set(value).size===value.length&&
        value.every(t=>typeof t==="string"&&t.trim()===t&&t.length&&t.length<=40));
      else check(typeof value==="string" && value===value.trim() && !value.includes("\0") &&
        (field==="label"?value.length<=240:field==="color"?/^[\w#-]{1,20}$/.test(value):true));
    }
    values=input;
    result={...clean(prior),...values,updated_at:created};
    if("body" in values){result.body_text=values.body;delete result.body;}
  }else if(post && name==="saved"){
    const saved=rows.find(r=>r.work===work);
    if(saved)return json(present(saved),201);
    values={work};
    result={id:operation,work,created_at:created};
  }else if(post){
    const src=await (await snapshot(env,g,"source")).json();
    check(src.document===document&&src.asset===asset&&src.sha===sha,409);
    if(name==="annotations"){
      values=validateNote(input,src);
      check(![values.body,values.quote,...values.tags].some(v=>v.includes("\0")));
      const {request_id,body,...rest}=values;
      result={...rest,id:operation,body_text:body,asset_sha256:sha,orphaned:false,created_at:created,updated_at:created};
      const old=rows.find(r=>r.id===operation);
      if(old){
        check(Object.entries(result).every(([k,v])=>k.endsWith("_at")||JSON.stringify(old[k])===JSON.stringify(v)),409);
        return json(present(old),201);
      }
    }else if(name==="bookmarks"){
      const page_index=src.pages.indexOf(input.page)+1, label=input.label??"";
      check(page_index && typeof label==="string" && label.length<=240 && !label.includes("\0"));
      const old=rows.find(r=>r.page===input.page);
      if(old){check(old.label===label.trim(),409);return json(present(old),201);}
      values={asset,page:input.page,label:label.trim()};
      result={...values,id:operation,page_index,created_at:created,updated_at:created};
    }else{
      const page=name==="progress"?input.current_page:input.page_index;
      check(Number.isInteger(page)&&page>=1&&page<=src.pages.length);
      if(name==="progress"){
        check(input.last_position?.page===page&&Number.isFinite(input.progress_ratio)&&
          input.progress_ratio>=0&&input.progress_ratio<=1);
        prior=rows.find(r=>r.asset===asset);
        values={asset,current_page:page,progress_ratio:input.progress_ratio,last_position:{page}};
        result={...values,id:prior?.id||operation,updated_at:created};
      }else{
        if(!shelf.history_enabled)return json({recorded:false,reason:"reading_history_disabled"});
        const seconds=input.session_seconds??0;
        check(Number.isInteger(seconds)&&seconds>=0&&seconds<=86400);
        prior=rows.find(r=>r.asset===asset&&Date.parse(created)-Date.parse(r.updated_at)<1800000);
        values={asset,page_index:page,session_seconds:seconds};
        result={...values,id:prior?.id||operation,session_seconds:(prior?.session_seconds||0)+seconds,
          created_at:prior?.created_at||created,updated_at:created};
      }
    }
  }
  check(prior || rows.length<1000,409);
  const slot=slotOf(name,result||prior), series="reader:"+actor+":"+name+":"+slot;
  const row={actor,operation,series,parent:heads.get(series)||"",created};
  const body={request_id:operation,resource:name,method,slot,id:prior?.id||operation,values,result,
    expected:prior?prior._last||prior._version:""};
  const sealed=await seal(key,row,{kind:"reader",epoch,generation,asset,edition,document,work,sha,body});
  const prefix="reader:"+actor+":"+name+":";
  const write=await db.prepare("INSERT INTO journal(actor,operation,series,parent,created,sealed,epoch) SELECT ?,?,?,?,?,?,? "+
    "WHERE EXISTS(SELECT 1 FROM active_grants WHERE session_hash=? AND epoch=? AND actor=? AND asset=? AND history=? "+
    "AND document=? AND can_read=1 AND disabled=0 AND expires>unixepoch() AND can_note>=?) "+
    "AND COALESCE((SELECT operation FROM pending_journal WHERE series=? ORDER BY seq DESC LIMIT 1),'')=? "+
    "AND (?<>'' OR (SELECT count(DISTINCT series) FROM pending_journal WHERE series>=? AND series<?)<1000) "+
    "ON CONFLICT DO NOTHING").bind(actor,operation,series,row.parent,created,sealed,epoch,session,epoch,actor,
      asset,history,document,+personal,series,row.parent,row.parent,prefix,prefix+"g").run();
  check(write.meta.changes===1,409);
  if(notebook)return json(notebookEntry({...result,_last:operation}));
  return remove?new Response(null,{status:204,headers:{"cache-control":"private, no-store"}}):json(present(result),post?201:200);
}
