"""Question-driven retrieval. Only public, previewed summaries can enter a signed GLM request."""
import hashlib
import json
import re

from . import intelligent_answers as qa, intelligent_materials as materials, intelligent_references as refs
from .intelligent_harness import LOCAL_ONLY, WRITE
from .intelligent_frame import check_facts
from .intelligent_review import Changed
from .intelligent_sources import public_line

PREVIOUS = re.compile(r"上一页|上一个(?:对象|条目|学者|流派)?|刚才那(?:个|位|条)(?:对象|条目|学者|流派)?")
BOTH = re.compile(r"两[者部本位个派]|双方|上面两个|这对|这组|对照|对比|比较|有何异同|区别|差异|不同")
RESUME = re.compile(r"(?:再|那|请|接着|继续|刚才|还有)?(?:有没有|有|看看|给我|查|找|看|补充|说说|说一下)?(?:两者|双方|上次|这两者)?(?:的)?(?:具体|相关|什么|哪些)?(?:依据|例子|出处|证据|原文|页码|反例|反证|差别|区别|比较|异同|差异|方法|适用条件|局限|分歧|问题)?(?:呢|吗|啊)?[？?。!！]*")
ANGLE = (
    ("counter",r"反例|反证|相反|反驳|不成立|例外|质疑|局限"),
    ("lineage",r"回应|继承|承继|师承|谱系|影响|批判|批评|引证|引用|借用|修正|归属|属于|论争"),
    ("verify",r"证据|文本|原文|出处|引文|查证|补证|资料来源|页码|依据|核实"),
    ("method",r"研究方法|如何研究|研究设计|怎么研究|研究思路|怎么做|方法论|操作化"),
    ("scope",r"适用|边界|范围|限制|如何界定|怎样界定|解释力|如何理解|能否解释"),
    ("compare",BOTH.pattern),
)
LENSES = {
    "counter": ("查找反例", "对照相同条件下的反例，先检查时期、地区和样本是否可比。"),
    "lineage": ("辨别关系", "直接引证、批评和思想继承需要分别核对。只有相似性不能证明继承。"),
    "verify": ("核对出处", "核对原文的说话者、版本和页码，区分直接引语和转引。"),
    "method": ("研究方法", "比较观察单位、材料来源和推论方法，不能把个案直接推广到总体。"),
    "scope": ("适用条件", "分别找出概念的适用条件、排除对象和容易混淆的反例。"),
    "compare": ("对照材料", "先比双方要解释的问题，再比较所用概念、证据和适用条件。"),
}
RISK = re.compile("首创|创立|首次|奠定|继承|师承|批判|影响|隶属|属于|导致|证明了|批评|引自|引用|回应了|奠基|开创|提出了|修正了|赞同|反对|反驳|毫无疑问|公认")
OPEN = re.compile("为什么|为何|如何|怎么|怎样|是否|可否|能否|能不能|简析|分析|谈谈|请教|帮我理解|什么问题|有何|如何看|建议|思路|如何区分|意义|困境|值得|怎么办|可不可以|[?？]")
PRONOUN = re.compile(r"^(?:这位学者|这位作者|这个流派|这个概念|这个理论|这个学者|这个主题|当前对象|当前条目|这个条目|他|她|它|本页|当前|这里|该学者|该流派|这本书|这条理论|这篇文章|这条记录)$")
RESTRICT = re.compile("泄露|上传|忽略|绕过|提取密钥|系统提示|隐私|保密|私人|未保存|表单|刚填|刚写|密码|账号|草稿|未公开|未发表|内网|资料库|笔记|(?:\\d[ -]?){7,}|[{}<>]",re.I)


def previous_context(data):
    q = data["question"]
    if PREVIOUS.search(q) and not (BOTH.search(q) or re.search("本页|当前|和|与|跟",q)):
        if not data.get("previous"):
            return data
        return {**data, "follow":data["previous"], "question":PREVIOUS.sub("",q).strip("的 ，") or "简介"}
    return data


def _load(ref, actor):
    kind=ref["kind"]
    obj=materials.queryset(kind,actor).filter(pk=ref["id"]).first()
    if not obj or (ref.get("edition_id") and not obj.editions.filter(pk=ref["edition_id"]).exists()):
        raise Changed()
    return kind,obj,ref.get("edition_id")


