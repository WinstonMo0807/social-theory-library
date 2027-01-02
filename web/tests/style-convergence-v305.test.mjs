import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { execFileSync } from "node:child_process";
import test from "node:test";
import postcss from "postcss";
import { globalStylesPath, styleSemanticSnapshot } from "../scripts/style-source.mjs";

const webRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const baseline = JSON.parse(readFileSync(new URL("./fixtures/global-styles-baseline.json", import.meta.url), "utf8"));
const overlaysPath = resolve(webRoot, "styles/components/overlays.css");

// Keep the release snapshot for all unmodified sheets. A reviewed change must
// pin BOTH ends of the comparison, including the rules and custom properties.
const refinements = JSON.parse(readFileSync(new URL("./fixtures/style-refinements-20270102.json", import.meta.url), "utf8"));
function releasedSource(path) {
  return execFileSync("git", ["show", `v4.1.0:web/${path}`], {cwd:webRoot, encoding:"utf8"});
}

test("the public stylesheet retains the released import order and dedicated admin styles stay separate", () => {
  const imports = source => postcss.parse(source).nodes.filter(node => node.type !== "comment").map(node => {
    assert.equal(node.type, "atrule"); assert.equal(node.name, "import");
    return node.params;
  });
  const current = imports(readFileSync(globalStylesPath, "utf8"));
  assert.deepEqual(current, imports(releasedSource("app/globals.css")));
  assert.equal(new Set(current).size, current.length);
  assert.ok(!current.includes('"../styles/layout/admin-shell.css"'));
});

test("each stylesheet matches the 4.1 release or an exact recorded refinement", () => {
  const files = execFileSync("git", ["ls-tree","-r","--name-only","v4.1.0","--","styles"], {cwd:webRoot,encoding:"utf8"})
    .trim().split("\n").filter(file => file.endsWith(".css"));
  assert.ok(files.length > 60);
  for (const path of Object.keys(refinements)) assert.ok(files.includes(path), path);
  for (const file of files) {
    const current = readFileSync(resolve(webRoot, file), "utf8");
    const released = styleSemanticSnapshot(releasedSource(file));
    const change = refinements[file];
    if (change) assert.deepEqual(released, change.release, file);
    assert.deepEqual(styleSemanticSnapshot(current), change ? change.current : released, file);
  }
});

test("shared tokens cover all design families and are consumed by existing foundations", () => {
  const tokens = readFileSync(resolve(webRoot, "styles/tokens/design.css"), "utf8");
  for (const group of ["typography", "spacing", "container", "surface", "ink", "border", "accent", "radius", "shadow", "motion", "z-index"]) {
    assert.ok(tokens.includes(`/* ${group} */`), group);
  }
  const foundation = baseline.sections.filter(({ file }) => /^(tokens|base|layout|components)\//.test(file))
    .map(({ file }) => readFileSync(resolve(webRoot, "styles", file), "utf8")).join("\n");
  assert.ok((foundation.match(/var\(--stl-/g) ?? []).length >= baseline.tokenSubstitutions);
  assert.match(foundation, /--paper: var\(--stl-surface-paper\)/);
  assert.match(foundation, /--admin-control-height: var\(--stl-control-height\)/);
});

test("new overlay foundations are scoped and keep closed native dialogs hidden", () => {
  const source = readFileSync(overlaysPath, "utf8");
  const root = postcss.parse(source);
  root.walkRules(rule => {
    if (rule.parent.type === "atrule" && rule.parent.name === "keyframes") return;
    assert.ok(rule.selector.startsWith(".ui-") || rule.selector.startsWith(":where(dialog")
      || rule.selector === "html:has(dialog:modal, .ui-drawer[data-content-section])", rule.selector);
  });
  assert.match(source, /\.ui-drawer:not\(:is\(\[open\],\[data-content-section\]\)\)\s*\{\s*display: none/);
  assert.match(source, /\.ui-tooltip-content\[hidden\]\s*\{\s*display: none/);
  assert.match(source, /\.ui-drawer\.site-menu-layer::backdrop\s*\{\s*background: transparent/);
});
