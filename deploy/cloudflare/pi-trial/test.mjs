import assert from "node:assert/strict";
import cases from "./cases.json" with {type:"json"};
import probe,{trial} from "./adapter.mjs";
import normal from "../intelligent.mjs";
import {createHmac,randomBytes} from "node:crypto";
import {MODEL} from "../intelligent.mjs";
const results=[];
const call=(slot,name="get_page_context",args={slot})=>({id:"call_1",type:"function",function:{name,arguments:JSON.stringify(args)}});
const task="native_trial";
for(const [section,question,slots,index,decision] of cases){
  for(const route of ["A","B"]){
    let count=0,total=0;
    const binding={async run(model,input,opts){
      assert.equal(model,MODEL);assert.equal(input.max_tokens,256);assert.equal(input.store,false);
      const turn=++count;
      assert(turn<=2);
      assert.equal(input.messages[1].content,question);
      if(turn===1){
        assert.equal(input.tools.length,1);assert.equal(input.tools[0].function.name,"get_page_context");
        assert(!JSON.stringify(input).includes(slots[index]));
      }else{
        assert.equal(input.messages.at(-1).role,"user");
        const tail=input.messages.at(-2);
        assert.equal(tail.role,"tool");assert.equal(tail.content,slots[index]);assert.equal(tail.tool_call_id,"call_1");
        assert.equal(input.messages.at(-3).tool_calls[0].function.name,"get_page_context");
        assert(!input.tools?.length);
      }
      total+=Buffer.byteLength(JSON.stringify(input));
      const obj={choices:[{index:0,finish_reason:turn===1?"tool_calls":"stop",
        message:{role:"assistant",...(turn===1?{tool_calls:[call(index)]}:{content:decision})}}]};
      return route==="A"?obj:Response.json(obj);
    }};
    const req={task,route,question};
    const first=await trial(binding,req);
    assert.equal(first.call.arguments.slot,index);
    const second=await trial(binding,{...req,call:first.call,detail:slots[first.call.arguments.slot]});
    assert.equal(second.decision,decision);
    results.push({section,route,mockBindingCalls:count,requestBytes:total});
  }
}
for(const route of ["A","B"]){
  const body={task,route,question:cases[0][1]};
  for(const calls of [[call(2)],[call(0,"commit_changes")],[call(0),call(1)],[call(0,undefined,{slot:0,url:"bad"})],[]]){
    const obj={choices:[{index:0,finish_reason:"tool_calls",message:{role:"assistant",tool_calls:calls}}]};
    const binding={run:async()=>route==="A"?obj:Response.json(obj)};
    await assert.rejects(trial(binding,body));
  }
  const single={choices:[{index:0,finish_reason:"tool_calls",message:{role:"assistant",content:"不保留前言",tool_calls:[call(1)]}}]};
  const res=await trial({run:async()=>route==="A"?single:Response.json(single)},body);
  assert.equal(res.call.arguments.slot,1);assert(!JSON.stringify(res).includes("前言"));
  let invocations=0;
  await assert.rejects(trial({run:async()=>{invocations++;throw Error("429")}},body));
  assert.equal(invocations,1);
}
const secret=randomBytes(32).toString("hex");
for(const route of ["A","B"]){
  let count=0;
  const env={SIGNING_KEY:secret,AI:{async run(){
    count++;
    const data={choices:[{index:0,finish_reason:"tool_calls",message:{role:"assistant",tool_calls:[call(1)]}}]};
    return route==="B"?Response.json(data):data;
  }}};
  function request(signed){
    const body=JSON.stringify({task,route,question:cases[0][1]});
    const stamp=String(Math.floor(Date.now()/1000));
    const mac=createHmac("sha256",secret).update(stamp+"."+body).digest("hex");
    return new Request("https://example.invalid/v1/intake",{method:"POST",body,
      headers:{"X-STL-Time":stamp,"X-STL-Signature":signed?mac:"0".repeat(64),"Content-Length":String(Buffer.byteLength(body))}});
  }
  assert.equal((await normal.fetch(request(true),env)).status,403);
  assert.equal((await probe.fetch(request(false),env)).status,403);
  assert.equal(count,0);
  const valid=await probe.fetch(request(true),env);
  assert.equal(valid.status,200);assert.equal((await valid.json()).call.arguments.slot,1);assert.equal(count,1);
}
console.log(JSON.stringify({simulated:true,cloudCalls:0,signedGate:true,invalidCasesPerRoute:6,results},null,2));
