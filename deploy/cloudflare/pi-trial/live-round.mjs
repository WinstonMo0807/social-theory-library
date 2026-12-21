// Local subprocess only. Django already checked the actor and reserved this single request.
// No listener, deployed Worker, command-line credentials, arbitrary prompts or retries.
import {readFileSync} from "node:fs";
import {trial} from "./adapter.mjs";
import {MODEL} from "../intelligent.mjs";
import cases from "./cases.json" with {type:"json"};

let status=503,stage="input";
try {
  const {account,token,payload}=JSON.parse(readFileSync(0,"utf8"));
  const item=cases.find(c=>c[1]===payload.question);
  if(!item||!token||!/^[a-f0-9]{32}$/.test(account)||
      (payload.call&&(payload.call.arguments.slot!==item[3]||payload.detail!==item[2][item[3]])))throw Error();
  let sent=false;
  const binding={async run(model,input){
    if(sent||model!==MODEL||input.max_tokens!==256||input.store!==false||
        Buffer.byteLength(JSON.stringify(input))>2800)throw Error();
    sent=true;stage='transport';
    const r=await fetch("https://api.cloudflare.com/client/v4/accounts/"+account+"/ai/v1/chat/completions",{
      method:"POST",redirect:"error",signal:AbortSignal.timeout(22000),
      headers:{"content-type":"application/json",authorization:"Bearer "+token},
      body:JSON.stringify({...input,model,...(input.stream?{stream_options:{include_usage:true}}:{})}),
    });
    stage='http';
    if(!r.ok){
      status=r.status;
      if((await r.text()).includes("3036"))status=429;
      throw Error();
    }
    stage='protocol';
    if(input.stream){
      if(!r.headers.get("content-type")?.includes("text/event-stream"))throw Error();
      return r;
    }
    const data=await r.json();
    const c=data.choices?.[0];
    if(c)stage=[payload.call?"decision":"tool",c.finish_reason,c.message?.tool_calls?.length,c.message?.content?.length,
      data.usage?.completion_tokens].join("-");
    return data;
  }};
  const result=await trial(binding,payload);
  process.stdout.write(JSON.stringify({status:200,result}));
} catch (err) {
  const reason=String(err.cause?.code??"").replace(/[^A-Z0-9_]/g,"").slice(0,32);
  process.stdout.write(JSON.stringify({status,stage,reason}));
}
