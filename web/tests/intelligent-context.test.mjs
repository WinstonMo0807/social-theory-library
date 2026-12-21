import test from "node:test";
import assert from "node:assert/strict";
import {pageDraft,pathDraft,relevantDraft,selectedRefs} from "../components/admin/workflow/page-context.ts";
import {initialLines,missingEvidence,selectionProblem} from "../components/admin/workflow/guide-context.ts";
const command="对读《集市里的熟人》和《雨季的渡口》";
const task=(section,row,op)=>relevantDraft({pageDraft:pageDraft(section,"intro",row,true)},op,"",[]);
test("form projection uses a field allow-list; no clipboard, full manuscript or private comments",()=>{
  const key="不要传输";
  for(const [section,op,row,field] of [
    ["work","edition",{publisher:"出版社"},"edition"],["scholar","identity",{birthYear:1902},"dates"],
    ["node","taxonomy",{core_questions:"如何区分？"},"question"],["topic","taxonomy",{description:"适用范围"},"description"],
    ["reading_path","reading",{learning_goal:"研读原文"},"question"],["issue","prose",{introduction:"导语"},"argument"],
    ["publication","consistency",{},undefined]]){
    const f=task(section,{...row,note:key,password:key,body_blocks:[key]},op);
    assert.equal(f[0]?.field,field);assert(!JSON.stringify(f).includes(key));
  }
  const long=task("scholar",{description:"𠮷".repeat(100)},"identity")[0];
  assert(long.partial);assert.equal(Array.from(long.value).length,80);
});
test("pair focus tracks a revised route goal, explicit question and manual override",()=>{
  const ctx={pageDraft:pageDraft("reading_path","stage",{learning_goal:"何时？"},true)};
  const project=(s,extra=[])=>relevantDraft(ctx,"reading",s,extra).map(f=>f.value);
  assert.deepEqual(project(command),["何时？"]);
  ctx.pageDraft.facts[0].value="范围？";
  assert.deepEqual(project(command),["范围？"]);
  assert.deepEqual(project(command+"，比较两地的季节。"),["比较两地的季节。"]);
  assert.deepEqual(project(command+"，比较季节",[{kind:"goal",value:"改看年份"}]),[]);
  assert.match(selectionProblem("reading",[{allowed:true,role:"goal",text:"季节？",draft:true},{allowed:true,role:"candidate",text:"书一"},{allowed:true,role:"candidate",text:"书二"}],[2,3]),/勾选本次问题/);
  assert.deepEqual(initialLines([{allowed:true,role:"goal",text:"未保存",draft:true},{allowed:true,role:"candidate",text:"公开"}],"reading"),[2]);
});
test("selected records retain distinct editions and update with the active stage",()=>{
  const path=pathDraft([{name:"引言",items:[{work:"w"},{node:"n"}]},{name:"对读",items:[{work:"w"}]}],1);
  assert.equal(path.activeStage,"对读");assert.equal(path.selected.length,2);
  const refs=selectedRefs({refs:[{kind:"work",id:"w",edition_id:"one"},{kind:"work",id:"w",edition_id:"two"}],pageDraft:path});
  assert.equal(refs.length,4);assert.deepEqual(selectedRefs({}),[]);
});

test("the next step matches the available evidence, without treating the draft as a source",()=>{
  const candidate={role:"candidate",allowed:true}, draft={...candidate,draft:true};
  assert.match(missingEvidence("taxonomy",[candidate],"topic"),/公开说明/);
  assert.match(missingEvidence("taxonomy",[draft,{...candidate,allowed:false}],"topic"),/检索词/);
  assert.match(missingEvidence("reading",[candidate],"reading_path"),/阅读问题/);
  assert.match(missingEvidence("reading",[],"issue"),/本期选材/);
  assert.match(missingEvidence("reading",[],"reading_path",true),/手动选材/);
  assert.match(missingEvidence("edition",[{role:"incoming",allowed:true}],"file"),/对照版本/);
  assert.match(missingEvidence("consistency",[],"publication"),/待发布记录/);
  assert.match(missingEvidence("prose",[],"media"),/图注/);
  assert.match(missingEvidence("identity",[{role:"person",allowed:true}],"scholar"),/分工/);
});
