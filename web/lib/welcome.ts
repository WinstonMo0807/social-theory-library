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
  { title: "按问题找原文", text: "读几段节选，选出值得细读的篇目。", href: "/explore/opinions", action: "检索观点" },
  { title: "读上下文", text: "翻到原页，看看作者前后怎样论证。", href: "/explore/original", action: "查找原文" },
  { title: "引用之前，核对出处", text: "逐条比对引文、版本和页码。", href: "/account/citation-audits", action: "核对引文" },
  { title: "回到研究笔记", text: "上次的问题、原文和笔记都在同一处。", href: "/account/research", action: "继续研究" },
];
export const welcomeCopies = [
  {
    id: "source", label: "原文优先", title: ["这句话，", "原文怎么说？"],
    lead: "按问题查找段落，翻到书中那一页。",
    question: "制度如何改变人的行动？", results: "先读相关原文", reader: "回到上下文", saved: "保存引文和笔记",
  },
  {
    id: "question", label: "问题出发", title: ["读一本书，", "从一个问题开始。"],
    lead: "检索不同著作，看作者怎样回答。",
    question: "国家如何认识社会？", results: "从节选进入原文", reader: "把原文读完整", saved: "记下疑问",
  },
  {
    id: "debate", label: "思想交锋", title: ["同一个问题，", "几种不同的解释。"],
    lead: "把两段原文放在一起，看看分歧在哪里。",
    question: "技术进步一定带来社会进步吗？", results: "比较不同论述", reader: "理解论证的差异", saved: "写下判断",
  },
];

export const welcomeTextDefaults = {
  "history_title": "社会思想的来路",
  "history_subjects": "社会学、人类学、民族学",
  "history_scholars": "学者",
  "history_theories": "理论流派",
  "history_works": "回到代表作品",
  "philosophy_title": "作者在回答谁？",
  "philosophy_body": "一句话常有几种读法。\n多读一页，看看它回应的是哪场争论。",
  "features_title": "从一段引文，\n读到一本书。",
  "features_body": "查找段落，核对原页，记下疑问。",
  "discovery_theory_title": "学者与作品",
  "discovery_theory_body": "按学者、流派或主题找书。",
  "discovery_issue_title": "特别策划",
  "discovery_issue_body": "每期围绕一个问题选书。",
  "principles_title": "怎样核读一段引文",
  "principle_source_title": "保留出处",
  "principle_source_body": "记下作者、版本和页码。",
  "principle_context_title": "读上下文",
  "principle_context_body": "向前后多翻几页，读完这段论证。",
  "principle_debate_title": "容纳不同解释",
  "principle_debate_body": "比较几位作者如何提出同一个问题。",
  "principle_judgment_title": "留下自己的判断",
  "principle_judgment_body": "在引文旁写下自己的看法。",
  "invitation_title": "想从哪本读起？",
  "invitation_body": "翻翻书架，或查一句你记得的话。",
  "faq_title": "你可能想知道",
  "faq_read_title": "需要登录才能阅读吗？",
  "faq_read_body": "需要。检索、阅读原文和下载前请登录。各版本的权限见书目页。",
  "faq_cite_title": "怎样核对一段引文？",
  "faq_cite_body": "点开节选，核对所用版本、印刷页码和上下文。也可以在读者中心逐条核对。",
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
