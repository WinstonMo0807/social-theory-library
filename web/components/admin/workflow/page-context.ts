import type {GuideContext,Task,Hint} from "./guide-context";
import type {RefItem} from "./intelligent-materials";

type Field="question"|"scope"|"definition"|"identity"|"dates"|"stage"|"description"|"argument"|"edition";
export type DraftFact={field:Field;value:string;partial?:boolean};
export type PageDraft={current?:RefItem & {version?:string};tab:string;dirty:boolean;facts:DraftFact[];selected:RefItem[]};
const usages:Record<Field,Task[]>={
  question:["reading","taxonomy","relation","prose","consistency"],
  scope:["reading","taxonomy","relation","prose","consistency"],
  definition:["taxonomy","relation","prose","consistency","attribution"],
  identity:["identity","prose","relation","consistency"],dates:["identity","relation","consistency","prose"],
  stage:["reading","consistency"],description:["identity","taxonomy","relation","prose","reading","consistency"],
  argument:["reading","consistency","prose"],edition:["edition","consistency"],
};
function text(v:unknown){return typeof v==="string"||typeof v==="number"?String(v).replace(/\s+/gu," ").trim():"";}
function fact(field:Field,v:unknown):DraftFact|undefined{
  const s=text(v);
  if(!s)return;
  const chars=Array.from(s);
  return {field,value:chars.slice(0,80).join(""),...(chars.length>80?{partial:true}:{})};
}
// Read typed form values only. No DOM capture, free-form notes, clipboard or full manuscript.
export function pageDraft(section:string,tab:string,row:Record<string,unknown>,dirty:boolean,selected:RefItem[]=[]):PageDraft{
  const facts:DraftFact[]=[];
  function add(field:Field,v:unknown){
    const f=fact(field,v);
    if(f&&!facts.some(t=>t.value===f.value)&&facts.length<6)facts.push(f);
  }
  if(section==="scholar"){
    add("identity",row.originalName);
    add("dates",[row.birthYear&&"生于"+row.birthYear,row.deathYear&&"卒于"+row.deathYear].filter(Boolean).join("，"));
  }else if(section==="reading_path"){
    add("question",row.learning_goal);
    add("scope",row.prerequisite);
    add("stage",row.activeStage);
    add("description",row.introduction);
  }else if(section==="issue"){
    add("argument",row.introduction);
  }else if(["work","bibliography","file"].includes(section)){
    add("edition",[row.version_label,row.publisher,row.publication_year,row.isbn13||row.isbn,row.doi].map(text).filter(Boolean).join(" · "));
  }else{
    add("question",row.question||row.research_question||row.core_questions);
    add("definition",row.definition||row.summary);
    add("scope",row.scope||row.boundary);
    if(section==="node")add("description",row.basic_propositions);
  }
  if(["topic","node","scholar","discipline","subdiscipline"].includes(section))add("description",row.description);
  return {tab,dirty,facts,selected};
}
export function pathDraft(stages:{name:string;items:{work?:string|null;node?:string|null}[]}[],active:number){
  const selected:RefItem[]=[];
  for(const stage of stages)for(const item of stage.items){
    const id=item.work||item.node,kind=item.work?"work":"node";
    if(id&&!selected.some(r=>r.id===id&&r.kind===kind))selected.push({kind,id});
  }
  return {selected,activeStage:stages[active]?.name||""};
}
export function comparisonFocus(command:string){
  if(!command.includes("对读")||command.match(/《[^《》\n]+》/gu)?.length!==2)return "";
  const rest=command.slice(command.lastIndexOf("》")+1).replace(/^[，,。；：:、\s]+/u,"").trim();
  return rest.length>=3?rest:"";
}
export function relevantDraft(context:GuideContext,task:Task,instruction:string,extra:Hint[]){
  const facts=context.pageDraft?.facts.filter(f=>usages[f.field].includes(task))||[];
  const override=task==="reading"&&extra.some(h=>h.kind==="goal");
  const q=task==="reading"&&fact("question",comparisonFocus(instruction));
  const active=facts.filter(f=>f.field!=="question"||(!q&&!override));
  if(!override&&q)active.unshift(q);
  return active.slice(0,6);
}
export function selectedRefs(context:GuideContext){
  return [...(context.refs||[]),...(context.pageDraft?.selected||[])].filter((r,i,list)=>
    list.findIndex(v=>v.kind===r.kind&&v.id===r.id&&v.edition_id===r.edition_id)===i);
}
