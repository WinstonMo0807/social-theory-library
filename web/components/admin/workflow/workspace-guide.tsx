"use client";

import { useCallback, useState, type ReactNode } from "react";
import { usePathname, useSearchParams } from "next/navigation";
import { MaterialAssistantProvider } from "./material-assistant";
import { CurationSidebar } from "./curation-sidebar";
import { GuideTools } from "./guide-tools";
import { AssistantPresence } from "./assistant-presence";
import { useAdminSession } from "@/lib/admin-session";

type Guide = [pattern: RegExp, title: string, guidance: string, terms: string];
// Match task details before their parent workbenches. Aliases share the same instructions.
const guides: Guide[] = [
  [/parallel-calibrations/, "审核并读校准", "对照投稿所指的两个版本和段落，核对对应范围及修订，再查看公开审核状态。", "校准 版本 修订 审核 发布"],
  [/page-mapping/, "核对原页", "对照印刷页与 PDF 页，先定位首处偏移，再核对后续页码。", "页码 校准 原页"],
  [/outline/, "校准目录", "逐项核对章节标题和起始页，留意扉页、前言与正文的页码差。", "目录 章节 页码"],
  [/ocr/, "检查文字识别", "打开质量异常的页，对照页面图像，再决定是否重做识别。", "质量 失败 原件 页码"],
  [/\/files$/, "给当前版本配文件", "核对书名和出版版本。已在收件台上传的文件可直接关联，随后查看阅读副本。", "关联收件 原件 阅读副本 预览"],
  [/uploads/, "跟踪传输与收件", "先看传输进度，再看后台识别。已有书目的文件可从该版本的文件页关联。", "传输 批次 最近批次 失败"],
  [/intake|review\/[^/]+/, "确认文件归属", "核对文件题名、责任者和 ISBN，选择已有版本或建立新版本。", "版本 同名 确认身份 候选"],
  [/cataloging|library\/works/, "整理书目", "先核对原件和出版项，保留责任者角色，再检查缺项与发布依据。", "题名 出版 贡献者 文件 发布"],
  [/library$/, "查找馆藏版本", "用题名或责任者缩小范围，比较版次与年份后打开需要维护的版本。", "搜索 版本 筛选"],
  [/recommendations.*view=home|content/, "编排栏目", "选择位置、核对公开来源及排序，通过预览检查首屏和长标题。", "位置 选取 排序 预览"],
  [/recommendations/, "编写特别策划", "从本期问题组织导语，逐段关联馆藏原页，再检查署名、期号、封面和展示日期。", "导语 原文 引用 期号 预览"],
  [/reading-paths/, "编排阅读路径", "确定读者的起点，给每一阶段配阅读材料，核对顺序和前置篇目。", "阶段 阅读材料 顺序 前置"],
  [/relations/, "核对学术关系", "确认关系两端、方向和时间，逐条回看支撑这段关系的原文。", "关系 来源 方向 依据"],
  [/timeline/, "维护时间线", "核对事件日期、时间精度和关联人物，连接可追溯的来源。", "事件 年份 来源 日期"],
  [/people/, "辨认同名人物", "比较原名、异名、年代和著作。保留能区分两人的证据，再决定归属。", "候选 异名 查重 证据"],
  [/scholars/, "策展学者页", "以署名和馆藏作品核对人物身份，围绕研究问题梳理生平、观点和代表作。", "人物 生平 代表作 来源"],
  [/topics/, "编写主题导读", "用一个可回答的问题界定主题，选择不同角度的原文，检查与相邻主题的边界。", "主题 问题 导读 材料"],
  [/disciplines|theor|taxonomy|knowledge$/, "整理理论与学科", "核对术语和别名，说明核心争论，以学者、作品和原页为观点提供依据。", "名称 别名 核心观点 关系 依据"],
  [/publication|preview/, "检查发布材料", "逐项查看阻断原因、改动和读者预览，核对引用材料仍然公开。", "阻断 差异 预览 依据"],
  [/media/, "核对配图", "检查裁切焦点、图片来源、署名与使用许可，再查看实际展示比例。", "焦点 署名 许可 来源"],
  [/welcome|about/, "编辑站点文字", "逐项核对导航、文案和关联馆藏，比较预览与当前公开版本。", "文案 预览 版本"],
  [/users/, "检查账号与角色", "先核对账号身份、启用状态和角色，再打开对应的权限详情。", "角色 状态 搜索"],
  [/backup/, "核对备份与恢复", "比较最近成功备份、校验结果和恢复记录，确认涉及的数据范围。", "备份 校验 恢复"],
  [/storage|distribution/, "检查文件可用性", "分别核对原件存储、公开副本和分发结果，定位出现错误的环节。", "存储 副本 失败 分发"],
  [/lexicon|semantic-index|search-maintenance/, "检查检索覆盖", "对照当前修订、已处理数量和错误项，找到需要重新索引的材料。", "修订 索引 失败 词"],
  [/feedback/, "处理管理员与读者反馈", "从反馈定位页面和对象，核对复现步骤后更新处理记录。", "反馈 状态 回复"],
  [/settings|research-sources/, "检查服务配置", "核对当前启用的服务、可用性与最近错误，再检查受影响的任务。", "服务 配置 错误 来源"],
  [/processing|status|health|candidates/, "诊断后台处理", "区分排队、执行和失败，查看任务最近活动及失败阶段，核对是否可以续跑。", "任务 失败 活动 重试"],
  [/recycle/, "核对回收记录", "检查对象原属位置、删除时间和关联记录，再决定是否恢复。", "恢复 关联 删除时间"],
  [/analytics/, "分析阅读与检索", "比较最近三十天的热门馆藏、检索词和空结果，找出读者常搜而找不到的材料。", "热门馆藏 搜索质量 热门搜索"],
  [/visual-review/, "校订页面与批注", "选择终稿页与实际工作台，对照同一位置后添加批注，核对标记是否跟随页面。", "实际页面 终稿 原图 批注"],
  [/\/search$/, "搜索工作与资料", "按书名、作者或任务编号查找，核对结果类型和关联版本，再进入对应的工作台。", "搜索 任务 书目 版本"],
  [/review|search|^\/admin(?:\?|$)/, "安排今日工作", "从待办进入具体对象，优先查看失败、需补材料或等待发布核对的记录。", "待办 失败 复核 搜索"],
];

export function WorkspaceAssistant({children,allowed}:{children:ReactNode;allowed:boolean}){
  const path=usePathname(), params=useSearchParams(), user=useAdminSession();
  const [specialized,setSpecialized]=useState(0);
  const register=useCallback((mounted:boolean)=>setSpecialized(n=>n+(mounted?1:-1)),[]);
  const scope=path+(path==="/admin/recommendations" && params.get("view")==="home" ? "?view=home" : "");
  const [,title,reason,terms]=guides.find(([test])=>test.test(scope)) || guides[guides.length-1];
  return <AssistantPresence.Provider value={register}>{children}
    {allowed && user?.role==="admin" && !specialized && <MaterialAssistantProvider dirty={false}>
      <CurationSidebar key={scope} general step="manual" stepLabel={title} formContext={{title}} dirty={false} issues={[]} onNavigate={()=>{}}
        pageAdvice={{label:title,reason,scope}} localContent={<GuideTools terms={terms}/>}>{null}</CurationSidebar>
    </MaterialAssistantProvider>}
  </AssistantPresence.Provider>;
}
