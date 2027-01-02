import {expect,test,type Page,type Locator} from "@playwright/test";
import type {IssueDraft} from "../components/admin/curation/use-issue-draft";

const issueId="11111111-1111-4111-8111-111111111111", blockId="22222222-2222-4222-8222-222222222222", oldId="33333333-3333-4333-8333-333333333333";
const initial:IssueDraft={id:issueId,slug:"editor-contract-only",title:"仅供隔离验收的专题",issue_label:"",introduction:"人工导语",public_byline:"",cover_url:"",cover_rendition_id:null,display_from:null,published_at:null,items:[],edit_version:"v1",has_unpublished_changes:true,saved_at:"2026-10-22T00:00:00Z",saved_by:"验收编辑",saved_revision:1,body_blocks:[{id:blockId,type:"paragraph",text:"人工正文"}]};
async function selectGuide(locator:Locator,start:number,end:number){
  await locator.evaluate((root:HTMLElement,{start,end})=>{root.focus();const walker=document.createTreeWalker(root,NodeFilter.SHOW_TEXT),nodes:Text[]=[];while(walker.nextNode())nodes.push(walker.currentNode as Text);const point=(offset:number):[Node,number]=>{for(const node of nodes){if(offset<=node.length)return [node,offset];offset-=node.length;}return [root,0];};const range=document.createRange();range.setStart(...point(start));range.setEnd(...point(end));window.getSelection()?.removeAllRanges();window.getSelection()?.addRange(range);root.dispatchEvent(new MouseEvent("mouseup",{bubbles:true}));},{start,end});
}
async function setup(page:Page, options:{unknown?:boolean;conflict?:boolean;source?:boolean;trailing?:boolean;unknownDiscard?:boolean;presenceFailure?:boolean}={}) {
  let value=structuredClone(initial);const writes:Record<string,unknown>[]=[];let fail=Boolean(options.unknown),discardFail=Boolean(options.unknownDiscard);const dismissals:Record<string,unknown>[]=[];let discarded=false;
  if(options.source)value.body_blocks=[{id:blockId,type:"evidence",text:"本页解释",target:{type:"span",id:oldId},resolved_sources:[{type:"span",id:oldId,title:"验收原文",text:"真实来源只读",page_start:3,printed_label:"iv",edition_label:"准确修订版",authors:["验收作者"],publisher:"验收出版社",publication_year:2001,section:"第三章 已核实章节",reader_url:"/reader/test?page=3"}],source_status:"available"}];
  if(options.trailing)value.body_blocks.push({id:"44444444-4444-4444-8444-444444444444",type:"paragraph",text:"保留后文"});
  await page.context().addCookies([{name:"stl_access",value:"opaque-editor-contract",domain:"127.0.0.1",path:"/",httpOnly:true,sameSite:"Lax"}]);
  await page.route("**/api/**",async route=>{
    const req=route.request(),url=new URL(req.url());
    if(url.pathname==="/api/auth/me/")return route.fulfill({json:{id:1,email:"editor@example.test",display_name:"验收编辑",role:"admin",capabilities:["access_back_office","can_edit_metadata","can_publish_authority"],reading_preferences:{}}});
    if(url.pathname.endsWith("/work-notices/"))return route.fulfill({json:{count:0,results:[],checked_at:initial.saved_at}});
    if(url.pathname.endsWith(`/${issueId}/presence/`))return options.presenceFailure?route.fulfill({status:503,json:{detail:"协作状态暂时不可用"}}):route.fulfill({json:{participants:[{id:"1",name:"验收编辑",is_self:true,mode:"viewing",last_seen:initial.saved_at}],checked_at:initial.saved_at,expires_after_seconds:90,shared:true,notice:"显示最近90秒内实际连接状态；不代表内容已保存。"}});
    if(url.pathname.endsWith(`/${issueId}/suggestions/`)){
      if(req.method()==="POST"){dismissals.push(req.postDataJSON());if(discardFail){discardFail=false;return route.abort("failed");}discarded=true;return route.fulfill({json:{dismissed:true,key:"candidate-1"}});}
      return route.fulfill({json:{results:discarded?[]:[{key:"candidate-1",token:"opaque-test-candidate",kind:"concept",target:{type:"node",id:oldId},source:{type:"node",id:oldId,title:"隔离验收概念",summary:"供契约验收的资料说明",href:"/theories/nodes/contract"},reason:"匹配已保存文章关键词，请核对关系。"}],query:"隔离验收",kind:"all",batch:1,has_more:false,edit_version:value.edit_version,checked_at:initial.saved_at,notice:"建议尚未写入正文。"}});
    }
    if(url.pathname.endsWith(`/${issueId}/history/`))return route.fulfill({json:{count:1,next:null,previous:null,results:[{id:oldId,revision:1,status:"superseded",created_at:initial.saved_at,created_by:"另一位编辑",note:"保存草稿",is_current:false,block_count:1}]}});
    if(url.pathname===`/api/catalog/admin/recommendation-issues/${issueId}/`){
      if(req.method()==="PUT"){
        const body=req.postDataJSON();writes.push(body);
        expect(req.headers()["x-editor-owner"]).toBe("1");
        if(options.conflict)return route.fulfill({status:409,json:{detail:"另一位管理员已修改"}});
        if(fail){fail=false;return route.abort("failed");}
        value={...value,...body,edit_version:"v2",saved_revision:2,request_found:true,is_current_revision:true};return route.fulfill({json:value});
      }
      if(url.searchParams.has("request_id"))return route.fulfill({json:{...value,request_found:false}});
      if(url.searchParams.has("revision"))return route.fulfill({json:{...initial,title:"历史标题",viewed_revision_id:oldId,viewed_revision:1}});
      return route.fulfill({json:value});
    }
    if(url.pathname.endsWith(`/${issueId}/preview/`))return route.fulfill({json:value});
    return route.fulfill({json:{results:[],count:0,next:null,previous:null}});
  });
  await page.goto(`/admin/recommendations/issues/${issueId}`);
  await expect(page.getByRole("textbox",{name:"标题",exact:true})).toHaveValue(initial.title);
  return {writes,dismissals};
}