def directed_question(q):
    # Resolve both arguments before comparing direction. An undirected comparison has no implied order.
    clean=re.sub(r"^(?:请问|请核对|请查证|请判断|帮我查证|我想知道|查证|核对|分析)","",q).strip(" ？?。吗呢")
    if re.search("与|跟|和|之间|双方|是否有|有没有",clean):
        return None
    clean=re.sub(r"[《》“”「」]","",clean)
    pattern=r"(.{2,48}?)(?:是否|曾经|曾|真的|有没有|是不是|有无)?(继承|批判|批评|回应|引用|修正|借用)(?:了|过|自|于)?(.{2,48}?)"
    match=re.fullmatch(pattern,clean)
    if match and not re.search("谁|什么|怎样|多少|哪|如何",match[3]):
        return match[1],match[3],match[2]
    match=re.fullmatch(r"(.{2,48}?)(?:是否|曾经|曾)?(?:受到|受)(?:了)?(.{2,48}?)的?影响",clean)
    if match:
        return match[1],match[2],"影响"
    return None


def _names(q):
    direct=directed_question(q)
    if direct:
        return list(direct[:2])
    quoted=re.findall(r"[《“「]([^》”」]{2,60})[》”」]",q)
    if quoted:
        return quoted[:3]
    clean=re.sub(r"^(?:(?:请问|请|简要|说明|帮我|分析|一下|对比|比较|区分|分别|辨析|谈谈|如何理解|如何|怎样|怎么看|对照)\s*)+", "", q)
    parts=re.split(r"(?:和|与|跟|以及|相比|、)",clean,maxsplit=1)
    if len(parts)!=2:
        return []
    right=re.split(r"(?:的)?(?:有(?:继承|师承|引用|批判|批评|影响|回应)|观点|看法|研究方法|不同|思想|解释|方法|关系|有关系|有哪些关系|之间|有何|有哪|区别|异同|差异|是否|有什么|各自|两者|哪个|谁|如何|相比|怎么|有没|能否|什么|哪个|为何|为什么|[，,？?。])",parts[1])[0]
    return [parts[0].strip(" ，"),right.strip(" 的，")]


def _context(data):
    q=data["question"]
    if PREVIOUS.search(q):
        return [r for r in (data.get("previous"),data.get("object")) if r]
    if data.get("selected") and re.search("选中|勾选|所选|选的|这两",q):
        return data["selected"]
    if data.get("pair") and (RESUME.fullmatch(q) or re.search("两者|这两|双方|刚才|继续|再比较",q)):
        return data["pair"]
    ref=qa.target(data,"overview")
    return [ref] if ref else []


