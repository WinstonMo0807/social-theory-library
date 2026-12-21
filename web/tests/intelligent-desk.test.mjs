import test from "node:test";
import assert from "node:assert/strict";
import {context, eligible, warning, safeLink, prefillFields} from "../components/admin/workflow/intelligent-state.ts";

test("Only short public catalogue keys leave the form",()=>{
  assert.deepEqual(context({title:"合成",authors:["甲"],abstract:"正文",internalNote:"私密",token:"x"}), {title:"合成",authors:["甲"]});
  assert.equal(safeLink("javascript:alert(0)"),undefined);
  assert.equal(safeLink("//outside.invalid/"),undefined);
  assert.equal(safeLink("/reader/abc?page=1"),"/reader/abc?page=1");
});
test("Immediate checksum and publication checks",()=>{
  assert.deepEqual(context({isbn:"ISBN 978-0-306-40615-7"}),{isbn13:"9780306406157"});
  assert.deepEqual(context({isbn:"ISBN-10: 0-306-40615-2"}),{isbn10:"0306406152"});
  assert.deepEqual(context({isbn:"bad",isbn13:"9780306406157"}),{isbn13:"9780306406157"});
  assert.equal(warning("isbn13","978-0-306-40615-7"),"");
  assert.ok(warning("isbn13","9780306406158"));
  assert.equal(warning("isbn10","0306406152"),"");
  assert.ok(warning("isbn10","030640615X"));
  assert.ok(warning("publication_year","202"));
  assert.ok(warning("doi","doi:bad"));
  assert.equal(warning("doi","10.1000/test"),"");
});
test("A single suggestion may only fill a visible untouched empty field",()=>{
  const entry={field:"title",current:"",writable:true,category:"missing",options:[{value:"合成"}]};
  assert.ok(eligible(entry,{},[],["title"]));
  for(const e of [{writable:false},{current:"已保存"},{options:[{},{}]},{category:"review"}])
    assert.equal(eligible({...entry,...e},{},[],["title"]),false);
  assert.equal(eligible(entry,{title:"正在编辑"},[],["title"]),false);
  assert.equal(eligible(entry,{title:""},["title"],["title"]),false);
  assert.equal(eligible(entry,{},[],[]),false);
});

test("Manual prefill respects identifiers, visible sections, owner receipts and hand edits",()=>{
  const candidate={token:"receipt",fields:{title:"候选",journal_title:"刊物",volume:"12",authors:["甲"],publisher:"出版社",publication_year:2009}};
  const values={document_type:"book",authors:[],publication_year:2018};
  assert.deepEqual(prefillFields(candidate,values,false,[]),["title","publisher","authors"]);
  assert.deepEqual(prefillFields(candidate,{...values,authors:["乙"]},true,[]),["publisher"]);
  assert.deepEqual(prefillFields(candidate,{...values,document_type:"journal_article",title:"手填"},false,["authors"]),["journal_title","volume"]);
  assert.deepEqual(prefillFields({...candidate,token:""},values,false,[]),[]);
});

import {onPage,tasks,forSection,hintsFor,selectLines,initialLines} from "../components/admin/workflow/guide-context.ts";

test("Administrator tools follow the current section and keep operational pages local",()=>{
  assert.equal(tasks(onPage("/admin/theories/relations"))[0],"relation");
  assert.equal(tasks(onPage("/admin/theories/reading-paths"))[0],"reading");
  assert.equal(tasks(onPage("/admin/people"))[0],"identity");
  assert.equal(tasks(onPage("/admin/theories/timeline"))[0],"relation");
  assert.equal(forSection("passages"),"attribution");
  assert.equal(forSection("publication"),"consistency");
  for(const route of ["users","processing/settings","library/assets/id/page-mapping","backups","settings","distribution"])
    assert.equal(onPage("/admin/"+route),undefined);
  assert.deepEqual(hintsFor("knowledge",{title:"示例",abstract:"内部",notes:"草稿",theories:["组织"]}),
    [{kind:"name",value:"示例"},{kind:"term",value:"组织"}]);
});

test("Review starts without excerpts and toggles both context rows together",()=>{
  const line=(group="",allowed=true)=>({group,allowed,title:"材料",text:"测试"});
  const rows=[line(),line("q"),line("q"),line("q"),line("",false),line()];
  assert.deepEqual(initialLines(rows),[1,6]);
  assert.deepEqual(selectLines(rows,[1],3),[1,2,3,4]);
  assert.deepEqual(selectLines(rows,[1,2,3,4],2),[1]);
  assert.equal(initialLines(Array(18).fill(line())).length,10);
});


