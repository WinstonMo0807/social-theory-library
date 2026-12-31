import type { WelcomeConfig, WelcomeBook } from "./welcome";
export type SiteConfig = {
  welcome?: WelcomeConfig;
  welcome_books?: WelcomeBook[];
  site_name: string;
  home_hero_image?: string;
  home_hero_alt?: string;
  home_hero_rendition_id?: string | null;
  wordmark_lines: string[];
  home_title_left_lines: string[];
  home_title_right_lines: string[];
  intro_lines: string[];
  about_label: string;
  about_title: string;
  about_body: string;
  about_why_title: string;
  about_why_body: string;
  about_feature_search_title: string;
  about_feature_search_body: string;
  about_feature_read_title: string;
  about_feature_read_body: string;
  about_feature_knowledge_title: string;
  about_feature_knowledge_body: string;
  about_ingestion_title: string;
  about_ingestion_body: string;
  about_access_title: string;
  about_access_body: string;
  about_rights_title: string;
  about_rights_body: string;
  about_privacy_title: string;
  about_privacy_body: string;
  about_warning_title: string;
  about_warning_body: string;
  copyright_text: string;
  navigation: {
    home: string;
    explore: string;
    theory_schools: string;
    scholars: string;
    topics: string;
    search: string;
  };
  sections: {
    featured: string;
    recent: string;
    random: string;
    featured_topic: string;
    theory_schools: string;
    search: string;
    scholars: string;
  };
};

export const defaultSiteConfig: SiteConfig = {
  site_name: "社会理论书库",
  wordmark_lines: ["SOCIAL", "THEORY", "LIBRARY"],
  home_title_left_lines: ["社会理论的"],
  home_title_right_lines: ["问题与证据"],
  intro_lines: ["研读社会学、人类学与民族学文献，", "比较不同解释所依据的材料。"],
  about_label: "关于书库",
  about_title: "关于社会理论书库",
  about_body: "社会理论书库收录社会学、人类学与民族学文献，围绕具体研究问题编排原著、调查资料和学术史研究。",
  about_why_title: "研究问题与文献语境",
  about_why_body: "文献中反复出现的概念，在不同作者那里可能指向不同的经验现象。以社会团结为例，法律制裁的形式、组织成员的相互支持和集体仪式中的情感经验，各自需要不同的观察材料。书库将概念释义同具体著作和原文位置相联系，便于读者判断作者试图解释什么，论证又能支持多大范围的结论。",
  about_feature_search_title: "馆藏范围与编排",
  about_feature_search_body: "馆藏包括理论著作、社区调查、民族志、比较历史研究和学科史文献。同一作品可以同时归入多个主题。书目按作品组织，译者、出版者、卷次与出版时间按具体版本标注。",
  about_feature_read_title: "版本与引文核对",
  about_feature_read_body: "同一部作品的译本、增订本或分卷本可能采用不同的术语和篇章次序。引用时应核对所用版本的题名页、版权页及正文。扫描文件的页序与书内印刷页码不一致时，引用以所用版本的印刷页码为准。",
  about_feature_knowledge_title: "书目来源与编辑说明",
  about_feature_knowledge_body: "书目以所收版本的题名页、版权页为主要依据，参照出版机构和图书馆的记录。内容提要依据出版说明和馆本材料撰写，所据版本和出处留在编目记录中。学者介绍、概念释义和专题导读属于编辑性文字。书目之间的对读安排表达可供比较的问题，作者间的学术承继另须文献佐证。",
  about_ingestion_title: "文献整理与校订",
  about_ingestion_body: "入库时核对作品、版本和责任者，检查文件中的文字层。需要识别的扫描页经光学字符识别生成检索文本。书目、章节定位与导读分别校订，以便区分原书内容、识别结果和编辑说明。",
  about_access_title: "阅读与检索权限",
  about_access_body: "访客可浏览已公开的书目和专题。原文阅读、下载与检索须登录，实际可用范围以各版本的访问权限为准。",
  about_rights_title: "版权与资源来源",
  about_rights_body: "作品版权归原始权利人所有。原文访问与下载以所选来源显示的权限为准。若发现来源或授权问题，请通过反馈提供可核对的信息。",
  about_privacy_title: "隐私",
  about_privacy_body: "个人笔记、标注与阅读记录默认按账户隔离。分享或授权使用需要本人明确选择，可在读者中心查看和管理。",
  about_warning_title: "检索材料的使用限度",
  about_warning_body: "扫描件可能出现漏字、错字和分栏错序。检索节选有时省略论述的限定条件。正式引用前，请核对原书页面、前后文及版本信息。",
  copyright_text: "© 2026 社会理论书库",
  navigation: {
    home: "首页",
    explore: "书库检索",
    theory_schools: "理论流派",
    scholars: "学者",
    topics: "主题",
    search: "搜索",
  },
  sections: {
    featured: "精选馆藏",
    recent: "最近入库",
    random: "随机推荐",
    featured_topic: "精选主题",
    theory_schools: "理论流派",
    search: "搜索书库",
    scholars: "学者聚焦",
  },
};
