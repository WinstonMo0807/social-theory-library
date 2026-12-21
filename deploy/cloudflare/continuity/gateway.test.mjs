import assert from "node:assert/strict";
import test from "node:test";
import {serve} from "../library.mjs";

const url="https://books.winstonmo.com";
const request=(p,options={})=>new Request(url+p,options);
const fail=async()=>new Response(null,{status:502});
const pub=body=>new Response(body,{headers:{"content-type":"text/html; charset=utf-8"}});
const services={STL_CATALOG:{fetch:async()=>pub("released")},PUBLISHED_WEB:{fetch:async()=>pub("filtered")}};

test("only exact anonymous client pages can avoid a Web render during takeover",async()=>{
  const visited=[];
  const env={...services,STL_RECORDS_MODE:"rehearsal",STL_RECORDS:{},STL_CATALOG:{fetch:async(input,init)=>{
    assert.equal(typeof input,"string");
    assert.equal(init,undefined);
    visited.push(input);
    if(input.endsWith("/account/notes"))return new Response("reject",{headers:{"set-cookie":"x=1","content-type":"text/html"}});
    if(input.endsWith("/account.rsc"))return new Response("navigation",{headers:{"content-type":"text/x-component; charset=utf-8"}});
    return pub("shell");
  }}};
  for(const p of ["/account","/login","/login?next=%2Faccount","/admin/library","/account.rsc?_rsc=changing"]){
    const res=await serve(request(p,{headers:{cookie:"stl_access=fixture"}}),env,fail);
    assert.equal(res.headers.get("x-stl-source"),"published-shell");
    assert.equal(res.headers.get("cache-control"),"private, no-store");
    assert.equal(visited.at(-1),"https://catalog.invalid/render"+p.replace("?_rsc=changing",""));
    assert.equal(await res.text(),p.includes(".rsc")?"navigation":"shell");
  }
  for(const p of ["/login?resume=1","/login?next=%2Fadmin","/admin/library?q=test","/account/notes?search=test",
      "/reader/12345678-1234-1234-1234-123456789012"]){
    const res=await serve(request(p),env,fail);
    assert.equal(await res.text(),"filtered");
  }
  assert.equal(visited.length,5);
  for(const p of ["/account/notes","/login.rsc"]){
    const res=await serve(request(p),env,fail);
    assert.equal(await res.text(),"filtered");
    assert.equal(res.headers.has("set-cookie"),false);
  }
});

test("standby keeps the original Django-authorized hot Range path online",async()=>{
  const sha="a".repeat(64);
  for (const mode of ["prepared","stale"]){
    const env={...services,STL_RECORDS_MODE:"standby-rehearsal",STL_RELEASE:"build",STL_RECORDS:{},
      STL_STATE:{prepare:()=>({bind:()=>({first:async()=>({mode,fresh:1})})})},
      PRIVATE:{get:async(name,{range})=>{
        assert.equal(name,"reading-v1/"+sha+".pdf");
        return {body:"PDF",size:100,range,customMetadata:{sha256:sha}};
      }}};
    const req=Object.assign(request("/api/distribution/assets/edge-v1/12345678-1234-1234-1234-123456789012/file/",
      {headers:{range:"bytes=1-3",cookie:"fixture"}}),{cf:{country:"HK"}});
    const result=await serve(req,env,async r=>{
      if(r.url.endsWith("/api/ready/"))return Response.json({status:"ready"});
      assert.equal(r.headers.get("cookie"),"fixture");
      assert.equal(r.headers.get("x-stl-edge"),"probe-v1");
      return new Response(null,{headers:{"x-stl-ready":sha,"x-stl-size":"100",etag:'"'+sha+'"'}});
    });
    assert.equal(result.status,206);
    assert.equal(result.headers.get("x-stl-source"),"r2");
    assert.equal(await result.text(),"PDF");
  }
});

test("online enrollment sends only the two binding requests to the verifier",async()=>{
  const env={STL_PASSKEY_ENROLLMENT:"1",STL_RECORDS:{fetch:async r=>{
    assert.equal(r.headers.get("cookie"),"stl_access=one; __Host-stl_bind=two; __Host-stl_flow=three");
    assert.equal(r.headers.has("authorization"),false);
    return new Response(null,{status:204});
  }}};
  const post=p=>request("/api/auth/"+p+"/",{method:"POST",headers:{authorization:"unused",
    cookie:"stl_refresh=secret; stl_access=one; __Host-stl_bind=two; __Host-stl_flow=three; other=ignored"}});
  for(const step of ["options","finish"]){
    const path="passkeys/bind/"+step;
    assert.equal((await serve(post(path),env,fail)).status,204);
    assert.equal((await serve(post(path),{},fail)).status,502);
    assert.equal((await serve(post(path),{...env,STL_RECORDS_MODE:"rehearsal",...services,STL_PASSKEY_ENROLLMENT:"0"},fail)).status,403);
  }
  for(const p of ["login","me","token/refresh","passkeys/login/options","logout"])
    assert.equal((await serve(post(p),env,fail)).status,502);
});

