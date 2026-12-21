"""One optional planning call, a fixed set of read tools, then at most one evidence selector.

The model never supplies destinations, object identifiers, SQL, tool parameters other than
literal terms, permissions or publication actions. The caller owns all of those.
"""
import re
from dataclasses import dataclass

from . import intelligent_sources as source

READ_TOOLS = {"identity": "人物消歧", "works": "作品", "passages": "原文", "relations": "关系", "path": "阅读顺序"}
AIMS = {"catalog", "curation", "quality"}
BASIC = re.compile(r"^(?:帮我)?(?:核对整本书|发布质检|查找相关作品|比较争议|检查书目|核对书目|核对(?:日期|出版年份|年份|书号|ISBN|DOI))$", re.I)
# Evaluate refusals before planning, open reference lookup or any other cloud action.
LOCAL_ONLY = re.compile(
    r"(?:勿|毋|禁|别|不|无需|拒绝|避免|关闭|取消|停止|不能|不要|不可|不准|切勿|请勿)"
    r"[\s\S]*?(?:联\s*网|连\s*网|网络|外\s*发|传输|发送|上传|调用|发给|发到|外部|在线|外网|云|模型|AI|GLM|检索|上网)"
    r"|(?:只|仅|限|留|在)[\s\S]*?(?:本\s*地|馆\s*内|本\s*机|书库\s*内|库\s*内|内网)"
    r"|(?:只|仅|限于)(?:能|可|在|依据|根据|参考|用|查|看|使用|检索|查阅)*\s*(?:本馆|馆藏|本库|书库)(?!外)"
    r"|离线|(?:云端|模型|联网|外发|外网|AI)\s*(?:禁用|关闭|停用|不要|不允许)"
    r"|offline|local[ -]only|(?:do not|don't|no|without|never)\b.*(?:internet|network|web|send|upload|cloud|online|ai|glm|model)",
    re.I,
)
WRITE = re.compile(r"直接发布|立即发布|替我发布|直接上架|自动上架|删除|解锁|撤回|合并条目|覆盖字段|修改权限")
TERM = re.compile(r"[\w·\-（）()《》 ]{2,40}")


@dataclass(frozen=True)
class Plan:
    aim: str
    terms: tuple
    tools: tuple
    focus: str
    angle: str
    online: bool
    cloud: bool

    @property
    def summary(self):
        return " · ".join(READ_TOOLS[k] for k in self.tools)


def parse_plan(obj, instruction):
    # Additional fields could represent unapproved tools or prompt-injected actions.
    if (set(obj) - {"aim", "terms", "tools", "focus", "angle"} or not isinstance(obj.get("aim"), str)
            or obj["aim"] not in AIMS
            or not isinstance(obj.get("tools", []), list) or not isinstance(obj.get("terms", []), list)):
        return {}
    if any(not isinstance(t, str) or t not in READ_TOOLS for t in obj.get("tools", [])):
        return {}
    terms = [t.strip() for t in obj.get("terms", []) if isinstance(t, str) and t.strip() in instruction
             and TERM.fullmatch(t.strip()) and source.public_line(t.strip())]
    terms = [t for t in terms if not any(t != other and t in other for other in terms)]
    focus = obj.get("focus")
    angle = obj.get("angle")
    return {"aim": obj["aim"], "tools": list(dict.fromkeys(obj.get("tools", [])))[:3],
            "terms": list(dict.fromkeys(terms))[:4],
            "focus": focus if isinstance(focus, str) and focus in source.SCALARS | source.GROUPS else "",
            "angle": angle if angle in ("context", "definition", "method", "dispute") else ""}


def route(data, values, actor, notes, *, default_task, default_terms, select):
    command = data["command"].strip()
    cloud, online = data["cloud"], data["online"]
    if LOCAL_ONLY.search(command):
        notes.append("已按要求只查馆内资料。")
        cloud = online = False
    if WRITE.search(command):
        notes.append("助手只核对资料。正式修改请在原编辑器中确认。")
        cloud = online = False
    book = data["kind"] in {"catalog", "manual"}
    task = default_task(data)
    compact = re.sub(r"\s+", "", command)
    if task == "catalog" and re.search(r"ISBN|DOI|书号|年份", compact, re.I):
        cloud = False
    chosen = {}
    if cloud and command and not BASIC.fullmatch(compact) and source.public_line(command):
        # A planning request contains only the explicitly authorized short instruction.
        chosen, _ = select("plan", [{"value": command}], actor, data["kind"], notes, False)
        if chosen and book:
            task = chosen["aim"]
        if not chosen:  # a failing provider must not be called again in this request
            cloud = False
    if book and re.search(r"质检|发布检查|上架前", command):
        task = "quality"
    terms = tuple(chosen.get("terms") or default_terms(command, values)) if task == "curation" else ()
    # Never turn a private issue's title into an implicit external query.
    if data["kind"] == "issue" and any(term not in command for term in terms):
        cloud = online = False
    focus = chosen.get("focus", "")
    if not focus:
        for name, pattern in (("isbn13", "ISBN|书号"), ("publication_year", "年份"), ("publisher", "出版社"),
                              ("authors", "作者"), ("translators", "译者"), ("title", "题名|书名")):
            if re.search(pattern, command, re.I):
                focus = name
                break
    steps = tuple(chosen.get("tools") or [])
    if task == "curation" and not steps:
        steps = (("relations", "passages") if re.search("争议|比较|反驳|关系|传承", command) else
                 ("identity", "works") if data["kind"] == "scholar" else ("works", "passages", "path"))
    angle = chosen.get("angle", "")
    if re.search(r"分歧|争议|反驳|批评|异议", command):
        angle = "dispute"
    return Plan(task, terms, steps if task == "curation" else (), focus, angle, online, cloud)