test("saved title autosaves after idle without publishing",async({page})=>{
  await page.clock.install();const state=await setup(page);
  await page.getByRole("textbox",{name:"标题",exact:true}).fill("修改后的专题");
  await page.clock.fastForward(10050);
  await expect(page.getByText("草稿已自动保存。",{exact:true})).toBeVisible();
  expect(state.writes).toHaveLength(1);expect(state.writes[0].autosave).toBe(true);
  expect(state.writes[0].request_id).toEqual(expect.any(String));
});
test("unknown response retries exactly the original command",async({page})=>{
  const state=await setup(page,{unknown:true});
  await page.getByRole("textbox",{name:"标题",exact:true}).fill("断线输入");
  await page.getByRole("button",{name:"保存",exact:true}).click();
  await expect(page.getByRole("button",{name:"查回保存结果"})).toBeVisible();
  await expect(page.getByRole("textbox",{name:"标题",exact:true})).toBeDisabled();
  await page.getByRole("button",{name:"查回保存结果"}).click();
  await expect(page.getByText("尚未查到这次保存。",{exact:false})).toBeVisible();
  await page.getByRole("button",{name:"重试原保存"}).click();
  await expect(page.getByText("草稿已保存。",{exact:true})).toBeVisible();
  expect(state.writes).toHaveLength(2);expect(state.writes[1]).toEqual(state.writes[0]);
  await page.getByRole("textbox",{name:"标题",exact:true}).fill("新一轮编辑");
  await expect(page.getByText("草稿已保存。",{exact:true})).toHaveCount(0);
  await expect(page.getByRole("button",{name:"保存",exact:true})).toBeEnabled();
});
test("reload offers local input without caching readonly source excerpts",async({page})=>{
  await setup(page,{source:true});
  await page.getByRole("textbox",{name:"标题",exact:true}).fill("尚未保存的输入");
  await expect.poll(()=>page.evaluate(()=>sessionStorage.getItem("stl:issue-draft:v1:1:11111111-1111-4111-8111-111111111111"))).toContain("尚未保存的输入");
  const raw=await page.evaluate(()=>sessionStorage.getItem("stl:issue-draft:v1:1:11111111-1111-4111-8111-111111111111"));expect(raw).not.toContain("真实来源只读");
  page.on("dialog",dialog=>dialog.accept());await page.reload();
  await page.getByRole("button",{name:"恢复本标签页输入"}).click();
  await expect(page.getByRole("textbox",{name:"标题",exact:true})).toHaveValue("尚未保存的输入");
});
test("source text stays readonly while guide remains editable",async({page})=>{
  await setup(page,{source:true});
  await page.getByRole("button",{name:/原文 验收原文/}).click();
  await expect(page.getByText("真实来源只读",{exact:true}).first()).toBeVisible();
  const source=page.getByRole("region",{name:"来源信息：验收原文"});
  const note=source.locator("[data-book-note]");
  await expect(note.locator("[data-book-author]")).toHaveText("验收作者");
  await expect(note.locator("[data-book-title]")).toHaveText("《验收原文》");
  await expect(note.locator("[data-book-chapter]")).toHaveText("第三章〈已核实章节〉");
  await expect(note.locator("[data-book-page]")).toHaveText("第iv页");
  await expect(source.getByText("验收作者",{exact:true})).toHaveCount(1);
  await expect(source.locator("dl")).toContainText("PDF 页3");
  await expect(source.getByText("准确修订版 · 验收出版社 · 2001",{exact:true})).toBeVisible();
  await expect(source.getByRole("link",{name:/查看原文/})).toHaveAttribute("href","/reader/test?page=3");
  await expect(page.getByRole("textbox",{name:"本页导读 / 说明"})).toHaveText("本页解释");
  expect(await page.locator("textarea,[contenteditable=true]").evaluateAll(rows=>rows.some(row=>(row instanceof HTMLTextAreaElement?row.value:row.textContent)==="真实来源只读"))).toBe(false);
});
test("a source picker opened before autosave follows the pending save lock",async({page})=>{
  await page.clock.install();const state=await setup(page,{unknown:true});
  await page.route(`**/api/catalog/admin/recommendation-issues/${issueId}/sources/**`,route=>route.fulfill({json:{count:1,next:null,previous:null,results:[{target:{type:"work",id:oldId,edition_id:oldId},source:{type:"work",id:oldId,title:"待插入验收材料",public_eligible:true}}]}}));
  await page.getByRole("textbox",{name:"标题",exact:true}).fill("即将自动保存");await page.getByRole("button",{name:"插入内容块",exact:true}).click();
  const picker=page.getByRole("dialog",{name:"插入内容块"});await picker.getByRole("button",{name:/^馆藏/}).click();await expect(picker.getByRole("button",{name:"使用这份材料"})).toBeEnabled();
  await page.clock.fastForward(10050);await expect.poll(()=>state.writes.length).toBe(1);await expect(picker.getByRole("button",{name:"使用这份材料"})).toBeDisabled();
  expect((state.writes[0].body_blocks as unknown[])).toHaveLength(1);
});
test("historical restore remains unsaved until explicit save",async({page})=>{
  await page.clock.install();const state=await setup(page);
  await page.getByLabel("更多编辑操作").click();await page.getByRole("button",{name:"版本历史",exact:true}).click();
  const history=page.getByRole("dialog",{name:"专题版本历史"});await history.getByRole("button",{name:/修订 1/}).click();
  await history.getByRole("button",{name:"将修订 1 恢复到编辑区"}).click();
  await expect(page.getByRole("textbox",{name:"标题",exact:true})).toHaveValue("历史标题");
  await page.clock.fastForward(15000);expect(state.writes).toHaveLength(0);
  await page.getByRole("button",{name:"保存",exact:true}).click();
  await expect.poll(()=>state.writes.length).toBe(1);expect(state.writes[0].restore_revision_id).toBe(oldId);
});
test("conflict preserves typed content and exposes explicit comparison",async({page})=>{
  await setup(page,{conflict:true});await page.getByRole("textbox",{name:"标题",exact:true}).fill("冲突中的输入");
  await page.getByRole("button",{name:"保存",exact:true}).click();
  await expect(page.getByRole("textbox",{name:"标题",exact:true})).toHaveValue("冲突中的输入");
  await page.getByRole("button",{name:"读取最新内容并比较"}).click();
  await expect(page.getByRole("heading",{name:"最新已保存内容"})).toBeVisible();
  await expect(page.getByRole("button",{name:"发布",exact:true})).toBeDisabled();
});
test("mobile edit preview structure and modal focus remain reachable",async({page})=>{
  await page.setViewportSize({width:390,height:844});await setup(page);
  const tabs=page.getByRole("navigation",{name:"编辑器视图"});await tabs.getByRole("button",{name:"预览",exact:true}).click();
  await expect(page.getByRole("heading",{name:initial.title,exact:true})).toBeVisible();
  await tabs.getByRole("button",{name:"结构",exact:true}).click();
  await page.getByRole("navigation",{name:"正文结构定位"}).getByRole("button",{name:/人工正文/}).click();
  await expect(page.getByRole("textbox",{name:"内容",exact:true})).toHaveText("人工正文");
  const insert=page.getByRole("button",{name:"插入内容块",exact:true});await insert.click();
  await expect(page.getByRole("dialog",{name:"插入内容块"})).toBeVisible();await page.keyboard.press("Escape");await expect(insert).toBeFocused();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth)).toBe(true);
});

