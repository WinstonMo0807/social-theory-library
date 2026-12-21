// Run the dry-built adapter inside workerd. No AI binding, network provider or live signing key.
import assert from "node:assert/strict";
import {createHmac,randomBytes} from "node:crypto";
import {readFileSync} from "node:fs";
import {createRequire} from "node:module";
import {gzipSync} from "node:zlib";
import cases from "./cases.json" with {type:"json"};

const requireWeb=createRequire(new URL("../../../web/package.json",import.meta.url));
const {Miniflare,convertV4MiniflareOptions}=createRequire(requireWeb.resolve("wrangler"))("miniflare");
const bundle=readFileSync(process.argv[2],"utf8");
const secret=randomBytes(32).toString("hex");
const shim=String.raw`
import probe from "./adapter.mjs";
const cases=FIXTURES;
function events(delta,finish){
  const packet=value=>"data: "+JSON.stringify(value)+"\n\n";
  const text=delta.map(d=>packet({choices:[{index:0,delta:d,finish_reason:null}]})).join("")+
    packet({choices:[{index:0,delta:{},finish_reason:finish}]})+"data: [DONE]\n\n";
  const raw=new TextEncoder().encode(text);
  return new Response(new ReadableStream({start(ctrl){
    // Deliberately break event boundaries and Chinese UTF-8 sequences.
    for(let i=0;i<raw.length;i+=13)ctrl.enqueue(raw.slice(i,i+13));
    ctrl.close();
  }}),{headers:{"Content-Type":"text/event-stream"}});
}
export default {async fetch(req,env){
  let count=0,bytes=0;
  const AI={async run(model,input){
    if(++count!==1||input.max_tokens!==256||input.store!==false||model!=="@cf/zai-org/glm-4.7-flash")throw Error("budget");
    const [,question,slots,index,answer]=cases.find(c=>c[1]===input.messages[1].content);
    const next=input.messages.length>2?input.messages.at(-2):input.messages.at(-1);
    bytes=new TextEncoder().encode(JSON.stringify(input)).length;
    if(next.role==="tool"?(next.content!==slots[index]||next.tool_call_id!=="turn1"||input.tools?.length):
        (input.tools?.length!==1||next.content!==question||JSON.stringify(input).includes(slots[index])))throw Error("scope");
    const mode=req.headers.get("x-mode");
    if(mode==="limited")throw Object.assign(Error("429"),{status:429});
    const name=mode==="unsafe"?"commit_changes":"get_page_context";
    const first={index:0,id:"turn1",type:"function",function:{name,arguments:'{"slot":'}};
    const last={index:0,function:{arguments:index+'}'}};
    if(input.stream){
      if(next.role==="tool")return events([{content:answer[0]},{content:answer.slice(1)}],"stop");
      return events([{tool_calls:[first]},{tool_calls:[last]}],"tool_calls");
    }
    const message=next.role==="tool"?{content:answer}:{tool_calls:[{...first,function:{name,arguments:JSON.stringify({slot:index})}}]};
    return {choices:[{message,finish_reason:next.role==="tool"?"stop":"tool_calls"}]};
  }};
  const response=await probe.fetch(req,{SIGNING_KEY:env.SIGNING_KEY,AI});
  return new Response(response.body,{status:response.status,headers:{"x-count":String(count),"x-bytes":String(bytes)}});
}};
`.replace("FIXTURES",JSON.stringify(cases));

let outbound=0;
const mf=new Miniflare(convertV4MiniflareOptions({
  compatibilityDate:"2026-05-22", compatibilityFlags:["nodejs_compat"],
  modules:[{type:"ESModule",path:"test-entry.mjs",contents:shim},{type:"ESModule",path:"adapter.mjs",contents:bundle}],
  bindings:{SIGNING_KEY:secret},host:"127.0.0.1",port:0,
  outboundService:()=>{outbound++;return new Response(null,{status:403});},
}));
const stats={A:{bytes:0,calls:0},B:{bytes:0,calls:0}};
async function send(body,mode="ok",expected=200){
  const time=String(Math.floor(Date.now()/1000)),text=JSON.stringify(body);
  const signature=createHmac("sha256",secret).update(time+"."+text).digest("hex");
  const r=await mf.dispatchFetch("http://localhost/v1/intake",{method:"POST",body:text,
    headers:{"content-length":String(Buffer.byteLength(text)),"x-stl-time":time,"x-stl-signature":mode==="unsigned"?"0".repeat(64):signature,"x-mode":mode}});
  assert.equal(r.status,expected,body.route+" "+mode+" "+r.status);
  const calls=Number(r.headers.get("x-count"));
  assert.equal(calls,mode==="unsigned"?0:1);
  if(expected!==200){await r.text();return;}
  stats[body.route].calls+=calls;
  stats[body.route].bytes+=Number(r.headers.get("x-bytes"));
  return r.json();
}
try{
  for(const route of ["A","B"]){
    for(const [,question,slots,index,answer] of cases){
      const req={route,question,task:"native_trial"};
      const {call}=await send(req);
      assert.equal(call.arguments.slot,index);
      const result=await send({...req,call,detail:slots[index]});
      assert.equal(result.decision,answer);
    }
    const req={route,question:cases[0][1],task:"native_trial"};
    await send(req,"unsigned",403);
    await send(req,"limited",429);
    await send(req,"unsafe",503);
  }
  assert.equal(outbound,0);
  console.log(JSON.stringify({runtime:"workerd",simulatedAI:true,cloudCalls:0,cases:cases.length,
    bundleBytes:Buffer.byteLength(bundle),gzip:gzipSync(bundle).length,stats,outbound}));
} finally {await mf.dispose();}
