// Matched public assets are served first by the platform. Unknown paths use the existing origin.
const fileRoute = /^\/api\/distribution\/assets\/edge-v1\/[a-f0-9-]{36}\/file\/$/;
export function parseRange(value, size) {
  if (!value) return {offset:0, length:size};
  const parts = /^bytes=(\d*)-(\d*)$/.exec(value);
  if (!parts || !(parts[1] || parts[2])) return null;
  const offset = parts[1] ? Number(parts[1]) : Math.max(0, size-Number(parts[2]));
  const end = parts[1] && parts[2] ? Math.min(size-1, Number(parts[2])) : size-1;
  if (!Number.isSafeInteger(offset) || !Number.isSafeInteger(end) || offset >= size || end < offset) return null;
  return {offset, length:end-offset+1};
}

// Optional bindings point to the existing web build and its anonymous catalogue.
// Keep the normal authenticated path for every mutation, account and private asset.
const publicPage = /^\/(?:|home|welcome|about|help|library|theories|(?:works|topics|scholars|recommendations|theories\/reading-paths)(?:\/[\w.%~-]+)?)(?:\.rsc)?$/;
const publicImage = /^\/api\/catalog\/(?:works\/[\w-]+\/(?:cover|recommendation-image)|recommendation-issues\/[\w-]+\/items\/[a-f0-9-]{36}\/cover|people\/[\w-]+\/portrait|knowledge-media\/[\w-]+\/[\w-]+\/file|editorial-media\/[\w-]+)\/$/;
const outage = status => [500,502,503,504,520,521,522,523,524,525,526,530].includes(status);

