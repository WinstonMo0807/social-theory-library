import test from "node:test";
import assert from "node:assert/strict";
import {adviceFor,wantsAnswer,questionContext,answerPrompt} from "../components/admin/workflow/intelligent-questions.ts";
import {pageDraft} from "../components/admin/workflow/page-context.ts";

test("questions reach direct answers without intercepting existing desk commands",()=>{
  for(const text of ["他生于哪年？","这位学者的生平","帮我写一段简介","这个流派如何发展","我刚填了什么？","他的作品呢？"])
    assert.equal(wantsAnswer(text,false),true,text);
  for(const text of ["对读《甲》和《乙》","写一条导读","查找相关作品","核对整本书","发布质检","安排选读","核对分类","核对关系","比较版本",""])
    assert.equal(wantsAnswer(text,false),false,text);
  assert.match(answerPrompt("scholar"),/生卒年/);
});
test("only the projected form and bound identity enter a question",()=>{
  const value={birthYear:"1956",deathYear:"1923",password:"forbidden",body_blocks:["manuscript"]};
  const guide={section:"scholar",object:{id:"scholar",kind:"scholar"},scholar:value,
    pageDraft:pageDraft("scholar","identity",value,true),destination:{value:"draft-private"}};
  const data=questionContext(guide);
  assert.deepEqual(data.object.id,"scholar");
  assert(!/manuscript|forbidden|draft-private/.test(JSON.stringify(data)));
  assert.match(adviceFor(guide),/出生年晚于/);
  assert.doesNotMatch(adviceFor({...guide,scholar:{...value,birthYear:"1900"}}),/出生年晚于/);
});
test("the cue changes with selected works and an assertion in the theory form",()=>{
  const path={section:"reading_path",pageDraft:pageDraft("reading_path","stage",{learning_goal:"研究什么"},true)};
  assert.match(adviceFor(path),/两部/);
  path.refs=[{kind:"work",id:"a"},{kind:"work",id:"b"}];
  assert.equal(questionContext(path).frame.total,2);
  assert.match(adviceFor(path),/已选 2/);
  assert.match(adviceFor({section:"node",pageDraft:pageDraft("node","summary",{definition:"继承了某一思想。"},true)}),/原文/);
});

test("new entries retain the form name and active tab without exposing the draft body",()=>{
  const guide={section:"scholar",hints:[{kind:"name",value:"陈某"}],pageDraft:pageDraft("scholar","biography",{notes:"private"},true)};
  const view=questionContext(guide);
  assert.equal(view.form_name,"陈某");
  assert.equal(view.frame.tab,"biography");
  assert(!JSON.stringify(view).includes("private"));
  assert.match(adviceFor({section:"issue",pageDraft:pageDraft("issue","identity",{introduction:"这句话转引自其他作者"},true)}),/转引/);
  assert.match(adviceFor({section:"work",pageDraft:pageDraft("work","manual",{version_label:"第七次印刷"},true)}),/印次/);
});

test("cross-page questions carry references only, scoped by owner and time",async()=>{
  const {remember,forget,continuation}=await import("../components/admin/workflow/intelligent-questions.ts");
  const store=new Map(),initial=globalThis.sessionStorage;
  Object.defineProperty(globalThis,"sessionStorage",{configurable:true,value:{
    getItem:k=>store.get(k),setItem:(k,v)=>store.set(k,v),removeItem:k=>store.delete(k),
  }});
  try{
    const a={kind:"node",id:"aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"};
    const b={kind:"node",id:"bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"};
    remember("a",a,{subject:{...a,label:"unpublished entry"},answer:"private text"});
    assert.equal(remember("a",b).previous.id,a.id);
    assert(!/private|unpublished/.test([...store.values()].join("")));
    assert.equal(continuation("a",b,"与上一页比较").previous.id,a.id);
    assert(!continuation("b",b,"与上一页比较").previous);
    remember("a",b,{focus:"compare",context:[a,b],keep_local:true});
    assert(continuation("a",b,"证据呢？").keep_local);
    assert(!continuation("a",b,"问一个新问题").keep_local);
    assert.deepEqual(continuation("a",b,"证据呢？").pair.map(x=>x.id),[a.id,b.id]);
    assert(!continuation("a",b,"当前条目的证据呢？").pair);
    const key="stl:dialog:a";store.set(key,JSON.stringify({...JSON.parse(store.get(key)),at:0}));
    assert(!continuation("a",b,"证据呢？").pair);
    forget("a");assert(!store.has(key));
    assert.equal(questionContext({section:"work",refs:[a,b]}).selected.length,2);
    assert.equal(questionContext({section:"work",refs:[a,b,{kind:"node",id:"c"}]}).selected,undefined);
  }finally{Object.defineProperty(globalThis,"sessionStorage",{configurable:true,value:initial});}
});

