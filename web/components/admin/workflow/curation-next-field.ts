import type { WorkflowStepKey } from "./workflow-state";

type Draft = Record<string, unknown>;
type NextField = {key: string; label: string; step: WorkflowStepKey; reason: string};
const has = (value: unknown) => Array.isArray(value) ? value.some(item => Boolean(String(item ?? "").trim())) :
  (typeof value === "string" || typeof value === "number") && String(value).trim().length > 0;

export function suggestNextField(draft: Draft, activeStep?: WorkflowStepKey | "manual"): NextField | null {
  const suggestions: NextField[] = [];
  function offer(key: string, label: string, step: WorkflowStepKey, reason: string) {
    if (!has(draft[key])) suggestions.push({key, label, step, reason});
  }
  offer("title", "题名", "work", "先核对题名，后面才能判断查到的是哪一本书或哪篇文章。");
  if (has(draft.doi) || has(draft.isbn10) || has(draft.isbn13)) {
    offer("authors", "作者", "contributors", "已有文献编号，可以用登记的署名核对作者。");
    offer("publication_year", "出版年", "bibliography", "已有文献编号，可以核对这个版本的年份。");
  }
  if (draft.document_type === "journal_article") {
    offer("journal_title", "期刊", "bibliography", "先核对刊名，再比对卷期和页码。");
  }
  offer("authors", "作者", "contributors", "请看署名页，区分作者、编者和译者。");
  offer("publication_year", "出版年", "bibliography", "请查看这个版本的出版信息。");
  if (draft.document_type === "book") offer("publisher", "出版社", "bibliography", "请用版权页上的名称核对这一版的出版社。");
  offer("abstract", "简介", "work", "写下文献讨论的问题，后面可以据此核对主题和理论。");
  if (has(draft.abstract) || activeStep === "knowledge" || activeStep === "curation") {
    offer("topics", "主题", "knowledge", "对照简介或正文，核对文献主要研究什么。");
    offer("theories", "理论传统", "knowledge", "先看作者如何使用或批评这项理论，再决定是否关联。");
  }
  if (activeStep === "curation") {
    const kinds = Array.isArray(draft.claimKinds) ? draft.claimKinds : [];
    if (!kinds.includes("core_viewpoint")) return {key:"core_viewpoint",label:"核心观点",step:"curation",
      reason:"从正文找出作者自己的主张，记下页码。引述他人的说法时，请注明是谁的观点。"};
    if (kinds.includes("major_criticism") && !kinds.includes("major_response"))
      return {key:"major_response", label:"主要回应", step:"curation", reason:"已有一条批评。可查正文是否回应了这项批评，找不到出处时留空。"};
  }
  if (activeStep === "knowledge" || activeStep === "curation") {
    return suggestions.find(item => item.step === "knowledge") || suggestions[0] || null;
  }
  if (activeStep === "manual") return suggestions.find(item => item.step !== "knowledge") || null;
  return suggestions.find(item => item.step === activeStep && item.key !== "abstract") || suggestions[0] || null;
}

export function theorySearchTerms(context: Draft): string[] {
  return [...new Set(["theories", "topics", "authors"].flatMap(key =>
    Array.isArray(context[key]) ? context[key].filter((value): value is string => typeof value === "string" && Boolean(value.trim())) : [])
  )].slice(0, 8);
}
