import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { createRequire } from "node:module";
import test from "node:test";

process.env.ALLOW_DEMO_FALLBACK = "false";

const {
  isSearchContext,
  scopedSearchHref,
  searchPage,
} = await import("../lib/search-context.ts");
const { loadScopedSearch } = await import("../lib/api/search.server.ts");


test("scoped search URLs preserve explicit context, query, filters and page", () => {
  assert.equal(
    scopedSearchHref("/topics", "topics", {
      q: "国家 与 社会",
      discipline: "sociology",
      page: 2,
    }),
    "/topics?context=topics&q=%E5%9B%BD%E5%AE%B6+%E4%B8%8E+%E7%A4%BE%E4%BC%9A&discipline=sociology&page=2",
  );
  assert.equal(searchPage("3"), 3);
  assert.equal(searchPage("invalid"), 1);
  assert.equal(isSearchContext("global"), true);
  assert.equal(isSearchContext("passages"), false);
});


test("scoped search API failures reject instead of becoming empty results", async (t) => {
  const nextHeaders = createRequire(import.meta.url)("next/headers");
  const cookieName = process.env.JWT_ACCESS_COOKIE_NAME || "stl_access";
  t.mock.method(nextHeaders, "cookies", async () => new Map([[cookieName, {value:"fixture-reader"}]]));
  const request = t.mock.method(globalThis, "fetch", async (url, init) => {
    assert.equal(new URL(url).searchParams.get("context"), "scholars");
    assert.equal(new Headers(init.headers).get("cookie"), cookieName + "=fixture-reader");
    return new Response(JSON.stringify({ detail:"temporary failure" }), {status:500});
  });

  await assert.rejects(
    () => loadScopedSearch("scholars", "布迪厄"),
    /temporary failure|500/,
  );
  assert.equal(request.mock.callCount(), 1);
});


test("major public pages declare their real search context", async () => {
  const [home, explore, scholars, topics, subdisciplines, theories, legacyTheories] = await Promise.all([
    readFile(new URL("../components/public/home-public-view.tsx", import.meta.url), "utf8"),
    readFile(new URL("../app/explore/page.tsx", import.meta.url), "utf8"),
    readFile(new URL("../app/scholars/page.tsx", import.meta.url), "utf8"),
    readFile(new URL("../app/topics/page.tsx", import.meta.url), "utf8"),
    readFile(new URL("../app/subdisciplines/page.tsx", import.meta.url), "utf8"),
    readFile(new URL("../app/theories/page.tsx", import.meta.url), "utf8"),
    readFile(new URL("../app/theory-schools/page.tsx", import.meta.url), "utf8"),
  ]);

  const load = (path) => readFile(new URL(path, import.meta.url), "utf8");
  const [homeSearch, scholarDirectory, topicDirectory, theoryOverview] = await Promise.all([
    load("../components/public/home-interactions.tsx"), load("../components/public/scholar-directory.tsx"),
    load("../components/public/topic-directory.tsx"), load("../components/theory/theory-overview.tsx"),
  ]);
  assert.match(home, /<HomeSearch \/>/);
  assert.match(homeSearch, /name="context" value="global"/);
  assert.match(explore, /name="context" value="global"/);
  assert.match(scholars, /loadPublicScholars\(params\)/);
  assert.match(scholarDirectory, /<form action="\/scholars"[^>]*role="search"[\s\S]*?type="search" name="q"/);
  assert.match(topics, /loadTopicDirectory\(params\)/);
  assert.match(topicDirectory, /<form action="\/topics" role="search"[\s\S]*?type="search" name="q"/);
  assert.match(subdisciplines, /<form action="\/subdisciplines" role="search"[\s\S]*?type="search" name="q"/);
  assert.match(theories, /TheoryOverviewPage[^>]+actionPath="\/theories"/);
  assert.match(legacyTheories, /TheoryOverviewPage[^>]+actionPath="\/theory-schools"/);
  assert.match(theoryOverview, /loadTheorySystemNodesPage\([\s\S]*?q: query/);
  assert.match(theoryOverview, /action=\{actionPath\} role="search"[\s\S]*?name="q"/);
});


test("subdiscipline and scholar directories no longer filter only the current page in memory", async () => {
  const [subdisciplines, scholarsAdmin] = await Promise.all([
    readFile(new URL("../app/subdisciplines/page.tsx", import.meta.url), "utf8"),
    readFile(new URL("../components/admin-sections.tsx", import.meta.url), "utf8"),
  ]);

  assert.match(subdisciplines, /loadSubdisciplinePage/);
  assert.doesNotMatch(subdisciplines, /items\.filter/);
  assert.match(scholarsAdmin, /catalog\/admin\/scholars\/.*search=/s);
  assert.doesNotMatch(scholarsAdmin, /resource\.data\?\.results\.filter\(\(scholar\)/);
});