import {requestedTask} from "../components/admin/workflow/guide-context.ts";
test("Explicit instructions open a matching tool without a planning call",()=>{
  assert.equal(requestedTask("帮我核对署名",{section:"contributors"}),"identity");
  assert.equal(requestedTask("这是谁的观点",{section:"knowledge"}),"attribution");
  assert.equal(requestedTask("不要核对署名",{section:"contributors"}),undefined);
  assert.equal(requestedTask("核对署名",{section:"classification"}),undefined);
  assert.equal(requestedTask("上架前核对署名",{section:"intake"}),undefined);
});

import {firstPageMismatch} from "../components/admin/workflow/guide-context.ts";
test("Pagination detects gaps while respecting roman front matter and section boundaries",()=>{
  const rows=["i","ii","1","2","5"].map((label,i)=>({pdf_page:i+1,labels:[label],page_type:i<2?"front":"body"}));
  assert.equal(firstPageMismatch(rows,[]).page,5);
  assert.equal(firstPageMismatch(rows,[{start:5,end:6}]),undefined);
  rows[4].labels=["2"];
  assert.match(firstPageMismatch(rows,[]).detail,/重复/);
  rows[4].labels=[];
  assert.equal(firstPageMismatch(rows,[]).page,5);
});
test("Content position review preserves the target instead of using a generic topic",()=>{
  const key="12345678-1234-1234-1234-123456789abc";
  const guide=onPage("/admin/content/topic/"+key);
  assert.equal(guide.placement,key);
  assert.equal(guide.placement_kind,"topic");
});


import {selectionProblem} from "../components/admin/workflow/guide-context.ts";
test("Review requires a complete, bounded set of sources before consent",()=>{
  const line=(role,text=role,group="")=>({title:"说明",allowed:true,group,role,text});
  const rows=[line("name"),line("candidate"),line("description")];
  assert.ok(selectionProblem("taxonomy",rows,[1,2]));
  assert.equal(selectionProblem("taxonomy",rows,[2,3]),"");
  assert.ok(selectionProblem("edition",rows,[1,2,3]));
  assert.ok(selectionProblem("relation",rows,[1,2,3]));
  assert.ok(selectionProblem("reading",Array(10).fill(line("candidate","说明".repeat(42))),Array.from({length:10},(_,i)=>i+1)));
  const quote=[line("context","前文","q"),line("passage","原文","q"),line("context","后文","q")];
  assert.deepEqual(selectLines(quote.slice(0,2),[],1),[]);
  assert.deepEqual(selectLines(quote,[],2),[1,2,3]);
  assert.ok(selectionProblem("attribution",[...quote,...quote],[1,2,3,4,5,6]));
  assert.deepEqual(tasks({section:"materials",placement:"area"}),["reading"]);
});

import {firstMissingSource} from "../components/admin/workflow/guide-context.ts";
test("An unsaved analysis points to the first missing or withdrawn source",()=>{
  const block={type:"analysis",id:"a",text:"草稿",style:"paragraph"};
  assert.equal(firstMissingSource([{...block,style:"heading"},block]).block_id,"a");
  assert.equal(firstMissingSource([{...block,references:[{}]}]),undefined);
  assert.equal(firstMissingSource([{...block,references:[{}],source_status:"unavailable"}]).block_id,"a");
  assert.equal(firstMissingSource([{...block,type:"paragraph"}]),undefined);
});