test("formatting is saved on guide only and shared by the article preview",async({page})=>{
  const state=await setup(page,{source:true});await page.getByRole("button",{name:/原文 验收原文/}).click();
  const guide=page.getByRole("textbox",{name:"本页导读 / 说明"});await guide.fill("中文😀导读");
  await selectGuide(guide,0,4);
  await page.getByRole("button",{name:"加粗所选文字"}).click();
  await expect(guide.locator("strong,b")).toHaveText("中文😀");
  await page.getByRole("button",{name:"预览",exact:true}).click();
  await expect(page.getByRole("region",{name:"文章预览"}).locator("strong").filter({hasText:"中文😀"})).toBeVisible();
  await page.getByRole("button",{name:"保存",exact:true}).click();await expect.poll(()=>state.writes.length).toBe(1);
  const block=(state.writes[0].body_blocks as Array<Record<string,unknown>>)[0];expect(block.text_marks).toEqual([{start:0,end:4,kind:"strong"}]);expect(block).not.toHaveProperty("resolved_sources");
  expect(JSON.stringify(state.writes[0])).not.toContain("真实来源只读");
});
test("unsafe prose links cannot be applied",async({page})=>{
  await setup(page);await page.getByRole("button",{name:/导读 人工正文/}).click();
  await selectGuide(page.getByRole("textbox",{name:"内容",exact:true}),0,2);
  await page.getByRole("button",{name:"为所选文字添加链接"}).click();const dialog=page.getByRole("dialog",{name:"设置导读链接"});
  await dialog.getByRole("textbox",{name:"链接地址"}).fill("javascript:alert(1)");await expect(dialog.getByRole("button",{name:"应用链接"})).toBeDisabled();
  await dialog.getByRole("textbox",{name:"链接地址"}).fill("/topics/contract");await dialog.getByRole("button",{name:"应用链接"}).click();
  await page.getByRole("button",{name:"预览",exact:true}).click();
  await expect(page.getByRole("region",{name:"文章预览"}).getByRole("link",{name:"人工"})).toHaveAttribute("href","/topics/contract");
});
test("material insertion preserves the canonical target and remains a draft",async({page})=>{
  const state=await setup(page);await page.getByRole("button",{name:"智能材料建议",exact:true}).last().click();
  const panel=page.getByRole("region",{name:"智能材料建议"});await expect(panel.getByRole("heading",{name:"隔离验收概念"})).toBeVisible();
  expect(state.writes).toHaveLength(0);await panel.getByRole("button",{name:"插入到文章",exact:true}).click();
  await expect(panel).toBeHidden();
  await page.getByRole("button",{name:"智能材料建议",exact:true}).last().click();
  await expect(panel.getByRole("button",{name:"已在正文",exact:true})).toBeDisabled();expect(state.writes).toHaveLength(0);
  await page.keyboard.press("Escape");
  await expect(panel).toBeHidden();
  await page.getByRole("button",{name:"保存",exact:true}).click();await expect.poll(()=>state.writes.length).toBe(1);
  const added=(state.writes[0].body_blocks as Array<Record<string,unknown>>)[1];expect(added.target).toEqual({type:"node",id:oldId});expect(added).not.toHaveProperty("resolved_sources");expect(added.text).toBe("");
});
test("unknown discard retries the same receipt and never edits article",async({page})=>{
  const state=await setup(page,{unknownDiscard:true});await page.getByRole("button",{name:"智能材料建议",exact:true}).last().click();
  const panel=page.getByRole("region",{name:"智能材料建议"});await panel.getByRole("button",{name:"放弃这条建议"}).click();await panel.getByRole("button",{name:"重试放弃"}).click();
  await expect(panel.getByText("已放弃这条建议，当前正文保持原样。",{exact:true})).toBeVisible();expect(state.dismissals).toHaveLength(2);expect(state.dismissals[1]).toEqual(state.dismissals[0]);expect(state.writes).toHaveLength(0);
});
test("presence failure is shown explicitly without invented online people",async({page})=>{
  await setup(page,{presenceFailure:true});const panel=page.getByRole("region",{name:"协作与版本"});await expect(panel.getByText(/协作状态暂时不可用/)).toBeVisible();await expect(panel.getByText(/浏览中/)).toHaveCount(0);await expect(panel.getByRole("button",{name:"查看全部版本"})).toBeVisible();
});
test("mobile suggestions expose real material and close detail with keyboard",async({page})=>{
  await page.setViewportSize({width:390,height:844});await setup(page);await page.getByLabel("更多编辑操作").click();await page.getByRole("button",{name:"智能材料建议",exact:true}).last().click();
  const panel=page.getByRole("region",{name:"智能材料建议"});await panel.getByRole("button",{name:"概念",exact:true}).click();const button=panel.getByRole("button",{name:"查看",exact:true});await button.click();
  await expect(page.getByRole("dialog",{name:"材料建议详情"}).getByRole("link",{name:"打开资料原页 ↗"})).toHaveAttribute("href","/theories/nodes/contract");await page.keyboard.press("Escape");await expect(button).toBeFocused();expect(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth)).toBe(true);
});

