// Rehearse the same URL and built web app. No external connection, production cookies or DNS change.
const fs = require("node:fs"), path = require("node:path"), assert = require("node:assert/strict");
const {createHash} = require("node:crypto");
const web = path.resolve(process.argv[2]), source = path.resolve(process.argv[3]);
const {Miniflare, convertV4MiniflareOptions} = require(path.join(web,"node_modules/miniflare"));
const {chromium} = require(path.join(web,"node_modules/playwright-core"));
const root = path.join(web,"dist/server"), origin = "https://books.winstonmo.com";
const modules = ["index.js", ...fs.readdirSync(root,{recursive:true}).filter(f=>f.endsWith(".js") && f!=="index.js")]
  .map(f => ({type:"ESModule",path:path.join(root,f)}));
const read = f => fs.readFileSync(path.join(source,f));
const json = f => JSON.parse(read(f));
const requests = [], misses = [], escape = [];
const output=process.argv[4] && path.resolve(process.argv[4]);
const integrated=process.env.STL_EXERCISE_RECORDS==="1";
let live=false, storageDown=false, onlineWrites=0, writeStatus=504;
const files={};
if(output) fs.mkdirSync(output,{mode:0o700});
async function storeObject(bucket,key,value,type) {
  await bucket.put("check"+key,value,{httpMetadata:{contentType:type}});
  if(output){
    const hash=createHash("sha256").update(value).digest("hex");
    const file=path.join(output,hash);
    if(!fs.existsSync(file))fs.writeFileSync(file,value,{flag:"wx",mode:0o600});
    files[key]={hash,type};
  }
}
const base = {compatibilityDate:"2026-05-22",outboundService:r=>{
  escape.push(new URL(r.url).pathname);
  return new Response(null,{status:503});
}};
const mf = new Miniflare(convertV4MiniflareOptions({cf:false,workers:[
  {...base,name:"gateway",modules:true,script:fs.readFileSync(path.join(__dirname,"../library.mjs"),"utf8"),
   assets:{directory:path.join(web,"dist/client"),binding:"ASSETS",routerConfig:{has_user_worker:true},assetConfig:{html_handling:"none"}},
   bindings:integrated?{STL_RECORDS_MODE:"standby-rehearsal",STL_RELEASE:"check",STL_STATIC_PAGES:"1"}:{},
   ...(integrated?{d1Databases:{STL_STATE:"fixture-state"}}:{}),
   serviceBindings:{...(integrated?{}:{PUBLISHED_WEB:"web"}),STL_CATALOG:"published",...(integrated?{STL_RECORDS:"records"}:{})},
   outboundService:r=>{
     const u=new URL(r.url);
     if(u.origin!==origin) escape.push(u.origin);
     requests.push(u.pathname);
     if(integrated && live){
       if(r.method==="POST"){onlineWrites++;return new Response(null,{status:writeStatus});}
       if(storageDown && u.pathname==="/api/ready/" && r.headers.get("x-stl-storage-probe")==="1")
         return Response.json({status:"not_ready",database:true,pending_migrations:0},{status:503});
       return Response.json({status:"ready",database:true,pending_migrations:0});
     }
     return new Response(null,{status:502});
   }},
  {...base,name:"web",modulesRoot:root,modules,compatibilityFlags:["nodejs_compat","nodejs_compat_populate_process_env"],
   bindings:{STL_CLIENT_PAGES:"1",STL_PUBLISHED_READS:"1",ALLOW_DEMO_FALLBACK:"false"},
   serviceBindings:{STL_CATALOG:"published",...(integrated?{STL_RECORDS:"records"}:{})}},
  ...(integrated?[{...base,name:"records",modules:true,script:require("./bundle.cjs")(web),
    serviceBindings:{STL_CATALOG:"published"},d1Databases:{DB:"fixture-state"},r2Buckets:["PRIVATE","READING"]}]:[]),
  {...base,name:"published",modules:true,script:fs.readFileSync(path.join(__dirname,"catalog.mjs"),"utf8"),
   bindings:{RELEASE_ID:"check"},r2Buckets:["EDITION"]}
]}));

