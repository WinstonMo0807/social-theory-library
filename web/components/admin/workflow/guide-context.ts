import type {RefItem} from "./intelligent-materials";

export const names = {
  edition:"比较版本", structure:"核对目录", identity:"核对署名", taxonomy:"核对分类",
  attribution:"核对说话者", relation:"核对关系", reading:"安排选读", prose:"起草短文", consistency:"查找矛盾",
};
export type Task=keyof typeof names;
export type Hint={kind:"name"|"goal"|"role"|"term"|"candidate"|"heading"|"stage"|"year"|"caption"|"description";value:string};
export const scholarLabels={originalName:"外文名",birthYear:"出生年",deathYear:"逝世年"};
export type ScholarKey=keyof typeof scholarLabels;
export type ScholarFacts=Partial<Record<ScholarKey,string>>;
export type ScholarFields=Record<ScholarKey,string>&{
  name:string;change:(key:ScholarKey,from:string,to:string)=>void;
};
export function scholarConflicts(fields:ScholarFields, facts:ScholarFacts, partial=false){
  const norm=(s:string)=>s.trim().normalize("NFKC").toLowerCase();
  const conflicts=(Object.keys(scholarLabels) as ScholarKey[]).filter(k=>
    fields[k].trim()&&facts[k]&&norm(fields[k])!==norm(facts[k]!));
  const born=fields.birthYear||facts.birthYear, died=fields.deathYear||facts.deathYear;
  if(born&&died&&Number(born)>Number(died))return "出生年晚于逝世年，请核对年代。";
  if(partial&&!conflicts.length&&(!fields.birthYear||!fields.deathYear||
      fields.birthYear!==facts.birthYear||fields.deathYear!==facts.deathYear))
    return "还有其他搜索结果。请先核实生卒年，再填外文名。";
  return conflicts.length?conflicts.map(k=>scholarLabels[k]+"已填“"+fields[k]+"”").join("，")+"，与来源不符。":"";
}
export type Destination={label:string;value:string;change:(v:string)=>void;maxLength?:number};
export type GuideContext={
  batchSelection?:RefItem[];
  section:string; event?:string; placement?:string; placement_kind?:string; candidate?:string; candidate_kind?:string;person?:string; prefer?:Task; intake?:string; publication_id?:string; media?:string; other?:string; other_version?:string; page?:number; asset?:string; passage?:string; revision?:string;
  edition?:string; version?:string; object?:RefItem; refs?:RefItem[]; hints?:Hint[];
  pageDraft?:import("./page-context").PageDraft;
  moreDestinations?:Destination[];
  scope?:string; destination?:Destination; readingDestination?:Destination; scholar?:ScholarFields;
  jump?:{label:string;run:()=>void};
};
const entity:Task[]=["taxonomy","relation","attribution","prose","reading","consistency"];
const path:Task[]=["reading","prose","consistency"];
const menus:Record<string,Task[]>={
  intake:["edition","identity"],file:["edition","structure"],work:["prose","edition"],contributors:["identity"],
  bibliography:["edition","structure","consistency"],classification:["taxonomy"],knowledge:["taxonomy","relation","attribution"],
  reader:["structure"],curation:["attribution","reading","prose","relation"],publication:["consistency"],
  scholar:["identity","prose","attribution","relation","reading","consistency"],node:entity,topic:entity,
  discipline:["taxonomy","prose","consistency"],subdiscipline:["taxonomy","prose","consistency"],
  issue:path,reading_path:path,materials:["reading","prose","taxonomy","identity","relation","consistency"],
  candidate:["consistency","identity","taxonomy"],person:["identity"],outline:["structure"],ocr:["structure"],timeline:["relation"],media:["prose"],
};
export function tasks({section,prefer,passage,placement}:GuideContext){
  if(placement)return ["reading"] as Task[];
  if(passage)return ["attribution","relation"] as Task[];
  const options=menus[section]||menus.materials;
  return prefer&&options.includes(prefer)?[prefer,...options.filter(v=>v!==prefer)]:options;
}
export function forSection(section:string):Task|undefined{
  if(section==="passages")return "attribution";
  if(["relations","network","theory","timeline","questions","debates"].includes(section))return "relation";
  if(["publication","preview","versions","schedule"].includes(section))return "consistency";
  if(["works","selection","stages","dependencies"].includes(section))return "reading";
  if(["body","article","introduction","description","cover","media","bio","biography","content"].includes(section))return "prose";
}
export function hintsFor(section:string, fields:Record<string,unknown>){
  const rows:Hint[]=[];
  function add(kind:Hint["kind"],v:unknown){
    if(typeof v==="string"&&v.trim()&&v.length<=80)rows.push({kind,value:v.trim()});
  }
  add("name",fields.title);
  for(const key of ["authors","translators","topics","theories","disciplines"]){
    const items=fields[key];
    if(Array.isArray(items))for(const item of items.slice(0,2))add(["authors","translators"].includes(key)?"role":"term",item);
  }
  if(section==="work")add("goal","写一句作品简介");
  if(section==="biography")add("goal","写一句学者简介");
  return rows;
}
export function onPage(path:string):GuideContext|undefined{
  const [,area,id,sub,tool]=path.replace(/^\/admin/,"").split("/");
  const object=(kind:string,key?:string)=>key&&/^[a-f0-9-]{36}$/i.test(key)?{kind,id:key}:undefined;
  if(area==="library"&&id==="assets"){
    if(tool==="ocr"||tool==="outline")return {section:tool,asset:sub};
    return;
  }
  if(area==="library")return {section:"file",object:object("work",sub)};
  if(area==="preview"&&id==="works"&&object("work",sub))return {section:"publication",publication_id:sub};
  if(area==="preview"||area==="publication"){
    const ref=object(sub,tool);
    return {section:"publication",object:ref&&["scholar","node","topic","reading_path","discipline","subdiscipline","work"].includes(ref.kind)?ref:undefined};
  }
  if(area==="uploads")return {section:"file"};
  if(area==="processing"||area==="system-health")return sub==="candidates"?{section:"publication"}:undefined;
  if(area==="scholars"&&id!=="people")return {section:"scholar",object:object("scholar",id),prefer:sub==="relations"?"relation":undefined};
  if(area==="people"||id==="people")return {section:"person"};
  if([area,id].includes("timeline")||area==="theory-timeline")return {section:"timeline"};
  if([area,id].includes("reading-paths"))return {section:"reading_path"};
  if([area,id].includes("disciplines"))return {section:"discipline"};
  if([area,id].includes("subdisciplines"))return {section:"subdiscipline"};
  if(["theories","theory-nodes","theory-relations"].includes(area))return {section:"node",object:object("node",id),prefer:id==="relations"||area==="theory-relations"?"relation":undefined};
  if(area==="topics"||area==="taxonomy")return {section:"topic",object:object("topic",id)};
  if(area==="media")return {section:"media"};
  if(area==="recommendations"&&id==="issues")return {section:"issue",object:object("issue",sub),prefer:tool==="preview"?"consistency":"reading"};
  if(area==="content"&&object(id,sub))return {section:"materials",placement_kind:id,placement:sub,prefer:"reading"};
  if(["content","knowledge","recommendations","candidates","review"].includes(area))
    return {section:"materials",prefer:area==="review"||area==="candidates"?"consistency":"reading"};
}
export function isNamedPair(command:string,guide:GuideContext){
  return guide.section==="reading_path"&&command.includes("对读")&&command.match(/《[^《》\n]+》/gu)?.length===2;
}
export function requestedTask(command:string,guide?:GuideContext){
  if(!guide||/勿|不要|不用|无需|不必|别|仅|不联|不连|不外发|只查|只在|本地|馆内|本机|离线|禁止|删除|发布|合并|上架|撤回|覆盖|offline|no cloud/i.test(command))return;
  if(isNamedPair(command,guide))return "reading";
  const patterns:Partial<Record<Task,RegExp>>={
    edition:/对照版本|对照版次|比较版本|译本差异|哪个版本/,
    identity:/核对署名|作者同名|同名人物|辨认作者/,structure:/核对目录|目录层级|检查目录/,
    attribution:/说话者|谁说的|谁的观点|转述/,taxonomy:/学科归属|核对分类|核对主题/,
    prose:/写.{0,5}(?:导语|导读|简介|图注)|起草短文/,relation:/关系方向|谁回应|核对关系|事件时间/,
    consistency:/查找矛盾|检查矛盾/,reading:/安排选读|(?:拟|写|出).{0,4}(?:阅读|对读)问题|两本书对读/,
  };
  return tasks(guide).find(t=>patterns[t]?.test(command));
}
export type Line={role:string;title:string;text:string;url:string;allowed:boolean;draft?:boolean;group:string};
export function selectLines(rows:Line[],current:number[],index:number){
  const group=rows[index-1].group;
  if(!rows[index-1].allowed)return current;
  if(group&&rows.filter(r=>r.group===group&&r.allowed).length!==3)return current;
  const ids=group?rows.flatMap((r,i)=>r.group===group&&r.allowed?[i+1]:[]):[index];
  const next=current.includes(index)?current.filter(i=>!ids.includes(i)):[...current,...ids].sort((a,b)=>a-b);
  return next.length>16?current:next;
}
export function taskHints(task:Task,hints:Hint[]=[]){
  return hints.filter(h=>h.kind!=="goal"||task==="prose"||
    (task==="reading"&&!/^(?:起草一条|写一句)/.test(h.value)));
}
export function initialLines(rows:Line[],task?:Task){
  const ids:number[]=[];
  const values:string[]=[];
  const order=Array.from(rows.entries());
  if(task==="reading"){
    const priority=(role:string)=>role==="goal"?0:role==="candidate"?1:2;
    order.sort((a,b)=>priority(a[1].role)-priority(b[1].role));
  }
  for(const [i,r] of order){
    if(!r.allowed||r.draft||r.group||ids.length>=10)continue;
    const value=r.title+"｜"+r.text;
    if(new TextEncoder().encode(JSON.stringify([...values,value])).length>=2000)continue;
    ids.push(i+1);values.push(value);
  }
  return ids.sort((a,b)=>a-b);
}