test("inline rich formatting and text can be undone without changing readonly material",async({page})=>{
  await setup(page,{source:true});await page.getByRole("button",{name:/原文 验收原文/}).click();const guide=page.getByRole("textbox",{name:"本页导读 / 说明"});
  await guide.fill("中文😀导读");await selectGuide(guide,0,4);await page.getByRole("button",{name:"加粗所选文字"}).click();await expect(guide.locator("strong,b")).toHaveText("中文😀");
  await page.getByRole("button",{name:"撤销",exact:true}).click();await expect(guide.locator("strong,b")).toHaveCount(0);await expect(guide).toHaveText("中文😀导读");
  await page.getByRole("button",{name:"重做",exact:true}).click();await expect(guide.locator("strong,b")).toHaveText("中文😀");await expect(page.getByText("真实来源只读",{exact:true}).first()).toBeVisible();
});
test("rich input uses plain clipboard text and renders real list items",async({page})=>{
  await setup(page);await page.getByRole("button",{name:/导读 人工正文/}).click();const guide=page.getByRole("textbox",{name:"内容",exact:true});await selectGuide(guide,0,4);
  await guide.evaluate((root:HTMLElement)=>{const data=new DataTransfer();data.setData("text/plain","第一行\n第二行");data.setData("text/html",'<img src="bad" onerror="window.__badPaste=true">');root.dispatchEvent(new ClipboardEvent("paste",{clipboardData:data,bubbles:true,cancelable:true}));});
  await expect(guide).toHaveText("第一行\n第二行");await expect(guide.locator("img")).toHaveCount(0);await page.getByRole("button",{name:"切换无序列表"}).click();await expect(guide.locator("ul > li")).toHaveCount(2);await expect(guide.locator("ul > li").first()).toHaveText("第一行");
});

