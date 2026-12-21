"""Local evidence checks shared by the request filter and the response validator."""
import re
from itertools import combinations

SEPARATE = re.compile(r"初版|首版|首次出版|第[一1]版|再版|修订版|重印|印刷|再印|第[二三四五六七八九十2-9]版|出生|生于|逝世|卒于")
YEAR = re.compile(r"(?<!\d)\d{4}(?!\d)")
DENIAL = re.compile(r"不能证明|不代表|未(?:曾|记录)|并未|不赞成|不同意|不支持|无法判断|没有证据|不是")
LINK = {"引用":r"引用|引自|引述|转引|援引", "直接回应":r"回应|答复|答辩|反驳",
        "批评":r"批评|反对|批判|反驳", "借用":r"借用|借鉴|采用|沿用"}
WRITING = {"reading","prose"}
CONTEXT = {"description","passage","caption","relation","line","role","heading"}
EMPTY = {"", "未填写", "无", "未知", "暂无"}
CIRCUMSTANCE = re.compile(r"仅限|仅在|如果|除非|不|未|但是|然而|条件|限于|并非|若|只有")
WORD = re.compile(r"[a-zA-Z]{2,}|[\u3400-\u9fff]{2,}")


def tokens(text):
    return {word[i:i+2] for word in WORD.findall(text.lower()) for i in range(len(word)-1)}


def phase(text):
    m = SEPARATE.search(text)
    if not m:
        return ""
    return {"首版":"初版","首次出版":"初版","第一版":"初版","第1版":"初版",
            "生于":"出生","卒于":"逝世","再印":"重印","印刷":"重印"}.get(m[0],m[0])


def comparable(a, b):
    left, right = a["text"], b["text"]
    if left == right or {left,right} & EMPTY or a["role"] in {"goal","term"} or b["role"] in {"goal","term"}:
        return False
    if phase(left) and phase(right) and phase(left) != phase(right):
        return False
    # Different catalogue fields and different identified editions are not competing claims.
    labels = [row.get("title","").split("·") for row in (a,b)]
    if all(len(s)>1 for s in labels) and labels[0][-1] != labels[1][-1]:
        return False
    if any(re.fullmatch(r"馆藏\d+",s[0]) for s in labels):
        return False
    if a["role"] == b["role"] == "candidate" and a.get("title") == b.get("title"):
        return False
    if a["role"] == b["role"] == "description":
        if not tokens(left) & tokens(right) and not (phase(left) and phase(left)==phase(right)):
            return False
    return True


def repeat_headers(rows):
    pages = {}
    for r in rows:
        if r["role"] != "heading":
            continue
        match = re.search(r"第(\d+)页",r.get("title",""))
        if match:
            pages.setdefault(r["text"],set()).add(match[1])
    return {s for s,p in pages.items() if len(p)>1}


def useful(task, rows):
    roles = {r["role"] for r in rows}
    if task == "taxonomy":
        return "candidate" in roles and bool(roles & CONTEXT)
    if task == "consistency":
        return any(comparable(a,b) for a,b in combinations(rows,2))
    if task == "attribution":
        return any(r["role"]=="passage" for r in rows)
    if task == "relation" and "year" not in roles:
        return any(r["role"]=="relation" or (r["role"]=="passage" and
            any(re.search(pattern,r["text"]) for pattern in LINK.values())) for r in rows)
    if task == "prose" and not roles & CONTEXT:
        return not any(re.search(r"概括|总结|阐述|生平|学术贡献|主要结论|核心主张",r["text"]) for r in rows if r["role"]=="goal")
    return True


def exact_timeline(text, rows, chosen):
    """Permit multiple sentences only for an exact ordered list of dated, cited events."""
    indexed = [r for r in rows if r.get("answer_event")]
    selected = [r for r in chosen if r.get("answer_event")]
    if len(indexed) < 2 or indexed != selected:
        return False

    def normalize(line):
        line = re.sub(r"\s+", "", line)
        return re.sub(r"^([0-9]{4})(?:年[，,]?|·)", r"\1·", line)

    expected = [normalize(r["text"].rstrip("。")) for r in indexed]
    actual = [normalize(s) for s in text.removesuffix("。").split("。")]
    return actual == expected


