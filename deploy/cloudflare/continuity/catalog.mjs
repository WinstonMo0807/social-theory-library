// Internal service binding only. R2 holds one versioned set of anonymous catalogue responses.
// Only the gateway can authorize public work search and the records service can attach grants.
const unavailable = () => new Response(null, { status: 503, headers: {"cache-control":"no-store"} });

function search(works, params) {
  const query = params.get("q")?.trim().toLowerCase() || "";
  const page = Number(params.get("page") || 1);
  const type = params.get("document_type");
  if (!Number.isSafeInteger(page) || page < 1 || query.length > 180) return unavailable();
  const rows = works.filter(w => {
    if (type && w.document_type !== type) return false;
    if (!query) return true;
    const authors = w.edition.contributors.flatMap(c =>
      [c.person?.preferred_name, c.person?.original_name, ...(c.person?.aliases || [])]);
    return [w.title, w.original_title, w.subtitle, w.edition.isbn, ...authors]
      .some(text => typeof text === "string" && text.toLowerCase().includes(query));
  });
  if (params.get("ordering") === "title") rows.sort((a, b) => a.title.localeCompare(b.title, "zh-CN"));
  const offset = (page - 1) * 24;
  if (page > 1 && offset >= rows.length) return new Response(null, {status:404});
  return Response.json({count:rows.length, next:offset+24 < rows.length ? page+1 : null,
    previous:page>1 ? page-1 : null, results:rows.slice(offset, offset+24)});
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const rendered = url.pathname.startsWith("/render/");
    if (request.method !== "GET" || url.origin !== "https://catalog.invalid" ||
        (!rendered && !url.pathname.startsWith("/api/catalog/")) || request.headers.has("cookie") ||
        request.headers.has("authorization") || !/^[a-z0-9-]{1,60}$/.test(env.RELEASE_ID || "")) {
      return unavailable();
    }
    url.searchParams.sort();
    const get=async path=>{
      if(!env.DB)return env.EDITION.get(env.RELEASE_ID+path);
      const item=await env.DB.prepare("SELECT digest,mime FROM catalogue WHERE path=?").bind(path).first();
      if(!item)return null;
      const file=await env.EDITION.get("continuity-v1/"+item.digest);
      if(!file || file.customMetadata?.sha256!==item.digest)return null;
      return {body:file.body,json:()=>file.json(),httpMetadata:{contentType:item.mime}};
    };
    let obj = await get(url.pathname + url.search);
    if (!obj && url.pathname === "/api/catalog/works/" &&
        [...url.searchParams.keys()].every(k => ["page","q","document_type","ordering"].includes(k))) {
      obj = await get("/works.json");
      if (obj) return search(await obj.json(), url.searchParams);
    }
    if (!obj) return unavailable();
    const type = obj.httpMetadata?.contentType;
    const allowed = rendered ? ["text/html; charset=utf-8","text/x-component; charset=utf-8"] :
      ["application/json","image/jpeg","image/png","image/avif","image/webp"];
    if (!allowed.includes(type)) {
      await obj.body.cancel();
      return unavailable();
    }
    return new Response(obj.body, {headers:{"content-type":type,"cache-control":"no-store",
      "x-content-type-options":"nosniff"}});
  }
};
