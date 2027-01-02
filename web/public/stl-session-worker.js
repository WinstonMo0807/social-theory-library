// Only a network failure on a top-level page gets the offline notice. Never
// cache HTML, documents, account data, tokens or requests for later replay.
self.addEventListener("activate", event => event.waitUntil(self.clients.claim()));
self.addEventListener("fetch", event => {
  const request = event.request;
  if (request.method !== "GET" || request.mode !== "navigate" || request.destination !== "document") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin ||
      !/^\/(?:$|(?:home|library|works|account|reader|login|reset-password|register|admin|explore|theories|topics|scholars|recommendations)(?:\/|$))/.test(url.pathname)) return;
  event.respondWith(fetch(request).catch(() => new Response(`<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>连接中断｜社会理论书库</title>
<style>body{margin:0;padding:12vh 7vw;color:#292721;background:#f7f4ee;font:16px/1.8 system-ui}
main{max-width:30rem;margin:auto;border-top:2px solid #a48146;padding-top:20px}
h1{font:600 2rem/1.3 "Songti SC",serif}button{background:#292721;color:white;padding:12px 24px;border:0;border-radius:4px;font:inherit;cursor:pointer}</style>
<main>社会理论书库<h1>暂时无法连接书库</h1><p>联网后，书库会重新打开这一页并核对本机的登录状态。</p>
<button type="button">重新连接</button></main>
<script>const retry=()=>location.reload();document.querySelector("button").onclick=retry;window.addEventListener("online",retry,{once:true});</script></html>`,
    {status:503,headers:{"Content-Type":"text/html; charset=utf-8","Cache-Control":"private, no-store",
      "Referrer-Policy":"no-referrer","Content-Security-Policy":"default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"}})));
});