test("list conversion preserves blank lines and clear format is one undo step",async({page})=>{
  const state=await setup(page);await page.getByRole("button",{name:/导读 人工正文/}).click();const guide=page.getByRole("textbox",{name:"内容",exact:true});
  await guide.fill("第一行\n\n第三行");await selectGuide(guide,0,3);await page.getByRole("button",{name:"加粗所选文字"}).click();
  await page.getByRole("button",{name:"切换有序列表"}).click();await expect(guide.locator("ol > li")).toHaveCount(3);await expect(guide.locator("ol > li").nth(1)).toHaveText("");
  await page.getByRole("button",{name:"清除格式",exact:true}).click();await expect(guide.locator("ol,strong,b")).toHaveCount(0);
  await page.getByRole("button",{name:"撤销",exact:true}).click();await expect(guide.locator("ol > li")).toHaveCount(3);await expect(guide.locator("strong")).toHaveText("第一行");
  await page.getByRole("button",{name:"保存",exact:true}).click();await expect.poll(()=>state.writes.length).toBe(1);
  expect((state.writes[0].body_blocks as Array<Record<string,unknown>>)[0]).toMatchObject({text:"第一行\n\n第三行",text_style:"ordered",text_marks:[{start:0,end:3,kind:"strong"}]});
});
test("IME composition pauses autosave and commits one completed input",async({page})=>{
  await page.clock.install();const state=await setup(page);await page.getByRole("button",{name:/导读 人工正文/}).click();const guide=page.getByRole("textbox",{name:"内容",exact:true});
  await guide.evaluate((root:HTMLElement)=>{root.focus();root.dispatchEvent(new CompositionEvent("compositionstart",{bubbles:true}));root.textContent="正在输入中文";root.dispatchEvent(new InputEvent("input",{bubbles:true,inputType:"insertCompositionText",data:"中文",isComposing:true}));});
  await page.clock.fastForward(15000);expect(state.writes).toHaveLength(0);await expect(page.getByRole("button",{name:"保存",exact:true})).toBeDisabled();
  await guide.evaluate((root:HTMLElement)=>root.dispatchEvent(new CompositionEvent("compositionend",{bubbles:true,data:"中文"})));await page.clock.fastForward(10050);await expect.poll(()=>state.writes.length).toBe(1);expect((state.writes[0].body_blocks as Array<{text:string}>)[0].text).toBe("正在输入中文");
});

