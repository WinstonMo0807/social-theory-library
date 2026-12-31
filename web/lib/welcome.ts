import type { HomeViewData } from "@/components/public/home-public-view";

export type WelcomeBook = { id: string; title: string; author: string; coverImage?: string; coverSources?: { url: string; width: number; height: number }[]; available?: boolean };

// Reuse the public homepage projection; the film never runs searches or infers relationships.
export function welcomeDiscovery(home: Pick<HomeViewData, "scholars" | "topics" | "works" | "issue" | "issues">) {
  const theories = [...new Map(home.works.flatMap(work => work.theories || []).map(theory => [theory.slug, theory])).values()].slice(0, 3);
  const issue = home.issues?.[0] || home.issue;
  return {
    scholars: home.scholars.slice(0, 3).map(({ name, originalName, years, portrait, portraitSources, slug }) => ({ name, originalName, years, portrait, portraitSources, slug })),
    theories,
    topics: home.topics.slice(0, 4).map(({ name, slug }) => ({ name, slug })),
    issue: issue ? { title: issue.title, introduction: issue.introduction, coverImage: issue.cover_url, coverSources: issue.cover_media?.renditions, href: `/recommendations/${issue.slug}` } : null,
  };
}
export type WelcomeDiscovery = ReturnType<typeof welcomeDiscovery>;
export const welcomeChapters = [
  { title: "按研究问题检索", text: "检索同一问题在不同著作中的表述，辨认作者采用的概念和观察单位。", href: "/explore/opinions", action: "检索观点" },
  { title: "核读原文", text: "在所选版本中查看段落前后的论证，确认材料的来源和适用范围。", href: "/explore/original", action: "查找原文" },
  { title: "核对引文与版本", text: "将引文逐句同原书核对，检查译者、卷次和印刷页码。", href: "/account/citation-audits", action: "核对引文" },
  { title: "整理研究记录", text: "按问题保存文献、引文和笔记，记录不同解释所依据的材料。", href: "/account/research", action: "继续研究" },
];
export const welcomeCopies = [
  {
    id: "source",
    label: "原文核读",
    title: ["核对原文，", "辨明论证。"],
    lead: "一段引文能支持怎样的判断，取决于作者使用的材料和限定的条件。",
    question: "组织规则如何影响个人行动？",
    results: "定位相关段落",
    reader: "核查论述的上下文",
    saved: "按版本保存引文与笔记",
  },
  {
    id: "question",
    label: "研究问题",
    title: ["同一种制度，", "何以产生不同后果？"],
    lead: "借助地方调查和比较研究，考察制度在不同社会条件下的实际运行。",
    question: "国家如何识别地方社会？",
    results: "查找调查记录",
    reader: "辨认比较单位",
    saved: "记录个案差异与材料出处",
  },
  {
    id: "debate",
    label: "学术争论",
    title: ["同一个问题，", "有哪些解释？"],
    lead: "对读不同作者的论述，区分概念、材料与比较范围的差异。",
    question: "技术变迁如何影响劳动控制？",
    results: "比较不同论述",
    reader: "核查各自的证据",
    saved: "记录解释分歧及其依据",
  },
];

export const welcomeTextDefaults = {
  "history_title": "社会理论的学科史",
  "history_subjects": "社会学、人类学、民族学",
  "history_scholars": "学者",
  "history_theories": "理论流派",
  "history_works": "代表著作",
  "philosophy_title": "原著中的概念与论证",
  "philosophy_body": "一个概念在何种问题中提出，\n又在怎样的材料中获得解释？",
  "features_title": "文献检索与原文核读",
  "features_body": "按问题查找论述，核对版本和页码，整理引文与研究笔记。",
  "discovery_theory_title": "学者与理论传统",
  "discovery_theory_body": "对照学者的研究经历、代表著作和概念用法，考察学术传统的形成。",
  "discovery_issue_title": "专题研究",
  "discovery_issue_body": "围绕同一经验问题，比较不同著作的材料、方法和解释。",
  "principles_title": "文献研读与证据",
  "principle_source_title": "版本依据",
  "principle_source_body": "核对著者、译者、出版时间和卷页。",
  "principle_context_title": "论述语境",
  "principle_context_body": "查明引文所指的对象、时期与成立条件。",
  "principle_debate_title": "解释分歧",
  "principle_debate_body": "分辨作者们对同一材料的不同解释。",
  "principle_judgment_title": "研究笔记",
  "principle_judgment_body": "分别记录原文、作者的解释和自己的判断。",
  "invitation_title": "作品之间的对读",
  "invitation_body": "比较不同著作如何界定同一概念，\n以及各自依据哪些材料。",
  "faq_title": "阅读与引用",
  "faq_read_title": "需要登录才能阅读吗？",
  "faq_read_body": "原文阅读、下载和检索须登录。不同版本的使用权限以书目页显示为准。",
  "faq_cite_title": "怎样核对一段引文？",
  "faq_cite_body": "由检索结果进入对应版本，核对印刷页码与上下文。读者中心另有引文核对功能。",
  "faq_private_title": "我的笔记和阅读资料保存在哪里？",
  "faq_private_body": "登录后在读者中心管理笔记、书单与阅读计划。私人资料按账户权限访问。",
  "closing_title": "社会理论\n文献与研究",
  "enter_label": "进入书库"
};
export const welcomeTextLabels: Record<keyof typeof welcomeTextDefaults, string> = {
  "history_title": "学科史演示标题",
  "history_subjects": "演示学科（以顿号分隔）",
  "history_scholars": "学者幕栏目名称",
  "history_theories": "理论幕栏目名称",
  "history_works": "原文阅读幕栏目名称",
  "philosophy_title": "原文理念标题",
  "philosophy_body": "原文理念正文",
  "features_title": "功能区标题",
  "features_body": "功能区引言",
  "discovery_theory_title": "理论入口标题",
  "discovery_theory_body": "理论入口介绍",
  "discovery_issue_title": "策划入口标题",
  "discovery_issue_body": "策划入口介绍",
  "principles_title": "阅读原则标题",
  "principle_source_title": "出处原则标题",
  "principle_source_body": "出处原则正文",
  "principle_context_title": "上下文原则标题",
  "principle_context_body": "上下文原则正文",
  "principle_debate_title": "多元解释标题",
  "principle_debate_body": "多元解释正文",
  "principle_judgment_title": "个人判断标题",
  "principle_judgment_body": "个人判断正文",
  "invitation_title": "阅读邀请标题",
  "invitation_body": "阅读邀请正文",
  "faq_title": "常见问题标题",
  "faq_read_title": "阅读问题",
  "faq_read_body": "阅读回答",
  "faq_cite_title": "引文问题",
  "faq_cite_body": "引文回答",
  "faq_private_title": "私人资料问题",
  "faq_private_body": "私人资料回答",
  "closing_title": "结束标题",
  "enter_label": "进入按钮文字"
};
export type WelcomeCopy = typeof welcomeCopies[number];
export type WelcomeConfig = {
  copies?: WelcomeCopy[];
  chapters?: Array<Pick<typeof welcomeChapters[number], "title" | "text" | "action">>;
  texts?: Partial<typeof welcomeTextDefaults>;
  edition_ids?: string[] | null;
};
export function welcomeContent(config?: WelcomeConfig) {
  return { copies: config?.copies ?? welcomeCopies,
    chapters: welcomeChapters.map((chapter, index) => ({ ...chapter, ...config?.chapters?.[index] })),
    texts: { ...welcomeTextDefaults, ...config?.texts } };
}
