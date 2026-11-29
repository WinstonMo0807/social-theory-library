import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const healthPanelUrl = new URL("../components/functional-health-panel.tsx", import.meta.url);
const diagnosticsUrl = new URL("../components/processing-diagnostics.tsx", import.meta.url);
const sourceRegistryUrl = new URL("../components/research-source-registry.tsx", import.meta.url);
const processingCenterUrl = new URL("../components/processing-center.tsx", import.meta.url);
const stylesUrl = new URL("../app/editorial-workspaces.css", import.meta.url);

test("Processing Center consumes persisted projection capability and provider diagnostics", async () => {
  const [healthPanel, diagnostics] = await Promise.all([
    readFile(healthPanelUrl, "utf8"),
    readFile(diagnosticsUrl, "utf8"),
  ]);

  assert.match(healthPanel, /diagnostics\?: ProcessingDiagnosticsPayload/);
  assert.match(healthPanel, /<ProcessingDiagnosticsPanel/);
  assert.match(diagnostics, /待同步索引/);
  assert.match(diagnostics, /缺少运行条件/);
  assert.match(diagnostics, /服务降级/);
  assert.match(diagnostics, /管理员采纳记录/);
  assert.match(diagnostics, /采纳率/);
  assert.match(diagnostics, /任务提示词/);
  assert.match(diagnostics, /missing_active_for_task_profiles/);
  assert.match(diagnostics, /page_load_performs_live_probes: false/);
});

test("each diagnostic explains impact blocking and next action", async () => {
  const diagnostics = await readFile(diagnosticsUrl, "utf8");

  for (const label of ["原因", "受影响功能", "是否阻断", "建议动作", "处理指引", "安全恢复说明"]) {
    assert.match(diagnostics, new RegExp(label));
  }
  assert.match(diagnostics, /item\.publication_blocking \? "阻断相关发布" : "不阻断发布"/);
  assert.match(diagnostics, /item\.safe_actions\.length/);
  assert.match(diagnostics, /onAction\(item, action\)/);
});

test("diagnostic recovery reuses backend-provided bounded actions and refreshes snapshot", async () => {
  const healthPanel = await readFile(healthPanelUrl, "utf8");
  const action = healthPanel.match(/async function runDiagnosticAction[\s\S]*?\n  }\n/)?.[0] ?? "";

  assert.match(action, /apiRequest\(/);
  assert.match(action, /action\.endpoint/);
  assert.match(action, /method: action\.method/);
  assert.match(action, /JSON\.stringify\(action\.body\)/);
  assert.match(action, /await loadSnapshot\(true\)/);
  assert.doesNotMatch(action, /run_probe/);
});

test("Processing Center diagnostics inherit the editorial workspace and stay responsive", async () => {
  const styles = await readFile(stylesUrl, "utf8");

  assert.match(styles, /\[data-ui-scope="editorial-v2"\] \.processing-diagnostics/);
  assert.match(styles, /var\(--stl2-paper-strong\)/);
  assert.match(styles, /var\(--stl2-line\)/);
  assert.match(styles, /@media \(max-width: 1080px\)[\s\S]*\.processing-diagnostic-sections \{ grid-template-columns: 1fr/);
  assert.match(styles, /@media \(max-width: 520px\)[\s\S]*\.processing-diagnostic-details > div \{ grid-template-columns: 1fr/);
});

test("Processing Center 3.0.1 exposes product-oriented work surfaces", async () => {
  const [processingCenter, healthPanel, diagnostics] = await Promise.all([
    readFile(processingCenterUrl, "utf8"),
    readFile(healthPanelUrl, "utf8"),
    readFile(diagnosticsUrl, "utf8"),
  ]);

  for (const label of ["总览", "资料来源", "AI 与模型", "OCR 与文档", "后台任务", "公开内容更新", "故障与恢复"]) {
    assert.match(processingCenter, new RegExp(label));
  }
  assert.match(healthPanel, /<ResearchSourceRegistryPanel revision=\{revision\}/);
  assert.match(diagnostics, /受影响的功能/);
  assert.match(diagnostics, /可领取任务/);
  assert.match(diagnostics, /配置模型/);
  assert.match(processingCenter, /暂停的文字识别/);
  assert.match(processingCenter, /resolve_paused_ocr/);
  assert.match(processingCenter, /处理理由/);
  assert.doesNotMatch(processingCenter, /job\.status === "paused" \? <ActionButton[\s\S]*?>继续<\/ActionButton>/);
});

test("Research Source Registry supports safe config tests and Chinese provider boundaries", async () => {
  const sourceRegistry = await readFile(sourceRegistryUrl, "utf8");

  assert.match(sourceRegistry, /\/catalog\/admin\/research-sources\//);
  assert.match(sourceRegistry, /method:\s*"PUT"/);
  assert.match(sourceRegistry, /method:\s*"POST"/);
  assert.match(sourceRegistry, /endpoint_alias/);
  assert.match(sourceRegistry, /credential_alias/);
  assert.match(sourceRegistry, /permissions\.can_edit_sensitive_aliases/);
  assert.match(sourceRegistry, /source\.label/);
  assert.match(sourceRegistry, /source\.usage_policy/);
  assert.match(sourceRegistry, /密钥加密保存在服务器/);
  assert.match(sourceRegistry, /credential_updated_at/);
  assert.match(sourceRegistry, /credential_last_tested_at/);
  assert.match(sourceRegistry, /凭据更新/);
  assert.match(sourceRegistry, /凭据检查时间/);
});
