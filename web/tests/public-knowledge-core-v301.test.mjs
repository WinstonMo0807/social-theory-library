import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const read = (path) => readFile(new URL(path, import.meta.url), "utf8");

test("Topic and Scholar pages prefer normalized Knowledge Core relations", async () => {
  const [serverApi, topic, scholar, topicSection, scholarSection] = await Promise.all([
    Promise.all([read("../lib/api/people.types.ts"), read("../lib/api/topics.types.ts")]).then((sources) => sources.join("\n")),
    read("../components/public/topic-content.tsx"),
    read("../components/public/scholar-content.tsx"),
    read("../components/public/topic-section-public-view.tsx"),
    read("../components/public/scholar-section-public-view.tsx"),
  ]);

  assert.match(serverApi, /knowledge_nodes\?: PublicKnowledgeNodeLink\[\]/);
  for (const view of [topic, scholar]) {
    assert.match(view, /data\.questions\.results/);
    assert.match(view, /data\.concepts\.results/);
    assert.match(view, /href=\{row\.href\}/);
  }
  assert.match(topicSection, /<TopicProfile topic=\{topic\} initialSection=\{section\}/);
  assert.match(scholarSection, /<ScholarPublicView data=\{data\}.*initialSection=\{initialSection \|\| section\}/);
  assert.doesNotMatch(serverApi, /derived_claims/);
});

test("Reading Path shows published goals and prerequisites without exposing private notes", async () => {
  const [contract, workspace, materials] = await Promise.all([
    read("../lib/api/reading-paths.types.ts"),
    read("../components/public/reading-path-workspace.tsx"),
    read("../components/public/reading-path-materials.tsx"),
  ]);
  assert.match(contract, /learning_goal:\s*string/);
  assert.match(contract, /prerequisite:\s*string/);
  assert.match(workspace, /current\.learning_goal/);
  assert.match(workspace, /current\.introduction/);
  assert.match(workspace, /current\.prerequisite/);
  assert.match(materials, /先修条件：\{item\.prerequisite\}/);
  assert.doesNotMatch(workspace + materials, /\.editorial_note/);
});