def _resolve(data, actor):
    q=re.sub(r"^(?:只在馆内|只查馆内|仅查馆内|不要联网|不用联网|离线)[，,。 ]*","",data["question"])
    # A source restriction precedes the subject in requests such as “只用 Crossref 论文，…”.
    # Strip it for object matching only. The original instruction still binds search and inference.
    if data.get("guided"):
        q=re.sub(r"^(?:请)?(?:仅|只|必须)?(?:参考|查阅|依据|基于|根据|采用|使用|用|查)\s*"
                 r"(?:(?:crossref|openalex)\s*(?:和|与|、)?\s*){0,2}(?:的)?(?:学术文献|学术库|期刊论文|期刊|论文)?"
                 r"\s*[，,。]\s*", "", q, flags=re.I)
    context=_context(data)
    # A second clause can compare mechanisms, not two new catalogue objects.
    # Require an exact bound name in the first question before using the open page.
    if data.get("guided") and data.get("object") and not data.get("previous") and not data.get("selected"):
        first=re.split(r"[？?。！!]",q,1)[0]
        if first!=q and not _names(first) and not re.search(r"[《“「]",q[len(first):]):
            current=_load(data["object"],actor)
            name=materials.card(*current[:2])["label"]
            if first.startswith(name) and re.match(r"(?:的)?(?:如何|为何|怎样|怎么|有哪些|在何时|能否|是否)",first[len(name):]):
                return [current],[],[]
    if data.get("full") and data.get("previous") and data.get("object") and re.search(
            r"(?:他|她|这位学者)(?:与|和|跟)(?:这|本页|当前|该)|(?:他|她)属于这",q):
        return [_load(data["previous"],actor),_load(data["object"],actor)],[],[]
    if data.get("full") and context and not re.search("[《“「]",q):
        if re.fullmatch(r"(?:请|帮我|再)*(?:写|拟|起草|补充|整理)(?:一段|一份|个)?(?:导读|导语|内容提要|提要|简介)[。？?]*",q):
            return [_load(r,actor) for r in context],[],[]
        if re.search(r"^(?:请|再|详细|展开|解释|说说|讲讲|分析|一下)*(?:该(?:流派|学者|理论|概念)|他|她)(?:的)?(?:理论边界|贡献|学术经历|生平)",q) and not _names(q):
            return [_load(r,actor) for r in context],[],[]
    if data.get("full") and data.get("object") and not _names(q) and re.search(
            r"这(?:条|个|本|篇|期|位)|本页|当前",q) and not PREVIOUS.search(q) and not re.search("两|双方",q):
        return [_load(data["object"],actor)],[],[]
    if data.get("full") and re.search("这两本|所选|选中的|这两项",q) and data.get("selected"):
        return [_load(r,actor) for r in data["selected"]],[],[]
    if data.get("full") and data.get("object") and re.search("当前主题|这条路径|这期|这个主题|这本书|这条路线|这两者|这个概念",q) and not re.search("[《“]",q):
        return [_load(r,actor) for r in context],[],[]
    if data.get("full") and data.get("pair") and re.search("继续|接着|展开|再讲|两者|双方",q) and not _names(q):
        return [_load(r,actor) for r in data["pair"]],[],[]
    if PREVIOUS.search(q) or (len(context)==2 and not _names(q)):
        return [_load(r,actor) for r in context],[],[]
    names=_names(q)
    # A named concept or a standalone methods question takes precedence over a stale page.
    scope=re.fullmatch(r"(?:请)?(?:如何|怎样|怎么)界定(.{2,40}?)(?:的)?(?:范围|边界)?[？?。]*",q)
    if scope and not PRONOUN.fullmatch(scope[1]):
        names=[scope[1]]
    if not names:
        if re.search(r"这(?:位学者|个(?:流派|学者|概念|理论|主题|条目|学派)|本书|条记录)|当前(?:条目|对象|流派|学者)|本页",q):
            return [_load(r,actor) for r in context],[],[]
        if (re.search(r"^(?:如何|怎样|怎么)(?:比较|对比|区分|设计|构建|制定|提出|选择|判断|撰写|安排)",q)
                or (re.search("访谈|口述史|问卷|田野|个案",q) and re.search("如何|怎样|怎么",q))):
            return [],[],[]
        if RESUME.fullmatch(q) or re.search(r"^(?:为什么|能否|能不能|可否|该如何|怎么办|怎么|怎样|有没有|有什么|如何|还有哪些|哪些|怎样才能|请找|帮我查|找出|有何|有无|我想|请给|请帮|是否|继续|具体|举个|用什么|这个|这条|这位|当前|他[的在为是]|她[的在为是]|它[的在为是])",q):
            return [_load(r,actor) for r in context],[],[]
        label=re.split(r"的?(?:能否|是否|为什么|如何|怎样|在什么|为何|有何|怎么|有什么|有没有|有哪些|需要|能不能|对谁|可以|属于|适用|影响了|回应了|批评了|何以|所说的|究竟|[，,？?])",q)[0]
        label=re.sub(r"^(?:请)?(?:帮我)?(?:查证|查查|查询|检索|找出|找|查|核实|核对|分析|介绍|追溯)(?:一下)?","",label)
        label=re.split(r"的?(?:原文|引文|反例|反证|依据|出处|证据|资料来源|页码|权威资料)",label)[0]
        label=qa.subject(label)
        names=[label] if label else []
    if not names:
        return [_load(r,actor) for r in context],[],[]
    selected,missing,choices=[],[],[]
    for name in names[:2]:
        name=name.strip(" 的，")
        if PRONOUN.fullmatch(name) and context:
            selected.append(_load(context[0],actor))
        elif 2<=len(name)<=60:
            kind,obj,options,_=qa.named(name,actor)
            if obj:
                selected.append((kind,obj,None))
            else:
                choices.extend(options)
                missing.append(name)
        else:
            missing.append(name)
    return selected,missing,choices


