// Only the test process can issue local Miniflare commands, through its own stdin/stdout.
const path=require("node:path"),fs=require("node:fs"),rl=require("node:readline");
const {Miniflare,convertV4MiniflareOptions}=require(path.join(process.env.WEB,"node_modules/miniflare"));
const read=name=>fs.readFileSync(path.join(__dirname,name),"utf8");
const common={modules:true,compatibilityDate:"2026-05-22",outboundService:()=>new Response(null,{status:502})};
const site="https://books.winstonmo.com";
async function visit(mf,fixture){
  const {chromium}=require(path.join(process.env.WEB,"node_modules/playwright-core"));
  const browser=await chromium.launch({channel:"msedge",headless:true,timeout:15000});
  let step="login";
  const failures=[];
  try{
    const context=await browser.newContext({serviceWorkers:"block",reducedMotion:"reduce"});
    const page=await context.newPage();
    page.setDefaultTimeout(8000);
    await context.route("**/*",async route=>{
      const req=route.request(),url=new URL(req.url());
      if(url.origin!==site)return route.abort();
      const headers=await req.allHeaders();
      for(const k of ["host","connection","accept-encoding","if-none-match","if-modified-since"])delete headers[k];
      const r=await mf.dispatchFetch(url.href,{method:req.method(),headers,body:req.postDataBuffer()||undefined});
      if(!r.ok)failures.push([url.pathname.slice(0,45),r.status]);
      const out=Object.fromEntries(r.headers);
      if(out["set-cookie"])out["set-cookie"]=r.headers.getSetCookie().join("\n");
      for(const k of ["content-length","content-encoding","transfer-encoding","connection"])delete out[k];
      await route.fulfill({status:r.status,headers:out,body:Buffer.from(await r.arrayBuffer())});
    });
    await page.goto(site+"/login?next=%2Faccount");
    await page.locator("form.auth-form input[name=email]").fill(fixture.email);
    await page.locator("form.auth-form input[name=password]").fill(fixture.password);
    await page.locator("form.auth-form button[type=submit]:not([name])").click();
    await page.waitForURL(site+"/account");
    step="reader-center";
    const notice=page.getByText(/知道了，开始浏览/);
    if(await notice.isVisible())await notice.click();
    await page.locator(".reader-account-navigation").getByRole("button",{name:"笔记",exact:true}).click();
    await page.getByText("浏览器原笔记",{exact:true}).first().waitFor();
    step="open-notebook";
    await page.getByText("检索与编辑笔记、摘录和书签",{exact:false}).first().click();
    await page.getByRole("button",{name:/浏览器原笔记/}).first().click();
    step="edit";
    await page.getByRole("button",{name:"编辑",exact:true}).click();
    await page.locator("fieldset textarea").fill("浏览器修订");
    const [write]=await Promise.all([page.waitForResponse(r=>r.request().method()==="PATCH"&&r.url().includes("/notebook/")),
      page.getByRole("button",{name:"保存",exact:true}).click()]);
    if(!write.ok())throw Error("write");
    await page.reload();
    await page.getByRole("button",{name:/浏览器修订/}).first().waitFor();
    step="editor-library";
    await context.clearCookies();
    await context.addCookies([{name:"stl_access",value:fixture.editor,url:site,secure:true,httpOnly:true}]);
    await page.goto(site+"/admin/library");
    await page.getByRole("link",{name:"编辑书目",exact:true}).first().click();
    step="editor-work";
    await page.getByRole("button",{name:"基本信息",exact:true}).click();
    const title=page.locator('[data-field="title"] input').first();
    await title.fill("浏览器修改题名");
    step="editor-save";
    const [saved]=await Promise.all([page.waitForResponse(r=>r.request().method()==="POST"&&r.url().endsWith("/edits/")),
      page.locator(".workflow-editor-header").getByRole("button",{name:"保存",exact:true}).click()]);
    if(saved.status()!==200)throw Error("save");
    await page.reload();
    await page.getByRole("button",{name:"基本信息",exact:true}).click();
    if(await title.inputValue()!=="浏览器修改题名")throw Error("reload");
    return {ok:true};
  }catch(e){return {step,failures:failures.slice(-8),reason:e.name};}
  finally{await browser.close();}
}
async function run(){
  const lines=rl.createInterface({input:process.stdin})[Symbol.asyncIterator]();
  const key=JSON.parse((await lines.next()).value);
  const ui=process.env.STL_BROWSER==="1", root=path.join(process.env.WEB,"dist/server");
  const web=ui && !process.env.STL_TEST_CATALOG?[{...common,name:"web",modulesRoot:root,modules:["index.js",...fs.readdirSync(root,{recursive:true})
    .filter(f=>f.endsWith(".js")&&f!=="index.js")].map(f=>({type:"ESModule",path:path.join(root,f)})),
    compatibilityFlags:["nodejs_compat","nodejs_compat_populate_process_env"],
    bindings:{STL_PUBLISHED_READS:"1",ALLOW_DEMO_FALLBACK:"false"},serviceBindings:{STL_CATALOG:"catalog",STL_RECORDS:"records"}}]:[];
  const mf=new Miniflare(convertV4MiniflareOptions({cf:false,workers:[
    {...common,name:"entry",script:read("../library.mjs"),bindings:{STL_RECORDS_MODE:"standby-rehearsal",STL_RELEASE:"build",STL_STATIC_PAGES:ui && !process.env.STL_TEST_CATALOG ? "0" : "1"},
      ...(ui?{assets:{directory:path.join(process.env.WEB,"dist/client"),binding:"ASSETS",
        routerConfig:{has_user_worker:true},assetConfig:{html_handling:"none"}}}:{}),
      d1Databases:{STL_STATE:"all"},serviceBindings:{STL_RECORDS:"records",STL_CATALOG:"catalog",...(web.length?{PUBLISHED_WEB:"web"}:{})}},
    ...web,
    {...common,name:"records",script:require("./bundle.cjs")(process.env.WEB),bindings:{RECORD_KEY:key,
      LOGIN_KEY:Buffer.from(key,"base64").reverse().toString("base64")},
      serviceBindings:{STL_CATALOG:"catalog"},d1Databases:{DB:"all"},r2Buckets:{READING:"objects",PRIVATE:"objects"}},
    {...common,name:"catalog",script:read("catalog.mjs"),bindings:{RELEASE_ID:"build"},d1Databases:{DB:"all"},r2Buckets:{EDITION:"objects"}}
  ]}));
  try{
    const db=await mf.getD1Database("DB","records"),bucket=await mf.getR2Bucket("EDITION","catalog");
    for(const sql of read("schema.sql").replace(/^--.*$/gm,"").split(";"))if(sql.trim())await db.prepare(sql).run();
    await db.prepare(read("install.sql")).run();
    await db.prepare("INSERT INTO continuity_state(singleton,release,mode,valid_until) VALUES(1,'build','stale',0)").run();
    for await(const line of lines){
      const p=JSON.parse(line);
      let reply;
      if(p.sql){
        reply=(await db.prepare(p.sql).bind(...p.params).all()).results;
      }else if(p.browser){
        reply=await visit(mf,p.browser);
      }else if(p.login){
        const {readerPassword}=await import(path.join(process.env.WEB,"lib/continuity-login.ts"));
        let flow="",access,refresh,replay;
        const call=(step,body)=>mf.dispatchFetch(site+"/api/auth/reader-login/"+step+"/",{method:"POST",
          headers:{cookie:flow,origin:site,"content-type":"application/json"},body:JSON.stringify(body)});
        try{
          const result=await readerPassword(p.login,p.password,true,async(step,body)=>{
            const response=await call(step,body);
            if(!response.ok)throw response;
            for(const cookie of response.headers.getSetCookie()){
              const first=cookie.split(";")[0];
              if(step==="start")flow=first;
              if(first.startsWith("stl_access="))access=first.split("=")[1];
              if(first.startsWith("stl_refresh="))refresh=first;
            }
            if(step==="finish")replay=(await call(step,body)).status;
            return response.json();
          });
          reply={status:200,actor:String(result.user.id),cookie:access,refresh,replay};
        }catch(e){reply={status:e.status||500};}
      }else if(p.store){
        await bucket.put(p.store,Buffer.from(p.data,"base64"),{customMetadata:p.meta});
        reply=true;
      }else{
        const response=await mf.dispatchFetch(site+p.url,{method:p.method||(p.body?"POST":"GET"),headers:{
          cookie:p.cookies||(p.cookie?"stl_access="+p.cookie:""),origin:site,"content-type":"application/json",
          "X-Reader-Owner":p.actor,"X-Editor-Owner":p.actor,...(p.range?{range:p.range}:{})},
          body:p.body?JSON.stringify(p.body):undefined});
        reply={status:response.status,text:await response.text()};
      }
      process.stdout.write(JSON.stringify(reply)+"\n");
    }
  }finally{await mf.dispose();}
}
run().catch(e=>{console.error(e.message.slice(0,180));process.exitCode=1;});
