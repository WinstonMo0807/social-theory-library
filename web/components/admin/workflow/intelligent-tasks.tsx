"use client";

import {useEffect, useRef, useState} from "react";
import {subscribeToSessionChanges} from "@/lib/api";
import {post} from "./intelligent-client";
import {labels} from "./intelligent-state";
import {References} from "./intelligent-references";
import {IntelligentGuide} from "./intelligent-guide";
import {pageDraft,selectedRefs} from "./page-context";
import type {GuideContext} from "./guide-context";
import type {RefItem} from "./intelligent-materials";
import css from "./intelligent-desk.module.css";

import type {Check,Request} from "./citation-check";
export type CitationInput={action:"citations";object:RefItem;version:string;citations:Request[]};
type Brief={id:string;parent:string;operation:string;goal:string;section:string;time:string;done:number;total:number;disputed:number};
type RecordItem=RefItem&{reason?:string;optional?:boolean;fields?:string[];unavailable?:boolean;can_compare?:boolean;index:number;changed:boolean;label:string;verdict?:string;comment?:string;version:string};
type Patch={id:string;edition_id:string;label:string;title:string;before:string;after:string;version:string};
type SourceProof={key?:string;title?:string;url?:string;excerpt?:string;partial?:boolean;before?:string;after?:string;page?:number;
  judgment?:{stance:string;comment:string}};
type Step=Brief&{batch?:{size:number;clear:number;urgent:number;optional:number;unavailable:number};criteria:string;skills:{label:string;rule:string;steps:string[]}[];records:RecordItem[];offset:number;
  searches:{query:string;method:string;count:number;notes:string[]}[];evidenceCount:number;evidence:(SourceProof&{id:string;page_start:number;start:number;end:number;recheck?:boolean})[];
  patches:Patch[];confirmation:string;phase?:string;branched:boolean;next:number|null};
type Summary={
  coverage:{query:string;catalog:number|null;books:number|null;text:number|null;limited:boolean;outdated:number;
    leads:{key:string;label:string;url:string;page:number;added:boolean}[]}[];
  aliases:string[];related:{id:string;label:string;version:string;via:string}[];
  projects:{issue__project__title:string;linked_work_id:string}[];
  relations:{left:{label:string};right:{label:string};relation:string;direction:string;proof?:SourceProof;missing?:boolean}[];
  route:(Omit<RefItem,"kind">&{why:string;label:string;index:number})[];
  prior:{index:number;comment:string;step:string}[];
};
type Comparison={total:number;rows:{field:string;current:string;reason:string;review:boolean;
  options:{value:string;label:string;page?:number}[]}[]};
type Response=Partial<Check>&{comparison?:Comparison;summary?:Summary;step?:Step;history?:Brief[];hits?:{url?:string;page?:number;text?:string;title?:string}[]};
const state:Record<string,string>={confirmed:"已核对",disputed:"待商榷",pending:"待处理"};
const steps:Record<string,string>={batch_review:"批量核对",save_task_checkpoint:"开始",fork:"分支",review_record:"人工核对",add_records:"加入材料",
  preview_batch_changes:"已预览",commit_changes:"已保存草稿",verify_changes:"已回读",rollback_changes:"已撤销",
  audit_collection:"查缺",add_discovery:"加入线索",review_source:"判断依据",order_route:"调整选读顺序",search_collection:"查书",search_passages:"查原文",save_evidence:"留存出处"};

const stances:Record<string,string>={supports:"支持",limits:"有保留",unclear:"证据不足"};

function SourceReview({proof,save}:{proof:SourceProof;save?:(stance:string,comment:string)=>void}){
  const [stance,setStance]=useState(proof.judgment?.stance||"unclear");
  const [comment,write]=useState(proof.judgment?.comment||"");
  if(!proof.key||!proof.url?.startsWith("/reader/"))return null;
  return <details data-disclosure="collection" className={css.evidence}>
    <summary>《{proof.title}》 · PDF 第 {proof.page} 页{proof.judgment?" · "+stances[proof.judgment.stance]:""}</summary>
    <div><small>{proof.before}</small><b>{proof.excerpt}</b><small>{proof.partial?"…":proof.after}</small></div>
    <a target="_blank" rel="noreferrer" href={proof.url}>回到原页</a>
    {proof.judgment&&<p>你的判断 · {proof.judgment.comment}</p>}
    {save&&<>
      <select data-stl-select aria-label="这段原文能否支持判断" value={stance} onChange={e=>setStance(e.target.value)}>
        {Object.entries(stances).map(([value,label])=><option key={value} value={value}>{label}</option>)}
      </select>
      <textarea aria-label="这段原文的依据或局限" placeholder="这段话能说明什么？有哪些限制？" value={comment} maxLength={400} onChange={e=>write(e.target.value)}/>
      <button type="button" disabled={!comment.trim()} onClick={()=>save(stance,comment)}>只记在本任务里</button>
    </>}
  </details>;
}

