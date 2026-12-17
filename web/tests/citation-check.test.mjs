import test from "node:test";
import assert from "node:assert/strict";
import {citations,batch,withReference,canAttach} from "../components/admin/workflow/citation-check.ts";
import {requestedTask} from "../components/admin/workflow/guide-context.ts";
const quote="到了集日，来往的人才在桥头碰面";
const block={type:"paragraph",id:"a",text:"《集市里的熟人》写道，“"+quote+"”。",text_marks:[{start:0,end:4,kind:"em"}]};
const ref={id:"span",document_revision_id:"v",type:"span"};
const result={state:"found",source:{...ref,text:quote,title:"集市里的熟人"},target:ref};

test("extract locally, avoid duplicate lookups, retain occurrence positions",()=>{
 const items=citations([block,{...block,id:"b"}]);
 assert.deepEqual(items.map(i=>i.block),[0,1]);
 assert.deepEqual(batch(items),{queries:[{title:"集市里的熟人",quote}],indices:[0,0]});
});
test("indirect, unpaired, and ambiguous passages do not trigger source requests",()=>{
 for(const text of ["《甲》与《乙说“这是很长的一段引文”。","甲转引《乙》中的“长长的一段原文”。","《甲》和《乙》都说“长长的一段原文”。","“没有说话者的引文”","《甲》写“前句”和“后句”"]){
  const items=citations([{...block,text}]);
  assert.ok(items.length);assert.deepEqual(batch(items).queries,[]);
 }
 assert.equal(citations([{...block,text:"《甲》提到这个问题。“另一句话”。"}])[0].quote,"");
});
test("preserve author wording, formatting and old references, reject duplicate or different revision",()=>{
 const row={...block,type:"analysis",references:[{type:"work",id:"w"}]};
 const item=citations([row])[0];
 const next=withReference(row,item,result);
 assert.equal(next.text,row.text);assert.equal(next.text_marks,row.text_marks);
 assert.deepEqual(next.references,[...row.references,ref]);assert.equal(row.references.length,1);
 assert.equal(canAttach(next,result),false);
 assert.equal(canAttach({...row,source_status:"unavailable"},result),false);
 assert.throws(()=>withReference(row,item,{...result,target:{...ref,document_revision_id:"changed"}}));
 assert.throws(()=>withReference({...block,text:"已改写"},item,result));
});
test("route a named pair directly from a reading path",()=>{
 assert.equal(requestedTask("对读《甲》和《乙》",{section:"reading_path"}),"reading");
 assert.equal(requestedTask("对读《甲》和《乙》",{section:"publication"}),undefined);
 for (const prefix of ["不要","发布","禁止","只在馆内"]) {
   assert.equal(requestedTask(prefix+"对读《甲》和《乙》",{section:"reading_path"}),undefined);
 }
});
