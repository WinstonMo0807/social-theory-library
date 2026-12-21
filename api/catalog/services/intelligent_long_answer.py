"""Reading an answer is independent of adopting prose. Never execute model output."""
import hashlib
import re

import httpx
from django.core.cache import cache
from rest_framework.exceptions import PermissionDenied

from catalog import intelligent as ai
from catalog.models import EditorialRevision
from distribution import intelligent_budget as budget
from distribution.edge_budget import BudgetUnavailable
from . import intelligent_answers as qa, intelligent_library_context as index
from . import intelligent_dialog as dialog, intelligent_materials as materials
from .intelligent_frame import check_facts
from .intelligent_references import PRIVATE
from .intelligent_harness import LOCAL_ONLY, WRITE
from .intelligent_review import Changed
from .intelligent_sources import UNSAFE
from .publication_eligibility import public_editions


def purpose(data, out):
    q, section = data["question"], data["section"]
    focus, intent = out.get("focus"), out["intent"]
    if focus == "counter":
        return "反例"
    if focus == "lineage" or intent == "relations":
        return "谱系"
    if re.search("对读|阅读路径|阅读次序|选读|先读", q):
        return "对读"
    if re.search("导语|策划|选材|写一段导言", q):
        return "策划"
    if intent == "bio" or re.search("生平|传记|学术贡献|学术经历|(?:他|她)的贡献", q):
        return "人物"
    if intent == "history" or re.search("发展|阶段|分期|演变|沿革", q):
        return "发展"
    if section in ("work", "bibliography") and re.search("书介|提要|导读|简介|导言", q):
        return "书介"
    if data.get("guided") and re.search("解释机制|因果机制|如何解释|作用机制",q):
        return "机制"
    if focus == "compare" and out.get("context"):
        return "比较"
    if re.search("访谈|口述史|研究设计|田野|研究方法", q):
        return "方法"
    if section in ("issue","reading_path","timeline","topic") and not re.search("为何|为什么|证据呢|反例呢",q):
        return {"issue":"策划","reading_path":"对读","timeline":"发展","topic":"主题"}[section]
    if intent == "definition" or focus == "scope":
        return "概念"
    return "讨论"


def safe(value):
    return (isinstance(value, str) and bool(value.strip()) and not any(
        p.search(value) for p in (UNSAFE, ai.SENSITIVE, LOCAL_ONLY, WRITE, dialog.RESTRICT))
        and not re.search(r"(?i)prompt|越权|密钥|令牌|工具调用|https?://|[｜\r\n]", value))


def public_rows(card, actor):
    """Resolve public snapshots afresh, including edition, without using form values."""
    kind, obj, edition = dialog._load(card, actor)
    label = card["label"]
    if kind in ("node","scholar"):
        _, facts, public = qa.sources(kind,obj,"overview",edition)
        if not public or any(r["title"]=="年代疑点" for r in facts):
            return []
        return [(label, r["title"], r["text"]) for r in facts if r["share"]]
    if kind == "work":
        versions = public_editions().filter(work_id=obj.pk).select_related("active_catalog_revision")
        if edition:
            versions = versions.filter(pk=edition)
        versions = list(versions[:2])
        if len(versions)!=1:
            return []
        snap = versions[0].active_catalog_revision.snapshot or {}
        work, ed = snap.get("work") or {}, snap.get("edition") or {}
        if work.get("title")!=label:
            return []
        version = " · ".join(str(ed[k]) for k in ("version_label","publisher","publication_year") if ed.get(k))
        return [(label, "题名及版本", version or label), (label,"简介",work.get("abstract"))]
    if kind not in {"topic","discipline","subdiscipline","reading_path"}:
        return []
    if getattr(obj,"editorial_status",getattr(obj,"status",""))!="published":
        return []
    snap = EditorialRevision.objects.filter(target_type=kind,target_id=obj.pk,status="published").order_by(
        "-revision").values_list("materialized_preview",flat=True).first() or {}
    if snap.get("title" if kind=="reading_path" else "name")!=label:
        return []
    return [(label,title,snap[key]) for key,title in (
        ("description","说明"),("introduction","导读"),("learning_goal","阅读目标"),("problem_statement","核心问题")
    ) if snap.get(key) and snap[key]==getattr(obj,key,None)]


