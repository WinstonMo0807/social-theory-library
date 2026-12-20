// The binding and the verifier use the original site only. No password or JWT signing key on the Worker.
import {generateRegistrationOptions,verifyRegistrationResponse,generateAuthenticationOptions,
  verifyAuthenticationResponse} from "@simplewebauthn/server";
import {passwordAvailable,passwordStart,passwordFinish} from "./reader-login.mjs";

const rpID="books.winstonmo.com", origin="https://"+rpID;
const bytes=new TextEncoder();
export const hex=data=>Array.from(new Uint8Array(data),n=>n.toString(16).padStart(2,"0")).join("");
const unhex=text=>Uint8Array.from(text.match(/../g),s=>parseInt(s,16));
export const digest=async text=>hex(await crypto.subtle.digest("SHA-256",bytes.encode(text)));
const random=()=>hex(crypto.getRandomValues(new Uint8Array(32)));
const now=()=>Math.floor(Date.now()/1000);
const flowCookie="__Host-stl_flow";
const grantCookie="__Host-stl_bind";
function check(ok,status=401) {
  if(!ok)throw Response.json({detail:status===429?"操作频繁，请稍后再试。":"身份核对未完成，请重新登录。"},
    {status,headers:{"cache-control":"private, no-store"}});
}
function reply(payload,cookies=[]) {
  const headers=new Headers({"cache-control":"private, no-store","x-content-type-options":"nosniff"});
  for(const cookie of cookies)headers.append("set-cookie",cookie);
  return payload===null?new Response(null,{status:204,headers}):Response.json(payload,{headers});
}
export function cookie(req,name){
  const matches=(req.headers.get("cookie")||"").split(/;\s*/).filter(s=>s.startsWith(name+"="));
  return matches.length===1?matches[0].slice(name.length+1):"";
}
const set=(name,value,ttl)=>name+"="+value+"; Secure; HttpOnly; "+
  (name==="stl_access"?"SameSite=Lax":"SameSite=Strict")+"; Path="+(name==="stl_refresh"?"/api/auth/":"/")+
  (ttl===null?"":"; Max-Age="+ttl);
const clear=name=>set(name,"",0);

export async function readPost(req){
  check(req.headers.get("origin")===origin && req.headers.get("content-type")?.split(";")[0]==="application/json",403);
  check(req.body && Number(req.headers.get("content-length")||0)<=32768,413);
  const reader=req.body.getReader(), buffer=new Uint8Array(32768);
  let length=0;
  for(;;){
    const {done,value}=await reader.read();
    if(done)break;
    if(length+value.length>buffer.length){await reader.cancel();check(false,413);}
    buffer.set(value,length);length+=value.length;
  }
  let body;
  try{body=JSON.parse(new TextDecoder().decode(buffer.subarray(0,length)));}catch{check(false,400);}
  check(body && typeof body==="object" && !Array.isArray(body),400);
  return body;
}

async function enrolment(req,env){
  const proof=cookie(req,grantCookie), access=cookie(req,"stl_access");
  check(/^[a-f0-9]{64}$/.test(env.ENROLLMENT_KEY||"") && access &&
    /^v1\.\d+\.\d+\.\d{10}\.[a-f0-9]{32}\.[a-f0-9]{64}\.[a-f0-9]{64}$/.test(proof),403);
  const [,actor,generation,expiry,nonce,hash,sig]=proof.split(".");
  const key=await crypto.subtle.importKey("raw",unhex(env.ENROLLMENT_KEY),{name:"HMAC",hash:"SHA-256"},false,["verify"]);
  check(await crypto.subtle.verify("HMAC",key,unhex(sig),bytes.encode(proof.slice(0,-65))) &&
    +expiry>now() && +expiry<=now()+120 && hash===await digest(access),403);
  const account=await env.DB.prepare("SELECT * FROM identities WHERE actor=? AND generation=? AND enabled=1")
    .bind(actor,+generation).first();
  check(account && !await env.DB.prepare("SELECT 1 FROM credentials WHERE proof=?").bind(nonce).first(),403);
  return {...account,nonce};
}