test("live, Django down with Node still returning HTML, lost connection, recovery",async()=>{
  let healthy=true, reads=0, checks=0;
  const origin=async r=>{
    if(r.url.endsWith("/api/ready/")){
      checks++;
      assert.equal(r.headers.get("cookie"),null);
      return Response.json({status:healthy?"ready":"not_ready",database:healthy,pending_migrations:0},{status:healthy?200:503});
    }
    reads++;
    assert.equal(r.headers.get("cookie"),"session=fixture");
    return pub(healthy?"live":"这部分内容没有正常载入");
  };
  const env={...services,STL_CATALOG:{fetch:async (input,options)=>{
    const r=new Request(input,options);
    assert.equal(r.headers.get("cookie"),null);
    assert.equal(r.url,"https://catalog.invalid/render/home");
    return pub("released");
  }}};
  const get=async fn=>(await serve(request("/home",{headers:{cookie:"session=fixture"}}),env,fn)).text();
  assert.equal(await get(origin),"live");
  healthy=false;
  assert.equal(await get(origin),"released");
  assert.equal(await get(async()=>{throw Error("offline");}),"released");
  healthy=true;
  assert.equal(await get(origin),"live");
  assert.equal(reads,2);
  assert.equal(checks,3);
});

test("no stale fallback on withdrawals, auth failures, redirects or throttling",async()=>{
  for(const status of [302,401,403,404,410,429]){
    const result=await serve(request("/works/work-test"),services,async r=>r.url.endsWith("/api/ready/")?
      Response.json({status:"ready",database:true,pending_migrations:0}):new Response(null,{status}));
    assert.equal(result.status,status);
    assert.equal(result.headers.has("x-stl-source"),false);
  }
});
test("protected paths and mutations remain outside public recovery",async()=>{
  for(const p of ["/reader/xyz","/admin","/account","/api/reading/annotations/","/api/auth/me/",
    "/api/catalog/works/","/api/distribution/assets/a/file/","/api/catalog/admin/works/a/cover/"]){
    assert.equal((await serve(request(p),services,fail)).status,502);
  }
  for(const options of [{method:"POST",body:"example"},{headers:{authorization:"Bearer fixture"}},{headers:{range:"bytes=0-1"}}]){
    assert.equal((await serve(request("/home",options),services,fail)).status,502);
  }
  const privateEnv={...services,STL_RECORDS_MODE:"rehearsal"};
  assert.equal((await serve(request("/api/reading/annotations/",{method:"POST"}),privateEnv,()=>assert.fail("dual writer"))).status,503);
  assert.equal((await serve(request("/home"),{},fail)).status,502);
});

test("RSC, JSON and cookie-bearing responses may not be substituted for anonymous HTML",async()=>{
  for(const result of [Response.json({}),new Response("flight",{headers:{"content-type":"text/x-component"}}),
      new Response("private",{headers:{"content-type":"text/html","set-cookie":"fixture=1"}})]){
    const env={...services,STL_CATALOG:{fetch:async()=>result}};
    assert.equal((await serve(request("/library"),env,fail)).status,503);
  }
});

test("static takeover needs no Web binding, never embeds private IDs, and closes on an invalid frame", async()=>{
  const calls=[];
  const env={STL_STATIC_PAGES:"1",STL_RECORDS_MODE:"rehearsal",STL_RECORDS:{},STL_CATALOG:{fetch:async (input,init)=>{
    assert.equal(init,undefined);
    calls.push(input);
    return input.includes(".rsc") ? new Response("flight",{headers:{"content-type":"text/x-component"}}) : pub("frame");
  }}};
  const id="12345678-1234-1234-1234-123456789012", empty="00000000-0000-4000-8000-000000000000";
  for(const [source,key] of [
    ["/login?next=%2Freader%2F"+id+"&resume=1","/login?resume=1"],
    ["/account?section=notes","/account"],
    ["/reader/"+id+"?page=4&q=private","/reader/"+empty],
    ["/admin/library/works/"+id+".rsc?edition="+id+"&_rsc=changing","/admin/library/works/"+empty+".rsc"],
    ["/account/notes/"+id,"/account/notes/"+empty],
    ["/library.rsc?q=%3Cscript%3E&view=list","/library.rsc?q=stl-filter"],
    ["/works/work-a.rsc","/works/work-a.rsc"],
  ]){
    const res=await serve(request(source,{headers:{cookie:"stl_access=test"}}),env,fail);
    assert.equal(res.status,200);
    assert.equal(res.headers.get("cache-control"),"private, no-store");
    assert.equal(calls.at(-1),"https://catalog.invalid/render"+key);
  }
  for(const path of ["/reader/"+"a".repeat(36),"/reader/bad","/admin/library/other"]){
    assert.equal((await serve(request(path),env,fail)).status,503);
  }
  assert.equal(calls.length,7);
  for(const r of [Response.json({}),new Response("bad",{headers:{"set-cookie":"test=x","content-type":"text/html"}})]){
    const result=await serve(request("/reader/"+id),{...env,STL_CATALOG:{fetch:async()=>r}},fail);
    assert.equal(result.status,503);
    assert.equal(result.headers.has("set-cookie"),false);
  }
});