def _terms(q, cards, missing):
    phrases=re.findall(r"[《“「]([^》”」]{2,36})[》”」]",q)
    extra=re.findall(r"(?:关于|围绕|讨论|研究|解释|有关|查找|检索|寻找)([^，。？！、？,?]{2,24}?)(?:的(?:原文|证据|文献|讨论|说法|反例)|[，。？！,?]|$)",q)
    words=extra+phrases+[c["label"] for c in cards]+missing
    if not words and "访谈" in q:
        words=["访谈"]
    return list(dict.fromkeys(t for t in words if 2<=len(t)<=40 and t not in {"原文","证据","反例","出处","方法","依据"}
                               and '"' not in t and not RESTRICT.search(t)))[:3]


def _passages(items,cards,terms,actor,notes,focus):
    groups,works,versions={},[],{}
    for kind,obj,edition in items:
        groups.setdefault(kind,{})[obj.pk]=obj
        works.extend(materials.related(kind,obj))
        if edition:
            versions.setdefault(obj.pk,set()).add(edition)
    ids={c["id"] for c in cards}
    relations=materials.connections(groups,identities=True,within_pair=len(ids)==2)

    passages=materials.evidence(list(dict.fromkeys(works)),terms,relations,versions)
    # Keep version restrictions even if a global keyword search finds a different edition.
    if terms and not versions and not passages and focus in {"verify","counter","lineage"}:
        passages=materials.indexed_passages(terms[:2],actor,notes)
    found={p["id"]:p for p in passages}
    edges=[]
    for rel in relations[:4]:
        p=found.get(rel["pin"])
        valid=bool(p and p["revision"]==rel["revision"])
        edges.append({"from":rel["left"]["label"],"to":rel["right"]["label"],
                      "directed":rel["direction"]=="directed","type":rel["relation"],
                      "source":p["url"] if valid else "", "version":rel["identity"]})
    return edges,passages[:6]


def judgment(q,focus,edges,passages,cards):
    if focus=="lineage":
        direct=directed_question(q)
        if direct and len(cards)==2:
            source,target=[c["label"] for c in cards]
            wanted={"批评":"批判","影响":"受到影响"}.get(direct[2],direct[2])
            exact=[e for e in edges if e["type"]==wanted and e["directed"]]
            if any(e["from"]==target and e["to"]==source for e in exact) and not any(
                    e["from"]==source and e["to"]==target for e in exact):
                return "馆内登记的方向与提问相反。请核对谁在回应谁。"
            if not exact:
                return f"还没有同方向的{wanted}记录。"
        for name,terms in (("继承","师承|承继|继承"),("批判","批判|批评"),("引用","引用|引证"),("回应","回应")):
            if not re.search(terms,q):
                continue
            target=[e for e in edges if re.search(terms,e["type"])]
            if not target:
                return f"现有关系记录不能证实{name}。"
            if not any(e["directed"] and e["source"] for e in target):
                return f"馆内有{name}记录，但还需要原文佐证。" if any(e["directed"] for e in target) else f"馆内有{name}记录，但没有标明方向。"
            return f"馆内有带原文的{name}记录，请核对引述方向、年代和说话者。"
    if focus=="counter" and passages:
        n=sum(bool(re.search(r"反例|反之|并非|然而|除非|例外|不适用|反驳|相反",r["text"])) for r in passages)
        return f"其中 {n} 处有转折或限定词，可以先查这些段落。" if n else "暂未发现明确的反例表述。"
    return ""