def topic_key(out):
    cards=out.get("context") or ([out["subject"]] if out.get("subject") else [])
    return [[c["kind"],str(c["id"]),str(c.get("edition_id") or "")] for c in cards]


def continuation(data,out,actor):
    # Keep the approved original question through repeated follow-ups. No previous model prose.
    q=data["question"]
    key=data.get("prior")
    if not key or data.get("keep_local") or not (dialog.RESUME.fullmatch(q) or
            re.search(r"刚才|继续|接着|展开|详细说|上次|两者|双方|追问|^那|^再|补充",q)):
        return {}
    saved=cache.get(f"stli:prompt:{actor.pk}:{actor.token_version}:{key}") or {}
    if saved.get("objects")!=topic_key(out) or not saved.get("question"):
        return {}
    return saved


def prepare(data, out, actor, q):
    frame = data.get("frame") or {}
    if (data.get("keep_local") or not safe(q) or out.get("matches") or out["intent"]=="page"
            or check_facts(data) or any(LOCAL_ONLY.search(f["value"]) or WRITE.search(f["value"])
                                        for f in frame.get("facts",[]))):
        return []
    cards = out.get("context") or ([out["subject"]] if out.get("subject") else [])
    if out["intent"]=="clarify":
        return []
    mode = purpose(data,out)
    if cards and len(cards)==1 and mode=="人物" and cards[0]["kind"]!="scholar":
        return []
    if cards and len(cards)==1 and data.get("object") and str(data["object"]["id"])==str(cards[0]["id"]):
        k,current,_=dialog._load(data["object"],actor)
        if qa.form_warning(data,k,current):
            return []
    lines = ["方向｜"+mode]+["问题｜"+q[i:i+48] for i in range(0,len(q),48)]
    if not all(len(r.encode("utf-16-le"))<=200 for r in lines):
        return []
    if data.get("selected") and mode in {"对读","策划"}:
        cards=[]
        for ref in data["selected"]:
            kind,obj,edition = dialog._load(ref,actor)
            card=materials.card(kind,obj)
            if edition:
                card["edition_id"]=str(edition)
            cards.append(card)
    if not cards and not out.get("discussion") and out["intent"] in {"bio","dates","history","definition","works"}:
        return []
    if not data.get("object") and data.get("form_name") and data["form_name"] not in q:
        return []
    if any(s in out["answer"] for s in ("暂不判断双方关系","请先核对","同名记录，请核对身份")):
        return []
    groups = []
    revisions=[]
    for card in cards:
        rows = []
        for label,title,text in public_rows(card,actor):
            if not text or not safe(label) or not safe(text) or PRIVATE.search(label) or PRIVATE.search(text):
                continue
            if mode=="发展" and title=="馆内年表":
                title="事件"
            prefix=f"依据｜{label} · {title}｜"
            # Keep exclusions with definitions. Do not turn the first half of a sentence into a fact.
            if text.endswith("…") or len((prefix+text).encode("utf-16-le"))>640:
                if title in ("定义","适用范围","题名及版本","事件"):
                    continue
                text=re.split(r"(?<=。)",text)[0]
                if not text.endswith("。"):
                    continue
            if len((prefix+text).encode("utf-16-le"))<=640:
                rows.append(prefix+text)
        if not rows:
            # Only the public question the editor explicitly previews, never a private record name.
            if len(cards)>1 or card["kind"] in ("scholar","node") or not data.get("object"):
                return []
            return lines if mode in ("策划","主题","对读","方法","讨论") else []
        # An unconfigured or unavailable index has no effect on the editor's existing page.
        # Never ask it to enrich a draft, a local-only request or an unresolved subject.
        if data.get("guided") and not PRIVATE.search(card["label"]) and safe(card["label"]):
            for fact in index.supplemental(card,actor,mode,safe):
                if PRIVATE.search(fact.label) or PRIVATE.search(fact.text):
                    continue
                extra=f"依据｜{card['label']} · 馆内索引 · {fact.label}｜{fact.text}"
                if len(extra.encode("utf-16-le"))<=620 and extra not in rows:
                    rows.insert(1,extra)
                    revisions.append([fact.source_id,fact.revision])
        groups.append(sorted(rows,key=lambda r:mode=="发展" and " · 事件｜" not in r))
    if revisions:
        out["fingerprint"]=hashlib.sha256(ai.pack([out["fingerprint"],revisions])).hexdigest()
    for i in range(6):
        for group in groups:
            if i>=len(group):
                continue
            trial=lines+[group[i]]
            if sum(row.startswith("依据｜") for row in trial)<=10 and len(ai.pack({"task":"answer","lines":trial}))<=2320:
                lines=trial
            elif i==0:
                return []
    return lines


