// Password proof based on SCRAM, with Django's KDF over TLS. Use the original
// Django UTF-8 password bytes, including whitespace, and its full work factor.
type Send = <T>(step: string, data: object) => Promise<T>;
type Result = { user: { id: number; role: string }; server_signature: string };
const utf8 = new TextEncoder();
const b64 = (bytes: ArrayBuffer) => btoa(String.fromCharCode(...new Uint8Array(bytes)));
const decode = (value: string) => Uint8Array.from(atob(value), c => c.charCodeAt(0));
const signKey = (key: ArrayBuffer) => crypto.subtle.importKey("raw", key,
  { name: "HMAC", hash: "SHA-256" }, false, ["sign", "verify"]);
const sign = async (key: ArrayBuffer, text: string) =>
  crypto.subtle.sign("HMAC", await signKey(key), utf8.encode(text));

export async function readerPassword(email: string, password: string, remember: boolean, send: Send) {
  const hash = await crypto.subtle.digest("SHA-256", utf8.encode(email.trim().toLowerCase()));
  const alias = Array.from(new Uint8Array(hash), n => n.toString(16).padStart(2,"0")).join("");
  const nonce = b64(crypto.getRandomValues(new Uint8Array(24)).buffer);
  const challenge = await send<{ nonce: string; salt: string; iterations: number; kdf: string }>("start", { alias, nonce });
  const { iterations, salt, kdf } = challenge;
  if (!challenge.nonce.startsWith(nonce) || challenge.nonce.length !== 64 ||
      !(kdf==="argon2id" && iterations===2 || kdf==="pbkdf2" && Number.isInteger(iterations) && iterations>=600000 && iterations<=5000000))
    throw new Error("登录核验未完成，请刷新后重试。");
  let salted: ArrayBuffer;
  if (kdf==="argon2id") {
    const {argon2id} = await import("hash-wasm");
    const raw = await argon2id({password:utf8.encode(password), salt:decode(salt), iterations,
      parallelism:8, memorySize:102400, hashLength:32, outputType:"binary"});
    salted = new Uint8Array(raw).buffer;
  } else {
    const input = await crypto.subtle.importKey("raw", utf8.encode(password), "PBKDF2", false, ["deriveBits"]);
    salted = await crypto.subtle.deriveBits({ name:"PBKDF2", hash:"SHA-256", salt:decode(salt), iterations }, input, 256);
  }
  const message = "n="+alias+",r="+nonce+",r="+challenge.nonce+",s="+salt+",i="+iterations+",k="+kdf+",c=biws,r="+challenge.nonce;
  const client = await sign(salted,"Client Key");
  const stored = await crypto.subtle.digest("SHA-256",client);
  const mask = new Uint8Array(await sign(stored,message));
  const proof = b64(new Uint8Array(client).map((n,i) => n ^ mask[i]).buffer);
  const result = await send<Result>("finish",{proof,remember_me:remember});
  if (!await crypto.subtle.verify("HMAC",await signKey(await sign(salted,"Server Key")),
      decode(result.server_signature),utf8.encode(message))) throw new Error("登录服务核验失败，请重新登录。");
  return result;
}
