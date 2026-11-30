import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import { opinionFilters, opinionResultHref } from "../lib/api/opinion-entry.client.ts";
import { actOnDiscoverySearch, canKeepDiscoveryContext, DEFAULT_DISCOVERY_PASSAGES,
         readDiscoveryContext, readDiscoverySearch } from "../lib/api/discovery.client.ts";

const read = (path) => readFile(new URL(path, import.meta.url), "utf8");

test("a selected passage keeps its source, revision and original text across refreshes", async () => {
  const passage = { id: "result", asset_id: "file", document_revision_id: "published", excerpt: "原文" };
  const current = (patch, source_changed = false) => ({ passages: [{ ...passage, ...patch }], source_changed });
  assert.equal(canKeepDiscoveryContext(passage, current({})), true);
  for (const key of Object.keys(passage)) assert.equal(canKeepDiscoveryContext(passage, current({ [key]: "changed" })), false);
  assert.equal(canKeepDiscoveryContext(passage, current({}, true)), false);
  const [source, detail] = await Promise.all([read("../components/discovery-source-page.tsx"), read("../components/discovery-evidence-detail.tsx")]);
  assert.ok(source.includes("text={item.excerpt}"));
  assert.ok(source.includes("item.section_title?.trim() &&"));
  assert.ok(detail.includes('item.reader_url.startsWith("/reader/")'));
  assert.ok(detail.includes('discoveryReaderHref(item, returnTo)'));
  for (const copy of ["原文定位", "按页定位", "OCR 识别", "查看上下文"]) assert.ok(detail.includes(copy), copy);
});

test("paging and source context carry the session token in a header and keep the user's scope", async t => {
  const calls = [];
  t.mock.method(globalThis, "fetch", async (url, options) => {
    calls.push({ url: new URL(url, "https://example.invalid"), method: options.method || "GET", headers: options.headers, cache: options.cache });
    return Response.json({ passages: [], entities: [], curation: [] });
  });
  const token = "test-reader-capability";
  await readDiscoverySearch("session", token, { cursor: "page-two", limit: DEFAULT_DISCOVERY_PASSAGES, sort: "relevance" });
  await readDiscoveryContext("session", token, "passage-id");
  await actOnDiscoverySearch("session", token, "expand");
  assert.deepEqual(Object.fromEntries(calls[0].url.searchParams), { cursor: "page-two", limit: String(DEFAULT_DISCOVERY_PASSAGES), sort: "relevance" });
  assert.equal(calls[1].url.searchParams.get("result_id"), "passage-id");
  assert.ok(calls[2].url.pathname.endsWith("/session/expand/"));
  for (const call of calls) {
    assert.equal(call.headers.get("X-Discovery-Token"), token);
    assert.equal(call.cache, "no-store");
    assert.equal(call.url.toString().includes(token), false);
  }
});

test("reader search keeps legacy work, repeatable filters and year limits on the results page", async () => {
  const params = { work: "original-work", topic: ["甲", "乙"], source_type: "edition", author: "author-id",
    scholar: "scholar-id", theory: "tradition-id", concept: "concept-id", language: "zh", year_min: "1980", year_max: "2026", unrelated: "private" };
  const query = "行动与制度";
  const filters = opinionFilters(params);
  const url = new URL(opinionResultHref(query, filters), "https://example.invalid");
  assert.equal(url.pathname, "/explore/evidence");
  assert.equal(url.searchParams.get("work_id"), params.work);
  assert.equal(url.searchParams.get("q"), query);
  assert.deepEqual(url.searchParams.getAll("topic"), params.topic);
  for (const key of ["year_min", "year_max", "language", "source_type", "author", "scholar", "theory", "concept"])
    assert.equal(url.searchParams.get(key), params[key]);
  assert.equal(url.searchParams.has("unrelated"), false);
  assert.equal(opinionFilters({ work: "old", work_id: "current" }).work_id, "current");
  const [entry, results] = await Promise.all([read("../app/explore/opinions/page.tsx"), read("../app/explore/evidence/page.tsx")]);
  assert.ok(entry.includes("await requireReaderSession")); assert.ok(results.includes("await requireReaderSession"));
  assert.ok(results.includes("legacyRelation={Boolean(params.relation)}"));
});