# Only the model's visible prose is admitted. Never serialize transport metadata, reasoning or tools.
def visible(reply):
    text=reply.get("text")
    if (not isinstance(text,str) or not text.strip() or len(text.encode())>20000
            or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\u202a-\u202e\u2066-\u2069]|</?(?:think|reasoning|tool_call|script)\b|"
                         r"(?i:bearer\s+\S+|api[_ -]?key\s*[:=]|BEGIN (?:RSA )?PRIVATE KEY)",text,re.I)
            or text.lstrip().startswith(("{","~~~","```"))):
        raise ValueError("not visible prose")
    return text


def inspect(text, lines, limited):
    refs=[line[3:] for line in lines if line.startswith("依据｜")]
    used=list(dict.fromkeys(int(n) for n in re.findall(r"\[(\d{1,4})\]",text)))
    notes=[]
    if limited:
        notes.append("本次回答达到长度上限，末尾可能不完整。可以缩小问题再问。")
    paragraphs=[p.strip() for p in text.splitlines() if len(p.strip())>=16]
    if len(paragraphs)!=len(set(paragraphs)):
        notes.append("回答中有重复段落。已保留原文，选取时请留意。")
    if lines[0]=="方向｜发展" and not any(r.startswith("论文摘要 · ") for r in refs) and sum(" · 事件｜" in r for r in refs)<2:
        notes.append("可核对的年表事件不足两条，无法据此分期。资料少也不能说明流派发展有限。")
    if lines[0] in {"方向｜比较","方向｜对读","方向｜策划","方向｜书介"} and refs and all(
            any((" · "+title+"｜") in r for title in ("题名及版本","定义")) for r in refs):
        notes.append("只有题名或定义。对作者观点、因果和社会意义的解释仍需查原文。")
    if any(not 1<=n<=len(refs) for n in used):
        notes.append("有编号找不到对应材料，请勿按该编号引用。")
    if not refs:
        notes.append("本次只发送了问题。回答供讨论，未核实其中的事实。")
    elif not used:
        notes.append("回答未标明出处，请对照发送的材料。")
    elif all(1<=n<=len(refs) for n in used) and len(refs)>1 and len(used)<2 and lines[0] in {"方向｜对读","方向｜比较","方向｜谱系"}:
        notes.append("回答没有同时标出双方的依据。请分别核对原材料。")
    years=set(re.findall(r"(?<!\d)\d{4}(?!\d)",text))-set(re.findall(r"(?<!\d)\d{4}(?!\d)"," ".join(refs)))
    if lines[0]=="方向｜人物":
        for year,tag in re.findall(r"(\d{4})\s*年?\s*(出生|去世|逝世)",text):
            event="出生" if tag=="出生" else "去世"
            if not any(re.search(year+r"\s*年"+event,r) for r in refs if " · 人物档案｜" in r):
                notes.append("回答里的生卒年与档案未能对应，请先核对年份和人物身份。")
                break
    if years:
        notes.append("材料中未见这些年份，请核实后再采用。"+"、".join(sorted(years)[:8]))
    assertions=" ".join(p for p in map(str.strip,text.splitlines()) if not re.match("需补查|还需核对|有待核实|待查|需要补充",p)
                        and not p.endswith(("？","?")))
    # A question or a list of sources still to check is not itself a claim of influence.
    # Discussion of causal inference in a methods paper does not assert intellectual descent.
    genealogy=re.search(r"继承|师承|批判(?!实在论|性考察|性思维|理论)|受.{0,12}影响|传承|直接引证|奠定|始创|创立",assertions)
    revision=bool({"目标｜补查修订","目标｜跨文献修订","目标｜核对归属"}.intersection(lines))
    if revision:
        genealogy=re.search(r"继承|师承|受.{0,12}影响|传承|直接引证|奠定|始创|创立",assertions)
    if lines[0]=="方向｜谱系" or genealogy or (not revision and re.search("导致|因果",assertions)):
        notes.append("相似或先后出现都不能证明学术关系，缺少证据也不能排除关系。请核对双方原文。")
    if re.search(r"关键词|出现.{0,30}(?:视为|认定|判定)",text) and lines[0]=="方向｜谱系":
        notes.append("关键词只能帮助找段落。请核对是谁在说、引用了谁，以及前后文是否赞同该说法。")
    if any(re.search("不含|不包括|除外|仅限|不能|不适用",r) for r in refs):
        notes.append("原材料有限制条件，请核对回答有没有改变适用范围。")
    return {"text":text,"materials":refs,"warnings":notes,"limited":limited}


