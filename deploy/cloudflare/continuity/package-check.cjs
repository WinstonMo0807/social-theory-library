// Compile only. No login, token, bindings, account ids, live routes or deployment.
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const {spawnSync}=require("node:child_process");
const bundle=require("./bundle.cjs");
const web=path.resolve(process.argv[2]), root=path.resolve(process.argv[3]);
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
  const cwd=path.join(root,name);
  fs.mkdirSync(cwd,{mode:0o700});
  const config={name:"stl-check-"+name,main:"index.js",compatibility_date:"2026-05-22",
    workers_dev:false,preview_urls:false,no_bundle:true};
  if(entry)fs.writeFileSync(path.join(cwd,"index.js"),bundle(web,entry),{mode:0o600,flag:"wx"});
  if(name==="web"){
    copyBuild(path.join(web,"dist/server"),cwd,true);
    Object.assign(config,{compatibility_flags:["nodejs_compat","nodejs_compat_populate_process_env"],
      find_additional_modules:true,rules:[{type:"ESModule",globs:["**/*.js"],fallthrough:true}]});
  }
  if(name==="gateway"){
    copyBuild(path.join(web,"dist/client"),path.join(root,"client"),false);
    config.assets={directory:"../client",binding:"ASSETS",html_handling:"none"};
  }
  fs.writeFileSync(path.join(cwd,"wrangler.json"),JSON.stringify(config),{mode:0o600,flag:"wx"});
  const result=spawnSync(process.execPath,[path.join(web,"node_modules/wrangler/bin/wrangler.js"),
    "deploy","--dry-run","--outdir",path.join(root,"output-"+name)],{cwd,timeout:60000,encoding:"utf8",
    env:{HOME:home,PATH:process.env.PATH,CI:"true",WRANGLER_SEND_METRICS:"false",NO_COLOR:"1"}});
  if(result.status!==0)throw new Error(name+" "+(result.stderr||result.stdout||String(result.error)).slice(-600));
  const summary=result.stdout.split("\n").find(s=>s.includes("Total Upload"));
  assert.ok(summary && result.stdout.includes("dry-run"),"check Wrangler dry run");
  console.log(name,summary.trim());
}
