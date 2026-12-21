"""Dated evidence files that may be opened in the native operations desk."""

REPORTS = {
    "retest": ("正式库 · 同一批原句复测", "STL_NATIVE_DESK_EXACT_RETEST_20261201", "正式库"),
    "desktop": (
        "正式库 · 逐书原句与前十条结果",
        "STL_NATIVE_DESK_RETRIEVAL_20261201",
        "正式库",
    ),
    "index": (
        "正式库 · 逐书索引核验",
        "STL_PUBLIC_VIEWPOINT_VERIFICATION_20261130",
        "正式库",
    ),
    "mcp": ("正式库 · 读者接口核验", "STL_PUBLIC_MCP_VERIFICATION_20261130", "正式库"),
    "wiki": (
        "八页文章 · Wiki 草稿与原文",
        "STL_ROLE_ARTICLE_WIKI_SOURCE_CHECK_20261130",
        "试验库",
    ),
    "references": (
        "文章核对点 · Wiki 引用",
        "STL_ROLE_WIKI_14_REFERENCES_20261130",
        "试验库",
    ),
    "pause": ("逐书深编 · 停用记录", "STL_CITATION_SCOPE_PAUSE_20261130", "试验库"),
    "citations": (
        "58 个测试版本 · 原页抽查",
        "STL_LIGHT_CITATIONS_58_20261130",
        "试验库",
    ),
}