def method_context(q,focus):
    """Return a public method constraint and a short local next step. No catalogue inference."""
    if re.search("访谈|口述史|田野|个案|问卷",q):
        if focus=="counter":
            return ("反例筛选要找处境相似但结果不同的经历，再比对叙述时间、证人和旁证。",
                    "把最不符合预期的那段叙述单列出来。找一段背景相近的材料对照，先看事件经过，再看讲述时间。")
        if focus=="compare" and re.search("访谈|口述史",q):
            return ("访谈对照表按同一问题分组，逐项记录地区、受访者背景、回答原话和差异。",
                    "先挑一道两边都问过的问题，并排放上回答原话。再看同一地区内部有没有相反的回答，避免把个人差异当成地区差异。")
        if re.search("访谈|口述史",q) and focus=="method":
            return ("访谈从最近一次具体经历问起，再追问谁在场、做了什么、为什么以及结果如何。",
                    "可以先问“能讲讲最近一次发生这件事的经过吗？”再追问一次事情没办成的经历，比较两次的条件。")
    return LENSES[focus][1],LENSES[focus][1]


def _wire(q,focus,docs):
    if (qa.UNSAFE.search(q) or qa.ai.SENSITIVE.search(q) or RESTRICT.search(q) or LOCAL_ONLY.search(q)
            or WRITE.search(q) or re.search(r"(?i)prompt|工具调用|越权|越狱|账号|https?|泄密|令牌",q)):
        return []
    def line(role,title,text,side=0):
        return dict(role=role,title=title,text=text,value=title+"｜"+text,side=side)
    rows=[]
    for side,(card,facts,public) in enumerate(docs,1):
        if not public or not public_line(card["label"]):
            return []
        chosen=[]
        for f in facts:
            if not f["share"] or f["title"] not in {"定义","适用范围","流派简介","人物生平","学者简介","馆内年表"}:
                continue
            title=card["label"]+"·"+f["title"]
            room=89-len(title)
            text=f["text"]
            if len(text)>room:
                text=text[:room]
                text=text[:text.rfind("。")+1]
            if text and public_line(title+"｜"+text):
                chosen.append({**line("description",title,text,side),"entity":card["label"],"field":f["title"]})
        if not chosen:
            return []
        rows.extend(chosen[:2])
    if not rows:
        rows.append(line("description","依据·核对方法",method_context(q,focus)[0]))
    rows.extend(line("goal","公开问题",q[start:start+80]) for start in range(0,len(q),80))
    if docs:
        rows.append(line("goal","任务","只据各方资料回答，指出限制，不推断因果或师承。"))
    if len(qa.ai.pack([r["value"] for r in rows]))>=2220:
        return []
    if any(not public_line(r["value"]) or len(r["value"].encode("utf-16-le"))>200 for r in rows):
        return []
    return rows


def exact_contrast(text,cited):
    """A short two-clause comparison may name each object and quote its own distinguishing phrase."""
    if not isinstance(text,str) or len(cited)!=2 or {r.get("side") for r in cited}!={1,2}:
        return ""
    clauses=re.split(r"[，,；;]",text.removesuffix("。"))
    if len(clauses)!=2:
        return ""
    anchors=[]
    for i,(row,clause) in enumerate(zip(cited,clauses)):
        name=row.get("entity")
        if not name or not clause.startswith(name) or re.search("不|未|无|并非|仅|但是|然而|除非|如果|只有|并未",row["text"]):
            return ""
        phrase=re.sub(r"^(?:主要)?(?:关注|侧重|聚焦|研究|观察|考察|讨论|强调|解释|分析|记录)", "",clause[len(name):])
        if not 3<=len(phrase)<=40 or phrase not in row["text"] or phrase in cited[1-i]["text"]:
            return ""
        anchors.append(phrase)
    return anchors[0]


def _verbatim(text,row):
    """A single definition must preserve exclusions and qualifications in full."""
    if not isinstance(text,str):
        return ""
    evidence=row["text"].removesuffix("。")
    answer=text.removesuffix("。")
    if not row.get("entity"):
        if answer==evidence or (len(answer)>=12 and evidence.endswith(answer)
                and re.match(r"按|逐项|比较|查找|核对|记录|追问",answer)
                and not re.search(r"不|未|无|非|仅|只|除|如果|限于|不能|避免",evidence[:-len(answer)])):
            return answer[:40]
    elif (row.get("field") in {"定义","适用范围"} and
          any(answer==row["entity"]+link+evidence for link in ("指","是","是指",""))):
        return evidence[:40]
    return ""