async function seed() {
  if(integrated){
    const db=await mf.getD1Database("DB","records");
    const sql=fs.readFileSync(path.join(__dirname,"schema.sql"),"utf8");
    for(const statement of sql.replace(/^--.*$/gm,"").split(";")) if(statement.trim())await db.prepare(statement).run();
  }
  const bucket = await mf.getR2Bucket("EDITION","published");
  const index = json("index.json");
  for(const [uri,info] of Object.entries(index)){
    assert.match(info.hash,/^[0-9a-f]{64}$/);
    assert.ok(uri.startsWith("/api/catalog/"));
    const data=read(info.hash);
    assert.equal(createHash("sha256").update(data).digest("hex"), info.hash);
    await storeObject(bucket,uri,data,info.type);
  }
  await storeObject(bucket,"/works.json",read("works.json"),"application/json");
  console.log("Anonymous objects",Object.keys(index).length);
}

async function takeover(){
  const db=await mf.getD1Database("DB","records");
  const state=async()=> (await db.prepare("SELECT mode FROM continuity_state").first()).mode;
  const post=()=>mf.dispatchFetch(origin+"/api/reading/annotations/",{method:"POST",body:"{}"});
  live=true;
  assert.equal((await post()).status,503);
  assert.equal(onlineWrites,0);
  await db.prepare("INSERT INTO continuity_state(singleton,release,mode,valid_until) VALUES(1,'check','prepared',unixepoch()+600)").run();
  // Origin may have committed even though the HTTP response never arrived.
  assert.equal((await post()).status,504);
  assert.equal(onlineWrites,1);
  assert.equal(await state(),"stale");
  assert.equal((await db.prepare("SELECT count(*) AS n FROM journal").first()).n,0);
  live=false;
  assert.equal((await mf.dispatchFetch(origin+"/home")).status,502);
  assert.equal(await state(),"stale");
  await db.prepare("UPDATE continuity_state SET mode='prepared',valid_until=0").run();
  assert.equal((await mf.dispatchFetch(origin+"/home")).status,502);
  assert.equal(await state(),"stale");
  await db.prepare("UPDATE continuity_state SET mode='prepared',valid_until=unixepoch()+600").run();
  live=true; writeStatus=200;
  const draft=field_locks=>mf.dispatchFetch(origin+"/api/catalog/admin/library/works/12345678-1234-1234-1234-123456789012/edits/",
    {method:"POST",body:JSON.stringify({sections:{work:{title:"合成修改"}},field_locks}),headers:{"content-type":"application/json"}});
  assert.equal((await draft([{name:"title"}])).status,200);
  assert.equal(await state(),"stale");
  await db.prepare("UPDATE continuity_state SET mode='prepared'").run();
  assert.equal((await draft([])).status,200);
  assert.equal(await state(),"refreshing");
  assert.equal((await post()).status,200);
  assert.equal(await state(),"refreshing");
  await db.prepare("UPDATE continuity_state SET pending=1").run();
  live=false;
  assert.equal((await mf.dispatchFetch(origin+"/home")).status,503);
  assert.equal(await state(),"refreshing");
  await db.prepare("UPDATE continuity_state SET pending=0").run();
  // Database and web service remain healthy. Only the storage probe reports a failure.
  live=true; storageDown=true;
  assert.equal((await mf.dispatchFetch(origin+"/api/ready/")).status,200);
  requests.length=0;
  assert.equal((await mf.dispatchFetch(origin+"/home")).status,200);
  assert.equal(await state(),"cloud");
  assert.deepEqual(requests,["/api/ready/"]);
  requests.length=0;
  storageDown=false;
  assert.equal((await post()).status,401);
  assert.equal(onlineWrites,4);
  assert.equal(await state(),"cloud");
  assert.deepEqual(requests,[]);
  live=false;
  console.log("Takeover: unprepared, dirty and expired blocked; NAS-only failure took over; cloud remained sole writer after origin recovery");
}

