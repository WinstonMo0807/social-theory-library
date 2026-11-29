import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import { readStyleSource } from "../scripts/style-source.mjs";

test("reader toolbar allocates the optional printed-page control without overflow", async () => {
  const css = readStyleSource();
  const source = await readFile(new URL("../components/reader-shell.tsx", import.meta.url), "utf8");
  const workspaceCss = await readFile(new URL("../components/reader-workspace.module.css", import.meta.url), "utf8");
  assert.match(source, /className=\{readerStyles\.printedPage\}[\s\S]*?currentPagePayload\?\.printed_label \|\| "未标注"/);
  assert.match(source, /aria-label="PDF 页码"/);
  assert.match(source, /aria-label="上一页"/);
  assert.match(source, /aria-label="下一页"/);
  assert.match(workspaceCss, /\.printedPage\s*\{[^}]*min-width:\s*0/);
  assert.match(workspaceCss, /@media\s*\(max-width:\s*760px\)[\s\S]*?reader-page-controls input\)\s*\{[^}]*width:\s*38px/);
  const statusRules = Array.from(css.matchAll(/\.reader-processing-status\s*\{([^}]+)\}/g), match => match[1]);
  assert.ok(statusRules.some(rule => /position:\s*relative/.test(rule)));
  assert.ok(statusRules.every(rule => !/position:\s*sticky/.test(rule)));
});

test("upload drop zone supports keyboard selection and drag depth", async () => {
  const source = await readFile(new URL("../components/admin/workflow/upload-batch-view.tsx", import.meta.url), "utf8");
  assert.match(source, /dragDepth/);
  assert.match(source, /onDragEnter/);
  assert.match(source, /onDrop/);
  assert.match(source, /\["Enter", " "\]\.includes\(event.key\)/);
  assert.match(source, /event.target !== event.currentTarget/);
  assert.match(source, /if \(!dragDepth.current\) setDragging\(false\)/);
});

test("public reader loads private records only after shared session bootstrap", async () => {
  const source = await readFile(new URL("../components/reader-shell.tsx", import.meta.url), "utf8");
  const records = await readFile(new URL("../components/reader/use-reader-records.ts", import.meta.url), "utf8");
  const progress = await readFile(new URL("../components/reader/use-reader-progress.ts", import.meta.url), "utf8");
  assert.match(source, /state: readerSession\s*\} = usePublicSession\(\)/);
  assert.doesNotMatch(source, /useSessionBootstrap\(/);
  assert.match(source, /readerSession\.status === "authenticated"/);
  assert.match(source, /useReaderRecords\(\{[\s\S]*readerAuthenticated/);
  assert.match(source, /useReaderProgress\(\{[\s\S]*readerAuthenticated/);
  assert.match(progress, /if \(!readerAuthenticated \|\| readerId === undefined\) return/);
  assert.match(progress, /"X-Reader-Owner": String\(readerId\)/);
  assert.match(progress, /if \(signal\.aborted\) return;[\s\S]*"\/reading\/history\/"/);
  assert.match(records, /if \(!readerAuthenticated\) \{[\s\S]*setGate\("书签"\)/);
  assert.doesNotMatch(source, /if \(!getServerSessionCredential\(\)\)/);
  assert.doesNotMatch(records, /if \(!getServerSessionCredential\(\)\)/);
});

test("public save buttons wait for one shared authenticated session", async () => {
  const layout = await readFile(new URL("../app/layout.tsx", import.meta.url), "utf8");
  const provider = await readFile(new URL("../components/public-session-provider.tsx", import.meta.url), "utf8");
  const header = await readFile(new URL("../components/site-header.tsx", import.meta.url), "utf8");
  const saveButton = await readFile(new URL("../components/save-work-button.tsx", import.meta.url), "utf8");
  const bootstrap = await readFile(new URL("../lib/use-session-bootstrap.ts", import.meta.url), "utf8");
  assert.match(layout, /<PublicSessionProvider>/);
  assert.match(provider, /useSessionBootstrap\(undefined, isPublicSessionRoute\(pathname\)\)/);
  assert.match(header, /usePublicSession\(\)/);
  assert.doesNotMatch(header, /bootstrapSession|subscribeToSessionChanges/);
  assert.match(saveButton, /session\.status === "authenticated" && session\.user \? String\(session\.user\.id\) : ""/);
  assert.match(saveButton, /if \(!owner \|\| batched\) return/);
  assert.match(saveButton, /withPrivateOwner\(owner, \(\) => apiRequest/);
  assert.match(saveButton, /if \(session\.status !== "authenticated"\) \{[\s\S]*?router\.push\(.*?login[\s\S]*?return;/);
  assert.match(saveButton, /\/reading\/saved\/\?work=/);
  assert.match(bootstrap, /if \(!enabled\) return/);
});
