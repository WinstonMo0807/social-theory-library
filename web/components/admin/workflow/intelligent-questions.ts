import type {GuideContext} from "./guide-context";
import type {RefItem} from "./intelligent-materials";
import {selectedRefs} from "./page-context";

export function wantsAnswer(raw:string, isBook:boolean){
  const q=raw.trim();
  if(!q||/对读《|两本书对读|安排选读|比较版本|核对署名|核对目录|核对分类|核对关系|核对整本书|发布质检|查找相关作品|比较争议|^写.{0,4}(导语|导读|图注)|^起草短文/.test(q))return false;
  if(/生卒|生年|卒年|出生|去世|逝世|生平|传记|经历|人物介绍|个人简介|代表作|学术贡献|发展|沿革|演变|源流|脉络|我填|我改|刚填|刚写|还缺|我在|哪里|在哪|怎么做|接下来|下一步|怎么填|当前页|这页|什么|几时|哪年|何时|是谁|怎么|为什么|[？?]|^介绍|^讲讲|^说说|^那.{0,12}呢/.test(q))return true;
  if(/上一页|上次|上一个|刚才|反证|反例|举个例子|如何|怎样|能否|查证|补证|原文|比较|区别|差异|分析|解释|接着|对比|批评|师承|继承|看法|证据|建议|选中|来源|依据/.test(q))return true;
  if(isBook)return false;
  return /简介|关系|著作|有哪些|如何|出生|年表|阶段|定义|适用范围|解释|说一下|介绍|梳理|说一说|谈谈|概述|简述|^他|^她/.test(q);
}

export function adviceFor(guide?:GuideContext){
  if(!guide)return "";
  const {section,pageDraft:frame,scholar}=guide;
  if(section==="scholar"){
    const b=String(scholar?.birthYear??"").trim(),d=String(scholar?.deathYear??"").trim();
    if(b&&d&&Number(b)>Number(d))return "出生年晚于逝世年。请先核对这两个年份。";
    if(scholar&&!b)return "出生年还没填。可以直接问“这位学者的生卒年？”";
    if(scholar&&b&&!d)return "已填出生年。逝世年没有可靠出处时可以留空。";
    if(frame?.dirty)return "已带入当前表单。可以问“我刚填了什么？”或核对学者生平。";
  }
  if(section==="issue"&&frame?.dirty&&frame.facts.some(f=>f.field==="argument"&&/转引|转述/.test(f.value)))
    return "导言中有转引。请保留转引出处，找到原文后再核对说话者。";
  if(["work","bibliography"].includes(section)&&frame?.facts.some(f=>f.field==="edition"&&/次印刷|次印|印次/.test(f.value)))
    return "这栏提到了印次。请对照版权页核对版次。";
  if(section==="topic"&&frame?.dirty){
    if(!frame.facts.some(f=>f.field==="scope"))return "已有修改。请检查主题说明有没有写清收录范围和例外。";
    return "已带入主题范围。可以查找一部容易误收的作品来核对。";
  }
  if(section==="timeline")return "先核对事件和年份，再问哪些变化足以划分阶段。";
  if(section==="issue"&&frame?.dirty)return "可以先核对导语中的引文，再看选材能否支持你的判断。";
  if(section==="node"){
    if(frame?.facts.some(f=>/继承|师承|影响了|创立/.test(f.value)))return "这段话涉及学术关系。先查看双方原文，确认谁回应了谁。";
    if(frame?.dirty&&!frame.facts.some(f=>f.field==="definition"))return "请先写清概念的含义，再梳理发展过程。";
    return "可以问“这个流派如何发展？”，按馆内年表核对。";
  }
  if(section==="reading_path"&&frame?.dirty){
    const n=selectedRefs(guide).length;
    if(!frame.facts.some(f=>f.field==="question"))return "先写下希望读者比较的问题。";
    if(n<2)return "已有阅读问题。要对读，还需要选两部不同的作品。";
    return "已选 "+n+" 项。请看每项材料能否回答当前问题。";
  }
  return "";
}

export function questionContext(guide?:GuideContext,object?:RefItem){
  const current=guide?.pageDraft?.current||guide?.object||object;
  const section=guide?.section||current?.kind||"materials";
  const draft=guide?.pageDraft;
  const total=guide?.batchSelection?.length||(guide?selectedRefs(guide).length:0);
  const name=guide?.scholar?.name||guide?.hints?.find(h=>h.kind==="name")?.value;
  const formName=draft&&["node","scholar"].includes(section)&&name&&Array.from(name.trim()).length<=80?name.trim():undefined;
  const tab=draft&&/^[A-Za-z0-9_-]{1,64}$/.test(draft.tab)?draft.tab:undefined;
  const picks=guide?.batchSelection?.length?guide.batchSelection:(guide?selectedRefs(guide):[]);
  const selected=picks.length===2?picks.map(({kind,id,edition_id})=>({kind,id,edition_id})):undefined;
  return {section,explore:true,selected,form_name:formName||undefined,object:current?{kind:current.kind,id:current.id,edition_id:current.edition_id}:undefined,
    frame:draft||total?{section,tab,dirty:draft?.dirty||false,facts:draft?.facts||[],total}:undefined};
}

// Only attach a draft to the question's record or to the two sources selected in this editor.
export function mayAdopt(page:ReturnType<typeof questionContext>,items:RefItem[]){
  const same=(a:RefItem,b:RefItem)=>a.kind===b.kind&&a.id===b.id&&(a.edition_id||"")===(b.edition_id||"");
  const here=page.object;
  if(!here||!items.length)return false;
  if(items.some(r=>same(here,r)))return true;
  return ["reading_path","issue"].includes(page.section)&&page.selected?.length===2&&items.length===2&&
    page.selected.every(sel=>items.some(r=>same(sel,r)));
}