test("cloud search uses only the public catalogue, single-edition access rechecks the access session",async()=>{
  const seen=[];
  const env={STL_STATIC_PAGES:"1",STL_RECORDS_MODE:"rehearsal",
    STL_CATALOG:{fetch:async (input,init)=>{seen.push(new Request(input,init));return Response.json({count:0});}},
    STL_RECORDS:{fetch:async (input,init)=>{seen.push(new Request(input,init));return Response.json({});}}};
  const headers={cookie:"other=ignored; stl_access=one; stl_refresh=two"};
  for (const p of ["/api/catalog/works/?q=example","/api/catalog/works/work-a/"]) {
    const result=await serve(request(p,{headers}),env,fail);
    assert.equal(result.status,200);
  }
  assert.equal(seen[0].url,"https://catalog.invalid/api/catalog/works/?q=example");
  assert.equal(seen[0].headers.get("cookie"),null);
  assert.equal(seen[1].url,"https://catalog-reader.invalid/api/catalog/works/work-a/");
  assert.equal(seen[1].headers.get("cookie"),"stl_access=one");
});

test("binding uses only the configured origin cookie, never the old cloud session",async()=>{
  let calls=0;
  const env={STL_ORIGIN_ACCESS_COOKIE:"stl4_preview_access",STL_PASSKEY_ENROLLMENT:"1",
    STL_RECORDS:{fetch:async r=>{
      calls++;
      assert.equal(r.headers.get("cookie"),"stl_access=current; __Host-stl_bind=proof");
      assert(!r.headers.has("authorization") && !r.headers.has("x-csrftoken"));
      return new Response(null,{status:204});
    }}};
  const post=cookie=>request("/api/auth/passkeys/bind/options/",{method:"POST",headers:{
    cookie:"stl_access=old; __Host-stl_bind=proof; stl4_preview_refresh=private; "+cookie,
    authorization:"unneeded","x-csrftoken":"unneeded"}});
  for(const cookie of ["","stl4_preview_access=","stl4_preview_access=current; stl4_preview_access=other"])
    assert.equal((await serve(post(cookie),env,fail)).status,403);
  assert.equal((await serve(post("stl4_preview_access=current"),env,fail)).status,204);
  assert.equal(calls,1);
});

test("only successful logins and logout expire the other authority's cookies at their original paths",async()=>{
  for(const mode of ["prepared","cloud"]){
    const cloud=mode==="cloud";
    const respond=async r=>{
      if(r.url.endsWith("/api/ready/"))return Response.json({status:"ready"});
      if(cloud)assert.equal(r.headers.get("cookie"),"stl_access=test");
      return new Response(null,{status:r.url.includes("failed")?401:204,headers:{"set-cookie":"keep=1; Secure"}});
    };
    const env={...services,STL_RECORDS_MODE:"standby-rehearsal",STL_RELEASE:"build",STL_RECORDS:{fetch:respond},
      STL_ORIGIN_ACCESS_COOKIE:"stl4_preview_access",STL_STATE:{prepare:()=>({bind:()=>({first:async()=>({mode,fresh:1})})})}};
    for(const path of cloud?["reader-login/finish","passkeys/login/finish","logout"]:["login","logout"]){
      for(const suffix of ["","?failed"]){
        const r=await serve(request("/api/auth/"+path+"/"+suffix,{method:"POST",headers:{
          cookie:"stl4_preview_access=private; stl4_preview_refresh=private; stl_access=test"}}),env,respond);
        const set=r.headers.getSetCookie();
        const name=cloud?"stl4_preview_":"stl_";
        assert.equal(set.length,suffix?1:3);
        assert.equal(set[0],"keep=1; Secure");
        if(!suffix){
          assert.equal(set[1],name+"access=; Max-Age=0; Secure; HttpOnly; Path=/; SameSite=Lax");
          assert.equal(set[2],name+"refresh=; Max-Age=0; Secure; HttpOnly; Path=/api/auth/; SameSite=Strict");
        }
      }
    }
  }
});
