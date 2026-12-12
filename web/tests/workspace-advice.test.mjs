import assert from "node:assert/strict";
import test from "node:test";
import {reviewReason, workspaceGuide} from "../components/admin/workflow/workspace-advice.ts";

// Dynamic identifiers use synthetic values. Preview routes never get an edit action.
const groups = {
  "安排今日工作": ["/admin", "/admin/review"],
  "搜索工作与资料": ["/admin/search"],
  "跟踪传输与收件": ["/admin/uploads"],
  "确认文件归属": ["/admin/intake/id", "/admin/review/id"],
  "整理书目": ["/admin/cataloging/id/candidates", "/admin/cataloging/id", "/admin/cataloging/new", "/admin/library/works/id"],
  "查找馆藏版本": ["/admin/library"],
  "给当前版本配文件": ["/admin/library/works/id/files"],
  "检查文字识别": ["/admin/library/assets/id/ocr"],
  "校准目录": ["/admin/library/assets/id/outline"],
  "核对原页": ["/admin/library/assets/id/page-mapping"],
  "辨认同名人物": ["/admin/people", "/admin/scholars/people"],
  "策展学者页": ["/admin/scholars/id", "/admin/scholars"],
  "整理理论与学科": ["/admin/candidates", "/admin/disciplines", "/admin/knowledge", "/admin/subdisciplines", "/admin/theories/id", "/admin/theories/disciplines", "/admin/theories", "/admin/theories/subdisciplines", "/admin/theory-nodes", "/admin/theory-schools/id", "/admin/theory-schools"],
  "编写主题导读": ["/admin/taxonomy", "/admin/topics/id", "/admin/topics"],
  "核对学术关系": ["/admin/scholars/id/relations", "/admin/theories/relations", "/admin/theory-relations"],
  "维护时间线": ["/admin/theories/timeline", "/admin/theory-timeline"],
  "编排阅读路径": ["/admin/reading-paths", "/admin/theories/reading-paths"],
  "编写特别策划": ["/admin/recommendations/issues/id", "/admin/recommendations"],
  "检查发布材料": ["/admin/recommendations/issues/id/preview", "/admin/about/preview", "/admin/publication/id", "/admin/publication/knowledge/id/id", "/admin/publication", "/admin/preview/evidence/id/id", "/admin/preview/knowledge/id/id", "/admin/preview/works/id"],
  "编排栏目": ["/admin/content/id/id", "/admin/content", "/admin/recommendations?view=home"],
  "编辑站点文字": ["/admin/about", "/admin/welcome"],
  "核对配图": ["/admin/media"],
  "校订页面与批注": ["/admin/visual-review"],
  "诊断后台处理": ["/admin/processing/health/knowledge", "/admin/system-health/knowledge", "/admin/processing/health/candidates", "/admin/processing/health", "/admin/processing", "/admin/processing/status", "/admin/status", "/admin/system-health/candidates", "/admin/system-health"],
  "检查检索覆盖": ["/admin/processing/query-lexicon", "/admin/processing/semantic-index", "/admin/query-lexicon", "/admin/semantic-index"],
  "检查文件可用性": ["/admin/distribution", "/admin/storage"],
  "分析阅读与检索": ["/admin/analytics"],
  "处理管理员与读者反馈": ["/admin/support/feedback"],
  "审核并读校准": ["/admin/support/parallel-calibrations"],
  "检查账号与角色": ["/admin/users"],
  "核对备份与恢复": ["/admin/backups"],
  "核对回收记录": ["/admin/recycle"],
  "检查服务配置": ["/admin/processing/settings", "/admin/settings"],
};

test("80 admin entry points resolve to the intended 33 work areas",()=>{
  const visited = new Set();
  for (const [title,paths] of Object.entries(groups)) {
    for (const path of paths) {
      assert.equal(workspaceGuide(path)[1],title,path);
      visited.add(path);
    }
  }
  assert.equal(visited.size,80);
  assert.equal(Object.keys(groups).length,33);
});
test("distinguish human review from computation and zero failure counts",()=>{
  for (const label of ["等待计算","失败 0 项","没有失败","暂无失败","运行中"])
    assert.equal(reviewReason(label,false),"");
  assert.match(reviewReason("识别失败",false),/原页/);
  assert.match(reviewReason("版本冲突",false),/版本/);
  assert.match(reviewReason("题名",true),/表单/);
});