test("questions about a scholar on the next page keep the previous record, never their text",async()=>{
  const {remember,continuation,suggestedQuestion}=await import("../components/admin/workflow/intelligent-questions.ts");
  const map=new Map(),initial=globalThis.sessionStorage;
  Object.defineProperty(globalThis,"sessionStorage",{configurable:true,value:{getItem:k=>map.get(k),setItem:(k,v)=>map.set(k,v)}});
  try{
    const a={kind:"scholar",id:"aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"};
    const b={kind:"node",id:"bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"};
    remember("a",a,{subject:a,prompt_ref:"1".repeat(64),text:"private"});
    assert.equal(continuation("a",b,"他与这个流派是什么关系？").previous.id,a.id);
    for(const question of ["反例呢？","出处呢？","原文呢？","页码呢？","依据呢？","局限呢？","适用条件呢？"])
      assert.equal(continuation("a",b,question).prior,"1".repeat(64));
    assert(!continuation("a",b,"当前的定义呢？").prior);
    assert(![...map.values()].join("").includes("private"));
    assert.match(suggestedQuestion({section:"topic"}),/排除/);
    assert.match(suggestedQuestion({section:"reading_path",refs:[a,b]}),/对读/);
    assert(!suggestedQuestion({section:"file"}));
  }finally{Object.defineProperty(globalThis,"sessionStorage",{configurable:true,value:initial});}
});

test("the draft destination follows the exact edition or both chosen reading sources",async()=>{
  const {mayAdopt}=await import("../components/admin/workflow/intelligent-questions.ts");
  const a={kind:"work",id:"book",edition_id:"first"},b={...a,edition_id:"other"};
  const page={section:"work",object:a};
  assert(!mayAdopt(page,[]));
  assert(!mayAdopt(page,[b]));
  assert(!mayAdopt(page,[{kind:"node",id:"book"}]));
  assert(mayAdopt(page,[b,a]));
  const path={section:"reading_path",object:{kind:"reading_path",id:"path"},selected:[a,b]};
  assert(!mayAdopt(path,[a]));
  assert(!mayAdopt(path,[a,{...b,edition_id:"third"}]));
  assert(mayAdopt(path,[a,b]));
});

test("task cues are a bounded list of labels, private to each administrator",async()=>{
  const {recordActivity,remember,forget}=await import("../components/admin/workflow/intelligent-questions.ts");
  const map=new Map(),initial=globalThis.sessionStorage;
  Object.defineProperty(globalThis,"sessionStorage",{configurable:true,value:{getItem:k=>map.get(k),
    setItem:(k,v)=>map.set(k,v),removeItem:k=>map.delete(k)}});
  try{
    for(const action of ["compare","verify","counter","insert","undo","private manuscript"])recordActivity("a",undefined,action);
    assert.deepEqual(remember("a").activity,["verify","counter","insert","undo"]);
    assert.equal(remember("b").activity,undefined);
    assert(!JSON.stringify([...map.values()]).includes("manuscript"));
    forget("a");assert.equal(remember("a").activity,undefined);
  }finally{Object.defineProperty(globalThis,"sessionStorage",{configurable:true,value:initial});}
});
