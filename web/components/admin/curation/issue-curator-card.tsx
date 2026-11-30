"use client";

import { getServerSessionCredential } from "@/lib/api";
import type { RecommendationIssue } from "@/lib/api/recommendation-issues.types";
import { CurationSidebar } from "../workflow/curation-sidebar";
import { CurationWebSearch } from "../workflow/curation-web-search";
import { MaterialAssistantProvider } from "../workflow/material-assistant";

function issueAdvice(draft: RecommendationIssue, tab: string) {
  if (tab === "identity" || !draft.title.trim()) {
    return draft.title.trim()
      ? {label: "文章署名", reason: draft.public_byline?.trim() ? "核对预览中显示的署名。" : "填写希望读者看到的策划人姓名。", target: "identity"}
      : {label: "文章标题", reason: "先填这期策划的标题，选材时可以据此查找馆藏。", target: "identity"};
  }
  if (tab === "cover") return {label: "主图", reason: "核对主图和图片说明，再看手机预览里的裁切。", target: "cover"};
  if (tab === "schedule") return {label: "发布前核对", reason: "核对展示时间、署名和公开预览里的引文。", target: "schedule"};
  if (tab === "body" && !draft.introduction?.trim()) return {label: "导言", reason: "写下这期策划要讨论的问题，再选择能说明它的原文。", target: "body"};
  return draft.items.length
    ? {label: "材料出处", reason: "逐项打开所选材料，核对版本、原页和选读理由。", target: "items"}
    : {label: "选一份馆藏材料", reason: "先选一份与这期问题有关的馆藏，再写下推荐它的理由。", target: "selection"};
}

export function IssueCuratorCard({draft, tab, owner, dirty, allowWeb, onNavigate}: {
  draft: RecommendationIssue; tab: string; owner: string; dirty: boolean; allowWeb: boolean; onNavigate: (tab: string) => void;
}) {
  const advice = issueAdvice(draft, tab);
  const context = {title: draft.title};
  const scope = `${draft.id}:${tab}`;
  return <MaterialAssistantProvider dirty={dirty}>
    <CurationSidebar step="curation" stepLabel="特别策划" formContext={context} dirty={dirty} issues={[]}
      onNavigate={() => {}} pageAdvice={{...advice, scope, allowWeb,
        action: advice.target === "selection" ? "去选材" : advice.target !== tab ? "打开相应栏目" : undefined,
        run: advice.target !== tab ? () => onNavigate(advice.target) : undefined}}>
      {allowWeb && <CurationWebSearch key={scope} owner={owner} editionId={null} token={getServerSessionCredential()}
        title={draft.title} abstract="" context={context} step="curation" />}
    </CurationSidebar>
  </MaterialAssistantProvider>;
}