async function render(routes) {
  const worker=await mf.getWorker("web"), bucket=await mf.getR2Bucket("EDITION","published");
  const paths=[];
  for(const uri of routes){
    const url=new URL(origin+uri);
    assert.equal(url.origin,origin);
    const views=[uri];
    if(uri!=="/")views.push(url.pathname+".rsc"+url.search);
    for(const view of views){
      const rsc=view.includes(".rsc");
      const resp=await worker.fetch(origin+view,{redirect:"manual",
        headers:rsc?{RSC:"1",accept:"text/x-component"}:{accept:"text/html"}});
      assert.equal(resp.status,200,view);
      assert.ok(!resp.headers.has("set-cookie"));
      const contentType=resp.headers.get("content-type");
      assert.equal(contentType,(rsc?"text/x-component":"text/html")+"; charset=utf-8");
      const payload=await resp.text();
      assert.doesNotMatch(payload,/这部分内容没有正常载入|暂时无法展示书目|延伸阅读暂时无法读取|"digest":"[0-9]+"/);
      await storeObject(bucket,"/render"+view,payload,contentType);
      paths.push(view);
    }
  }
  return paths;
}

async function verifyRoutes(routes,expectedSource="published") {
  const failures=[];
  for(const uri of routes){
    const r=await mf.dispatchFetch(origin+uri);
    const s=await r.text();
    const error=s.match(/这部分内容没有正常载入|暂时无法展示书目|延伸阅读暂时无法读取|当前无法读取公开路径|阅读路径暂时无法读取|暂时无法加载|载入失败|"digest":"[0-9]+"/);
    if(r.status!==200 || r.headers.get("x-stl-source")!==expectedSource || error ||
        (uri.includes(".rsc") ? !s.includes(':I[') : !s.includes("社会理论书库"))){
      failures.push([uri,r.status,error?.[0],s.length]);
    }
  }
  console.log("Documents", routes.length, "failures", failures.length, failures.slice(0,5));
  assert.equal(failures.length,0);
}

