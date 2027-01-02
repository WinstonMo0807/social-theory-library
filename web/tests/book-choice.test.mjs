import assert from "node:assert/strict";
import { test } from "node:test";
import { readFileSync } from "node:fs";
import { nextBookChoice, readingPreferences, workKey } from "../lib/book-choice.ts";

const book = (slug, topic = "", author = "") => ({
  slug, workId:slug, title:slug, topics:topic ? [{slug:topic,name:topic}] : [],
  authors:author ? [{slug:author,name:author}] : [],
});
const a=book("one","城市","甲"), b=book("two","城市","乙"), c=book("three","家庭","丙");
const like=[{book:a,weight:2}];

test("manual preferences promote or demote matches and explain the strongest shared tag",()=>{
  assert.equal(nextBookChoice([c,b],like,new Set(),a,1).book,b);
  assert.equal(nextBookChoice([c,b],like,new Set(),a,1).reason,"城市");
  assert.equal(nextBookChoice([b,c],[{book:a,weight:-2}],new Set(),a,1).book,c);
  assert.equal(nextBookChoice([b,c],like,new Set(),a,5).book,c);
  assert.equal(nextBookChoice([b],like,new Set(),a,5).book,b);
});

test("diversity uses the last displayed author; seeds, other editions and previously seen works are skipped",()=>{
  const d=book("four","城市","乙"), e=book("five","城市","丁");
  const pool=[a,{...a,slug:"another-edition"},b,d,e,c];
  const seen = new Set([workKey(b)]);
  assert.equal(nextBookChoice(pool,like,seen,b,2).book,e);
  assert.equal(seen.size,1);
  assert.equal(nextBookChoice(pool,like,new Set(["two","three","four","five"]),b,2),undefined);
  assert.equal(nextBookChoice([],[],new Set(),a,1),undefined);
  assert.equal(nextBookChoice([book("unknown")],like,seen,b,2).reason,"");
});

test("progress ignores invalid, unstarted and old books, caps page jumps, halves after 30 days",()=>{
  const day=86400000, now=190*day;
  const row=(book,ratio,days)=>({book,ratio,time:now-days*day});
  const prefs=readingPreferences([row(a,1,30),row(a,0.03,1),row(b,0.5,0),row(c,0,0),row(c,1,181),row(c,NaN,1)],now);
  assert.deepEqual(prefs,[{book:b,weight:.7},{book:a,weight:.35}]);
  assert.equal(readingPreferences(Array.from({length:24},(_,n)=>row(book(String(n)),1,n)),now).length,10);
});

test("home leaves a stable mount for the scrolling shelf with no promotional search block",()=>{
  const page=readFileSync(new URL("../components/public/home-public-view.tsx",import.meta.url),"utf8");
  assert.match(page,/data-home-shelf-anchor[\s\S]+特别策划/);
  assert.doesNotMatch(page,/stl4-home-hero|HomeSearch|home_hero_image/);
  assert.match(page,/HomeContinueReading/);
});