async function start(req,env,register){
  const account=register?await enrolment(req,env):null;
  const db=env.DB, flow=random();
  const source=await digest(Math.floor(now()/600)+":"+(req.headers.get("cf-connecting-ip")||"local"));
  const options=register?await generateRegistrationOptions({rpID,rpName:"社会理论书库",
    userID:unhex(account.handle),userName:"书库账号 "+account.actor,attestationType:"none",
    authenticatorSelection:{residentKey:"required",userVerification:"required"},supportedAlgorithmIDs:[-7,-257]})
    :await generateAuthenticationOptions({rpID,userVerification:"required"});
  const result=await db.batch([
    db.prepare("DELETE FROM challenges WHERE expires<=unixepoch()"),
    db.prepare("DELETE FROM sessions WHERE renew_until<=unixepoch()"),
    db.prepare("INSERT INTO challenges(flow,kind,challenge,proof,expires,source) SELECT ?,?,?,?,unixepoch()+120,? "+
      "WHERE (SELECT COUNT(*) FROM challenges WHERE source=?)<20")
      .bind(await digest(flow),register?"bind":"login",options.challenge,account?.nonce||null,source,source)
  ]);
  check(result[2].meta.changes===1,429);
  return reply(options,[set(flowCookie,flow,120)]);
}

async function profile(env,actor,generation) {
  const account=await env.DB.prepare("SELECT profile FROM identities WHERE actor=? AND generation=? AND enabled=1")
    .bind(actor,generation).first();
  check(account,403);
  let value;
  if(account.profile)value=JSON.parse(account.profile);
  else{
    const file=await env.PRIVATE.get("accounts/"+actor+"-"+generation+".json");
    check(file,403);
    value=await file.json();
  }
  check(String(value.id)===actor && value.generation===generation,403);
  const {id,role,access_level,display_name,capabilities}=value;
  return {id,role,access_level,display_name,capabilities,...(account.profile?{library_offline:true}:{})};
}

function issued(access,refresh,remember,until,user,signature) {
  const ttl=Math.max(1,until-now());
  return reply(user?{session:"cookie",user,server_signature:signature}:{detail:"登录状态已续期。"},[
    set("stl_access",access,remember?Math.min(1200,ttl):null),
    set("stl_refresh",refresh,remember?ttl:null),clear(flowCookie),clear(grantCookie)]);
}

async function finish(req,env,body,register) {
  const flow=cookie(req,flowCookie), db=env.DB, response=body.credential;
  check(flow && typeof response?.id==="string");
  const challenge=await db.prepare("DELETE FROM challenges WHERE flow=? AND kind=? AND expires>unixepoch() RETURNING *")
    .bind(await digest(flow),register?"bind":"login").first();
  check(challenge);
  const options={response,expectedOrigin:origin,expectedRPID:rpID,expectedChallenge:challenge.challenge,
    requireUserVerification:true};
  if(register){
    const a=await enrolment(req,env);
    check(a.nonce===challenge.proof,403);
    const result=await verifyRegistrationResponse({...options,supportedAlgorithmIDs:[-7,-257]}).catch(()=>null);
    check(result?.verified && result.registrationInfo.userVerified);
    const c=result.registrationInfo.credential;
    const saved=await db.prepare("INSERT INTO credentials(id,actor,generation,public_key,counter,proof) "+
      "SELECT ?,actor,generation,?,?,? FROM identities WHERE actor=? AND generation=? AND enabled=1 ON CONFLICT DO NOTHING")
      .bind(c.id,c.publicKey,c.counter,a.nonce,a.actor,a.generation).run();
    check(saved.meta.changes===1,409);
    return reply({registered:true},[clear(grantCookie),clear(flowCookie)]);
  }
  const c=await db.prepare("SELECT c.*,i.handle FROM credentials c JOIN identities i USING(actor,generation) "+
    "WHERE c.id=? AND i.enabled=1 AND c.enabled=1").bind(response.id).first();
  check(c);
  const handle=btoa(String.fromCharCode(...unhex(c.handle))).replaceAll("+","-").replaceAll("/","_").replace(/=+$/,"");
  check(response.response?.userHandle===handle);
  const proof=await verifyAuthenticationResponse({...options,
    credential:{id:c.id,publicKey:new Uint8Array(c.public_key),counter:c.counter}}).catch(()=>null);
  check(proof?.verified && proof.authenticationInfo.userVerified);
  const access=random(),refresh=random(),remember=body.remember_me===true;
  const until=now()+(remember?30*86400:12*3600);
  const user=await profile(env,c.actor,c.generation);
  // Compare the observed counter and recheck account state inside the same D1 write transaction.
  const [write]=await db.batch([
    db.prepare("INSERT INTO sessions(access_hash,refresh_hash,actor,generation,credential,expires,renew_until,remember) "+
      "SELECT ?,?,c.actor,c.generation,c.id,unixepoch()+1200,?,? FROM credentials c JOIN identities i USING(actor,generation) "+
      "WHERE c.id=? AND c.counter=? AND i.enabled=1 AND c.enabled=1")
      .bind(await digest(access),await digest(refresh),until,+remember,c.id,c.counter),
    db.prepare("UPDATE credentials SET counter=? WHERE id=? AND counter=? AND enabled=1")
      .bind(proof.authenticationInfo.newCounter,c.id,c.counter)
  ]);
  check(write.meta.changes===1);
  return issued(access,refresh,remember,until,user);
}