export function suggestedQuestion(guide?:GuideContext){
  if(!guide)return;
  const section=guide.section;
  if(guide.prefer==="relation"||guide.pageDraft?.tab==="relations")
    return guide.refs?.length===2?"这两项的关系有原文依据吗？":"这个条目有哪些已经登记的学术关系？";
  if(section==="work")return "怎样为这本书写一段内容提要？";
  if(section==="scholar")return "介绍一下这位学者的生平";
  if(section==="topic")return "这个主题应当纳入和排除哪些材料？";
  if(section==="node")return "这个流派如何发展？";
  if(section==="timeline")return "怎样判断哪些事件足以划分发展阶段？";
  if(section==="reading_path")return selectedRefs(guide).length===2?"选中的这两项怎样对读？":"如何为这条阅读路径安排先后次序？";
  if(section==="issue")return "如何为这期策划写一段导语？";
}

export function answerPrompt(section?:string){
  if(section==="work")return "问版本差异，或起草内容提要…";
  if(section==="scholar")return "问生卒年、生平或代表作…";
  if(section==="node")return "问这条理论的定义或发展…";
  if(section==="topic")return "问收录标准、哪些情况应排除…";
  if(section==="reading_path")return "问这两本书该怎样对读…";
  if(section==="issue")return "问如何组织导语和选材…";
  return "直接提问，或说说想核对什么…";
}

const actions=["compare","verify","counter","search","answer","insert","undo","online"] as const;
export type Activity=typeof actions[number];
type Trail={activity?:Activity[];prior?:string;page?:RefItem;previous?:RefItem;pair?:RefItem[];focus?:string;keep_local?:boolean;at:number};
export type Continuation=Pick<Trail,"previous"|"pair"|"focus"|"keep_local"|"prior">;
const storageKey=(owner:string)=>"stl:dialog:"+owner;
const equal=(a?:RefItem,b?:RefItem)=>a?.kind===b?.kind&&a?.id===b?.id&&a?.edition_id===b?.edition_id;
function ref(item?:RefItem):RefItem|undefined{
  if(!item||!["work","node","topic","scholar","reading_path","issue","discipline","subdiscipline"].includes(item.kind)||
    !/^[a-f0-9-]{36}$/i.test(item.id))return;
  return {kind:item.kind,id:item.id,edition_id:item.kind==="work"&&/^[a-f0-9-]{36}$/i.test(item.edition_id||"")?item.edition_id:undefined};
}
export function forget(owner:string){
  try{sessionStorage.removeItem(storageKey(owner));}catch{}
}
export function remember(owner:string,current?:RefItem,answer?:{prompt_ref?:string;context?:RefItem[];subject?:RefItem;focus?:string;keep_local?:boolean}):Trail{
  const now=Date.now();
  const trail:Trail={at:now};
  try{
    const saved=JSON.parse(sessionStorage.getItem(storageKey(owner))||"null");
    if(saved&&Number.isSafeInteger(saved.at)&&saved.at<=now&&now-saved.at<90*60000){
      if(Array.isArray(saved.activity))trail.activity=saved.activity.filter((v:Activity)=>actions.includes(v)).slice(-4);
      trail.keep_local=saved.keep_local===true;
      if(typeof saved.prior==="string"&&/^[a-f0-9]{64}$/.test(saved.prior))trail.prior=saved.prior;
      trail.page=ref(saved.page);trail.previous=ref(saved.previous);
      if(Array.isArray(saved.pair))trail.pair=saved.pair.slice(0,2).map(ref).filter(Boolean);
      if(["compare","lineage","counter","scope","method","verify"].includes(saved.focus))trail.focus=saved.focus;
    }
    const page=ref(current);
    if(page&&!equal(page,trail.page)){
      trail.previous=trail.page||trail.pair?.find(r=>!equal(r,page));
      trail.page=page;
    }
    if(answer){
      trail.pair=(answer.context||[answer.subject]).slice(0,2).map(ref).filter((r):r is RefItem=>!!r);
      trail.focus=answer.focus;
      trail.prior=answer.keep_local?undefined:answer.prompt_ref;
      trail.keep_local=answer.keep_local===true;
    }
    sessionStorage.setItem(storageKey(owner),JSON.stringify(trail));
  }catch{/* A blocked storage area leaves in-page questions available. */}
  return trail;
}

export function recordActivity(owner:string,current:RefItem|undefined,action:Activity){
  if(!actions.includes(action))return;
  const trail=remember(owner,current);
  const activity=[...(trail.activity||[]).filter(v=>v!==action),action].slice(-4);
  try{sessionStorage.setItem(storageKey(owner),JSON.stringify({...trail,activity}));}catch{/* Private browsing. */}
}

export function continuation(owner:string,current:RefItem|undefined,q:string):Continuation{
  const trail=remember(owner,current);
  const relates=/^(?:请问|那么|那)?(?:他|她|这位学者)(?:与|和|跟|属于)(?:这|本页|当前|该)/.test(q);
  const previous=/上一页|刚才那|上一个/.test(q)||relates?trail.previous:undefined;
  const resume=/刚才|继续|接着|展开|详细说|上次|两者|双方|^那|(?:证据|原文|反例|出处|方法|页码|依据|反证|局限|适用条件)呢|^再/.test(q);
  const keep_local=trail.keep_local&&!!(previous||resume||/^(?:他|她|它|生卒年|介绍一下生平|有哪些代表作)/.test(q));
  if(!resume||previous||/本页|当前|这条记录|选中|勾选/.test(q))return {previous,keep_local};
  return {previous,keep_local,pair:trail.pair?.length?trail.pair:undefined,focus:trail.focus,prior:keep_local?undefined:trail.prior};
}
