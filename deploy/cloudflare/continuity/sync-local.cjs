// Only the test process can issue local Miniflare commands, through its own stdin/stdout.
const path=require("node:path"),fs=require("node:fs"),rl=require("node:readline");
const {Miniflare,convertV4MiniflareOptions}=require(path.join(process.env.WEB,"node_modules/miniflare"));
const read=name=>fs.readFileSync(path.join(__dirname,name),"utf8");
const common={modules:true,compatibilityDate:"2026-05-22",outboundService:()=>new Response(null,{status:502})};
const site="https://books.winstonmo.com";
async function run(){
  const lines=rl.createInterface({input:process.stdin})[Symbol.asyncIterator]();
  const key=JSON.parse((await lines.next()).value);
  const mf=new Miniflare(convertV4MiniflareOptions({cf:false,workers:[
    {...common,name:"entry",script:read("../library.mjs"),bindings:{STL_RECORDS_MODE:"standby-rehearsal",STL_RELEASE:"build"},
      d1Databases:{STL_STATE:"all"},serviceBindings:{STL_RECORDS:"records",STL_CATALOG:"catalog",PUBLISHED_WEB:"catalog"}},
    {...common,name:"records",script:require("./bundle.cjs")(process.env.WEB),bindings:{RECORD_KEY:key},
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
      }else if(p.store){
        await bucket.put(p.store,Buffer.from(p.data,"base64"),{customMetadata:p.meta});
        reply=true;
      }else{
        const response=await mf.dispatchFetch(site+p.url,{method:p.body?"POST":"GET",headers:{
          ...(p.cookie?{cookie:"stl_access="+p.cookie}:{}),origin:site,"content-type":"application/json",
          "X-Reader-Owner":p.actor,"X-Editor-Owner":p.actor,...(p.range?{range:p.range}:{})},
          body:p.body?JSON.stringify(p.body):undefined});
        reply={status:response.status,text:await response.text()};
      }
      process.stdout.write(JSON.stringify(reply)+"\n");
    }
  }finally{await mf.dispose();}
}
run().catch(e=>{console.error(e.message.slice(0,180));process.exitCode=1;});
