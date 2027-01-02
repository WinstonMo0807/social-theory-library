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
  home_title_left_lines: ["社会理论"],
  home_title_right_lines: ["文献与研究"],
  intro_lines: [
    "读社会学、人类学与民族学原著，",
    "查找引文和出处。",
  ],
  about_label: "关于书库",
  about_title: "关于社会理论书库",
  about_body: "读社会理论原著，查找引文和出处。",
  about_why_title: "为什么建设这座书库",
  about_why_body: "我们常在论文和课堂上读到同一句引文。作者在回应谁？紧接着又说了什么？回到原页，可以读到引文前后的论证。",
  about_feature_search_title: "我们收录什么",
  about_feature_search_body: "书库收录社会理论著作、论文和相关文献。书目页列出作者、版本、出版信息和简介。可获取的原文附在书目下。",
  about_feature_read_title: "如何阅读与引用",
  about_feature_read_body: "打开原文，按版本和页码核对引文。导读和评述由编者撰写，引用时请与作者原文分开。",
  about_feature_knowledge_title: "内容与来源",
  about_feature_knowledge_body: "书目以题名页和版权页为据，另参照出版社和图书馆的记录。",
  about_ingestion_title: "一本书如何入库",
  about_ingestion_body: "书库先提取文字，扫描件需做文字识别。编目员再核对书名、作者、版本、正文和关联资料，校订后发布。",
  about_access_title: "访问权限",
  about_access_body: "访客可以浏览书目和专题。检索、阅读原文和下载需登录，具体权限见各版本。",
  about_rights_title: "版权与资源来源",
  about_rights_body: "版权归原权利人所有。阅读和下载权限见各来源。如有疑问，请在反馈中附上书名和来源。",
  about_privacy_title: "隐私",
  about_privacy_body: "笔记、标注和阅读记录按账户分开保存。你可以在读者中心选择分享或授权使用的内容。",
  about_warning_title: "引用前请核对原页",
  about_warning_body: "文字识别、观点检索和自动分类都可能有误。引用时请以原书和所用版本的页码为准。",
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