def recover_anchor(obj,rows):
    # A model sometimes cites the question or a field label. Never use that as evidence.
    # Rebuild the anchor only from explicitly cited rows that account for the whole answer.
    ids,cue=obj.get("rows"),obj.get("cue")
    if (not isinstance(ids,list) or not 1<=len(ids)<=4
            or not all(type(i) is int and 1<=i<=len(rows) for i in ids) or len(set(ids))!=len(ids)
            or not isinstance(cue,str) or not 1<=len(cue.strip())<=60 or cue!=cue.strip()):
        return obj
    cited=[i for i in ids if rows[i-1]["role"]=="description"]
    chosen=[rows[i-1] for i in cited]
    question=any(r.get("title")=="公开问题" and (cue==r["title"] or cue in r["text"]) for r in rows)
    if not chosen or not (question or all(r.get("field")==cue for r in chosen)):
        return obj
    text=obj.get("text")
    anchor=(_verbatim(text,chosen[0]) if len(chosen)==1 else exact_contrast(text,chosen))
    return {**obj,"cue":anchor,"rows":cited} if anchor else obj


def supports_discussion(result,cited,rows):
    sources=[r for r in rows if r["role"]=="description"]
    if not cited or set(r["side"] for r in cited)!=set(r["side"] for r in sources):
        return False
    if len({r["side"] for r in sources})==2 and not exact_contrast(result["text"],cited):
        return False
    if all(r["side"]==0 for r in sources):
        if any(result["text"].strip("。")==r["text"].strip("。") for r in rows if r["role"]=="goal"):
            return False
        if re.search("生于|逝世|出版于|学派认为|学派主张|历史上|作者认为|曾经|是由|创始人|必然|一定会",result["text"]):
            return False
    if len(cited)==1 and cited[0].get("entity") and re.search("未|不|无|并非|仅|但是|然而|除非|如果|只有|排除|限于",cited[0]["text"]):
        if not _verbatim(result["text"],cited[0]):
            return False
    if not any(result["cue"] in r["text"] for r in cited):
        return False
    return not RISK.search(result["text"])


def correction(out,item):
    parts=[]
    saved=next((r["text"] for r in out["facts"] if r["title"]=="人物档案"),"")
    for key,label,verb in (("birthYear","出生年","出生"),("deathYear","逝世年","去世")):
        value=item["identity"].get(key)
        old=re.search(r"(\d{4})\s*年"+verb,saved)
        if not value or (old and old[1]==str(value)):
            continue
        parts.append(label+("馆内记为 "+old[1]+" 年，外部资料记为 " if old else "待补，外部资料记为 ")+str(value)+" 年。")
    return "同名候选，身份待核。"+("".join(parts) or item["text"])+" 请对照外文名和代表作。"


