import test from "node:test";
import assert from "node:assert/strict";
import {suggestNextField, theorySearchTerms} from "../components/admin/workflow/curation-next-field.ts";

test("guidance follows out-of-order edits and clears suggestions after completion",()=>{
  const draft={document_type:"book", authors:["作者"], publisher:"社", publication_year:2020};
  assert.equal(suggestNextField(draft,"manual").key,"title");
  assert.equal(suggestNextField({...draft,title:"题名"},"manual").key,"abstract");
  assert.equal(suggestNextField({...draft,title:"题名",abstract:"片段"},"manual"),null);
  assert.equal(suggestNextField({...draft,title:"题名",abstract:"片段",topics:["主题"]},"knowledge").key,"theories");
  assert.equal(suggestNextField({...draft,title:"题名",abstract:"片段",topics:["主题"],theories:["理论"]},"knowledge"),null);
});
test("research terms include edited identities and never send free-text notes or the abstract",()=>{
  assert.deepEqual(theorySearchTerms({authors:["甲"],theories:["乙"],topics:["乙","丙"],abstract:"私人笔记"}),["乙","丙","甲"]);
});
test("an editor who records criticism before a response gets a conditional suggestion",()=>{
  const draft={title:"题名",claimKinds:["major_criticism","core_viewpoint"]};
  assert.equal(suggestNextField(draft,"curation").key,"major_response");
  assert.equal(suggestNextField({...draft,claimKinds:["core_viewpoint"]},"curation").key,"topics");
});

test("completed contributor and bibliographic sections do not offer fields from another section", () => {
  const draft = {title:"田野调查", authors:["甲"], abstract:"已有简介", document_type:"book"};
  assert.equal(suggestNextField(draft, "contributors"), null);
  assert.equal(suggestNextField(draft, "work"), null);
  assert.equal(suggestNextField({...draft, abstract:""}, "work").key, "abstract");
  assert.equal(suggestNextField({...draft, authors:[]}, "contributors").key, "authors");
  assert.equal(suggestNextField(draft, "bibliography").key, "publication_year");
});