export async function authenticate(req,env){
  const path=new URL(req.url).pathname.slice("/api/auth/".length);
  const db=env.DB;
  if(req.method==="GET"){
    if(path==="login/")return reply({password_login:passwordAvailable(env),reader_password:passwordAvailable(env),
      passkey_login:true,email_delivery_available:false});
    check(path==="me/",404);
    check(cookie(req,"stl_access"));
    const s=await db.prepare("SELECT actor,generation FROM active_sessions WHERE access_hash=? AND expires>unixepoch()")
      .bind(await digest(cookie(req,"stl_access"))).first();
    check(s);
    return reply(await profile(env,s.actor,s.generation));
  }
  check(req.method==="POST",405);
  if(path==="login/")throw Response.json({detail:"馆内密码服务暂时无法连接，请使用已绑定的通行密钥。"},
    {status:503,headers:{"cache-control":"no-store"}});
  const body=await readPost(req);
  if(path==="reader-login/start/" && passwordAvailable(env)){
    const flow=random();
    return reply(await passwordStart(req,env,body,flow),[set(flowCookie,flow,120)]);
  }
  if(path==="reader-login/finish/" && passwordAvailable(env)){
    const access=random(),refresh=random(),remember=body.remember_me===true;
    const until=now()+(remember?30*86400:12*3600);
    const result=await passwordFinish(env,body,cookie(req,flowCookie),access,refresh,until,remember);
    return issued(access,refresh,remember,until,await profile(env,result.actor,result.generation),result.signature);
  }
  if(path==="passkeys/bind/options/"||path==="passkeys/login/options/")return start(req,env,path.includes("/bind/"));
  if(path==="passkeys/bind/finish/"||path==="passkeys/login/finish/")return finish(req,env,body,path.includes("/bind/"));
  if(path==="token/refresh/"){
    const old=cookie(req,"stl_refresh");
    // The existing browser bootstrap checks status only on 401 and never consumes a response body.
    const expired=()=>new Response(null,{status:401,headers:{"cache-control":"private, no-store"}});
    if(!old)return expired();
    const access=random(), refresh=random();
    const next=await db.prepare("UPDATE sessions SET access_hash=?,refresh_hash=?,expires=MIN(unixepoch()+1200,renew_until) "+
      "WHERE access_hash IN (SELECT access_hash FROM active_sessions WHERE refresh_hash=? "+
      "AND (credential IS NOT NULL OR password_policy IS NOT NULL)) "+
      "RETURNING remember,renew_until").bind(await digest(access),await digest(refresh),await digest(old)).first();
    if(!next)return expired();
    return issued(access,refresh,next.remember,next.renew_until);
  }
  if(path==="logout/"){
    const owner=req.headers.get("X-Reader-Owner"),a=await digest(cookie(req,"stl_access")),r=await digest(cookie(req,"stl_refresh"));
    const rows=(await db.prepare("SELECT actor FROM sessions WHERE access_hash=? OR refresh_hash=?").bind(a,r).all()).results;
    check(!owner||rows.every(row=>row.actor===owner),403);
    await db.prepare("DELETE FROM sessions WHERE access_hash=? OR refresh_hash=?").bind(a,r).run();
    return reply(null,["stl_access","stl_refresh",flowCookie,grantCookie].map(clear));
  }
  check(false,404);
}