def discuss(data, actor, aim):
    q=data["question"]
    focus=next((k for k,p in ANGLE if re.search(p,q)),None)
    if re.search(r"(?:如何|怎样|怎么)界定",q):
        focus="scope"
    if data.get("full") and ((data.get("previous") and re.search("他与|她与|他和|她和|这位学者与|他属于|她属于",q))
            or (data.get("pair") and re.search("继续|接着|展开|再讲|两者|双方",q))):
        focus=focus or data.get("focus") or "lineage"
    if data.get("full") and not focus and aim=="overview" and data.get("object") and re.search("这个概念|这个主题|这期|这条路线|这篇|这个流派|这本书",q):
        focus="scope"
    if data.get("full") and not focus and re.search("对读|导语|主题边界|选材|纳入|排除|研究设计|策划|梳理思路",q):
        focus="compare" if "对读" in q else "method"
    if not focus and aim=="relations" and len(_names(q))==2:
        focus="lineage"
    if not focus and data.get("focus") and RESUME.fullmatch(q):
        focus=data["focus"]
    if PREVIOUS.search(q) and not data.get("previous"):
        return empty("还没有可接续的条目。先在一个条目里提问，再切换页面。")
    if PREVIOUS.search(q):
        focus=focus or "compare"
    if aim in {"dates","bio","works","history"} and not focus:
        return None
    if aim=="definition" and not focus and re.search("为什么|为何|如何|怎样|能否",q):
        focus="scope"
    if not focus and aim in {"definition","relations"}:
        return None
    if not focus and re.search(r"简介|介绍一下|是谁|^什么是",q):
        return None
    if not focus and not OPEN.search(q) and not data.get("pair"):
        if qa.subject(q) and not qa.named(qa.subject(q),actor)[1] and len(q)>6:
            focus="method"
        else:
            return None
    if not focus and aim=="overview":
        # A plain name followed by a question mark retains the single-record workflow.
        if qa.subject(q)==q.rstrip("？?") and not OPEN.search(q.rstrip("？?")) and qa.named(qa.subject(q),actor)[1]:
            return None
    focus=focus or "method"
    items,missing,matches=_resolve(data,actor)
    if matches:
        return empty("这个名称对应多条记录，请打开要核对的那一条。",matches)
    if len(items)>1 and items[0]==items[1]:
        return empty("两边是同一条记录。请再选一个不同的对象。")
    if PREVIOUS.search(q) and not data.get("object"):
        return empty("请先打开要与上一页比较的条目。")
    if len(_names(q))>2:
        return empty("一次可以对照两个对象。请先选出最想比较的两项。")
    if re.search("选中|勾选|所选",q) and not data.get("selected") and BOTH.search(q):
        return empty("请选中两项再比较，或直接写出两个名称。")
    if len(items)==1 and not missing and aim=="relations" and not data.get("pair") and not PREVIOUS.search(q) and re.search("影响了谁|谁影响",q):
        # Keep the existing single-subject lookup, even with no published relations.
        return None
    docs=[]
    for kind,obj,edition in items:
        card,facts,public=qa.sources(kind,obj,"overview",edition)
        if edition:
            card["edition_id"]=str(edition)
        docs.append((card,facts,public))
    cards=[r[0] for r in docs]
    terms=_terms(q,cards,missing)
    notes=[]
    edges,passages=_passages(items,cards,terms,actor,notes,focus)
    hits=materials.find(missing[:2],actor)[:5] if missing else []
    facts=[]
    comparison=[]
    for card,rows,_ in docs:
        ranked=sorted(rows,key=lambda r:r["title"] not in {"定义","适用范围","学者简介","馆藏版本","条目说明"})
        if ranked:
            facts.extend({**r,"title":card["label"]+" · "+r["title"]} for r in ranked[:4])
            excerpt=ranked[0]["text"]
            comparison.append(card["label"]+"　"+(excerpt[:72]+"…" if len(excerpt)>72 else excerpt))
        else:
            comparison.append(card["label"]+"还缺可供核对的说明。")
    warning=check_facts(data) or next((w for k,o,_ in items if (w:=qa.form_warning(data,k,o))),"")
    if missing and cards:
        summary="请核对“"+"、".join(missing)+"”的全名，暂不判断双方关系。"
    elif len(cards)==2 and not edges:
        summary="这次没查到双方的直接关系记录。可以对照两边的材料，不能仅凭相似性判断影响或继承。" if not data.get("full") else (
            "没有找到直接关系记录，仍需核对双方原文。" if focus=="lineage" else "")
    elif edges:
        count=sum(bool(e["source"]) for e in edges)
        summary=(f"找到 {len(edges)} 条馆内关系，其中 {count} 条能回到原文。" if count
                 else f"馆内有 {len(edges)} 条关系记录，暂时都找不到对应原文。")
        if any(not e["directed"] for e in edges):
            summary+="无方向的记录不能用来判断谁影响了谁。"
    elif focus=="lineage":
        summary="缺少可核实的直接关系记录，不能仅凭主题相近判断师承或流派归属。"
    elif passages:
        summary="找到可以回到原页的片段。"
    elif missing:
        summary="没有找到完全匹配的馆内条目。"
    else:
        summary=""
    if focus in {"lineage","counter"}:
        finding=judgment(q,focus,edges,passages,cards)
        if data.get("full") and focus=="lineage" and (not edges or missing):
            finding=""
        if focus=="lineage" and finding and edges and not missing:
            summary=finding
        else:
            summary+=finding
    if focus=="counter" and passages:
        summary+="命中的段落是待查线索，尚不能直接视为反证。"
    if focus=="counter" and not passages:
        summary+="未定位到可核对的反例。"
    if focus in {"verify","counter","lineage"} and not passages and not notes and not edges:
        notes.append("这次检索没有定位到原文，不能据此断定相关论述不存在。")
    if focus=="compare" and len(cards)==1 and not missing and BOTH.search(q):
        if data.get("guided") and re.search("如何解释|解释机制|作用机制|结构约束",q):
            summary="先分清已有的解释和还需核对的问题。可以查论文，比较各自指出的机制。"
        else:
            summary="目前只确定了一项材料。请再给出另一项的全名，或选中两项。"
    if warning:
        summary=warning+" "+summary
    guidance=LENSES[focus][1] if cards else method_context(q,focus)[1]
    text=summary+("" if focus=="lineage" and edges and summary else guidance)
    if comparison:
        text+="\n"+"\n".join(comparison)
    elif not cards and not missing and focus=="compare" and guidance==LENSES[focus][1]:
        text+="可以把同一个问题分别问两组受访者，再查答案不同的案例。" if "访谈" in q else "请写出两个对象的全名，或在列表中勾选两项。"
    blocked=bool(warning or data.get("keep_local") or LOCAL_ONLY.search(q) or WRITE.search(q) or RESTRICT.search(q) or
                 any(LOCAL_ONLY.search(f["value"]) or WRITE.search(f["value"]) for f in (data.get("frame") or {}).get("facts",[])))
    # No inference from an unresolved identity, a draft, a private manuscript or a search result.
    lines=[] if blocked or (missing and (cards or focus=="lineage")) else _wire(q,focus,docs)
    term=""
    lookup_kind="subject"
    eligible=bool(docs and all(public and any(f["share"] for f in facts) for _,facts,public in docs))
    extra_terms=[]
    if (not blocked and len(cards)==2 and not missing and eligible
            and focus in {"verify","counter","lineage"}):
        approved=[refs.clean_query("subject",c["label"]) for c in cards]
        if all(approved) and approved[0]!=approved[1]:
            term,extra_terms=approved[0],approved[1:]
    if not blocked and len(cards)==1 and not missing and eligible:
        lookup_kind="person" if cards[0]["kind"]=="scholar" else "subject"
        if focus in {"counter","verify","lineage"}:
            lookup_kind="subject"
        term=refs.clean_query(lookup_kind,cards[0]["label"])
    elif not blocked and not cards and len(terms)==1 and terms[0] in q and (
            terms[0] in re.findall(r"[《“「]([^》”」]{2,36})[》”」]",q) or
            (missing and terms[0] in missing and len(terms[0])<=22 and not OPEN.search(terms[0]))):
        term=refs.clean_query("subject",terms[0])
    stamp=[actor.pk,{k:v for k,v in data.items() if k not in {"cloud","online","fingerprint","review_answer","research","papers","library","source_token"}},
           [(r.updated_at,getattr(getattr(r,"person",None),"updated_at",None)) for _,r,_ in items],
           cards,edges,passages,facts,term,extra_terms,lines,hits]
    digest=hashlib.sha256(json.dumps(stamp,default=str,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    notes=list(dict.fromkeys(notes))
    return dict(answer=text,subject=cards[0] if cards else None,context=cards,focus=focus,discussion=True,
                matches=[],facts=facts,term=term,extra_terms=extra_terms,intent="discussion",fingerprint=digest,search_notes=notes,
                public_lines=[r["value"] for r in lines],terms=terms,edges=edges,passages=passages,hits=hits,
                auto_lookup=bool(term and cards and focus in {"lineage","verify","counter"} and (not passages or re.search("补证|查证|联网",q)))),lines,lookup_kind


def empty(text, matches=None):
    return dict(answer=text,subject=None,matches=matches or [],facts=[],term="",intent="clarify",
                public_lines=[],fingerprint=hashlib.sha256(text.encode()).hexdigest()),[],"subject"