type PageLabel={pdf_page:number;labels:string[];page_type:string};
export function firstPageMismatch(pages:PageLabel[],segments:{start:number;end:number}[]){
  const seen=new Map<string,number>();
  const starts=new Set(segments.map(s=>s.start));
  let previous:{page:number;offset:number}|undefined;
  for(const row of pages){
    const page=row.pdf_page;
    if(starts.has(page)){previous=undefined;seen.clear();}
    const label=row.labels[0]?.trim()||"";
    if(row.page_type==="blank"){previous=undefined;continue;}
    if(!label){
      if(row.page_type==="body")return {page,detail:"正文没有印刷页码，请对照原页。"};
      previous=undefined;continue;
    }
    const key=label.toLocaleLowerCase();
    if(seen.has(key))return {page,detail:"与 PDF 第 "+seen.get(key)+" 页的印刷页码重复。"};
    seen.set(key,page);
    if(!/^\d{1,6}$/.test(label)){previous=undefined;continue;}
    const offset=Number(label)-page;
    if(previous&&previous.page===page-1&&offset!==previous.offset)
      return {page,detail:"印刷页码为 "+label+"，按上一页应为 "+(previous.offset+page)+"。请核对分段。"};
    previous={offset,page};
  }
}

// The server decides readiness. Suggest a single next step using only this page's public rows.
export function missingEvidence(task:Task,rows:Line[],section:string,namedPair=false){
  const publicRows=rows.filter(r=>r.allowed&&!r.draft);
  const has=(...roles:string[])=>publicRows.some(r=>roles.includes(r.role));
  if(namedPair)return "请核对两部作品的书名和版本，或从“更多”里手动选材。";
  if(task==="structure")return "请打开原页，逐行对照目录标题和页码。";
  if(task==="attribution")return "请打开原页，先看引号前后的说话人和出处。";
  if(task==="edition"){
    if(!has("incoming"))return "请先填本版书名和版次，再找馆藏版本比较。";
    if(!has("edition"))return "还缺对照版本。请核对书名或其他译名，再查看馆藏。";
    return "请核对两版的出版社、版次和出版年份。";
  }
  if(task==="identity")return has("person")?"请补充扉页上的署名，保留“著”“译”等分工。":"请按书上原样填写署名，例如“李明 译”。";
  if(task==="taxonomy")return has("candidate")?"已有分类可供比较。请补一条公开说明，或引用讨论这一主题的原文。":"请在“检索词”里填一个馆内主题、学科或理论名称。";
  if(task==="relation")return section==="timeline"?"请补充事件时间，再核对来源中的年代。":"请选出双方，再查谁在哪篇文献里回应了谁。";
  if(task==="reading"){
    if(has("candidate"))return "请补充一个阅读问题，说明想比较什么。";
    return section==="issue"?"请先在本期选材中加入作品，再拟阅读问题。":"请加入对读材料，或选“名称”查找作品。";
  }
  if(task==="prose"){
    if(section==="media")return "请补充图注，写明画面内容和来源。";
    return has("description","role","caption","relation","passage","candidate")?"请在“目标”里写明想介绍什么。":"请在“公开说明”里补一条有出处的事实。";
  }
  if(section==="publication"&&!rows.length)return "请打开一条待发布记录，再对照书目信息和发布要求。";
  return "请补充同一件事的两处说法，例如两条不同的初版年份。";
}

