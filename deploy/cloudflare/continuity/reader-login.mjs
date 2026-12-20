// A server-issued, single-use SCRAM challenge. No plaintext passwords or Django signing keys.
const bytes=new TextEncoder();
const decode=s=>Uint8Array.from(atob(s),c=>c.charCodeAt(0));
const b64=b=>btoa(String.fromCharCode(...new Uint8Array(b)));
const random=()=>b64(crypto.getRandomValues(new Uint8Array(24)));
const hex=b=>Array.from(new Uint8Array(b),n=>n.toString(16).padStart(2,"0")).join("");
const hash=b=>crypto.subtle.digest("SHA-256",b);
const sign=async(key,text)=>crypto.subtle.sign("HMAC",await crypto.subtle.importKey("raw",key,
  {name:"HMAC",hash:"SHA-256"},false,["sign"]),bytes.encode(text));
const stamp=async text=>hex(await hash(bytes.encode(text)));
function requireLogin(ok,status=401){
  if(!ok)throw Response.json({detail:status===429?"尝试次数过多，请稍后登录。":"账号或密码不正确，或此账号未开启离线登录。"},
    {status,headers:{"cache-control":"private, no-store"}});
}
export function passwordAvailable(env){
  return Boolean(env.LOGIN_KEY && env.LOGIN_KEY!==env.RECORD_KEY && decode(env.LOGIN_KEY).length===32);
}
async function limit(db,keys){
  const rows=await db.batch([
    db.prepare("DELETE FROM login_limits WHERE expires<=unixepoch()"),
    ...keys.map(([id,max])=>db.prepare("INSERT INTO login_limits VALUES(?,1,unixepoch()+600) "+
      "ON CONFLICT(key) DO UPDATE SET attempts=attempts+1 WHERE attempts<? RETURNING attempts").bind(id,max))]);
  requireLogin(rows.slice(1).every(r=>r.results.length),429);
}
export async function passwordStart(req,env,body,flow){
  const {alias,nonce}=body, db=env.DB;
  requireLogin(typeof alias==="string" && /^[0-9a-f]{64}$/.test(alias) &&
    typeof nonce==="string" && /^[A-Za-z0-9+/]{32}$/.test(nonce),400);
  const source=await stamp("login/"+(req.headers.get("cf-connecting-ip")||"local"));
  await limit(db,[[source,30],["user/"+alias,8]]);
  const state=await db.prepare("SELECT epoch FROM continuity_state WHERE mode='cloud' AND valid_until>unixepoch()").first();
  requireLogin(state,503);
  const user=await db.prepare("SELECT l.actor,l.policy,l.salt,l.kdf,l.iterations FROM reader_logins l JOIN identities i "+
    "ON i.actor=l.actor AND i.policy=l.policy WHERE i.enabled=1 AND alias=?").bind(alias).first();
  const salt=user?.salt || b64((await sign(decode(env.LOGIN_KEY),"unknown/"+alias)).slice(0,22));
  const iterations=user?.iterations || 2, kdf=user?.kdf || 'argon2id', both=nonce+random();
  const msg="n="+alias+",r="+nonce+",r="+both+",s="+salt+",i="+iterations+",k="+kdf+",c=biws,r="+both;
  const data=JSON.stringify({alias,policy:user?.policy||"",epoch:state.epoch});
  await db.batch([db.prepare("DELETE FROM challenges WHERE expires<=unixepoch()"),
    db.prepare("DELETE FROM sessions WHERE renew_until<=unixepoch()"),
    db.prepare("INSERT INTO challenges VALUES(?,'password',?,?,unixepoch()+120,?)")
      .bind(await stamp(flow),msg,data,source)]);
  return {salt,kdf,iterations,nonce:both};
}

export async function passwordFinish(env,body,flow,access,refresh,until,remember){
  requireLogin(flow && typeof body.proof==="string" && /^[A-Za-z0-9+/]{43}=$/.test(body.proof));
  const db=env.DB;
  const c=await db.prepare("DELETE FROM challenges WHERE flow=? AND kind='password' AND expires>unixepoch() RETURNING *")
    .bind(await stamp(flow)).first();
  requireLogin(c);
  const {alias,policy,epoch}=JSON.parse(c.proof);
  const row=await db.prepare("SELECT l.actor,i.generation,l.sealed FROM reader_logins l JOIN identities i "+
    "ON i.actor=l.actor AND l.policy=i.policy WHERE i.enabled=1 AND l.alias=? AND l.policy=?").bind(alias,policy).first();
  requireLogin(row);
  const secret=await crypto.subtle.importKey("raw",decode(env.LOGIN_KEY),"AES-GCM",false,["decrypt"]);
  const blob=decode(row.sealed);
  const raw=await crypto.subtle.decrypt({name:"AES-GCM",iv:blob.slice(0,12),
    additionalData:bytes.encode("stl.login.v1/"+row.actor+"/"+policy)},secret,blob.slice(12));
  const stored=raw.slice(0,32), server=raw.slice(32);
  const signature=new Uint8Array(await sign(stored,c.challenge));
  const recovered=decode(body.proof).map((n,i)=>n^signature[i]);
  requireLogin(crypto.subtle.timingSafeEqual(await hash(recovered),stored));
  const result=await db.prepare("INSERT INTO sessions(access_hash,refresh_hash,actor,generation,expires,renew_until,remember,password_policy) "+
    "SELECT ?,?,actor,generation,unixepoch()+1200,?,?,policy FROM identities WHERE actor=? AND generation=? "+
    "AND policy=? AND enabled=1 AND EXISTS(SELECT 1 FROM continuity_state WHERE mode='cloud' AND epoch=? AND valid_until>unixepoch())")
    .bind(await stamp(access),await stamp(refresh),until,+remember,row.actor,row.generation,policy,epoch).run();
  requireLogin(result.meta.changes===1);
  return {actor:row.actor,generation:row.generation,signature:b64(await sign(server,c.challenge))};
}