def validate(task, obj, rows, chosen):
    kind, cue = obj["kind"], obj["cue"]
    if task=="structure":
        repeated=repeat_headers(rows)
        hit=any(r["text"] in repeated for r in chosen)
        if (hit and kind!="页眉") or (kind=="页眉" and not hit):
            raise ValueError("ambiguous repeated heading")
    if task=="identity" and kind=="同名":
        people=[r["text"].split(" · ") for r in chosen if r["role"]=="person"]
        if len({p[0] for p in people})!=1 or not all(len(p)>1 for p in people):
            raise ValueError("unsupported identity")
    if task=="taxonomy":
        candidate=next(r for r in chosen if r["role"]=="candidate" and cue in r["text"])
        support=[r for r in chosen if r["role"] in CONTEXT]
        if not support or not any(tokens(candidate["text"]) & tokens(r["text"]) for r in support):
            raise ValueError("no independent subject evidence")
        if "学科" in kind and not ("学科" in candidate.get("title","") or candidate.get("title")=="候选"):
            raise ValueError("wrong authority type")
        if candidate.get("title") == "主题" and kind not in {"研究主题", "讨论对象", "仅提及"}:
            raise ValueError("not a method or discipline")
        if candidate.get("title") in {"理论流派", "理论传统"} and kind in {"主要学科", "相关学科", "子学科", "研究主题"}:
            raise ValueError("not a school affiliation")
        if kind!="仅提及" and all(DENIAL.search(r["text"]) for r in support):
            raise ValueError("denied attribution")
    if task=="consistency":
        if not comparable(*chosen):
            raise ValueError("different publishing events")
        years=[set(YEAR.findall(r["text"])) for r in chosen]
        if all(years) and years[0]!=years[1] and all(phase(r["text"]) for r in chosen):
            if kind!="年代" or not YEAR.search(cue):
                raise ValueError("missing date evidence")
    if task=="attribution":
        target=next(r for r in chosen if r["role"]=="passage")
        context=[r for r in rows if r.get("group")==target.get("group") and r["role"] in {"passage","context"}]
        if any(r not in context for r in chosen):
            raise ValueError("mixed speakers")
        whole="".join(r["text"] for r in context)
        if re.search(r"说话者.{0,15}(?:不明|无法辨认)", whole) or (
                kind=="本人陈述" and re.search(r"转述|据他|引述|不赞成|他认为|引自",whole)):
            raise ValueError("ambiguous speaker")
    if task=="relation" and kind in LINK:
        a,b=chosen[0]["text"],chosen[1]["text"]
        direct=False
        for row in chosen[2:]:
            t=row["text"]
            if DENIAL.search(t):
                continue
            if row["role"]=="relation" and t.startswith(a+" → "+b+" · "):
                direct |= bool(re.search(LINK[kind],t.split(" · ")[-1]))
            if row["role"]=="passage":
                direct |= bool(re.search(re.escape(a)+r"[^。！？]{0,18}(?:"+LINK[kind]+r")[^。！？]{0,12}"+re.escape(b),t))
        if not direct:
            raise ValueError("unsupported predicate")
    if task=="edition":
        versions=[r["text"] for r in chosen if r["role"] in {"incoming","edition"}]
        if kind=="版次" and any("印" in text for text in versions):
            editions={v for value in versions for v in re.findall(r"第[一二三四五六七八九十0-9]+版",value)}
            if len(editions)<2 and not any("修订" in value for value in versions):
                raise ValueError("printing is not an edition")
    if task in WRITING:
        proof=[r["text"] for r in chosen if r["role"] in CONTEXT|{"candidate"}]
        text=obj["text"]
        if not any(cue in t for t in proof) or not any(tokens(text)&tokens(t) for t in proof):
            raise ValueError("task is not evidence")
        if any(r not in chosen and r["role"]=="candidate" and r["text"] in text for r in rows):
            raise ValueError("uncited title")
        if task=="prose" and any(r.get("answer_event") for r in rows):
            if not exact_timeline(text, rows, chosen):
                raise ValueError("timeline must preserve the source events and dates")
        elif task=="prose" and len(re.findall(r"[。！？]",text))>1:
            raise ValueError("one sourced sentence only")
        if re.search("直接争论|影响了|开创了|奠定了|首次提出|主张|提出了|证明了|反驳了",text) and not any(text in t for t in proof):
            raise ValueError("unsupported historical assertion")
        if task=="reading" and len([r for r in rows if r["role"]=="candidate"])>1 and any(
                re.search(r"对读|比较两",r["text"]) for r in rows if r["role"]=="goal") and kind!="对读":
            raise ValueError("expected two eligible titles")