export function IntelligentTasks({owner,context,initial,close,disabled,citation,batchStep,resumeTasks,onDraftChange}:{onDraftChange:(ids:string[])=>void;batchStep?:string;resumeTasks?:boolean;owner:string;citation?:CitationInput;context?:GuideContext;initial:string;close:()=>void;disabled?:boolean}){
  const current=context?.pageDraft?.current||context?.object;
  const refs=[...(current?[current]:[]),...(context?selectedRefs(context):[])].filter((r,i,arr)=>arr.findIndex(o=>o.id===r.id&&o.kind===r.kind&&o.edition_id===r.edition_id)===i);
  const [goal,setGoal]=useState(initial||(context?.batchSelection?.length?"整理选中的馆藏":"")),[criteria,setCriteria]=useState(""),[query,setQuery]=useState("");
  const [step,setStep]=useState<Step>(),[history,setHistory]=useState<Brief[]>(),[page,setPage]=useState(0);
  const [heads,setHeads]=useState(true);
  const [summary,setSummary]=useState<Summary>(),[usingRoute,setRoute]=useState(false);
  const [proof,setProof]=useState<Check>();
  const [comparison,compare]=useState<Comparison>();
  const [hits,setHits]=useState<Response["hits"]>(),[notice,say]=useState(""),[busy,setBusy]=useState(false);
  const [detail,open]=useState(-1),[note,write]=useState(""),[field,setField]=useState("publication_place"),[value,setValue]=useState("");
  const [checked,choose]=useState<number[]>([]),[approve,setApprove]=useState(false);
  const active=useRef<AbortController|null>(null),retry=useRef({key:"",id:""});
  useEffect(()=>{
    const off=subscribeToSessionChanges(()=>{active.current?.abort();setSummary(undefined);setStep(undefined);setHistory(undefined);setProof(undefined);close();});
    return ()=>{off();active.current?.abort();active.current=null;};
  },[close]);
  async function run(tool:string,args:Record<string,unknown>={}){
    if(active.current||disabled)return;
    const controller=new AbortController();active.current=controller;
    setBusy(true);say("");
    const payload={tool,step:step?.id,offset:step?.offset||0,...args};
    const key=JSON.stringify(payload);
    if(retry.current.key!==key)retry.current={key,id:crypto.randomUUID()};
    try{
      const data=await post<Response>(owner,{...payload,request_id:retry.current.id},controller.signal,true);
      if(controller.signal.aborted)return;
      if(data.comparison){
        compare(data.comparison);
      }else if(data.results&&data.fingerprint){
        setProof({results:data.results,fingerprint:data.fingerprint});
      }else if(data.step){
        setProof(undefined);compare(undefined);
        setSummary(data.summary);setStep(data.step);setHistory(undefined);setHits(data.hits);open(-1);write("");choose([]);setApprove(false);
        if(tool==="resume"||tool==="fork"||tool==="continue_batch"){setCriteria(data.step.criteria);setGoal(data.step.goal);}
        if(tool==="commit_changes"||tool==="rollback_changes"){
          onDraftChange(data.step.patches.map(p=>p.edition_id));
          say("已回读草稿。请刷新对应书目后再编辑。");
        }
        if(tool==="review_source")say("判断已保存，可在原文旁查看。");
        if(tool==="add_discovery")say("已把这个版本加入待处理清单。");
        if(tool==="order_route")say("已保存选读顺序。");
        if(tool==="verify_changes")say("回读结果和记录一致。");
      }else if(data.history){setHeads(!!args.heads);setSummary(undefined);setProof(undefined);setHistory(data.history);setPage(Number(args.offset||0));}
      retry.current={key:"",id:""};
    }catch(e){
      if(!controller.signal.aborted)say(e instanceof Error?e.message:"未收到结果。请先查看任务记录，再重试。");
    }finally{if(active.current===controller){active.current=null;setBusy(false);}}
  }
  const load=useRef(run);
  useEffect(()=>{load.current=run;});
  useEffect(()=>{
    if(disabled)return;
    if(batchStep)void load.current("continue_batch",{step:batchStep});
    else if(resumeTasks)void load.current("history",{heads:true,offset:0});
  },[batchStep,resumeTasks,disabled]);
  const publication=context?.publication_id?{publication:context.publication_id,publication_version:context.version}:{};
  const count=refs.length+(context?.publication_id?1:0);
  const attachable=count>0&&count<=60&&(
    refs.some(r=>!step?.records.some(o=>o.id===r.id&&o.kind===r.kind&&o.edition_id===r.edition_id))||
    (context?.publication_id&&!step?.records.some(o=>o.edition_id===context.publication_id)));
  const fields=<>
    <input aria-label="整理目标" placeholder="这次要整理什么？" maxLength={240} value={goal} onChange={e=>setGoal(e.target.value)}/>
    <textarea aria-label="核对标准" placeholder="按什么标准区分？（选填）" maxLength={400} value={criteria} onChange={e=>setCriteria(e.target.value)}/>
  </>;
  const resume=(id:string,offset=0)=>void run("resume",{step:id,offset});
  const review=(r:RecordItem,verdict:string)=>void run("review_record",{index:r.index,verdict,comment:note});
  const lock=!!context?.pageDraft?.dirty&&context.pageDraft.tab!=="manual";
  if(usingRoute&&summary?.route.length&&step){
    return <IntelligentGuide owner={owner} disabled={disabled} close={()=>setRoute(false)}
      context={{section:"materials",prefer:"reading",scope:step.id,
        refs:summary.route.map(r=>({kind:"work",id:r.id,...(r.edition_id?{edition_id:r.edition_id}:{})})),
        pageDraft:pageDraft("reading_path","task",{learning_goal:step.goal,prerequisite:step.criteria},false)}}/>;
  }
  const source=(proof:SourceProof)=><SourceReview key={step?.id+":"+proof.key} proof={proof} save={step?.branched?undefined:
    (stance,comment)=>void run("review_source",{source_key:proof.key,stance,comment})}/>;
  const audit=(term:string)=>void run("audit_collection",{query:term});
  const options=step&&<>
      <button type="button" onClick={()=>summary?setSummary(undefined):void run("summarize")}>{summary?"收起整理结果":"查看覆盖范围和关联"}</button>
      {summary&&<article>
        <small>只看最近八个检索词。每个词最多列六部书和六条原文，没找到时可换个译名再查。</small>
        {!summary.coverage.length&&<p>还没有检索记录。</p>}
        {summary.coverage.map(c=><div key={c.query}>
          <p><b>{c.query}</b> · {c.books!==null?"书目 "+c.books:c.catalog===null?"馆藏未查":"馆藏 "+c.catalog+" 项"} · 原文 {c.text??"未查"}
            {c.limited?"，原文检索受限":c.books===0&&c.text===0?"，可以换个译名试试":""}</p>
          {c.outdated>0&&<small>有 {c.outdated} 条原文需要重查。</small>}
          {c.leads.map(h=><div className={css.comparison} key={h.key}>
            <small>只在这次原文结果中找到</small><br/>
            <a href={h.url} target="_blank" rel="noreferrer">《{h.label}》 · PDF 第 {h.page} 页</a>
            {h.added?<small>　已加入</small>:!step.branched&&<button type="button" onClick={()=>void run("add_discovery",{source_key:h.key})}>加入这个版本</button>}
          </div>)}
          {!step.branched&&(c.limited||c.outdated>0||c.text===null||c.catalog===null)&&<button type="button" onClick={()=>audit(c.query)}>再查书目和原文</button>}
        </div>)}
        {!step.branched&&!!summary.aliases.length&&<div className={css.actions}><small>还可以查</small>
          {summary.aliases.map(name=><button key={name} type="button" onClick={()=>audit(name)}>{name}</button>)}</div>}
        {!!summary.related.length&&<details data-disclosure="collection"><summary>还有 {summary.related.length} 部关联作品未选</summary>
          {summary.related.map(r=><div key={r.id}><p>《{r.label}》 · 馆内关联“{r.via}”</p>
            {!step.branched&&<button type="button" onClick={()=>void run("add_records",{records:[{kind:"work",id:r.id,version:r.version}]})}>加入这部作品</button>}</div>)}
        </details>}
        {summary.projects.map((p,i)=><p key={i}>《{step.records.find(r=>r.id===p.linked_work_id)?.label}》也被选入了“{p.issue__project__title}”。</p>)}
        {summary.relations.map((r,i)=><div key={i}>
          <p>馆内记录 · {r.left.label}{r.direction==="directed"?" → ":" 与 "}{r.right.label} · {r.relation||"关系待核对"}</p>
          {r.proof?source(r.proof):<small>{r.missing?"原文或版本已变，请重新核对。":"尚未关联原文。"}</small>}
        </div>)}
        {summary.prior.map(p=><p key={p.index}>{step.records.find(r=>r.index===p.index)?.label} · 你在同一标准下曾记下“{p.comment}”。
          <button type="button" onClick={()=>resume(p.step)}>查看当时的判断</button></p>)}
        {!summary.route.length?<p>给作品记下判断后，可以在这里整理选读顺序。</p>:<>
          <strong>选读草案</strong><br/><small>本组最多列八部已核对的作品。</small>
          {summary.route.map((r,i)=><p key={r.index}>{i+1}.《{r.label}》　{r.why}
            {!step.branched&&i>0&&<button type="button" aria-label={"提前阅读"+r.label} onClick={()=>{
              const order=summary.route.map(t=>t.index);
              [order[i-1],order[i]]=[order[i],order[i-1]];
              void run("order_route",{order});
            }}>上移</button>}</p>)}
          <button type="button" onClick={()=>setRoute(true)}>带入材料和目标，安排选读</button>
        </>}
      </article>}
      <details data-disclosure="collection"><summary>核对依据与历史</summary>
        {step.skills.map(s=><div key={s.label}><b>{s.label}</b>　{s.rule}{s.steps.map(t=><p key={t}>{t}</p>)}</div>)}
        {step.parent&&<button type="button" onClick={()=>resume(step.parent)}>查看上一步</button>}
        <small>已保留 {step.evidenceCount} 条出处。只显示最近六次检索，未命中不代表缺藏。</small>
        {step.evidence.map((e,i)=><div key={i}>{e.recheck?<p>第 {e.page_start} 页 · 原文或任务已变，请重新核对。</p>:
          <>{source({...e,page:e.page_start})}<small>第 {e.start+1} 至 {e.end} 字</small></>}</div>)}
        {step.searches.map((s,i)=><p key={i}>{steps[s.method]} · {s.query} · 本次返回 {s.count} 项 {s.notes.join(" ")}</p>)}
      </details>
      <details key={step.id} data-disclosure="collection"><summary>另开分支</summary>{fields}<p>改变目标或标准后，原判断需要重新核对。</p>
        <button type="button" disabled={!goal.trim()} onClick={()=>void run("fork",{goal,criteria})}>从这一步另存</button></details>
      {!step.branched&&<>
        {citation&&<details data-disclosure="collection"><summary>核对本页引文并保存出处</summary>
          <p>检查前八处引文，跳过转引和不完整的句子。只保存定位信息。</p>
          <button type="button" onClick={()=>void run("verify_citation",{citation})}>查看出处</button>
          {proof?.results.map((r,i)=><p key={i}>{r.state==="found"?"《"+citation.citations[i].title+"》 · PDF 第 "+r.source.page_start+" 页 · "+r.source.text:"未定位，请先核对原句和版本。"}</p>)}
          {proof?.results.length&&proof.results.every(r=>r.state==="found")?
            <button type="button" onClick={()=>void run("save_evidence",{citation:{...citation,fingerprint:proof.fingerprint}})}>保留这些出处</button>:null}
        </details>}
        {attachable&&<button type="button" onClick={()=>void run("add_records",{records:refs,...publication})}>加入当前材料 · {count} 项</button>}
        <input aria-label="馆内检索词" placeholder="书名、学者、概念或原话" maxLength={80} value={query} onChange={e=>setQuery(e.target.value)}/>
        <div className={css.actions}>
          <button type="button" disabled={query.trim().length<2} onClick={()=>audit(query)}>书目与原文查缺</button>
          <button type="button" disabled={!query.trim()} onClick={()=>void run("search_collection",{query,offset:0})}>查馆藏并加入</button>
          <button type="button" disabled={query.trim().length<2} onClick={()=>void run("search_passages",{query})}>查原文</button>
        </div>
        <References owner={owner} category="subject" disabled={busy||disabled}/>
        {hits?.map((hit,i)=>hit.text&&<article key={i}><p>{hit.text}</p>{hit.url?.startsWith("/reader/")&&<a href={hit.url} target="_blank" rel="noreferrer">{hit.title} · PDF 第 {hit.page} 页</a>}</article>)}
      </>}
    </>;
  return <div className={css.desk}>
    <header><strong>整理任务</strong><button type="button" onClick={close}>返回</button></header>
    <fieldset className={css.task} disabled={busy||disabled}>
    <div className={css.actions}><button type="button" onClick={()=>void run("history",{offset:0,heads:true})}>查看任务记录</button>
      {(history||step)&&<button type="button" onClick={()=>{setStep(undefined);setHistory(undefined);setGoal("");setCriteria("");setHits(undefined);}}>新任务</button>}</div>
    {history?<><button type="button" onClick={()=>void run("history",{offset:0,heads:!heads})}>
        {heads?"展开每一步":"只看各分支的最新进度"}</button>
      {history.length===0&&<p>还没有可继续的任务。</p>}
      {history.map(item=><article key={item.id}><button type="button" onClick={()=>resume(item.id)}>{item.goal}</button>
        <small>{steps[item.operation]} · {item.done}/{item.total} · {new Date(item.time).toLocaleString("zh-CN")}</small></article>)}
      <div className={css.actions}>{page>0&&<button type="button" onClick={()=>void run("history",{heads,offset:page-20})}>上一组</button>}
        {history.length===20&&<button type="button" onClick={()=>void run("history",{heads,offset:page+20})}>下一组</button>}</div>
    </>:!step&&batchStep&&notice?<button type="button" onClick={()=>void run("continue_batch",{step:batchStep})}>重新读取核对结果</button>
      :!step?<>{fields}
      <p>目标和进度只保存在书库，只有你可以查看。{count>0&&"当前有 "+count+" 项材料。"}</p>
      {count>60?<p>每次最多加入 60 项。请先减少选材。</p>:
      <button type="button" className={css.primary} disabled={!goal.trim()} onClick={()=>void run("save_task_checkpoint",{section:context?.section||"materials",records:refs,goal,criteria,...publication})}>保存任务{count>0?"和选材":""}</button>}
    </>:<>
      <strong>{step.goal}</strong>
      {step.batch?<p>{[
        step.batch.urgent&&step.batch.urgent+" 本需复核",step.batch.optional&&step.batch.optional+" 本可补充",
        step.batch.clear&&step.batch.clear+" 本未发现问题",step.batch.unavailable&&step.batch.unavailable+" 本已不可用",
      ].filter(Boolean).join(" · ")}</p>:step.criteria&&<p>{step.criteria}</p>}
      {!!step.total&&<div>已核对 {step.done} / {step.total} · 待商榷 {step.disputed}</div>}
      {!!step.total&&<progress max={step.total} value={step.done}/>}
      {step.batch?<details data-disclosure="collection"><summary>检索、分支与历史</summary>{options}</details>:options}
      {step.branched?<p>这一步已有后续。可从任务记录继续，或另开分支。</p>:<>
        {step.records.map(r=>r.unavailable?<p key={r.index}>{r.label}{r.edition_id?" · 当前草稿或文件已不可用":""}</p>:<article key={r.index} data-review={!!r.reason&&!r.optional&&r.verdict!=="confirmed"}>
          {r.reason&&<small>{r.reason}{r.fields?.length?" · "+r.fields.map(f=>labels[f]||"书目信息").join("、"):""}</small>}
          <button type="button" aria-expanded={detail===r.index} onClick={()=>{
            compare(undefined);open(detail===r.index?-1:r.index);write(r.comment||"");
            if(detail!==r.index&&r.can_compare&&!r.changed)void run("compare_record",{index:r.index});
          }}>{r.label} · {r.changed?"版本已变":state[r.verdict||"pending"]}</button>
          {detail===r.index&&<>
            {comparison&&<div className={css.comparison}>
              <small>当前馆内资料 · 未联网</small>
              {!comparison.total&&<p>没有查到可直接比对的值。请打开书目核对。</p>}
              {comparison.rows.map(c=><div key={c.field}>
                <b>{labels[c.field]||"书目信息"}</b>　{c.current||"未填"}
                {c.reason&&<p>{c.reason}</p>}
                {c.options.map((o,i)=><p key={i}>{o.value} <small>· {o.label}{o.page?" 第 "+o.page+" 页":""}</small></p>)}
              </div>)}
              {comparison.total>comparison.rows.length&&<small>其余 {comparison.total-comparison.rows.length} 项请在书目里查看。</small>}
            </div>}
            {r.edition_id&&<a target="_blank" rel="noreferrer" href={"/admin/library/works/"+r.id+"?edition="+r.edition_id}>打开这一版书目</a>}
            <textarea aria-label="判断依据" placeholder="写下判断依据或疑问" maxLength={400} value={note} onChange={e=>write(e.target.value)}/>
            <div className={css.actions}>
              {r.changed?<button type="button" disabled={!note.trim()} onClick={()=>review(r,"pending")}>按新版本重新核对</button>:<>
              <button type="button" disabled={!note.trim()} onClick={()=>review(r,"confirmed")}>记录判断</button>
              <button type="button" disabled={!note.trim()} onClick={()=>review(r,"disputed")}>保留争议</button></>}
            </div>
          </>}
          {r.edition_id&&!r.changed&&(!step.batch||detail===r.index||checked.includes(r.index))&&step.phase!=="preview"&&<label><input type="checkbox" checked={checked.includes(r.index)} onChange={e=>choose(e.target.checked?[...checked,r.index]:checked.filter(n=>n!==r.index))}/>列入修改预览</label>}
        </article>)}
        <div className={css.actions}>
          {step.offset>=20&&<button type="button" onClick={()=>resume(step.id,step.offset-20)}>上一组</button>}
          {step.total>step.offset+20&&<button type="button" onClick={()=>resume(step.id,step.offset+20)}>下一组</button>}
          {step.next!==null&&Math.floor(step.next/20)*20!==step.offset&&<button type="button" onClick={()=>resume(step.id,Math.floor(step.next!/20)*20)}>到待处理处</button>}
        </div>
        {checked.length>0&&<>
          <select data-stl-select aria-label="修改栏位" value={field} onChange={e=>setField(e.target.value)}><option value="publication_place">出版地</option><option value="version_label">版次</option><option value="series">丛书</option></select>
          <input aria-label="建议新值" maxLength={120} value={value} onChange={e=>setValue(e.target.value)}/>
          <button type="button" disabled={!value.trim()} onClick={()=>void run("preview_batch_changes",{patches:step.records.filter(r=>checked.includes(r.index)).map(r=>({work_id:r.id,edition_id:r.edition_id,field,value,version:r.version}))})}>预览 {checked.length} 项修改</button>
        </>}
        {step.patches.map(p=><p key={p.edition_id}>{p.title} · {p.label}　{p.before||"空白"} → {p.after}</p>)}
        {step.phase==="preview"&&!step.confirmation&&<p role="alert">版本已变，请先重新核对，再预览修改。</p>}
        {step.phase==="preview"&&<button type="button" onClick={()=>void run("fork",{goal:step.goal,criteria:step.criteria})}>另存一份，重新选择</button>}
        {step.phase&&<p>{step.phase==="preview"?"尚未修改书目。":step.phase==="committed"?"草稿已修改，尚未发布。":"已撤销本批修改。"}</p>}
        {step.confirmation&&<>
          {lock?<p>当前页有未保存的内容，请先处理草稿。</p>:<>
            <label><input type="checkbox" checked={approve} onChange={e=>setApprove(e.target.checked)}/>已核对这 {step.patches.length} 项差异</label>
            <button type="button" disabled={!approve} onClick={()=>void run(step.phase==="preview"?"commit_changes":"rollback_changes",{confirm:step.confirmation,manual:true})}>{step.phase==="preview"?"确认修改书目草稿":"撤销本批修改"}</button>
          </>}
        </>}
        {["committed","rolled_back"].includes(step.phase||"")&&<button type="button" onClick={()=>void run("verify_changes")}>重新核查结果</button>}
      </>}
    </>}
    </fieldset>
    {busy&&<p role="status">正在核对…</p>}{notice&&<p role="status">{notice}</p>}
  </div>;
}
