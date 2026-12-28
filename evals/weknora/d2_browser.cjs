const fs=require('fs'),os=require('os'),readline=require('readline')
const {chromium}=require(process.env.STL_PLAYWRIGHT_CORE)
const base='http://127.0.0.1:59446', root=process.env.LAB
const read=name=>JSON.parse(fs.readFileSync(root+'/'+name+'.json'))
const kb=read('kb').kb,wiki=read('wiki').kb
const detail='/platform/knowledge-bases/', search='/api/v1/knowledge-bases/'+kb+'/hybrid-search'
const rec='one-login.json'
let browser,context,main,doc,login=0,refresh=0,blocked=0,external=0,errors=0,pending=false,authStatus=0,ready=false
const seen={}
const uiErrors={}
let queueAvailable=null
const watched=new WeakSet()
async function watchGuide(page){
 if(watched.has(page))return
 const skip=page.locator('.guide[role="dialog"] button.guide__skip:visible').first()
 await page.addLocatorHandler(skip,async()=>{
  await skip.click()
  seen.guideSkipped=(seen.guideSkipped||0)+1
 })
 watched.add(page)
}
const documents=p=>p.locator("button.row-file-name:visible, button.card-content-title:visible")
const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms))
const report=data=>process.stdout.write(JSON.stringify(data)+'\n')
const state=()=>({login,authStatus,refresh,blocked,external,errors,seen,uiErrors,queueAvailable})
async function goto(path){
 await main.bringToFront()
 await main.goto(base+path,{waitUntil:'domcontentloaded'})
}
async function start(){
 browser=await chromium.launch({executablePath:'/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',headless:true,chromiumSandbox:true,args:['--use-mock-keychain','--disable-background-networking','--disable-sync','--disable-extensions']})
 context=await browser.newContext({viewport:{width:1440,height:970},locale:'zh-CN',serviceWorkers:'block',acceptDownloads:false})
 context.setDefaultTimeout(8500)
 await context.route('**/*',async route=>{
  const req=route.request(),u=new URL(req.url())
  if(u.origin!==base){external++;return route.abort()}
  if(/\/auth\/refresh/.test(u.pathname)){refresh++;return route.abort()}
  if(req.method()==='GET' || req.method()==='HEAD')return route.continue()
  if(req.method()==='POST' && u.pathname==='/api/v1/auth/login' && pending && !login){login++;return route.continue()}
  if(req.method()==='POST' && ready && u.pathname===search)return route.continue()
  blocked++;return route.abort()
 })
 // Keep error categories only. Exception text and request URLs may include private data.
 const classify=msg=>{
  const category=['TypeError','SyntaxError','ReferenceError','RangeError','ResizeObserver','Unhandled'].find(s=>msg.includes(s))||'other'
  uiErrors[category]=(uiErrors[category]||0)+1
 }
 context.on('weberror',e=>classify(e.error().name))
 context.on('console',m=>{if(m.type()==='error')classify(m.text())})
 context.on('response',async r=>{
  const p=new URL(r.url()).pathname
  if(p==='/api/v1/auth/login')authStatus=r.status()
  if(p==='/api/v1/system/admin/runtime/queues'&&r.status()===200){
   try{
    const v=await r.json()
    queueAvailable=(v?.data??v)?.available===true
   }catch{queueAvailable=false}
  }
  if(r.status()>=400)errors++
  if(r.status()===200)for(const [k,pattern]of Object.entries({chunk:/\/chunks\//,wiki:/\/wiki\//,history:/\/revisions/,models:/\/models/,queue:/^\/api\/v1\/system\/admin\/runtime\/queues$/,docs:/\/knowledge$/,search:/\/hybrid-search$/})){
   if(pattern.test(p))seen[k]=(seen[k]||0)+1
  }
 })
 main=await context.newPage()
 await watchGuide(main)
 await goto('/platform/knowledge-bases')
 await main.getByPlaceholder('输入邮箱地址').waitFor()
 await main.getByPlaceholder('输入密码').waitFor()
 await main.getByRole('button',{name:'登录',exact:true}).waitFor()
 return {preflight:true}
}
// Record only counts of known controls. Never log page contents, request data or raw errors.
async function diagnostic(e, page){
 const counts={}
 for(const selector of ['.view-mode-btn','.chunk-index','.doc-merged-content','.model-settings','.model-card','.model-type-tab','.rq-overview','.rq-state','.rq-refresh','.wiki-rev-item','.wiki-rev-item--active','.wiki-action-btn','.all-settings-overlay','.t-dialog','.t-drawer','.t-guide','.t-guide__overlay','.t-popup','.t-loading','.nav-item.active','.guide__skip','.guide__backdrop','.rq-view-tabs','.runtime-queues','.nav-item','.settings-modal','.rq-loading','.rq-details']){
  try{counts[selector]=await page.locator(selector+':visible').count()}catch{}
 }
 const msg=String(e.message)
 const url=page?new URL(page.url()):null
 const queueNav=page&&await page.locator('.nav-item:visible').filter({hasText:'任务队列'}).count()
 return {counts,queueNav,queueRoute:url?.searchParams.get('section')==='runtime-queues',intercepted:msg.includes('intercepts pointer events'),detached:msg.includes('detached'),
         waiting:msg.includes('waiting for locator'),timeoutClick:msg.includes('locator.click'),
         authScreen:!!page&&new URL(page.url()).pathname.includes('login')}
}
async function action(job){
 switch(job.op){
 case 'start':return await start()
 case 'login':{
  if(login||fs.existsSync(rec))throw Error()
  const info=read('admin')
  await main.getByPlaceholder('输入邮箱地址').fill(info.email)
  await main.getByPlaceholder('输入密码').fill(info.password)
  fs.writeFileSync(rec,JSON.stringify({attempted:Date.now()}),{flag:'wx',mode:0o600})
  pending=true
  await main.getByRole('button',{name:'登录',exact:true}).click()
  await main.waitForFunction(()=>Boolean(localStorage.getItem('weknora_token')),null,{timeout:20000})
  pending=false
  ready=login===1&&authStatus===200
  if(!ready)throw Error()
  return state()
 }
 case 'inventory':{
  const title=main.getByText('STL · 原文核验（隔离样本）',{exact:true}).first()
  let clicked=false
  try{await title.click({timeout:6400});clicked=true}catch{}
  await pause(1100)
  doc=context.pages().find(p=>new URL(p.url()).pathname.endsWith('/'+kb))
  if(!doc){await goto(detail+kb);doc=main}
  await watchGuide(doc)
  await documents(doc).first().waitFor({timeout:16500})
  if(!new URL(doc.url()).pathname.endsWith('/'+kb))throw Error()
  return {visible:await documents(doc).count(),clicked}
 }
 case 'chunks':{
  if(!doc || !new URL(doc.url()).pathname.endsWith('/'+kb)){await goto(detail+kb);doc=main}
  await doc.bringToFront()
  if(!await doc.locator('.view-mode-btn:visible').count())await documents(doc).first().click()
  await doc.locator('.view-mode-btn').last().click()
  await doc.locator('.chunk-index').first().waitFor()
  const n=await doc.locator('.chunk-index').count()
  await doc.locator('.view-mode-btn').first().click()
  await doc.locator('.doc-merged-content').first().waitFor()
  return {chunks:n,merged:true}
 }
 case 'models':{
  await goto('/platform/settings?section=models')
  await main.locator('.model-settings:visible').first().waitFor()
  await main.locator('.model-card:visible').first().waitFor()
  const cards=await main.locator('.model-card').count()
  const tabs=main.locator('.model-type-tab:visible')
  const hits=[]
  for (const [label,kind] of [[/Embedding|嵌入|向量/i,'embedding'],[/Rerank|重排/i,'rerank']]){
   const tab=tabs.filter({hasText:label}).first()
   if(await tab.isVisible()){await tab.click();await pause(450);hits.push(await main.locator('.model-card--'+kind+':visible').count())}
  }
  return {cards,tabs:hits}
 }
 case 'queue':{
  // Same boolean as authStore.isSystemAdmin. Do not request a platform-only API when unavailable.
  const platform=await main.evaluate(()=>{
   const u=JSON.parse(localStorage.getItem('weknora_user')||'{}')
   return typeof u.is_system_admin==='boolean'?u.is_system_admin:null
  })
  const link=main.locator('.nav-item:visible').filter({hasText:'任务队列'}).first()
  const present=await link.isVisible()
  if(platform!==true)return {visible:false,available:false,platform,menu:present,refreshed:false}
  if(present)await link.click()
  else await goto('/platform/settings?section=runtime-queues')
  const refresh=main.locator('.rq-refresh:visible').first()
  const nav=main.locator('.nav-item:visible').filter({hasText:'任务队列'}).first()
  await pause(1250)
  if(!await refresh.isVisible()&&await nav.isVisible())await nav.click()
  await refresh.waitFor()
  const before=seen.queue||0
  await refresh.click()
  await main.locator('.rq-overview:visible').first().waitFor()
  for(let i=0;i<20&&(!(seen.queue>before)||queueAvailable===null);i++)await pause(150)
  return {platform,menu:present,visible:await main.locator('.rq-overview').first().isVisible(),error:await main.locator('.rq-state--error').count(),refreshed:seen.queue>before,available:queueAvailable}
 }
 case 'wiki':{
  await goto(detail+wiki+'?tab=wiki')
  await main.locator('.wiki-page-item:visible').first().click()
  await main.locator('button.wiki-action-btn[aria-label="历史"]').first().waitFor()
  return {pages:await main.locator('.wiki-page-item:visible').count()}
 }
 case 'history':{
  await main.locator('button.wiki-action-btn[aria-label="历史"]').first().click()
  const rows=main.locator('.wiki-rev-item:visible')
  await rows.first().waitFor()
  await pause(800)
  const previous=main.locator('.wiki-rev-item:visible:not(.wiki-rev-item--active)').first()
  const switched=await previous.count()>0
  if(switched)await previous.click()
  await pause(550)
  return {switched,items:await rows.count(),selected:await main.locator('.wiki-rev-item--active:visible').count()}
 }
 case 'wikiDraft':{
  if(!ready || !/^stl-d2-(reading|auto)-[0-9a-f]{24}$/.test(job.slug))throw Error()
  const hash=s=>require('node:crypto').createHash('sha256').update(s,'utf8').digest('hex')
  const current=main.waitForResponse(r=>new URL(r.url()).pathname===
    '/api/v1/knowledgebase/'+wiki+'/wiki/pages/'+job.slug && r.status()===200,{timeout:23000})
   .then(r=>r.json()).catch(()=>null)
  await goto(detail+wiki+'?tab=wiki')
  const entry=main.locator('.wiki-page-item:visible').filter({hasText:job.title})
  await entry.first().waitFor()
  if(await entry.count()!==1)throw Error()
  await entry.click()
  const body=main.locator('.wiki-reader-body:visible')
  await body.filter({hasText:'机器整理的原文核读草稿'}).waitFor()
  const links=await body.locator('a[href]').evaluateAll(els=>els.map(el=>el.href))
  const hrefs=links.map(hash).sort()
  const readerMatch=JSON.stringify(hrefs)===JSON.stringify(job.links.slice().sort())
  const notice=(await body.innerText()).includes('未经学术审核')
  const badge=await main.locator('.wiki-content:visible').getByText('草稿',{exact:true}).count()
  const page=await current
  const origin=job.slug.startsWith('stl-d2-auto-')?'stl_machine_draft':'stl_machine_exercise'
  const draft=!!(page && page.status==='draft' && page.version===3 &&
    page.page_metadata?.origin===origin && hash(page.content)===job.versions[2])
  const button=main.locator('button.wiki-action-btn[aria-label="历史"]:visible')
  await button.click()
  const rows=main.locator('.wiki-rev-item:visible')
  await rows.filter({hasText:'v1'}).waitFor()
  const manual=await rows.filter({hasText:'手动编辑'}).count()
  const automatic=await rows.filter({hasText:'自动生成'}).count()
  const active=await rows.filter({hasText:'v3'}).locator('.wiki-rev-current-label:visible').count()
  const checks=[]
  for(const version of [2,1]){
   const choice=rows.filter({hasText:'v'+version})
   await choice.click()
   const tab=main.getByRole('tab',{name:'查看原文',exact:true})
   await tab.click()
   const raw=main.locator('.wiki-rev-raw-body:visible')
   await raw.filter({hasText:version===2?'模拟暂撤一处':'两处出处均在本次回读范围内'}).waitFor()
   const text=await raw.textContent()
   const prefix=job.title+'\n\n'
   checks.push(text.startsWith(prefix)&&hash(text.slice(prefix.length))===job.versions[version-1])
  }
  return {rows:await rows.count(),manual,automatic,active,checks,links:links.length,readerMatch,notice,badge,draft}
 }
 case 'api':{
  if(!ready||!((job.method==='GET'&& (job.path==='knowledge-bases/'+kb+'/knowledge'||/^chunks\/[a-f0-9-]{36}$/.test(job.path)))||(job.method==='POST'&&'/api/v1/'+job.path===search)))throw Error()
  return await main.evaluate(async ({method,path,params,body})=>{
   const headers={'Content-Type':'application/json','Authorization':'Bearer '+localStorage.getItem('weknora_token')}
   const tenant=localStorage.getItem('weknora_selected_tenant_id')
   if(tenant)headers['X-Tenant-ID']=tenant
   const response=await fetch('/api/v1/'+path+(params?'?'+new URLSearchParams(params):''),{method,headers,redirect:'error',signal:AbortSignal.timeout(45000),body:body?JSON.stringify(body):undefined})
   if(!response.ok) return {error:response.status}
   return {json:await response.json()}
  },job)
 }
 case 'state':return state()
 default:throw Error()
 }
}
;(async()=>{
 for await(const line of readline.createInterface({input:process.stdin})){
  let job;try{job=JSON.parse(line);if(job.op==='exit')break
   report({ok:true,value:await action(job)})
  }catch(e){report({ok:false,errorType:e.name,state:state(),diagnostic:await diagnostic(e,job?.op==='chunks'?doc:main)})}
 }
})().finally(async()=>{if(context)await context.close();if(browser)await browser.close()}).catch(()=>{process.exitCode=1})
