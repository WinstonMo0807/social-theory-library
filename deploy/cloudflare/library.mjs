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

export async function serve(req, env, origin = fetch) {
  const url = new URL(req.url);
  const clean = new Request(req, {redirect:"manual"});
  clean.headers.delete("x-stl-edge");
  if (url.hostname !== "books.winstonmo.com") return new Response(null,{status:404});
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
  ctx.passThroughOnException();
  return serve(req,env);
}};