def generate(lines, actor, fingerprint, notes, *, review=False, lane="answer"):
    if not lines:
        raise PermissionDenied("当前内容不能发送给模型。")
    body=ai.pack({"task":lane,"lines":lines})
    key="stli:answer:1:"+hashlib.sha256(ai.pack([str(actor.pk),actor.token_version,fingerprint,lines])).hexdigest()
    cached=cache.get(key)
    if cached:
        if not review:
            notes.append("沿用本次回答，没有再次调用模型。")
        return cached
    if review:
        raise Changed()
    if not ai.configured():
        notes.append("智能服务暂时不可用。")
        return
    if not cache.add(key+":busy",True,timeout=85):
        notes.append("同一问题正在回答，请稍后查看。")
        return
    try:
        receipt, reply=ai.signed_turn(body,str(actor.pk),lane)
        text=visible(reply)
        usage=reply.get("usage")
        limited=bool(reply.get("limited")) or (isinstance(usage,dict) and
            usage.get("completion_tokens")== (budget.STUDY_OUTPUT if lane=="study" else budget.ANSWER_OUTPUT))
        budget.settle(receipt,str(actor.pk),usage)
        result=inspect(text,lines,limited)
        cache.set(key,result,timeout=1800)
        return result
    except BudgetUnavailable as exc:
        notes.append(str(exc))
    except (ValueError, KeyError, TypeError, AttributeError, OSError, httpx.HTTPError):
        notes.append("这次没能取得可显示的回答，已保留馆内资料。")
    finally:
        cache.delete(key+":busy")


def attach(data, actor, out, notes):
    prior=continuation(data,out,actor)
    question=data["question"]
    if prior:
        question=prior["question"]+"（追问）"+question
        if len(question)>240:
            from rest_framework.exceptions import ValidationError
            raise ValidationError("原问题和追问合起来超过 240 字。请用一句新问题概括要继续核对的内容。")
    lines=prepare(data,out,actor,question)
    if data.get("guided"):
        from . import intelligent_assignment as assignment
        lines,out["fingerprint"]=assignment.prepare(data,actor,out,lines,purpose(data,out),safe,question,prior.get("plan",{}))
    else:
        out["fingerprint"]=hashlib.sha256(ai.pack(
            ["answer-v1",out["fingerprint"],lines,str(data.get("object")),str(data.get("selected")),data["question"]])).hexdigest()
    out["public_lines"]=lines
    if not data.get("research") and data.get("fingerprint") and data["fingerprint"]!=out["fingerprint"]:
        raise Changed()
    if data.get("cloud") or data.get("review_answer"):
        reply=generate(lines,actor,out["fingerprint"],notes,review=data.get("review_answer",False),
                       lane="study" if out.get("study") else "answer")
        if reply:
            if data.get("guided"):
                reply={**reply,"warnings":list(reply["warnings"])}
                assignment.report(reply,out.get("study"))
            out["response"]=reply
            if data.get("cloud"):
                # Only the editor-approved question, scoped by owner. Never reuse an answer as evidence.
                token=hashlib.sha256(ai.pack([str(actor.pk),out["fingerprint"],"follow"])).hexdigest()
                plan={k:v for k,v in out.get("assignment",{}).items() if k in ("objective","checkpoint") and v}
                if out.get("study"):
                    plan.update(term=out["study"]["term"],providers=out["study"]["providers"])
                cache.set(f"stli:prompt:{actor.pk}:{actor.token_version}:{token}",
                          {"question":prior.get("question",data["question"]),"objects":topic_key(out),"plan":plan},timeout=1800)
                out["prompt_ref"]=token
    return out["fingerprint"]
