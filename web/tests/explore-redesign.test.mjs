import assert from "node:assert/strict";
import { access, readFile } from "node:fs/promises";
import test from "node:test";
import { readStyleSource } from "../scripts/style-source.mjs";

const read = (path) => readFile(new URL(path, import.meta.url), "utf8");

test("explore has a landing page, canonical SSR routes and legacy mode compatibility", async () => {
  const [page, landing] = await Promise.all([
    read("../app/explore/page.tsx"),
    read("../components/explore-landing.tsx"),
    access(new URL("../app/explore/original/page.tsx", import.meta.url)),
    access(new URL("../app/explore/opinions/page.tsx", import.meta.url)),
    access(new URL("../app/explore/ask/page.tsx", import.meta.url)),
  ]);

  assert.match(page, /if \(!Object\.keys\(params\)\.length\)/);
  assert.match(page, /requestedMode === "semantic" \|\| requestedMode === "ask"/);
  assert.match(landing, /href: "\/explore\/original"/);
  assert.match(landing, /href: "\/explore\/opinions"/);
  assert.match(landing, /href: "\/explore\/ask"/);
  assert.ok(landing.includes('href={entry.href} className="stl4-explore-entry"'));
  assert.ok(landing.includes('aria-labelledby="explore-entries-title"'));
  for (const image of ["book","shelves","desk"]) assert.ok(landing.includes(`imageClass: "${image}"`));
});

test("exact search retains paging and passage focus after retiring the home search panel", async () => {
  const [page, home] = await Promise.all([read("../app/explore/page.tsx"),read("../components/public/home-public-view.tsx")]);
  assert.doesNotMatch(home, /热门搜索|stl4-hero-picture|HomeSearch/);
  assert.match(home, /data-home-shelf-anchor[\s\S]*?HomeContinueReading[\s\S]*?特别策划/);
  assert.ok(page.includes("passage=${encodeURIComponent(passage.id)}"));
  assert.ok(page.includes('role="table" aria-label="全文命中原文"'));
  assert.ok(page.includes('name="sort" aria-label="结果排序"'));
  for (const component of ["ExactMobileFilters","SemanticMobileFilters"]) assert.ok(page.includes("<" + component));
});

test("opinion search labels the active retrieval method and returns to the cited PDF page", async () => {
  const [page, api] = await Promise.all([read("../app/explore/page.tsx"),read("../lib/api/search.server.ts")]);
  for (const text of ["优先核对", "并排核对", "请结合原文判断作者立场", "当前使用关键词检索", "service_unavailable", "semanticResponseLabel(item)", "回到原文"])
    assert.ok(page.includes(text), text);
  assert.ok(page.includes('href={item.reader_url} aria-label={`打开《${item.title}》PDF 第 ${item.page_index} 页核对原文`}'));
  assert.ok(page.includes('<SourceText text={(item.snippet) || ""}'));
  assert.ok(api.includes('engine: "unavailable"'));
  assert.ok(api.includes("无法验证关键词或语义检索是否已经执行"));
});

test("the opinion entry announces its real loading state without invented search stages", async () => {
  const [entry, shared, css] = await Promise.all([read("../app/explore/opinions/loading.tsx"),read("../components/ui/loading-state.tsx"),read("../components/ui/loading-state.module.css")]);
  assert.ok(entry.includes('正在打开观点检索'));
  assert.ok(entry.includes('<LoadingState variant="rows"'));
  assert.ok(shared.includes('role="status" aria-busy="true"'));
  assert.ok(css.includes("prefers-reduced-motion:no-preference"));
});

test("library assistant follows the authenticated status and SSE API contract", async () => {
  const client = await read("../components/explore-ask-client.tsx");

  assert.match(client, /\/reading\/library-assistant\/status\//);
  assert.match(client, /\/reading\/library-conversations\//);
  assert.match(client, /messages\/stream\//);
  assert.match(client, /\/reading\/library-messages\/\$\{messageId\}\/sources\//);
  assert.match(client, /event === "meta"|streamEvent === "meta"/);
  assert.match(client, /streamEvent === "delta"/);
  assert.match(client, /streamEvent === "sources"/);
  assert.match(client, /streamEvent === "done"/);
  assert.match(client, /streamEvent === "error"/);
  assert.match(client, /问答模型尚未配置/);
  assert.match(client, /已有会话与来源仍可查看/);
  assert.match(client, /apiStreamRequest/);
  assert.match(client, /disabled=\{!canGenerate \|\| isSending\}/);
  assert.match(client, /\/login\?next=\/explore\/ask/);
  assert.match(client, /useSessionBootstrap/);
  assert.doesNotMatch(client, /apiRequest[^\n]*\/auth\/me\//);
  assert.match(client, /\/reading\/library-assistant\/connection\//);
  assert.match(client, /type="password"/);
  assert.match(client, /setConnectionDraft\(\(current\) => \(\{ \.\.\.current, api_key: "" \}\)\)/);
  assert.doesNotMatch(client, /localStorage/);
  assert.doesNotMatch(client, /experimental_v2/);
});

test("explore workspaces use the reference-aligned responsive three-column composition", async () => {
  const [page, css] = await Promise.all([
    read("../app/explore/page.tsx"),
    readStyleSource(),
  ]);

  for (const layout of ["search-layout", "semantic-search-layout", "semantic-source-mark", "semantic-more-evidence", "semantic-aside-explainer"])
    assert.ok(page.includes(`className="${layout}"`),layout);
  assert.ok(page.includes("<S4SearchRoute"));
  assert.ok(page.includes("item.cover_url"));
  for (const selector of [".search-layout",".semantic-search-layout",".stl4-explore-entry",".ask-configuration-workspace"])
    assert.ok(css.includes(selector),selector);
});

test("explore motion and responsive filters remain accessible", async () => {
  const css = readStyleSource();

  assert.match(css, /\.explore-entry-card[\s\S]*transition: transform 190ms/);
  assert.match(css, /\.explore-entry-card:focus-visible/);
  assert.match(css, /\.mobile-filter-disclosure[\s\S]*display: none/);
  assert.match(css, /@media \(max-width: 760px\)[\s\S]*\.mobile-filter-disclosure[\s\S]*display: block/);
  assert.match(css, /@media \(prefers-reduced-motion: reduce\)/);
});