// Deferred 2026-10-24 input safeguards; defined only, not run during development.
for (const field of ["标题", "导语"] as const) test(`${field} composition also pauses autosave and structural navigation`,async({page})=>{
  await page.clock.install();const state=await setup(page);const input=page.getByRole("textbox",{name:field,exact:true});
  await input.evaluate((root:HTMLInputElement|HTMLTextAreaElement)=>{
    root.focus();root.dispatchEvent(new CompositionEvent("compositionstart",{bubbles:true}));
    const prototype=root instanceof HTMLInputElement?HTMLInputElement.prototype:HTMLTextAreaElement.prototype;
    Object.getOwnPropertyDescriptor(prototype,"value")!.set!.call(root,"中文输入尚未确认");
    root.dispatchEvent(new InputEvent("input",{bubbles:true,inputType:"insertCompositionText",data:"中文",isComposing:true}));
  });
  await page.clock.fastForward(15000);expect(state.writes).toHaveLength(0);
  await expect(page.getByRole("button",{name:"保存",exact:true})).toBeDisabled();
  await expect(page.getByRole("button",{name:"插入内容块",exact:true})).toBeDisabled();
  await input.evaluate(root=>root.dispatchEvent(new CompositionEvent("compositionend",{bubbles:true,data:"中文"})));
  await page.clock.fastForward(10050);await expect.poll(()=>state.writes.length).toBe(1);
  expect(state.writes[0][field==="标题"?"title":"introduction"]).toBe("中文输入尚未确认");
});
test("touch-style selection changes format the exact selection without mouseup",async({page})=>{
  await page.setViewportSize({width:390,height:844});await setup(page);
  await page.getByRole("button",{name:/导读 人工正文/}).click();const guide=page.getByRole("textbox",{name:"内容",exact:true});
  await guide.evaluate(root=>{root.focus();const range=document.createRange();range.setStart(root.firstChild!,0);range.setEnd(root.firstChild!,2);const selected=window.getSelection();selected?.removeAllRanges();selected?.addRange(range);document.dispatchEvent(new Event("selectionchange"));});
  await page.getByRole("button",{name:"加粗所选文字"}).click();await expect(guide.locator("strong,b")).toHaveText("人工");
});
test("an internal block drop over prose never inserts the block identifier",async({page})=>{
  await setup(page);await page.getByRole("button",{name:/导读 人工正文/}).click();const guide=page.getByRole("textbox",{name:"内容",exact:true});
  await guide.evaluate((root,id)=>{const data=new DataTransfer();data.setData("application/x-stl-article-block",id);data.setData("text/plain",id);root.dispatchEvent(new DragEvent("drop",{bubbles:true,cancelable:true,dataTransfer:data}));},blockId);
  await expect(guide).toHaveText("人工正文");
});