def comparison_gap(obj, chosen, rows):
    """Keep only the two identified works if the question adds no usable comparison."""
    text=obj["text"]

    def normalize(value):
        return re.sub(r"[\W_]+","",value).casefold()

    if any(normalize(text)==normalize(r["text"]) for r in rows if r["role"]=="goal"):
        return "repeated"
    a,b=(tokens(r["text"]) for r in chosen[:2])
    if any(distinct and not distinct & tokens(text) for distinct in (a-b,b-a)):
        return "one_sided"
    return ""


def arrange(task,rows):
    """Optimize wire order without changing the numbers shown in the editor."""
    order=list(range(len(rows)))
    if task in WRITING and len(rows)>2:
        order.sort(key=lambda i: rows[i]["role"] in {"goal","term"})
    if task=="relation":
        links=[r["text"] for r in rows if r["role"]=="relation" and " → " in r["text"]]
        if len(links)==1:
            names=links[0].rsplit(" · ",1)[0].split(" → ",1)
            order.sort(key=lambda i:names.index(rows[i]["text"]) if rows[i]["text"] in names else 2)
    return order

# GLM selects evidence and a lens. The application quotes both titles verbatim.
LENSES = {
    "研究对象": "分别研究谁或什么现象",
    "研究方法": "各用什么方法，能回答哪些问题",
    "材料来源": "各用了哪些材料，能说明什么",
    "概念用法": "如何界定同一概念，范围有何不同",
    "适用条件": "讨论的情形各受哪些条件限制",
    "案例范围": "各选了哪些案例，范围有何不同",
}
GENERIC = tokens("研究 研究问题 调查 目录 导论 文选 选集 论文 版本 出版 阅读 材料 作品 方法 论集 中国 社会 第一 第二 比较 关系 理论 什么 如何 两种 问题 各自 对读 候选 简介 分析")


def comparison_question(angle, a, b, focus=""):
    if angle not in LENSES:
        raise ValueError("unknown comparison lens")
    # An identical title with two imprints needs edition comparison instead.
    a_title, b_title = [v.split(" · ", 1)[0] for v in (a, b)]
    left, right = tokens(a_title)-GENERIC, tokens(b_title)-GENERIC
    topic = tokens(focus)-GENERIC-tokens("两个地方 各自依据 哪些 什么材料 两项 分别 使用 研究对象 方法 选材 适用条件 如何比较 观察 同一 讨论 不同 有何")
    if (not left or not right or not left-right or not right-left
            or not (left & right or (left & topic and right & topic))
            or (topic and not (topic & (left | right)))):
        raise ValueError("no specific shared comparison")
    question = LENSES[angle]
    if angle == "概念用法":
        # Only carry a named concept from the question, without asserting it occurs in either book.
        concept = re.search(r"(?:中的|所谓|[“‘])([\u3400-\u9fff]{2,8}?)(?:概念|[”’])", focus)
        if concept:
            question = f"是否都用到“{concept[1]}”，各指什么"
    elif angle == "研究对象" and "的" in a_title and "的" in b_title:
        common = a_title.rsplit("的", 1)[1]
        if 2 <= len(common) <= 8 and b_title.endswith("的"+common):
            question = f"各涉及哪些人，{common}对谁适用"
    return f"《{a_title}》和《{b_title}》{question}？"
