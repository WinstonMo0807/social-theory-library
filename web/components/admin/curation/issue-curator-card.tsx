"use client";

import { getServerSessionCredential } from "@/lib/api";
import type { IssueBlock, RecommendationIssue } from "@/lib/api/recommendation-issues.types";
import {pageDraft} from "../workflow/page-context";
import { CitationAssistant } from "../workflow/citation-assistant";
import { batch, citations, type Check } from "../workflow/citation-check";
import { post } from "../workflow/intelligent-client";
import { firstMissingSource, forSection } from "../workflow/guide-context";
import { IntelligentDesk } from "../workflow/intelligent-desk";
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
  if (tab === "body" && !draft.introduction?.trim()) return {label: "导言", reason: "先写下本期想讨论的问题，再挑一段原文举例。", target: "body"};
  return draft.items.length
    ? {label: "材料出处", reason: "逐项打开所选材料，核对版本、原页和选读理由。", target: "items"}
    : {label: "选一份馆藏材料", reason: "选一份回应本期问题的馆藏，写一句推荐理由。", target: "selection"};
}

export function IssueCuratorCard({draft, tab, owner, dirty, allowWeb, onNavigate, insertIntroduction,focusBlock, changeBlock,composing}: {
  composing:boolean;changeBlock:(id:string,previous:IssueBlock,next:IssueBlock)=>void;
  draft: RecommendationIssue; tab: string; owner: string; dirty: boolean; allowWeb: boolean; insertIntroduction?:(text:string)=>void; onNavigate: (tab: string) => void;focusBlock:(id:string)=>void;
}) {
  const advice = issueAdvice(draft, tab);
  const context = {title: draft.title};
  const refs=draft.items.filter(i=>i.kind==="catalog"&&i.work_id).map(i=>({kind:"work",id:i.work_id!,edition_id:i.edition_id||undefined}));
  const {queries}=batch(citations(draft.body_blocks).slice(0,8));
  const issue=firstMissingSource(draft.body_blocks)??draft.body_source_problems?.find(p=>p.block_id);
  const scope = `${draft.id}:${tab}`;
  return <MaterialAssistantProvider dirty={dirty}>
    <CurationSidebar startClosed launcher="助手" intakeTools={allowWeb&&<IntelligentDesk key={owner+":"+draft.id} owner={owner} kind="issue"
      citation={tab==="body"&&queries.length&&draft.edit_version?{action:"citations",version:draft.edit_version,
        object:{kind:"issue",id:draft.id},citations:queries}:undefined}
      manuscript={tab==="body"&&citations(draft.body_blocks).length>0&&
        <CitationAssistant blocks={draft.body_blocks} focus={focusBlock} version={draft.edit_version}
          disabled={composing} change={changeBlock}
          inspect={(inputs,signal,fingerprint)=>post<Check>(owner,{action:"citations",version:draft.edit_version,
            object:{kind:"issue",id:draft.id},citations:inputs,fingerprint},signal)}/>}
      guide={{section:"issue",pageDraft:pageDraft("issue",tab,{introduction:draft.introduction},dirty,refs),object:{kind:"issue",id:draft.id},prefer:issue?"consistency":forSection(tab),scope:scope+draft.edit_version+(issue?.block_id||""),
        jump:issue?.block_id?{label:"查看问题段落",run:()=>focusBlock(issue.block_id!)}:tab!=="selection"?{label:"调整选材",run:()=>onNavigate("selection")}:undefined,
        destination:insertIntroduction?{label:"导语",value:draft.introduction||"",change:insertIntroduction}:undefined}}
      values={context} object={{kind:"issue",id:draft.id}} section={advice.label} advice={issue?.detail||advice.reason} insertIntroduction={draft.introduction?.trim()?undefined:insertIntroduction}/>} step="curation" stepLabel="特别策划" formContext={context} dirty={dirty} issues={[]}
      onNavigate={() => {}} pageAdvice={{...advice, reason:issue?.detail||advice.reason, scope, allowWeb,
        action: issue?.block_id?"查看问题段落":advice.target === "selection" ? "去选材" : advice.target !== tab ? "打开相应栏目" : undefined,
        run: issue?.block_id?()=>focusBlock(issue.block_id!):advice.target !== tab ? () => onNavigate(advice.target) : undefined}}>
      {allowWeb && <CurationWebSearch key={scope} owner={owner} editionId={null} token={getServerSessionCredential()}
        title={draft.title} abstract="" context={context} step="curation" />}
    </CurationSidebar>
  </MaterialAssistantProvider>;
}