// These original pages load identity and all user data in the browser. Only
// use exact anonymous renders. Never put cookies, query variants or a live
// Web response into the catalogue.
const staticPages = env => env.STL_STATIC_PAGES === "1";
const fixtureId = "00000000-0000-4000-8000-000000000000";
const privateRoute = /^\/(reader|account\/notes|admin\/library\/works)\/[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/;
async function clientPage(req, url, env) {
  if (!env.STL_CATALOG || req.headers.has("authorization") || req.headers.has("range")) return;
  const key = new URL(url);
  const flight = key.pathname.endsWith(".rsc");
  if (flight) key.searchParams.delete("_rsc");
  const page = flight ? key.pathname.slice(0,-4) : key.pathname;
  const simple = ["/login","/account","/account/notes","/admin/library"].includes(page);
  const resume = page === "/login" && key.searchParams.get("resume")==="1";
  if (staticPages(env)) {
    // Browser reads the actual URL after hydration. Never interpolate user
    // input into generated HTML, React Flight, or the internal object key.
    const matched = privateRoute.exec(page);
    if (!simple && !matched) return;
    if (matched) key.pathname = "/"+matched[1]+"/"+fixtureId+(flight?".rsc":"");
    key.search = resume ? "?resume=1" : page==="/login" && key.search==="?next=%2Faccount" ? key.search : "";
  } else if (!simple || (key.search && !(page==="/login" && key.search==="?next=%2Faccount"))) return;
  try {
    const result = await env.STL_CATALOG.fetch("https://catalog.invalid/render"+key.pathname+key.search);
    const mime = flight ? "text/x-component" : "text/html";
    if (result.status===200 && result.headers.get("content-type")?.split(";")[0]===mime &&
        !result.headers.has("set-cookie")) return result;
    await result.body?.cancel();
  } catch { /* An older snapshot can still use the original Web service. */ }
}

async function publishedRead(req, url, env, origin) {
  const image = publicImage.test(url.pathname);
  let live;
  if (env.STL_RECORDS_MODE !== "rehearsal") {
   try {
    if (!image) {
      // A healthy Node process can still stream an HTTP 200 error shell when Django is down.
      const ready = await origin(new Request(url.origin + "/api/ready/", {
        redirect:"manual", signal:AbortSignal.timeout(3000), headers:{accept:"application/json"}
      }));
      await ready.body?.cancel();
      if (!ready.ok && !outage(ready.status)) return origin(req);
      if (!ready.ok) throw new Error("origin unavailable");
    }
    live = await origin(new Request(req, {signal:AbortSignal.timeout(8000)}));
    if (!outage(live.status)) return live;
   } catch { /* Only the explicitly published routes below can recover. */ }
  }
  try {
    // Resolve only the original build's exact HTML or RSC for this URL. No private headers.
    // vinext redirects a mismatched router cache key. This request has no client router state.
    if (!image && url.pathname.endsWith(".rsc")) url.searchParams.delete("_rsc");
    const shelf = /^\/library(?:\.rsc)?$/.test(url.pathname) && url.search &&
      !/^\?page=[1-9]\d*$/.test(url.search) &&
      [...url.searchParams.keys()].every(k=>["q","kind","view","sort","page"].includes(k));
    // A dynamic library filter still uses LibraryBrowse from the same deployment.
    const result = shelf && staticPages(env)
      ? await env.STL_CATALOG.fetch("https://catalog.invalid/render"+url.pathname+"?q=stl-filter")
      : shelf ? await env.PUBLISHED_WEB.fetch(url.href, {redirect:"manual", headers:
          url.pathname.endsWith(".rsc") ? {RSC:"1",accept:"text/x-component"} : {accept:"text/html"}})
      : await env.STL_CATALOG.fetch("https://catalog.invalid"+(image?"":"/render")+url.pathname+url.search);
    const type = result.headers.get("content-type") || "";
    const expected = image ? type.startsWith("image/") :
      type.startsWith(url.pathname.endsWith(".rsc") ? "text/x-component" : "text/html");
    if (result.ok && expected && !result.headers.has("set-cookie")) {
      await live?.body?.cancel();
      const headers = new Headers(result.headers);
      headers.set("cache-control", "private, no-store");
      headers.set("x-content-type-options","nosniff");
      headers.set("x-frame-options","SAMEORIGIN");
      headers.set("referrer-policy","strict-origin-when-cross-origin");
      headers.set("x-stl-source",shelf ? "published-filter" : "published");
      return new Response(result.body, {headers});
    }
    await result.body?.cancel();
  } catch { /* Preserve the origin failure when the release is missing. */ }
  return live || new Response(null, {status:503,headers:{"cache-control":"no-store","retry-after":"60"}});
}

// Only private record changes and unpublished work drafts may keep a verified
// release available during refresh. Anything affecting public visibility fails closed.
const deferredWrite=/^\/api\/(?:reading\/(?:annotations|bookmarks|progress|saved|history)\/(?:[a-f0-9-]{36}\/)?|catalog\/admin\/library\/works\/[a-f0-9-]{36}\/edits\/)$/;
async function plainDraft(request){
  if(!request.body || Number(request.headers.get("content-length"))>32768 ||
     request.headers.get("content-type")?.split(";")[0]!=="application/json")return false;
  const stream=request.clone().body.getReader(), buffer=new Uint8Array(32768);
  let size=0;
  try{
    for(;;){
      const {done,value}=await stream.read();
      if(done)break;
      if(size+value.byteLength>buffer.length)return false;
      buffer.set(value,size);size+=value.byteLength;
    }
    const data=JSON.parse(new TextDecoder().decode(buffer.subarray(0,size)));
    return Boolean(data?.sections && Object.keys(data.sections).every(k=>["work","bibliography"].includes(k)) &&
      !data.item_id && [data.confirm_sections,data.field_locks,data.suggestions].every(v=>v===undefined||Array.isArray(v)&&!v.length));
  }catch{return false;}
  finally{stream.cancel().catch(()=>{});}
}
// Decide before forwarding the request. Never replay an uncertain write.
async function standby(req,url,env,origin){
  const db=env.STL_STATE, id=env.STL_RELEASE;
  if(!db || !env.STL_RECORDS || !env.STL_CATALOG || (!staticPages(env) && !env.PUBLISHED_WEB) ||
     !/^[a-z0-9-]{1,60}$/.test(id||""))return "paused";
  const read=()=>db.prepare("SELECT mode,valid_until>unixepoch() AS fresh FROM continuity_state "+
    "WHERE singleton=1 AND release=?").bind(id).first();
  const state=await read();
  if(!state || state.mode==="paused")return "paused";
  if(state.mode==="cloud")return "cloud";
  if(state.mode==="stale")return "origin";
  let down=false;
  if(state.fresh){
    try{
      const r=await origin(new Request(url.origin+"/api/ready/",{
        redirect:"manual",signal:AbortSignal.timeout(3000),
        headers:{accept:"application/json","cache-control":"no-cache","x-stl-storage-probe":"1"}}));
      down=outage(r.status);
      await r.body?.cancel().catch(()=>{});
    }catch{down=true;}
  }
  if(down || !state.fresh){
    // Serializes a takeover against the first new edit in the origin.
    const result=await db.prepare("UPDATE continuity_state SET mode=CASE WHEN pending>0 THEN mode "+
      "WHEN ?=1 AND valid_until>unixepoch() "+
      "AND NOT EXISTS(SELECT 1 FROM sessions WHERE credential IS NULL AND expires>unixepoch()) "+
      "THEN 'cloud' ELSE 'stale' END,healthy=0 WHERE singleton=1 AND release=? AND mode IN ('prepared','refreshing') RETURNING mode")
      .bind(+down,id).first();
    const mode=result?.mode || (await read())?.mode;
    return mode==="cloud"?"cloud":mode==="stale"?"origin":"paused";
  }
  return "origin";
}

// Keep both authorities' credentials separate. Switching identities or signing out
// must not resurrect a previous user when the other authority becomes active.
const originalNames = ["stl4_preview_access", "stl4_preview_refresh"];
const cloudNames = ["stl_access", "stl_refresh"];
const separateCookies = env => env.STL_ORIGIN_ACCESS_COOKIE === originalNames[0];
function clearOtherSession(response, names) {
  if (!response.ok) return response;
  const result = new Response(response.body, response);
  for (const [i,name] of names.entries()) {
    const scope = i ? "Path=/api/auth/; SameSite=Strict" : "Path=/; SameSite=Lax";
    result.headers.append("set-cookie",name+"=; Max-Age=0; Secure; HttpOnly; "+scope);
  }
  result.headers.set("cache-control","private, no-store");
  return result;
}

export async function serve(req, env, origin = fetch) {
  const url = new URL(req.url);
  const clean = new Request(req, {redirect:"manual"});
  clean.headers.delete("x-stl-edge");
  if (url.hostname !== "books.winstonmo.com") return new Response(null,{status:404});
  if(env.STL_RECORDS_MODE && url.origin==="http://books.winstonmo.com" && ["GET","HEAD"].includes(req.method)){
    url.protocol="https:";
    return Response.redirect(url.href,308);
  }
  if(env.STL_RECORDS_MODE && url.origin!=="https://books.winstonmo.com")
    return new Response(null,{status:403,headers:{"cache-control":"no-store"}});
  if(env.STL_RECORDS_MODE==="standby-rehearsal"){
    // The sync process must see the real origin, including after takeover.
    if(req.method==="GET" && url.pathname==="/api/ready/"){
      const health=await origin(new Request(url.origin+url.pathname,{redirect:"manual",headers:{accept:"application/json"}}));
      return new Response(health.body,{status:health.status,headers:{"content-type":"application/json","cache-control":"no-store"}});
    }
    let mode;
    try{mode=await standby(clean,url,env,origin);}catch{mode="paused";}
    if(mode==="paused")return new Response(null,{status:503,headers:{"cache-control":"private, no-store"}});
    if(mode==="cloud")env={...env,STL_RECORDS_MODE:"rehearsal"};
    else if(!url.pathname.startsWith("/api/auth/passkeys/bind/")){
      if(req.method==="GET" && fileRoute.test(url.pathname))return regionalRead(req,clean,url,env,origin);
      if(separateCookies(env) && req.method==="POST" && /^\/api\/auth\/(?:login|logout)\/$/.test(url.pathname))
        return clearOtherSession(await origin(clean),cloudNames);
      if(["GET","HEAD","OPTIONS"].includes(req.method) ||
         /^\/api\/auth\/(?:login|logout|token\/refresh)\/$/.test(url.pathname))return origin(clean);
      // A build that overlaps an origin mutation cannot become eligible for takeover.
      const update=(sql)=>env.STL_STATE.prepare("UPDATE continuity_state SET "+sql+
        " WHERE singleton=1 AND release=? AND mode IN ('prepared','refreshing','stale') RETURNING revision")
        .bind(env.STL_RELEASE).first();
      // Field locks and workflow confirmations share the editor's save endpoint.
      // Only a plain draft save can keep the previous release available.
      const permitted=deferredWrite.test(url.pathname) && req.method==="POST" &&
        (!url.pathname.endsWith("/edits/") || await plainDraft(clean));
      const target=permitted?"CASE WHEN mode='stale' THEN 'stale' ELSE 'refreshing' END":"'stale'";
      if(!await update("mode="+target+",pending=pending+1,revision=revision+1"))
        return new Response(null,{status:409,headers:{"cache-control":"no-store"}});
      let success=false;
      try{const response=await origin(clean);success=response.ok;return response;}
      finally{await update((success?"":"mode='stale',")+"pending=pending-1,revision=revision+1");}
    }
  }
  // While Django still owns login and all edits, only the two enrollment POSTs
  // may reach the private verifier. No forwarding of the actual login body.
  if (env.STL_RECORDS_MODE !== "rehearsal" && env.STL_PASSKEY_ENROLLMENT === "1" && /^\/api\/auth\/passkeys\/bind\/(?:options|finish)\/$/.test(url.pathname)) {
    if (req.method !== "POST") return new Response(null,{status:405,headers:{allow:"POST","cache-control":"no-store"}});
    if (!env.STL_RECORDS) return new Response(null,{status:503});
    const name=env.STL_ORIGIN_ACCESS_COOKIE || cloudNames[0];
    if (![originalNames[0],cloudNames[0]].includes(name)) return new Response(null,{status:503});
    const parts=(clean.headers.get("cookie")||"").split(/;\s*/);
    const access=parts.filter(v=>v.startsWith(name+"="));
    if(access.length!==1 || access[0].length===name.length+1)
      return new Response(null,{status:403,headers:{"cache-control":"no-store"}});
    const allowed=["stl_access"+access[0].slice(name.length),
      ...parts.filter(value=>/^(?:__Host-stl_bind|__Host-stl_flow)=/.test(value))];
    clean.headers.set("cookie",allowed.join("; "));
    clean.headers.delete("authorization");
    clean.headers.delete("x-csrftoken");
    return env.STL_RECORDS.fetch(clean);
  }
  // Entered through standby on the live site. Never replay a write at the other authority.
  if (env.STL_RECORDS_MODE === "rehearsal") {
    if (!env.STL_RECORDS || (!staticPages(env) && !env.PUBLISHED_WEB)) return new Response(null,{status:503});
    if (url.pathname.startsWith("/api/auth/passkeys/bind/")) return new Response(null,{status:403,headers:{"cache-control":"no-store"}});
    if (staticPages(env) && env.STL_CATALOG && req.method==="GET" &&
        !req.headers.has("authorization") && !req.headers.has("range")) {
      if (url.pathname==="/api/catalog/works/" &&
          [...url.searchParams.keys()].every(k=>["page","q","document_type","ordering"].includes(k))) {
        const data = await env.STL_CATALOG.fetch("https://catalog.invalid"+url.pathname+url.search);
        if (data.status===404) return new Response(null,{status:404,headers:{"cache-control":"no-store"}});
        if (!data.ok || data.headers.has("set-cookie") || data.headers.get("content-type")?.split(";")[0]!=="application/json") {
          await data.body?.cancel();
          return new Response(null,{status:503,headers:{"cache-control":"no-store"}});
        }
        return new Response(data.body,{headers:{"content-type":"application/json","cache-control":"private, no-store",
          "x-content-type-options":"nosniff"}});
      }
      if (/^\/api\/catalog\/works\/[\w.%~-]+\/$/.test(url.pathname) && !url.search) {
        const token = (req.headers.get("cookie")||"").split(/;\s*/).find(v=>v.startsWith("stl_access="));
        return env.STL_RECORDS.fetch("https://catalog-reader.invalid"+url.pathname,
          {redirect:"manual",headers:token?{cookie:token}:{}});
      }
    }
    if (url.pathname.startsWith("/api/") && !publicImage.test(url.pathname)) {
      if(separateCookies(env)){
        const allowed=(clean.headers.get("cookie")||"").split(/;\s*/).filter(v=>!originalNames.some(k=>v.startsWith(k+"=")));
        clean.headers.set("cookie",allowed.join("; "));
        if(req.method==="POST" && /^\/api\/auth\/(?:reader-login\/finish|passkeys\/login\/finish|logout)\/$/.test(url.pathname))
          return clearOtherSession(await env.STL_RECORDS.fetch(clean),originalNames);
      }
      return env.STL_RECORDS.fetch(clean);
    }
    const viewerWork=!staticPages(env) && /^\/works\/[\w.%~-]+$/.test(url.pathname) && /(?:^|;\s*)stl_access=/.test(req.headers.get("cookie")||"");
    if (req.method === "GET" && (viewerWork || /^\/(?:login|admin\/library|account(?:\/notes)?|(?:account\/notes|reader|admin\/library\/works)\/[a-f0-9-]{36})(?:\.rsc)?$/.test(url.pathname))) {
      const shell = await clientPage(clean,url,env);
      if (!shell && staticPages(env)) return new Response(null,{status:503,headers:{"cache-control":"private, no-store"}});
      const response = shell || await env.PUBLISHED_WEB.fetch(clean);
      const headers = new Headers(response.headers);
      if (shell) headers.set("x-stl-source","published-shell");
      headers.set("cache-control","private, no-store");
      headers.set("referrer-policy","same-origin");
      headers.set("x-frame-options","SAMEORIGIN");
      headers.set("x-content-type-options","nosniff");
      return new Response(response.body,{status:response.status,headers});
    }
    if (!env.STL_CATALOG || !(publicPage.test(url.pathname) || publicImage.test(url.pathname)) ||
        req.method !== "GET" || req.headers.has("authorization") || req.headers.has("range"))
      return new Response(null,{status:503,headers:{"cache-control":"no-store"}});
  }
  if ((staticPages(env) || env.PUBLISHED_WEB) && env.STL_CATALOG && req.method === "GET" &&
      (publicPage.test(url.pathname) || publicImage.test(url.pathname)) &&
      !req.headers.has("authorization") && !req.headers.has("range")) {
    return publishedRead(clean, url, env, origin);
  }
  return regionalRead(req,clean,url,env,origin);
}

async function regionalRead(req,clean,url,env,origin){
  const region = req.cf?.country;
  if (req.method !== "GET" || !/^[A-Z]{2}$/.test(region) || ["CN","XX","ZZ"].includes(region)) return origin(clean);
  if (!fileRoute.test(url.pathname) || req.headers.has("if-range") || req.headers.has("if-none-match")) {
    if (url.pathname === "/" && !url.search && req.headers.get("accept")?.includes("text/html")
        && !["cookie","authorization","rsc","next-url","next-router-state-tree","next-router-prefetch"].some(k=>req.headers.has(k))) {
      // Only the generic, separately generated availability page. No caching of live SSR responses.
      let result;
      try { result = await origin(clean); } catch {}
      if (result && (result.status < 502 || result.status === 511)) return result;
      try {
        const page = await env.ASSETS.fetch(new Request(url.origin + "/stl-public-snapshot.html"));
        if (page.ok) return new Response(page.body, {status:503,headers:{
          "content-type":"text/html; charset=utf-8","cache-control":"no-store","retry-after":"60",
          "content-security-policy":"default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'",
          "x-content-type-options":"nosniff","x-robots-tag":"noindex"
        }});
      } catch {}
      return result || new Response(null,{status:503});
    }
    return origin(clean);
  }
  const probe = new Request(clean);
  probe.headers.set("x-stl-edge","probe-v1");
  // Each request, including each range, is authorized by the very same Django view.
  const allowed = await origin(probe);
  const sha = allowed.headers.get("x-stl-ready");
  if (!sha || allowed.status !== 200) return allowed;
  const size = Number(allowed.headers.get("x-stl-size"));
  const requested = req.headers.get("range");
  const range = parseRange(requested,size);
  if (!range || !Number.isSafeInteger(size) || size < 1 || !/^[0-9a-f]{64}$/.test(sha)
      || allowed.headers.get("etag") !== '"' + sha + '"' || size > 512000000) return origin(clean);
  try {
    let timer;
    const lookup = env.PRIVATE.get("reading-v1/" + sha + ".pdf",requested ? {range} : {});
    const obj = await Promise.race([lookup,new Promise(resolve=>{
      timer=setTimeout(()=>resolve(null),1200);
    })]).finally(()=>clearTimeout(timer));
    if (obj && obj.size === size && obj.customMetadata?.sha256 === sha && obj.body
        && (!requested || (obj.range?.offset === range.offset && obj.range?.length === range.length))) {
      const headers = new Headers(allowed.headers);
      for (const name of ["x-stl-ready","x-stl-size","content-encoding","transfer-encoding","content-range"]) headers.delete(name);
      headers.set("Content-Type","application/pdf");
      headers.set("X-STL-Source","r2");
      headers.set("Cache-Control","private, no-store, no-transform");
      headers.set("Vary","Cookie, Authorization");
      headers.set("X-Content-Type-Options","nosniff");
      headers.set("Accept-Ranges","bytes");
      headers.set("Content-Length",String(range.length));
      if (requested) headers.set("Content-Range","bytes " + range.offset + "-" + (range.offset+range.length-1) + "/" + size);
      return new Response(obj.body,{status:requested?206:200,headers});
    }
    if (obj?.body) await obj.body.cancel();
  } catch { /* fail back to the same authenticated endpoint */ }
  return origin(clean);
}
export default {async fetch(req,env,ctx) {
  if (!env.STL_RECORDS_MODE && env.STL_PASSKEY_ENROLLMENT !== "1") ctx.passThroughOnException();
  return serve(req,env);
}};