import {scholarConflicts,taskHints} from "../components/admin/workflow/guide-context.ts";
test("Reading keeps a real question and excludes the prose prompt",()=>{
  const intro={kind:"goal",value:"起草一条路径介绍"}, ask={kind:"goal",value:"集市如何交易？"};
  assert.deepEqual(taskHints("reading",[intro,ask]),[ask]);
  assert.deepEqual(taskHints("prose",[intro]),[intro]);
  assert.equal(requestedTask("帮我拟一个对读问题",{section:"reading_path"}),"reading");
  assert.equal(requestedTask("只在馆内拟一个对读问题",{section:"reading_path"}),undefined);
  const line=(role,text)=>({role,text,title:"材料",allowed:true,group:""});
  const rows=[...Array(11).fill(line("name","题名")),line("candidate","集市 · 甲"),line("candidate","集市 · 乙"),line("goal","拟个对读问题")];
  assert.deepEqual(initialLines(rows,"reading").slice(-3),[12,13,14]);
  assert.ok(selectionProblem("reading",rows,[12,13,14]));
  assert.ok(selectionProblem("reading",rows,[12,14]));
  assert.ok(selectionProblem("identity",[line("person","甲"),line("name","甲")],[1,2]));
});
test("Scholar suggestions cannot bypass a conflict in a different field",()=>{
  const person={originalName:"",birthYear:"1910",deathYear:""};
  assert.equal(scholarConflicts(person,{birthYear:"1910",originalName:"Fei Xiaotong"}),"");
  assert.match(scholarConflicts(person,{birthYear:"1921"}),/出生年/);
  const source={birthYear:"1910",deathYear:"2005",originalName:"Fei Xiaotong"};
  assert.match(scholarConflicts(person,source,true),/核实生卒年/);
  assert.equal(scholarConflicts({...person,deathYear:"2005"},source,true),"");
  assert.match(scholarConflicts(person,{deathYear:"1900"}),/晚于/);
  assert.match(scholarConflicts({...person,originalName:"手工输入"},{originalName:"Fei Xiaotong"}),/外文名/);
});

test("Simplified Chinese books get edition links without leaking draft fields",async()=>{
  const {doubanEdition,compareEdition}=await import("../components/admin/workflow/intelligent-state.ts");
  const v={document_type:"book",language:"zh-CN",title:"合成条目",isbn:"978-7-02-000220-7",translators:["甲"],publisher:"测试社",publication_year:2020,private:"不应带出"};
  assert.equal(doubanEdition(v).url,"https://book.douban.com/isbn/9787020002207/");
  assert.equal(doubanEdition({...v,language:"en"}),undefined);
  assert.equal(doubanEdition({...v,document_type:"journal_article"}),undefined);
  assert.match(doubanEdition({...v,isbn:"9787020002208"}).url,/subject_search/);
  assert.equal(doubanEdition({...v,isbn:"",title:"内部草稿"}),undefined);
  assert.match(compareEdition(v,{isbn:"9780306406157"}).message,/ISBN 不同/);
  const result=compareEdition(v,{isbn:"9787020002207",translators:"乙",publisher:"测试社",publication_date:"2020-02",edition:"修订版"});
  assert.deepEqual(result.rows.map(x=>x.label),["译者","版次"]);
  assert.equal(doubanEdition({...v,isbn:"0-306-40615-2"}).isbn,"9780306406157");
  assert.equal(doubanEdition({...v,isbn13:"9780306406157"}).isbn,"");
});

test("Only eligible public Chinese book keys and names start a lookup",async()=>{
  const {entryTerm,referenceConflict}=await import("../components/admin/workflow/intelligent-state.ts");
  const form={language:"zh-CN",document_type:"book",title:"乡土中国",isbn:"978-7-100-21557-2",abstract:"不要传给外部"};
  assert.equal(entryTerm("manual",form),"9787100215572");
  assert.equal(entryTerm("manual",{...form,isbn:""}),"乡土中国");
  for(const fields of [{isbn:"9787100215573"},{isbn:"9787"},{title:"内部草稿"},{document_type:"journal_article"},{language:"en"}])
    assert.equal(entryTerm("catalog",{...form,...fields}),"");
  assert.equal(entryTerm("scholar",{title:"陈甲"}),"陈甲");
  assert.equal(entryTerm("scholar",{title:"陈甲@邮箱"}),"");
  assert.equal(entryTerm("topic",{title:"乡土中国"}),"");
  assert.equal(entryTerm("manual",{title:"States and Social Revolutions",language:"en"}),"States and Social Revolutions");
  assert.equal(entryTerm("manual",{isbn:"9780521294997",language:"en"}),"9780521294997");
  assert.equal(entryTerm("manual",{isbn:"9780521294998",language:"en"}),"");
  assert.equal(entryTerm("scholar",{title:"Émile Durkheim"}),"Émile Durkheim");
  assert.equal(entryTerm("scholar",{title:"Private notes"}),"");
  assert.ok(referenceConflict({title:"资料甲",authors:["甲"]},form));
  assert.equal(referenceConflict({title:"《乡土中国》",authors:["费孝通"]},{...form,authors:["费孝通"]}),"");
  assert.ok(referenceConflict({publication_year:"2022"},{...form,publication_year:2025}));
});
