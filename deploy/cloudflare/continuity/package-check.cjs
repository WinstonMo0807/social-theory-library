// Compile and dry-run only. Production configuration takes identifiers, never credentials.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {spawnSync}=require("node:child_process");
const bundle=require("./bundle.cjs");
const web=path.resolve(process.argv[2]), root=path.resolve(process.argv[3]);
const continuity=process.argv[4]==="--continuity";
function configure(config,name){
  const {CLOUDFLARE_ACCOUNT_ID:account,STL_D1_DATABASE_ID:database}=process.env;
  const bucket=process.argv[5], gateway=name==="gateway";
  assert.match(account||"",/^[0-9a-f]{32}$/);
  assert.match(database||"",/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/);
  assert.match(bucket||"",/^[a-z0-9-]{3,63}$/);
  const service=part=>({binding:"STL_"+part.toUpperCase(),service:"stl-library-"+part+"-v1"});
  Object.assign(config,{account_id:account,name:gateway?"stl-library":service(name).service,
    observability:{enabled:false},
    d1_databases:[{binding:gateway?"STL_STATE":"DB",database_name:"stl-library-continuity-v1",database_id:database}],
    r2_buckets:(name==="records"?["PRIVATE","READING"]:[gateway?"PRIVATE":"EDITION"])
      .map(binding=>({binding,bucket_name:bucket}))});
  if(name==="catalog")config.vars={RELEASE_ID:"library-v1"};
  else config.services=gateway?[service("catalog"),service("records")]:[service("catalog")];
  if(gateway){
    config.vars={STL_STATIC_PAGES:"1",STL_ORIGIN_ACCESS_COOKIE:"stl4_preview_access",
      STL_PASSKEY_ENROLLMENT:"1",STL_RECORDS_MODE:"standby-rehearsal",STL_RELEASE:"library-v1"};
    Object.assign(config.assets,{not_found_handling:"none",run_worker_first:false});
  }
}
fs.mkdirSync(root,{mode:0o700});
const home=path.join(root,"home");
fs.mkdirSync(home,{mode:0o700});
function copyBuild(from,to,server){
  let count=0,size=0,largest=0;
  for(const name of fs.readdirSync(from,{recursive:true})){
    const src=path.join(from,name), stat=fs.lstatSync(src);
    assert.ok(!stat.isSymbolicLink());
    if(stat.isDirectory() || (server&&!name.endsWith(".js")) || name===".assetsignore" || name.startsWith(".vite/"))continue;
    assert.ok(stat.isFile() && !name.split(path.sep).some(part=>part.startsWith(".")) &&
      !/\.(?:key|pem|map|env|sqlite3?|log|p12|pdf)$/i.test(name),"Review unexpected build file: "+name);
    const dest=path.join(to,name);
    fs.mkdirSync(path.dirname(dest),{mode:0o700,recursive:true});
    fs.copyFileSync(src,dest,fs.constants.COPYFILE_EXCL);
    count++;size+=stat.size;largest=Math.max(largest,stat.size);
  }
  console.log(server?"Server JS":"Client",count,size,largest);
}
for(const [name,entry] of [["gateway","../library.mjs"],["catalog","catalog.mjs"],["records","records.mjs"],["web",null]]){
  if(continuity && name==="web")continue;
  const cwd=path.join(root,name);
  fs.mkdirSync(cwd,{mode:0o700});
  const config={name:"stl-check-"+name,main:"index.js",compatibility_date:"2026-05-22",
    workers_dev:false,preview_urls:false,no_bundle:true};
  if(continuity && name==="gateway")fs.copyFileSync(path.join(__dirname,entry),path.join(cwd,"index.js"),fs.constants.COPYFILE_EXCL);
  else if(entry)fs.writeFileSync(path.join(cwd,"index.js"),bundle(web,entry),{mode:0o600,flag:"wx"});
  if(name==="web"){
    copyBuild(path.join(web,"dist/server"),cwd,true);
    Object.assign(config,{compatibility_flags:["nodejs_compat","nodejs_compat_populate_process_env"],
      find_additional_modules:true,rules:[{type:"ESModule",globs:["**/*.js"],fallthrough:true}]});
  }
  if(name==="gateway"){
    copyBuild(path.join(web,"dist/client"),path.join(root,"client"),false);
    config.assets={directory:"../client",binding:"ASSETS",html_handling:"none"};
  }
  if(continuity)configure(config,name);
  fs.writeFileSync(path.join(cwd,"wrangler.json"),JSON.stringify(config),{mode:0o600,flag:"wx"});
  const result=spawnSync(process.execPath,[path.join(web,"node_modules/wrangler/bin/wrangler.js"),
    "deploy","--dry-run","--outdir",path.join(root,"output-"+name)],{cwd,timeout:60000,encoding:"utf8",
    env:{HOME:home,PATH:process.env.PATH,CI:"true",WRANGLER_SEND_METRICS:"false",NO_COLOR:"1"}});
  if(result.status!==0)throw new Error(name+" "+(result.stderr||result.stdout||String(result.error)).slice(-600));
  const summary=result.stdout.split("\n").find(s=>s.includes("Total Upload"));
  assert.ok(summary && result.stdout.includes("dry-run"),"check Wrangler dry run");
  console.log(name,summary.trim());
}
