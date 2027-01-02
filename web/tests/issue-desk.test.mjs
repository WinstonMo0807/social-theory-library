import test from "node:test";
import assert from "node:assert/strict";
import { insertRelative, excerptNotes, sectionHeading, issueSections, materialFamily, placeAfter } from "../components/admin/curation/issue-desk.ts";
const block = id => ({id,type:"paragraph",text:"正文"});
test("insert beside an anchor, preserving other blocks and insertion order",()=>{
  const before=[block("start"),block("end")];
  const first=insertRelative(before,block("a"),"start");
  assert.deepEqual(insertRelative(first,block("b"),"a").map(b=>b.id),["start","a","b","end"]);
  assert.deepEqual(before.map(b=>b.id),["start","end"]);
  assert.equal(insertRelative(before,block("x"),"deleted"),null);
  assert.equal(insertRelative(before,block("x"),"").at(-1).id,"x");
  assert.equal(insertRelative([{type:"quote",text:"甲"},block("b")],block("x"),"0")[1].id,"x");
  assert.equal(insertRelative(Array(150).fill(before[0]),block("x")),null);
});
test("navigation labels use the same book locator and omit unavailable evidence",()=>{
  const row={type:"span",authors:["作者"],title:"书名",page_start:4,printed_label:"000003.pdg",section:"第三章 章名"};
  assert.deepEqual(excerptNotes({type:"comparison",resolved_sources:[row,row]}),["作者《书名》　第三章〈章名〉　PDF 第4页"]);
  assert.deepEqual(excerptNotes({type:"evidence",source_status:"unavailable",resolved_sources:[row]}),["来源待核对"]);
  assert.deepEqual(excerptNotes({type:"quote",text:"原话",source:"口述出处"}),["口述出处"]);
  assert.equal(sectionHeading({type:"analysis",style:"heading"}),true);
  assert.equal(sectionHeading({type:"analysis",text:"原文分析"}),false);
});

test("the chapter board keeps the introduction, subheadings and an untitled section",()=>{
  const entries=[block("intro"),{id:"a",type:"heading",text:"  村与牌 "},
    {id:"b",type:"heading",text:"村庄",heading_level:2},block("c"),
    {id:"d",type:"analysis",style:"heading",text:""}];
  assert.deepEqual(issueSections(entries),[
    {start:0,end:0,title:"正文",heading:false},
    {start:1,end:3,title:"村与牌",heading:true},
    {start:4,end:4,title:"未题名章节",heading:true},
  ]);
  assert.deepEqual(issueSections([]),[]);
  assert.equal(materialFamily({type:"evidence",source_status:"unavailable"}),"missing");
  assert.equal(materialFamily({type:"quote"}),"source");
  assert.equal(materialFamily({type:"comparison"}),"figure");
});

test("moving a citation preserves the passage, guide and source and refuses stale destinations",()=>{
  const source={id:"s",type:"evidence",text:"导读",source_status:"available",resolved_sources:[{id:"page-3"}]};
  const entries=[{id:"h",type:"heading",text:"标题"},source,block("p"),block("q")];
  const moved=placeAfter(entries,"s","q");
  assert.deepEqual(moved.map(b=>b.id),["h","p","q","s"]);
  assert.equal(moved[3],source);
  assert.equal(entries[1],source);
  assert.deepEqual(placeAfter(moved,"s","h"),entries);
  assert.equal(placeAfter(entries,"s","")[0],source);
  for(const [id,anchor] of [["","q"],["s","s"],["s","h"],["h","p"],["stale","p"],["s","stale"]])
    assert.equal(placeAfter(entries,id,anchor),null);
});
