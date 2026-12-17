import assert from "node:assert/strict";
import test from "node:test";
import {serve,parseRange} from "./library.mjs";
import assistant,{MODEL} from "./intelligent.mjs";

const path="https://books.winstonmo.com/api/distribution/assets/edge-v1/12345678-1234-1234-1234-123456789012/file/";
const sha="8".repeat(64);
const req=(range,extra={},country="HK")=>Object.assign(new Request(path,
  {headers:{cookie:"fixture",...(range?{range}:{}),...extra}}), {cf:{country}});
test("mainland and unknown locations keep the authenticated origin", async()=>{
  for(const country of ["CN","T1",null,"XX",""]){
    let calls=0;
    const res=await serve(req("bytes=0-1",{"x-stl-edge":"probe-v1"},country),{},async clean=>{
      assert.equal(clean.headers.has("x-stl-edge"),false);
      calls++;
      return new Response("ok",{status:206});
    });
    assert.equal(calls,1);
    assert.equal(await res.text(),"ok");
  }
});
const check=()=>new Response(null,{headers:{"x-stl-ready":sha,etag:'"'+sha+'"',"x-stl-size":"100","content-disposition":"inline"}});
test("single or suffix range, content identity and original session",async()=>{
  assert.deepEqual(parseRange("bytes=-12",100),{offset:88,length:12});
  assert.deepEqual(parseRange("bytes=1-111",100),{offset:1,length:99});
  for(const item of ["bytes=-0","bytes=100-","bytes=0-1,2-5","bytes=-","units=47","bytes=4-1"])
    assert.equal(parseRange(item,100),null);
  for (const value of ["bytes=-12",null]){
    const r=await serve(req(value),{PRIVATE:{async get(k,{range}){
      assert.equal(k,"reading-v1/"+sha+".pdf");
      return {range,size:100,body:new Uint8Array(range?.length??100),customMetadata:{sha256:sha}};
    }}},async request=>{
      assert.equal(request.headers.get("cookie"),"fixture");
      assert.equal(request.headers.get("x-stl-edge"),"probe-v1");
      return check();
    });
    assert.equal(r.status,value?206:200);
    assert.equal(r.headers.has("x-stl-ready"),false);
    assert.equal(r.headers.get("content-range"),value?"bytes 88-99/100":null);
    assert.equal((await r.arrayBuffer()).byteLength,value?12:100);
    assert.match(r.headers.get("cache-control"),/no-store/);
  }
});
test("auth denial, withdrawal and malformed range never read the bucket",async()=>{
  let called=0;
  for (const status of [401,403,404,416,503]){
    const r=await serve(req("bytes=0-9",{"x-stl-ready":sha}),{PRIVATE:{get(){called++}}},
      async()=>new Response(null,{status}));
    assert.equal(r.status,status);
  }
  assert.equal(called,0);
});
test("storage miss, mismatched metadata, timeout all reauthorize",async()=>{
  for(const obj of [null,{size:99},{size:100,customMetadata:{sha256:"other"}},new Error("timeout")]){
    let calls=0;
    const r=await serve(req("bytes=2-5"),{PRIVATE:{get(){if(obj instanceof Error)throw obj;return obj;}}},
      async request=>{
        calls++;
        if(calls===1)return check();
        assert.equal(request.headers.has("x-stl-edge"),false);
        return new Response(null,{status:403});
      });
    assert.equal(calls,2);assert.equal(r.status,403);
  }
});
test("only anonymous navigation receives public outage content",async()=>{
  for (const header of [{},{cookie:"fixture"},{rsc:"1"},{authorization:"test"}]){
    const r=await serve(Object.assign(new Request("https://books.winstonmo.com/",{headers:{accept:"text/html",...header}}),{cf:{country:"HK"}}),
      {ASSETS:{fetch:()=>new Response("fallback")}},()=>new Response("original",{status:503}));
    assert.equal(await r.text(),Object.keys(header).length?"original":"fallback");
  }
});
test("STL Intelligent requires fresh authentication and limits the model",async()=>{
  const key="fake-fixture-secret";
  const env={SIGNING_KEY:key,AI:{run(model,data){
    assert.equal(model,MODEL);assert.equal(data.max_tokens,256);assert.equal(data.messages.length,2);
    return {response:'{"title":[1,"示例书目"]}'};
  }}};
  const body='["示例书目"]';
  const enc=new TextEncoder();
  const cryptoKey=await crypto.subtle.importKey("raw",enc.encode(key),{name:"HMAC",hash:"SHA-256"},false,["sign"]);
  async function request(age,bad=false){
    const t=String(Math.floor(Date.now()/1000)-age);
    const sig=await crypto.subtle.sign("HMAC",cryptoKey,enc.encode(t+"."+body));
    return assistant.fetch(new Request("https://example.invalid/v1/intake",{method:"POST",body,
      headers:{"X-STL-Time":t,"X-STL-Signature":bad?"0".repeat(64):Buffer.from(sig).toString("hex"),
        "Content-Length":String(enc.encode(body).length)}}),env);
  }
  assert.equal((await request(50)).status,403);
  assert.equal((await request(1,true)).status,403);
  assert.equal((await request(0)).status,200);
});

test("signed review tasks use a fixed model, bounded output and a closed task list", async()=>{
  const enc=new TextEncoder(),secret="x".repeat(40);
  const key=await crypto.subtle.importKey("raw",enc.encode(secret),{name:"HMAC",hash:"SHA-256"},false,["sign"]);
  let calls=0;
  async function invoke(data){
    const body=JSON.stringify(data),stamp=String(Math.floor(Date.now()/1000));
    const signature=await crypto.subtle.sign("HMAC",key,enc.encode(stamp+"."+body));
    return assistant.fetch(new Request("https://example.invalid/v1/intake",{method:"POST",body,
      headers:{"X-STL-Time":stamp,"X-STL-Signature":Buffer.from(signature).toString("hex"),
        "Content-Length":String(enc.encode(body).length)}}),{SIGNING_KEY:secret,AI:{async run(name,options){
      calls++;assert.equal(name,MODEL);assert.equal(options.max_tokens,256);
      assert.equal(options.store,false);
      assert.equal(options.chat_template_kwargs.enable_thinking,false);
      assert.equal(options.tools,undefined);
      assert.ok(enc.encode(options.messages[0].content).length < 1200);
      return {choices:[{message:{content:"{}"}}],usage:{prompt_tokens:10,completion_tokens:2}};
    }}});
  }
  const lines=["测试书名","作者：甲"];
  for(const task of ["plan","catalog","quality","curation","edition","structure","identity","taxonomy","attribution","relation","reading","prose","consistency"])assert.equal((await invoke({task,lines})).status,200);
  for(const invalid of [{task:"other",lines},{task:"quality",model:"other",lines},{task:"catalog",lines:["a\nb"]},{task:"__proto__",lines}]){
    assert.equal((await invoke(invalid)).status,403);
  }
  assert.equal(calls,13);
});
