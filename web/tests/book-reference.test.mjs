import assert from "node:assert/strict";
import test from "node:test";
import { bookReference, bookReferenceParts, readerPage } from "../lib/book-reference.ts";
import { formatSourceText } from "../lib/source-text.ts";

const key = { asset_id: "48717b3b-15cc-425e-9f1b-bb583b8bd11e", document_revision_id: "7348c044-7166-4042-a6c7-4f2f1784ad31", page_start: 203 };
test("a verified printed page and its exact reader target remain distinct", () => {
  const href = "/reader/" + key.asset_id + "?page=203&revision=" + key.document_revision_id;
  assert.deepEqual(readerPage(href), key);
  assert.deepEqual(bookReference({ reader_url: href, printed_label: "000180.pdg" }), {
    book:"庄孔韶《银翅》", chapter:"第八章〈松软的田埂〉", page:"第180页", verified:true
  });
  assert.equal(bookReference({ ...key, page_start: 243 }).chapter, "第十章〈宗族与房的理念与行为〉");
  for (const change of [{ page_start: 12 }, { asset_id:"different" }, { document_revision_id: "new" }]) {
    const result = bookReference({ ...key, ...change, printed_label:"000180.pdg" });
    assert.equal(result.verified, false);
    assert.equal(result.chapter, "");
    assert.match(result.page, /^PDF 第(?:12|203)页$/);
  }
  assert.equal(readerPage("//reader/other?page=3"), undefined);
});
test("book labels preserve collective authorship, ranges and provenance", () => {
  const source = { authors:["甲",{name:"乙"}], work_title:"书名", section:"第五章 章名", printed_label:"009", page_start:38 };
  assert.deepEqual(bookReference(source), {book:"甲、乙《书名》",chapter:"第五章〈章名〉",page:"第9页",verified:false});
  assert.equal(bookReference({...source,page_end:40}).page, "PDF 第38至40页");
  assert.equal(bookReference({section:"323",printed_label:"000180.pdg"}).chapter, "");
  assert.equal(bookReference({section_title:"第三章 未核", section_title_status:"needs_review"}).chapter, "");
});
test("scan column breaks at semicolons reflow without swallowing a new paragraph or a list", () => {
  const row = "甲".repeat(28), last = "乙".repeat(27) + "；";
  for (const next of ["短句。","　　"+row,"第一章"+row, "1. "+row]) {
    assert.ok(formatSourceText([row,last,next].join("\n\n")).includes("\n"));
  }
  assert.equal(formatSourceText([row,last,row].join("\n\n")),row+last+row);
});
test("numbered clauses inside one sentence and a wrapped bilingual credit remain intact", () => {
  assert.equal(formatSourceText("分两项：（1）第一项；\n（2）第二项的内\n容。"), "分两项：（1）第一项；（2）第二项的内容。");
  assert.equal(formatSourceText("——作者（Title of\n\nWork）\n\n另起一段。"), "——作者（Title of Work）\n\n另起一段。");
});

test("framed citations keep structured authors, titles and locators without reparsing the display line",()=>{
  assert.deepEqual(bookReferenceParts({...key,authors:["错误署名"],title:"错误题名",section:"第五章 另一章"}),{
    author:"庄孔韶",bookTitle:"《银翅》",ordinal:"第八章",heading:"〈松软的田埂〉",pageSource:"",pageNumber:"180",verified:true
  });
  assert.deepEqual(bookReferenceParts({authors:["《甲》编辑部",{name:"乙"}],title:"《书名》",section_title_status:"needs_review",section_title:"第六章 待核",page_start:12,page_end:14}),{
    author:"《甲》编辑部、乙",bookTitle:"《书名》",ordinal:"",heading:"",pageSource:"PDF ",pageNumber:"12至14",verified:false
  });
  assert.equal(bookReferenceParts({title:"未署名"}).author,"");
  assert.equal(bookReferenceParts({printed_label:"000180.pdg"}).pageNumber,"");
});

test("long headings survive all four input fields and retain ordinal and part", () => {
  const value = "乡村制度".repeat(150), full = "第一部分 第八章 " + value;
  for (const field of ["section", "chapter_title", "section_title", "source_outline_path"]) {
    const result = bookReferenceParts({[field]:field==="source_outline_path" ? [full] : full, section_title_status:"mapped"});
    assert.equal(result.ordinal, "第一部分 第八章");
    assert.equal(result.heading, "〈" + value + "〉");
  }
  assert.equal(bookReference({source_outline_path:["第8章分析了社会变迁"]}).chapter,"");
  assert.equal(bookReference({chapter_title:"56�",section:"134"}).chapter,"");
});
test("file indices and stale guesses do not become printed folios", () => {
  const row={title:"例",page_start:47,printed_label:"００９"};
  assert.equal(bookReference(row).page,"第9页");
  assert.equal(bookReference({...row,printed_label:"001.pdg",printed_page_label:"Ⅳ"}).page,"第Ⅳ页");
  for (const invalid of ["xixx", "0", "34至30", "0至25", "image.pdg", "�"])
    assert.equal(bookReference({...row,printed_label:invalid}).page,"PDF 第47页");
  for (const label_source of ["file_index","sequence"])
    assert.equal(bookReference({...row,label_source}).page,"PDF 第47页");
});
test("a missing leaf changes the offset only in the reviewed edition",()=>{
  const id={asset_id:"38135283-d2be-45fe-bbfa-8788508cbbce",document_revision_id:"2ea1d59e-c983-4d4a-bec1-82911d37d74c"};
  for (const [page_start,paper] of [[12,1],[186,175],[187,177],[293,283],[402,392]])
    assert.equal(bookReference({...id,page_start,printed_label:"282"}).page,"第"+paper+"页");
  assert.equal(bookReference({...id,page_start:294}).chapter,"第十一章〈清查“黑地”〉");
  for (const change of [{page_start:11},{page_start:403},{page_end:295},{document_revision_id:"other"},{reader_url:"/reader/other?page=293"}])
    assert.equal(bookReference({...id,page_start:293,...change}).verified,false);
});

test("secondary pagination in the margin cannot replace the running page number",()=>{
  const id={asset_id:"cbd2bc8f-cb6b-418d-aa0c-0e2ec455ece1",document_revision_id:"7c54932a-abe0-4cb0-a120-07e84f8db89f"};
  for (const [page_start,printed_label,paper] of [[295,"254",250],[296,"255",251],[333,"289",288],[334,"290",289],[404,"369",359]])
    assert.equal(bookReference({...id,page_start,printed_label}).page,"第"+paper+"页");
});

test("a blank leaf or scan credits outside a verified run do not inherit a nearby chapter",()=>{
  const leaf={asset_id:"22b88e13-beb1-45f1-9acb-2f074ecacf87",document_revision_id:"0f95303c-05ba-4374-951e-228d996e69f7",page_start:75,printed_label:"64",section:"第四章 错误目录"};
  assert.equal(bookReference(leaf).page,"PDF 第75页");
  assert.equal(bookReference(leaf).chapter,"");
  assert.equal(bookReference({...leaf,page_start:76}).page,"第65页");
  assert.equal(bookReference({...key,page_start:1,printed_label:"I"}).page,"PDF 第1页");
});