async function browserCheck(routes) {
  const browser = await chromium.launch({channel:"msedge",headless:true});
  const pending=new Set(),totals=new Map();
  let count=0, images=0, rsc=0;
  try{
    const context=await browser.newContext({serviceWorkers:"block",reducedMotion:"reduce"});
    const inflight=new Set();
    context.on("request",r=>inflight.add(r));
    for(const event of ["requestfailed","requestfinished"])context.on(event,r=>inflight.delete(r));
    await context.route("**/*",async route=>{
      const req=route.request(), u=new URL(req.url());
      pending.add(req);
      const anonymousRefresh=integrated && u.pathname==="/api/auth/token/refresh/" && req.method()==="POST";
      if(u.origin!==origin || (req.method()!=="GET"&&!anonymousRefresh)){
        escape.push(u.origin+u.pathname);
        return route.abort();
      }
      const headers=await req.allHeaders();
      for(const key of ["connection","host","accept-encoding","content-length"]) delete headers[key];
      const result=await mf.dispatchFetch(u.href,{method:req.method(),headers,body:req.postDataBuffer()||undefined});
      const pair=u.pathname+" "+result.status;
      totals.set(pair,(totals.get(pair)||0)+1);
      const body=Buffer.from(await result.arrayBuffer());
      const out=Object.fromEntries(result.headers);
      for(const key of ["transfer-encoding","content-encoding","content-length","connection"]) delete out[key];
      count++;
      if(result.status>=400) misses.push([u.pathname,result.status]);
      if(out["content-type"]?.startsWith("image/")) images++;
      if(out["content-type"]?.startsWith("text/x-component")) rsc++;
      await route.fulfill({status:result.status,headers:out,body});
      pending.delete(req);
    });
    const page=await context.newPage();
    page.setDefaultTimeout(12000);
    page.on("pageerror",e=>misses.push(["script",new URL(page.url()).pathname,e.message.slice(0,120)]));
    const visit=async uri=>{
      await page.goto(origin+uri,{waitUntil:"load"});
      try{await page.waitForLoadState("networkidle",{timeout:5000});}
      catch(e){
        console.log("Waiting on browser", [...inflight].map(r=>new URL(r.url()).pathname).slice(0,6),
          [...totals.keys()].filter(k=>!k.endsWith(" 200")).slice(0,12));
        throw e;
      }
      const text=await page.locator("body").innerText();
      assert.doesNotMatch(text,/这部分内容没有正常载入|暂时无法展示书目|延伸阅读暂时无法读取|公开浏览版/);
      const broken=await page.locator("img").evaluateAll(imgs=>imgs.filter(i=>i.complete&&!i.naturalWidth).length);
      console.log("Browser",decodeURI(uri),await page.title(),text.length,"broken",broken);
      assert.equal(broken,0);
    };
    for(const uri of ["/","/home","/library"]) await visit(uri);
    assert.equal(await page.locator(".library-book").count(),24);
    await page.getByRole("link",{name:"下一页"}).first().click();
    await page.waitForURL("**/library?page=2");
    await page.locator(".library-pagination").getByText(/第 2 页/).waitFor();
    const title=json("works.json")[0].title;
    await page.getByRole("search",{name:"查找馆藏"}).locator("input").fill(title);
    await page.getByRole("search",{name:"查找馆藏"}).getByRole("button",{name:"查找",exact:true}).click();
    await page.locator(".library-book h2").filter({hasText:title}).first().waitFor();
    console.log("Original library search and pagination",await page.locator(".library-count").innerText());
    for(const prefix of ["/works/","/scholars/","/topics/","/recommendations/","/theories/reading-paths/"]){
      await visit(routes.find(u=>u.startsWith(prefix)));
    }
    await context.close();
  }finally{
    if(pending.size || [...totals.values()].some(n=>n>40))console.log("Waiting",
      [...pending].map(req=>new URL(req.url()).pathname).slice(0,6),
      [...totals.entries()].sort((a,b)=>b[1]-a[1]).slice(0,6));
    await browser.close();
    console.log("Browser requests",count,"images",images,"RSC",rsc,"exceptions",misses.length,
      JSON.stringify([...new Set(misses.map(m=>JSON.stringify(m)))].slice(0,14)));
  }
  assert.ok(rsc>0);
  // Do not mistake rejected session probes, live comments or protected prefetches for success.
  const dependent = /^\/(?:api\/auth\/me\/|api\/reading\/article-comments\/public\/[a-f0-9-]{36}\/|(?:explore|login)\.rsc)$/;
  if(integrated){
    assert.deepEqual(requests,[]);
    assert.deepEqual(misses.filter(([p,status])=>!(
      (status===401 && ["/api/auth/me/","/api/auth/token/refresh/"].includes(p)) ||
      (status===503 && p==="/explore.rsc") ||
      (status===404 && /^\/api\/reading\/article-comments\/public\/[a-f0-9-]{36}\/$/.test(p)))),[]);
  }else assert.deepEqual(misses.filter(([p,status])=>status!==502 || !dependent.test(p)),[]);
}

(async()=>{
  try{
    await seed();
    const routes=json("routes.json");
    const views=await render(routes);
    // Original, anonymous client-rendered frames only. Account contents and
    // staff actions still require an authenticated request to the record service.
    const id="00000000-0000-4000-8000-000000000000";
    const frames=await render(["/login","/login?next=%2Faccount","/login?resume=1","/account","/account/notes",
      "/admin/library","/reader/"+id,"/account/notes/"+id,"/admin/library/works/"+id]);
    const filters=await render(["/library?q=stl-filter"]);
    if(integrated)await takeover();
    await verifyRoutes(views);
    if(integrated){
      await verifyRoutes(frames,"published-shell");
      await verifyRoutes(filters,"published-filter");
    }
    if(process.env.STL_RENDER_ONLY!=="1")await browserCheck(routes);
    assert.deepEqual(escape,[]);
    if(output){
      // The inventory is the last write. Never use the output as a public asset directory.
      fs.writeFileSync(path.join(output,"inventory.json"),JSON.stringify(files),{flag:"wx",mode:0o600});
      console.log("Private objects",Object.keys(files).length);
    }
    console.log("No local or external connections. Simulated origin calls during browsing",requests.length);
  }finally{await mf.dispose();}
})().catch(e=>{console.error(e);process.exitCode=1});
