"""Private, read-only review copies for public evidence. No account or publishing code."""
from collections import defaultdict
from uuid import UUID

from catalog.services.retrieval.compiled_evidence import identity
from catalog.services.retrieval.weknora import require, revalidate_public


def inspect(compiled, sources):
    """Resolve each excerpt against its parent segments; do not assume a one-page anchor."""
    answers = []
    for card in compiled["cards"]:
        require(card["status"]=="pending" and card["attribution"]=="unresolved"
                and card["stance"]=="unresolved" and card["origin"]=="machine_excerpt")
        require(card["documents"] and len(set(card["documents"]))==len(card["documents"]))
        primary = None
        for doc in card["documents"]:
            source, text = sources[doc]
            require(source.access=="public" and card["revision"]==source.revision)
            pos = 0
            found = False
            for part in source.segments:
                if (part["page_number"] == card["page"] and
                        part["start"] <= card["start"] < card["end"] <= part["end"]):
                    begin = pos + card["start"] - part["start"]
                    value = text[begin:begin + card["end"]-card["start"]]
                    require(value == card["exact"] and card["address"] == identity(
                        [source.edition,source.revision,card["page"],card["start"],card["end"],value]))
                    found = True
                pos += part["end"]-part["start"]+1
            require(found)
            if primary is None:
                primary = source
        answers.append(dict(address=card["address"], anchor=primary.anchor, revision=primary.revision,
            page=card["page"], start=card["start"], end=card["end"], digest=primary.anchor_hash,
            link=(f"https://books.winstonmo.com/reader/{UUID(primary.asset)}?page={card['page']}"
                  f"&anchor={UUID(primary.anchor)}&revision={UUID(primary.revision)}")))
    require(len({r["address"] for r in answers})==len(answers))
    return answers


def topics(compiled, sources, generation, check):
    """Build extractive Wiki review material. Missing dependencies invalidate the whole entry."""
    check()
    refs = inspect(compiled,sources)
    cards = compiled["cards"]
    links = {}
    for index,topic in enumerate(compiled["topics"]):
        if index % 8 == 0:
            check()
        indices = topic["entries"]
        require(2 <= len(indices) == len(set(indices)) <= 12 and topic["term"]
                and topic["relation"]=="parallel_use" and topic["status"]=="pending"
                and topic["origin"]=="machine_concordance")
        require(all(type(i) is int and 0<=i<len(refs) for i in indices))
        require(all(topic["term"] in cards[i]["exact"] for i in indices))
        require(len({cards[i]["node"] for i in indices if cards[i]["node"]})>=2)
        require(topic["term"] not in links)
        links[topic["term"]] = [refs[i]["address"] for i in indices]
    documents = sorted({key for card in cards for key in card["documents"]})
    for offset in range(0,len(documents),20):
        check()
        revalidate_public({k:sources[k] for k in documents[offset:offset+20]},generation)
    return refs,links


def impact(links, changed):
    """Dependency analysis only. Never update a user's work or archive a page."""
    return sorted(term for term,required in links.items() if set(required).intersection(changed))


def checklist(compiled, refs, links):
    """No verbatim text in the work list. Reader access is checked at the destination."""
    grouped = defaultdict(list)
    for term,required in links.items():
        for address in required:
            grouped[address].append(term)
    names = {"example":"经验材料", "objection":"反驳或转折", "reported":"发言者",
             "definition":"定义", "comparison":"比较", "boundary":"适用范围",
             "sequence":"时间次序", "explanation":"解释"}
    lines = ["# 原文核页与跨节对读", "",
             "本机试验，全部待核。材料按 PDF 页码编号。阅读链接打开现有阅读器，需重新通过访问检查。",
             "先核对原页与区间，再分开记录发言者、作者态度、适用条件和反例。线索重复不证明赞同、批评或思想承继。",
             "此表只用于定位。请在既有 STL 编纂流程中审稿，修改本地副本不会发布或改变审核状态。",
             "", "## 同词跨节对读", "", "一个词还可能有不同含义。逐处对照，再决定是否需要建立关系。", ""]
    by_id = {r["address"]:r for r in refs}
    def link(k):
        ref = by_id[k]
        return f"[第 {ref['page']} 页]({ref['link']})"
    for term,keys in sorted(links.items()):
        require(len(term)==2 and all("\u3400"<=ch<="\u9fff" for ch in term))
        lines.append("- **"+term+"**　"+"、".join(link(k) for k in keys))
    lines += ["", "## 逐页核查", "", "区间按当前修订页文本的 Unicode 码点计，起点从零开始，终点不含。链接定位包含该句的原文段。", "",
              "|原页|句子区间|机器提示的核查事项|跨节词|", "|---|---|---|---|"]
    for card,ref in zip(compiled["cards"],refs,strict=True):
        require(card["address"] == ref["address"])
        hints = "、".join(names[k] for k in card["cues"])
        words = "、".join(sorted(grouped[ref["address"]])) or "—"
        lines.append(f"|{link(ref['address'])}|{ref['start']}–{ref['end']}|{hints}|{words}|")
    return "\n".join(lines)+"\n"