test("source search locates the original page and a preview returns to the matching guide",async({page})=>{
  const state=await setup(page,{source:true,trailing:true});
  const index=page.getByRole("navigation",{name:"正文结构定位"});
  await index.getByRole("button",{name:"出处",exact:true}).click();
  const lookup=index.getByRole("textbox",{name:"查找正文和出处"});
  await lookup.fill("已核实章节");
  await expect(index.getByRole("button",{name:/定位第1段/})).toContainText("验收原文");
  await lookup.press("Enter");
  const guide=page.getByRole("textbox",{name:"本页导读 / 说明"});
  await guide.fill("待核的导读");
  await page.getByRole("button",{name:"预览",exact:true}).click();
  const proof=page.getByRole("region",{name:"文章预览"});
  await proof.getByRole("button",{name:"手机",exact:true}).click();
  await expect(proof).toContainText("真实来源只读");
  await expect(proof).toContainText("待核的导读");
  await proof.getByRole("button",{name:"编辑第 1 块"}).click();
  await expect(guide).toHaveText("待核的导读");
  await expect(lookup).toHaveValue("已核实章节");
  expect(state.writes).toHaveLength(0);
});

test("inline writing continues at the current paragraph and preserves the following text",async({page})=>{
  const state=await setup(page,{trailing:true});
  const first=page.locator("#editor-block-"+blockId);
  const before=await first.locator("p").first().evaluate(el=>getComputedStyle(el).fontSize);
  await first.locator("p").first().click();
  const prose=page.getByRole("textbox",{name:"内容",exact:true});
  await expect(prose).toHaveCSS("font-size",before);
  await prose.press("Control+Enter");
  await expect(prose).toHaveText("");
  await prose.fill("新的一段");
  await prose.press("Control+s");
  await expect.poll(()=>state.writes.length).toBe(1);
  const blocks=state.writes[0].body_blocks as Array<{text:string}>;
  expect(blocks.map(block=>block.text)).toEqual(["人工正文","新的一段","保留后文"]);
});

test("arrangement counts belong to this issue and include unused types",async({page})=>{
  await setup(page,{source:true,trailing:true});
  const nav=page.getByRole("navigation",{name:"正文结构定位"});
  await nav.getByRole("button",{name:"编排",exact:true}).click();
  const kinds=nav.getByRole("combobox",{name:"本期内容类型与数量"});
  await expect(kinds.locator('option[value="evidence"]')).toHaveText("原文（1）");
  await expect(kinds.locator('option[value="comparison"]')).toHaveText("比较（0）");
  await kinds.selectOption("comparison");
  await expect(nav.getByText("本期尚未使用这类内容。")).toBeVisible();
  await kinds.selectOption("evidence");
  await nav.getByRole("textbox",{name:"查找正文和出处"}).fill("真实来源只读");
  await nav.getByRole("button",{name:/定位第1段/}).click();
  await expect(page.getByRole("textbox",{name:"本页导读 / 说明"})).toHaveText("本页解释");
});

for (const drag of [true,false]) test(drag?"drag a source in the chapter board and undo it":"place a source on a small screen and return to its guide",async({page})=>{
  if (!drag) await page.setViewportSize({width:320,height:760});
  const state=await setup(page,{source:true,trailing:true});
  await page.getByRole("button",{name:"全篇编排",exact:true}).click();
  const board=page.getByRole("region",{name:"全篇编排"});
  await board.getByRole("button",{name:/书摘与引文/}).click();
  await expect(board).toContainText("第三章〈已核实章节〉");
  await expect(board).toContainText("第iv页");
  await expect(board).toContainText("真实来源只读");
  await board.getByRole("button",{name:"全篇",exact:true}).click();
  const handle=board.getByRole("button",{name:"移动第 1 段",exact:true});
  if (drag) await handle.dragTo(board.getByRole("button",{name:/打开第 2 段/}));
  else {
    await handle.click();
    const dialog=page.getByRole("dialog",{name:"移动材料"});
    await dialog.getByRole("combobox").selectOption("44444444-4444-4444-8444-444444444444");
    await dialog.getByRole("button",{name:"确认移动"}).click();
  }
  await expect(board.getByRole("status")).toContainText("原文已移至第 2 段");
  await expect(board.getByRole("button",{name:/打开第 2 段/})).toContainText("原文");
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await board.getByRole("button",{name:"撤销移动"}).click();
  await board.getByRole("button",{name:/打开第 1 段/}).click();
  await expect(page.getByRole("textbox",{name:"本页导读 / 说明"})).toHaveText("本页解释");
  const source=page.getByRole("region",{name:"来源信息：验收原文"});
  await expect(source.locator("[data-book-note]")).toContainText("已核实章节");
  await expect(source).toContainText("真实来源只读");
  expect(state.writes).toHaveLength(0);
});
