// Isolated Django responses, an in-process workerd and a browser virtual authenticator.
const assert = require("node:assert/strict"), fs = require("node:fs"), path = require("node:path");
const {createHash,randomUUID,randomBytes}=require("node:crypto");
const bundled=require("./bundle.cjs")(process.env.WEB);
const {Miniflare,convertV4MiniflareOptions}=require(path.join(process.env.WEB,"node_modules/miniflare"));
const read=f=>fs.readFileSync(path.join(__dirname,f),"utf8");
const input=JSON.parse(fs.readFileSync(0,"utf8"));
const root=path.join(process.env.WEB,"dist/server");
const modules=["index.js",...fs.readdirSync(root,{recursive:true}).filter(f=>f.endsWith(".js")&&f!=="index.js")]
  .map(f=>({type:"ESModule",path:path.join(root,f)}));
const mf=new Miniflare(convertV4MiniflareOptions({cf:false,workers:[{
  name:"test",modules:true,script:read("../library.mjs").replace("export default {async fetch","const gateway={async fetch")+
    "export default {fetch: (req,env,ctx) => req.headers.has('x-fixture-online') ? env.ONLINE.fetch(req) : gateway.fetch(req,env,ctx)};",
  assets:{directory:path.join(process.env.WEB,"dist/client"),binding:"ASSETS",routerConfig:{has_user_worker:true},assetConfig:{html_handling:"none"}},
  compatibilityDate:"2026-05-22",serviceBindings:{STL_RECORDS:"records",PUBLISHED_WEB:"web",ONLINE:"online",STL_CATALOG:"published"},
  bindings:{STL_RECORDS_MODE:"rehearsal"},outboundService:()=>{throw Error("no network");}
},{
  name:"online",modules:true,script:read("../library.mjs"),compatibilityDate:"2026-05-22",
  serviceBindings:{STL_RECORDS:"records"},bindings:{STL_PASSKEY_ENROLLMENT:"1"},
  outboundService:()=>{throw Error("no network");}
},{
  name:"web",modules,modulesRoot:root,compatibilityDate:"2026-05-22",
  compatibilityFlags:["nodejs_compat","nodejs_compat_populate_process_env"],
  bindings:{STL_PUBLISHED_READS:"1",ALLOW_DEMO_FALLBACK:"false"},
  outboundService:()=>{throw Error("no network");},
  serviceBindings:{STL_CATALOG:"published",STL_RECORDS:"records"}
},{name:"published",modules:true,script:read("catalog.mjs"),compatibilityDate:"2026-05-22",
  bindings:{RELEASE_ID:"fixture"},r2Buckets:["EDITION"],outboundService:()=>{throw Error("no network");}
},{name:"records",modules:true,
  serviceBindings:{STL_CATALOG:"published"},
  script:bundled,compatibilityDate:"2026-05-22",d1Databases:["DB"],r2Buckets:["PRIVATE","READING"],
  bindings:{RECORD_KEY:input.key,ENROLLMENT_KEY:input.enrollKey},outboundService:()=>{throw Error("no network");}}]}));