export function selectionProblem(task:Task,rows:Line[],ids:number[]){
  const selected=ids.map(id=>rows[id-1]);
  if(selected.some(r=>!r?.allowed))return "所选资料已变化，请重新选材。";
  const has=(...kinds:string[])=>selected.some(r=>kinds.includes(r.role));
  if(new TextEncoder().encode(JSON.stringify(selected.map(r=>r.title+"｜"+r.text))).length>=2220)
    return "所选文字太长，请少选几行。";
  if(task==="attribution"&&selected.filter(r=>r.role==="passage").length!==1)
    return "请选一段原文。前后文会一起选中。";
  if(ids.length<2)return "至少选两行资料，才能互相核对。";
  if(task==="edition"&&(!has("edition")||!has("incoming")))return "本版和对照版本各选一行。";
  if(task==="identity"&&!has("role","line")&&selected.filter(r=>r.role==="person").length<2)return "请补充一条署名，或选两条人物记录。";
  if(task==="structure"&&!has("heading"))return "请选择目录中的标题。";
  if(task==="taxonomy"&&(!has("candidate")||!has("description","passage","caption","relation","line","role","heading")))
    return "请选择一个分类和一条独立依据。";
  if(task==="reading"){
    if(!has("candidate"))return "请先选择一项材料。";
    if(rows.some((r,i)=>r.draft&&r.allowed&&!ids.includes(i+1)))return "请勾选本次问题，或另填一个可公开的问题。";
    const titles=selected.filter(r=>r.role==="candidate").map(r=>r.text.split(" · ")[0].trim().toLowerCase());
    const compare=(r:Line)=>r.allowed&&r.role==="goal"&&/对读|比较两/.test(r.text);
    if(rows.some(compare)&&!selected.some(compare))return "请勾选对读问题，或先移除这条要求。";
    if((titles.length>1||selected.some(compare))&&new Set(titles).size<2)
      return "对读要选两部不同的作品。同一部书请用版本比较。";
  }
  if(task==="relation"&&!has("year")&&(!has("passage","relation")||
    selected.filter(r=>["name","candidate","person"].includes(r.role)).length<2))return "请选出双方和出处。";
  if(task==="prose"&&!has("description","passage","caption","relation","role","candidate"))
    return "请选一条能支持短稿的资料。";
  if(task==="consistency"&&new Set(selected.map(r=>r.text)).size<2)return "请选两条内容不同的记录。";
  return "";
}

export function firstMissingSource(blocks:{id?:string;type:string;text:string;style?:string;references?:unknown[];source_status?:string}[]){
  const index=blocks.findIndex(block=>block.id&&(
    block.source_status==="unavailable"||
    (block.type==="analysis"&&block.style!=="heading"&&block.text.trim()&&!block.references?.length)));
  if(index<0)return;
  return {block_id:blocks[index].id,detail:blocks[index].source_status==="unavailable"?
    `第 ${index+1} 段的来源已失效，请重新选择。`:`第 ${index+1} 段还没有依据，请先选材。`};
}
