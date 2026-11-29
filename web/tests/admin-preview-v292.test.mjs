import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import { safeAdminHref } from "../lib/admin-route-context.ts";

test("public work and authenticated preview reuse one presentational component", async () => {
  const [publicPage, previewRoute, previewPage, view] = await Promise.all([
    readFile(new URL("../app/works/[slug]/page.tsx", import.meta.url), "utf8"),
    readFile(new URL("../app/admin/preview/works/[editionId]/page.tsx", import.meta.url), "utf8"),
    readFile(new URL("../components/admin/preview/work-page-preview.tsx", import.meta.url), "utf8"),
    readFile(new URL("../components/work-detail-view.tsx", import.meta.url), "utf8"),
  ]);

  assert.match(publicPage, /<WorkDetailView[^>]+work=\{work\} footer=[\s\S]*?<SiteFooter/);
  assert.match(previewRoute, /<AdminWorkPagePreview[^>]*editionId=\{editionId\} footer=\{<SiteFooter/);
  assert.match(previewPage, /<WorkDetailView[\s\S]*preview=\{\{/);
  assert.match(previewPage, /\/catalog\/admin\/page-preview\/editions\/\$\{editionId\}\//);
  assert.match(view, /草稿预览/);
  assert.match(view, /返回编辑/);
  assert.match(previewPage, /returnHref: safeAdminHref\(routeParams\.get\("return_to"\), payload\.return_url\)/);
  assert.equal(safeAdminHref(null, "/admin/library/works/work?edition=edition"), "/admin/library/works/work?edition=edition");
  assert.equal(safeAdminHref("https://external.invalid", "/admin/library/works/work?edition=edition"), "/admin/library/works/work?edition=edition");
});

test("draft preview preserves the approved admin navigation shell", async () => {
  const shell = await readFile(new URL("../components/admin-shell.tsx", import.meta.url), "utf8");
  assert.match(shell, /const focusMode = false/);
  assert.match(shell, /\{!focusMode \? <aside/);
  assert.match(shell, /\{!focusMode \? <header/);
});

test("workbench opens a compact preview in the existing inspector", async () => {
  const [editor, inspector] = await Promise.all([
    readFile(new URL("../components/admin/workflow/workflow-editor.tsx", import.meta.url), "utf8"),
    readFile(new URL("../components/admin/inspector/workflow-inspector.tsx", import.meta.url), "utf8"),
  ]);
  assert.match(editor, /kind: "page_preview"/);
  assert.doesNotMatch(editor, /window\.open\(previewUrl/);
  assert.match(inspector, /打开完整前台预览/);
  assert.doesNotMatch(inspector, /Math\.round\(candidate\.confidence/);
  assert.doesNotMatch(inspector, /词典影响/);
});

test("admin preview keeps async server components outside the client module graph", async () => {
  const [previewPage, view] = await Promise.all([
    readFile(new URL("../components/admin/preview/work-page-preview.tsx", import.meta.url), "utf8"),
    readFile(new URL("../components/work-detail-view.tsx", import.meta.url), "utf8"),
  ]);

  assert.doesNotMatch(previewPage, /@\/components\/site-footer/);
  assert.doesNotMatch(view, /@\/components\/site-footer/);
  assert.match(previewPage, /footer: ReactNode/);
  assert.match(view, /footer: ReactNode/);
  assert.match(view, /\{footer\}/);
});

test("admin preview keeps reader, download, save and public links inactive", async () => {
  const view = await readFile(new URL("../components/work-detail-view.tsx", import.meta.url), "utf8");

  const evidence = await readFile(new URL("../components/work-detail-evidence.tsx", import.meta.url), "utf8");
  assert.match(view, /Boolean\(!preview && work\.readerHref\)/);
  assert.match(view, /!preview \? <div[^>]+><SaveWorkButton workId=\{work\.workId\}/);
  assert.match(view, /preview \? <span>草稿预览<\/span> : <>[\s\S]*?<AssetDownloadButton assetId=\{asset\.id\}/);
  assert.match(view, /excerpt && !preview/);
  assert.match(view, /related\.map\(item => preview \? <div[\s\S]*?: <BookCard/);
  assert.match(evidence, /preview \? association\.node\.name/);
  assert.match(evidence, /preview \? <span>发布后可打开原文/);
});

test("public work routes preserve API 404 semantics without masking service failures", async () => {
  const [publicPage, serverApi] = await Promise.all([
    readFile(new URL("../app/works/[slug]/page.tsx", import.meta.url), "utf8"),
    Promise.all([
      readFile(new URL("../lib/api/server-request.ts", import.meta.url), "utf8"),
      readFile(new URL("../lib/api/catalog.server.ts", import.meta.url), "utf8"),
    ]).then((sources) => sources.join("\n")),
  ]);

  assert.match(serverApi, /export class ServerApiError extends Error/);
  assert.match(serverApi, /throw new ServerApiError\(response\.status, path\)/);
  assert.match(serverApi, /error instanceof ServerApiError && error\.status === 404/);
  assert.match(publicPage, /if \(!work\) notFound\(\)/);
  assert.match(serverApi, /if \(!allowDemoFallback\) throw error/);
});