const origin="https://books.winstonmo.com", {workspace,source,reader,editor}=input;
const detailURL="/works/"+input.published.edition.public_slug;
const notes="/api/reading/annotations/", base="/api/catalog/admin/library/works/"+workspace.context.work_id+"/";
async function run() {
  const db=await mf.getD1Database("DB","records"), bucket=await mf.getR2Bucket("PRIVATE","records");
  const catalogue=await mf.getR2Bucket("EDITION","published");
  for(const [url,payload] of [["/site-config/",input.config],[detailURL+"/",input.published]])
    await catalogue.put("fixture/api/catalog"+url,JSON.stringify(payload),{httpMetadata:{contentType:"application/json"}});
  const web=await mf.getWorker("web");
  const guest=await web.fetch(origin+detailURL,{redirect:"manual",headers:{accept:"text/html"}});
  assert.equal(guest.status,200);
  const html=await guest.text();
  assert.ok(html.includes("登录阅读") && !html.includes("/reader/"+source.asset));
  await catalogue.put("fixture/render"+detailURL,html,{httpMetadata:{contentType:"text/html; charset=utf-8"}});
  for(const sql of read("schema.sql").replace(/^--.*$/gm,"").split(";")) if(sql.trim()) await db.prepare(sql).run();
  for(const user of [reader,editor]){
    const sha=createHash("sha256").update(user.cookie).digest("hex");
    await bucket.put("accounts/"+user.id+"-"+user.generation+".json",JSON.stringify({...user.profile,generation:user.generation}));
    await db.prepare("INSERT INTO identities(actor,generation,handle) VALUES(?,?,?)")
      .bind(user.id,user.generation,randomBytes(32).toString("hex")).run();
    await db.prepare("INSERT INTO sessions(access_hash,actor,generation,expires,renew_until,remember) VALUES(?,?,?,?,?,0)")
      .bind(sha,user.id,user.generation,user.expires,user.expires).run();
    await bucket.put("history/"+user.history.hash,Buffer.from(user.history.sealed,"base64"));
    await db.prepare("INSERT INTO grants(actor,generation,asset,document,work_id,edition,can_note,can_edit,expires,history,can_read) VALUES(?,?,?,?,?,?,?,?,?,?,1)")
      .bind(user.id,user.generation,source.asset,source.document,workspace.context.work_id,
        workspace.context.edition_id,1,+(user===editor),user.expires+30*86400,user.history.hash).run();
    for(const id of user.history.note_ids)
      await db.prepare("INSERT INTO prior_notes(note_id,actor,asset,history) VALUES(?,?,?,?)")
        .bind(id,user.id,source.asset,user.history.hash).run();
  }
  for(const [label,data] of Object.entries({workspace,source}))
    await bucket.put("records/"+source.document+"/"+label+".json",JSON.stringify(data));
  const prefix="records/"+source.document+"/";
  const reading=await mf.getR2Bucket("READING","records");
  await reading.put("reading-v1/"+source.sha+".pdf",Buffer.from(input.pdf,"base64"),{customMetadata:{sha256:source.sha}});
  for(const p of input.pages)await bucket.put(prefix+"page-"+p.page_index+".json",JSON.stringify(p));
  const pdf=origin+"/api/distribution/assets/"+source.asset+"/file/";
  assert.equal((await mf.dispatchFetch(pdf)).status,401);
  const chunk=await mf.dispatchFetch(pdf,{headers:{range:"bytes=0-4",cookie:"stl_access="+reader.cookie}});
  assert.equal(chunk.status,206);
  assert.equal(await chunk.text(),"%PDF-");
  async function call(url,user,payload,status=200,owner=user.id,site=origin){
    const body=payload?JSON.stringify(payload):undefined;
    const response=await mf.dispatchFetch(origin+url,{method:body?"POST":"GET",body,headers:{
      cookie:"stl_access="+user.cookie,origin:site,"X-Reader-Owner":owner,"X-Editor-Owner":owner,
      ...(body?{"content-length":String(Buffer.byteLength(body)),"content-type":"application/json"}:{})}});
    const data=await response.json();
    assert.equal(response.status,status,url.split("?")[0]+" "+response.status);
    assert.match(response.headers.get("cache-control"),/no-store/);
    return data;
  }
  const note={asset:source.asset,page:source.pages[0],request_id:randomUUID(),kind:"note",body:"合成笔记",
    tags:["合成标签"],quote:"合成原文",color:"yellow",selector:{type:"TextQuoteSelector",page_index:1,exact:"合成原文",bboxes:[[1,2,3,4]]}};
  await call(notes,reader,note,403,editor.id);
  await call(notes,reader,note,403,reader.id,"https://other.invalid");
  await call(notes,reader,{...note,page:source.pages[1]},400);
  const previous=reader.history.note_ids[0], prior=await call(notes+previous+"/",reader);
  assert.equal(prior.body_text,"原有合成笔记");
  assert.deepEqual(prior.tags,["既有标签"]);
  assert.equal(prior.page,source.pages[1]);
  await call(notes+previous+"/",editor,undefined,404);
  await call(notes,reader,{...note,request_id:previous},409);
  const marks="/api/reading/bookmarks/?asset="+source.asset;
  assert.equal((await call(marks,reader)).results[0].label,"第二页书签");
  assert.equal((await call(marks,editor)).count,0);
  for(const hash of [null,reader.history.hash,editor.history.hash]){
    await db.prepare("UPDATE grants SET history=? WHERE actor=?").bind(hash,editor.id).run();
    if(hash!==editor.history.hash)await call(marks,editor,undefined,503);
  }
  const record=await call(notes,reader,note,201);
  assert.equal(record.id,note.request_id);
  assert.equal(record.body_text,note.body);
  assert.deepEqual(record.selector,note.selector);
  assert.deepEqual(await call(notes,reader,note,201),record);
  await call(notes,reader,{...note,body:"不同内容"},409);
  assert.deepEqual(await call(notes+note.request_id+"/",reader),record);
  await call(notes+note.request_id+"/",editor,undefined,404);
  assert.equal((await call(notes+"?asset="+source.asset,editor)).count,0);
  assert.deepEqual((await call(notes+"?asset="+source.asset,reader)).results,[record,prior]);
  assert.deepEqual((await call(notes+"?asset="+source.asset+"&page="+source.pages[1],reader)).results,[prior]);
  const url=base+"?edition="+workspace.context.edition_id;
  const initial=await call(url,editor);
  const draft={edition_id:workspace.context.edition_id,sections:{work:{...initial.data.work,abstract:"合成简介甲"}},
    edit_version:initial.editing.edit_version,request_id:randomUUID(),suggestions:[],confirm_sections:[]};
  await call(base+"edits/",reader,draft,403);
  await call(base+"edits/",editor,{...draft,confirm_sections:["work"]},400);
  await call(base+"edits/",editor,{...draft,sections:{work:{abstract:"A",title:"B"}}},400);
  const saved=await call(base+"edits/",editor,draft);
  assert.equal(saved.data.work.abstract,"合成简介甲");
  assert.ok((await call(base+"edits/",editor,draft)).save_result.replayed);
  await call(base+"edits/",editor,{...draft,request_id:randomUUID()},409);
  const next={...draft,sections:{work:{abstract:"合成简介乙"}},request_id:randomUUID(),edit_version:saved.editing.edit_version};
  const raced=await Promise.allSettled([call(base+"edits/",editor,next),call(base+"edits/",editor,{...next,request_id:randomUUID()})]);
  assert.equal(raced.filter(x=>x.status==="fulfilled").length,1);
  assert.equal(raced.find(x=>x.status==="rejected").reason.actual,409);
  assert.equal((await call(url,editor)).data.work.abstract,"合成简介乙");
  await editInBrowser(db,pdf);
  await db.prepare("UPDATE grants SET disabled=1 WHERE actor=?").bind(reader.id).run();
  assert.equal((await mf.dispatchFetch(pdf,{headers:{range:"bytes=0-4",cookie:"stl_access="+reader.cookie}})).status,403);
  await call(notes+"?asset="+source.asset,reader,undefined,403);
  await db.prepare("UPDATE grants SET expires=0").run();
  await call(url,editor,undefined,403);
  const rows=(await db.prepare("SELECT * FROM journal ORDER BY seq").all()).results;
  assert.equal(rows.length,5);
  for(const row of rows) row.sealed=Buffer.from(row.sealed).toString("base64");
  process.stdout.write(JSON.stringify(rows));
}
async function auth(path,cookie,status,body={},site=origin){
  const r=await mf.dispatchFetch(origin+"/api/auth/"+path+"/",{
    method:body?"POST":"GET",body:body?JSON.stringify(body):undefined,
    headers:{"content-type":"application/json",origin:site,cookie,
      ...(path.startsWith("passkeys/bind/")?{"x-fixture-online":"1"}:{})}});
  assert.equal(r.status,status,path+" returned "+r.status);
  assert.match(r.headers.get("cache-control")||"",/no-store/,path+" "+r.status+" response lacks no-store");
  return r;
}
async function editInBrowser(db,pdf) {
  const {chromium}=require(path.join(process.env.WEB,"node_modules/playwright-core"));
  const browser=await chromium.launch({channel:"msedge",headless:true,timeout:15000});
  const context=await browser.newContext({serviceWorkers:"block",reducedMotion:"reduce"});
  const page=await context.newPage(), errors=[];
  const cdp=await context.newCDPSession(page);
  await cdp.send("WebAuthn.enable");
  const {authenticatorId}=await cdp.send("WebAuthn.addVirtualAuthenticator",{options:{protocol:"ctap2",transport:"internal",
    hasResidentKey:true,hasUserVerification:true,isUserVerified:true,automaticPresenceSimulation:true}});
  let online=false,loginReplay,enrol;
  page.setDefaultTimeout(6000);
  await context.route("**/*",async route=>{
    const req=route.request(),u=new URL(req.url());
    if(u.origin!==origin)return route.abort();
    const headers=await req.allHeaders();
    if(online && u.pathname==="/api/auth/login/"){
      if(req.method()==="GET")return route.fulfill({json:enrol.entry});
      const posted=req.postDataJSON();
      if(!Object.keys(enrol.data).every(k=>posted[k]===enrol.data[k]))
        return route.fulfill({status:400,json:{detail:"unexpected login parameters"}});
      await context.addCookies([["stl_access",enrol.access],["__Host-stl_bind",enrol.bind]]
        .map(([name,value])=>({name,value,url:origin,secure:true,httpOnly:true,sameSite:"Strict"})));
      return route.fulfill({json:enrol.result});
    }
    if(u.pathname==="/api/auth/passkeys/login/finish/")loginReplay=[headers.cookie,req.postDataJSON()];
    for(const k of ["host","connection","accept-encoding","if-none-match","if-modified-since"])delete headers[k];
    const init={method:req.method(),headers,body:req.postDataBuffer()||undefined};
    if(online && u.pathname.startsWith("/api/auth/passkeys/bind/"))headers["x-fixture-online"]="1";
    const r=await mf.dispatchFetch(u.href,init);
    if(!r.ok)errors.push([req.method(),u.pathname.split("/").slice(1,5).join("/"),r.status]);
    const out=Object.fromEntries(r.headers);
    if(out["set-cookie"])out["set-cookie"]=r.headers.getSetCookie().join("\n");
    for(const k of ["content-length","content-encoding","transfer-encoding","connection"])delete out[k];
    await route.fulfill({status:r.status,headers:out,body:Buffer.from(await r.arrayBuffer())});
  });
  async function signIn(account,target){
    enrol=account;
    const grant="__Host-stl_bind="+enrol.bind, signed=grant+"; stl_access="+enrol.access;
    await auth("passkeys/bind/options","",403);
    await auth("passkeys/bind/options","__Host-stl_bind="+enrol.expired+"; stl_access="+enrol.old_access,403);
    await auth("passkeys/bind/options",grant+"; stl_access="+editor.cookie,403);
    await auth("passkeys/bind/options",signed,403,{},"https://other.invalid");
    online=true;
    const loginURL=origin+"/login?next="+encodeURIComponent(target);
    await page.goto(loginURL);
    await page.locator('input[name="bindPasskey"]').check();
    await page.locator('input[name="email"]').fill(enrol.data.email);
    await page.locator('input[name="password"]').fill(enrol.data.password);
    await page.locator('form.auth-form button[type="submit"]').click();
    await page.getByText("通行密钥已绑定",{exact:false}).waitFor();
    await auth("passkeys/bind/options",signed,403);
    online=false;
    await context.clearCookies();
    await page.evaluate(()=>{localStorage.clear();sessionStorage.clear();});
    if(account===input.enrol){
      await Promise.all([page.waitForResponse(r=>r.url()===origin+"/api/auth/token/refresh/"),page.goto(origin+target)]);
      assert.equal(await page.locator('a[href*="/reader/"]').count(),0);
      await page.getByRole("link",{name:"登录阅读",exact:true}).click();
      await page.locator("dialog.auth-session-dialog").waitFor();
    }else await page.goto(loginURL);
    await page.getByRole("button",{name:"使用通行密钥登录"}).waitFor();
    await page.locator('input[name="remember"]').check();
    await Promise.all([page.waitForResponse(r=>r.url()===origin+"/api/auth/passkeys/login/finish/"&&r.status()===200),
      page.getByRole("button",{name:"使用通行密钥登录"}).click()]);
    await page.waitForURL(origin+target);
    await auth("passkeys/login/finish",loginReplay[0],401,loginReplay[1]);
    return loginURL;
  }
  try{
    await signIn(input.staff,"/admin/library/works/"+workspace.context.work_id+"?edition="+workspace.context.edition_id);
    await page.getByRole("button",{name:"基本信息",exact:true}).click();
    const field=page.locator('[data-field="abstract"] textarea').first();
    assert.equal(await field.inputValue(),"合成简介乙");
    await field.fill("合成简介丙");
    const [done]=await Promise.all([
      page.waitForResponse(r=>r.url()===origin+base+"edits/"&&r.request().method()==="POST"),
      page.locator(".workflow-editor-header").getByRole("button",{name:"保存",exact:true}).click()
    ]);
    assert.equal(done.status(),200);
    await page.getByText("本页所有书目修改已保存",{exact:false}).first().waitFor();
    await page.reload();
    await page.getByRole("button",{name:"基本信息",exact:true}).click();
    assert.equal(await field.inputValue(),"合成简介丙");
    await context.clearCookies();
    await cdp.send("WebAuthn.clearCredentials",{authenticatorId});
    await signIn(input.enrol,detailURL);
    await page.getByRole("button",{name:/知道了，开始浏览/}).click();
    await page.getByRole("link",{name:/开始阅读/}).first().click();
    await page.waitForURL(origin+"/reader/"+source.asset);
    const loginURL=origin+"/login?next="+encodeURIComponent("/reader/"+source.asset+"?page=1");
    const text=page.locator('.pdf-page-shell[data-page-number="1"] .pdf-native-text-layer span').first();
    await text.waitFor({timeout:12000});
    await page.waitForLoadState("networkidle");
    await text.evaluate(element=>{
      const range=document.createRange();range.selectNodeContents(element);
      const sel=window.getSelection();sel.removeAllRanges();sel.addRange(range);
    });
    await page.locator(".reader-document").dispatchEvent("mouseup");
    await page.getByRole("toolbar",{name:"所选文字操作"}).getByRole("button",{name:"记笔记",exact:true}).click();
    const composer=page.locator(".reader-note-editor");
    await composer.getByRole("textbox",{name:"笔记内容"}).fill("浏览器合成笔记");
    const [saved]=await Promise.all([
      page.waitForResponse(r=>r.url()===origin+notes&&r.request().method()==="POST"),
      composer.getByRole("button",{name:"保存笔记",exact:true}).click()
    ]);
    assert.equal(saved.status(),201);
    const created=await saved.json();
    assert.equal(created.body_text,"浏览器合成笔记");
    assert.equal(created.page,source.pages[0]);
    assert.equal(created.id,saved.request().postDataJSON().request_id);
    await composer.waitFor({state:"hidden"});
    const [restored]=await Promise.all([
      page.waitForResponse(r=>r.url().startsWith(origin+notes+"?asset=")),
      page.reload()
    ]);
    const rows=(await restored.json()).results;
    assert.ok(rows.some(x=>x.id===created.id && x.body_text===created.body_text));
    assert.ok(rows.some(x=>x.id===reader.history.note_ids[0] && x.body_text==="原有合成笔记"));
    const jar=async()=> (await context.cookies(origin+"/api/auth/")).filter(c=>c.name.startsWith("stl_"));
    const line=cookies=>cookies.map(c=>c.name+"="+c.value).join("; ");
    const session=await jar(), original=line(session);
    assert.equal(session.length,2);
    assert.ok(session.every(c=>c.secure&&c.httpOnly&&c.expires>Date.now()/1000));
    assert.equal(session.find(c=>c.name==="stl_refresh").path,"/api/auth/");
    assert.equal(String((await (await auth("me",original,200,null)).json()).id),reader.id);
    await db.prepare("UPDATE sessions SET expires=0 WHERE credential IS NOT NULL").run();
    await auth("me",original,401,null);
    const [refreshed]=await Promise.all([page.waitForResponse(r=>r.url()===origin+"/api/auth/token/refresh/"),
      page.reload()]);
    assert.equal(refreshed.status(),200);
    await text.waitFor({timeout:12000});
    const renewed=line(await jar());
    await auth("token/refresh",original,401);
    await auth("me",original,401,null);
    await auth("me",renewed,200,null);
    await auth("logout",renewed,204);
    await auth("me",renewed,401,null);
    await auth("token/refresh",renewed,401);
    assert.equal((await mf.dispatchFetch(pdf,{headers:{range:"bytes=0-4",cookie:renewed}})).status,403);
    await context.clearCookies();
    await page.goto(loginURL);
    await page.getByRole("button",{name:"使用通行密钥登录"}).click();
    await text.waitFor({timeout:12000});
    const temporary=await jar();
    assert.ok(temporary.length===2 && temporary.every(c=>c.expires===-1));
    await db.prepare("UPDATE credentials SET enabled=0 WHERE actor=?").bind(reader.id).run();
    await auth("me",line(temporary),401,null);
    await auth("token/refresh",line(temporary),401);
    const blocked=await mf.dispatchFetch(origin+detailURL,{headers:{cookie:line(temporary)}});
    assert.equal(blocked.status,200);
    assert.match(blocked.headers.get("cache-control"),/no-store/);
    const html=await blocked.text();
    assert.ok(html.includes("登录阅读") && !html.includes("/reader/"+source.asset));
    assert.equal((await mf.dispatchFetch(pdf,{headers:{range:"bytes=0-4",cookie:line(temporary)}})).status,403);
  }catch(e){
    console.error(JSON.stringify(errors.slice(-4)));
    throw e;
  }finally{await browser.close();}
}
run().catch(err=>{console.error(err.message,err.stack.split("\n")[1]);process.exitCode=1}).finally(()=>mf.dispose());
